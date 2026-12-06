import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.wake_word import StreamTimeout, WakeWordDetector, WakeWordError, sensitivity_to_threshold
from utils.audio import MicrophoneError


class FakeStream:
    def __init__(self, owner): self.owner = owner
    def __enter__(self):
        self.owner.open_count += 1; self.owner.open = True; return self
    def __exit__(self, *a): self.owner.open = False
    def read(self, n):
        time.sleep(0.002); self.owner.reads += 1
        return b"\x00\x00" * n, False


class Rig:
    """Fake mic + model. Model reports `score` for every frame."""
    def __init__(self, score=0.0, key="hey_jarvis_v0.1"):
        self.score, self.key, self.open, self.open_count, self.reads, self.resets = score, key, False, 0, 0, 0
    def model_factory(self, name): return self
    def predict(self, arr): return {self.key: self.score}
    def reset(self): self.resets += 1
    def stream_factory(self): return FakeStream(self)


def _det(rig, hits, **kw):
    kw.setdefault("cooldown_s", 0.5)
    return WakeWordDetector(on_detect=lambda: hits.append(time.monotonic()), model_factory=rig.model_factory,
                            stream_factory=rig.stream_factory, to_array=lambda b: b, **kw)


def _wait(cond, t=2.0):
    end = time.time() + t
    while time.time() < end:
        if cond(): return True
        time.sleep(0.01)
    return False


def test_sensitivity_mapping():
    assert sensitivity_to_threshold(0.5) == 0.5
    assert sensitivity_to_threshold(1.0) == 0.1 and sensitivity_to_threshold(0.0) == 0.95


def test_score_matching_and_threshold():
    d = _det(Rig(), [], sensitivity=0.5)
    assert d._score({"hey_jarvis_v0.1": 0.8, "other": 0.99}) == 0.8
    assert d._score({"only_model": 0.3}) == 0.3
    assert d._score({}) == 0.0
    assert not d._check({"hey_jarvis": 0.49}, 100.0)
    assert d._check({"hey_jarvis": 0.5}, 100.0)


def test_cooldown_blocks_repeat_activation():
    d = _det(Rig(), [], cooldown_s=3.0)
    assert d._check({"hey_jarvis": 0.9}, 10.0)
    assert not d._check({"hey_jarvis": 0.9}, 11.0)
    assert d._check({"hey_jarvis": 0.9}, 13.1)


def test_no_detection_on_silence():
    rig, hits = Rig(score=0.01), []
    d = _det(rig, hits); d.start()
    assert _wait(lambda: rig.reads > 20)
    d.stop()
    assert hits == [] and not rig.open


def test_detection_fires_once_releases_mic_and_stays_paused_until_resume():
    rig, hits = Rig(score=0.9), []
    d = _det(rig, hits); d.start()
    assert _wait(lambda: len(hits) == 1)
    assert not rig.open and rig.resets == 1       # mic released at detection
    reads = rig.reads; time.sleep(0.1)
    assert rig.reads == reads and len(hits) == 1  # no more listening while paused
    d.resume()                                    # cooldown still suppresses an immediate re-trigger
    assert _wait(lambda: rig.open_count == 2)
    time.sleep(0.2)
    assert len(hits) == 1
    d.stop()


def test_pause_blocks_until_mic_released_then_resume():
    rig, hits = Rig(score=0.0), []
    d = _det(rig, hits); d.start()
    assert _wait(lambda: rig.open)
    d.pause()
    assert not rig.open
    d.resume()
    assert _wait(lambda: rig.open)
    d.stop()
    assert not rig.open


def test_mic_error_reported_once_but_detector_keeps_retrying():
    errs, attempts = [], []

    class Bad(Rig):
        def stream_factory(self):
            attempts.append(1)
            raise MicrophoneError("no mic")

    r = Bad()
    d = WakeWordDetector(on_detect=lambda: None, on_error=errs.append, model_factory=r.model_factory,
                         stream_factory=r.stream_factory, to_array=lambda b: b, retry_delay_s=0.01, max_delay_s=0.02)
    d.start()
    assert _wait(lambda: len(attempts) >= 8)
    d.stop()
    assert errs == ["no mic"]  # reported once, not on every retry


def test_stalled_stream_is_reopened_and_detection_resumes():
    hits = []

    class Stalling(Rig):
        def stream_factory(self):
            st = FakeStream(self)
            if self.open_count == 0:  # first stream never delivers audio
                def read(n):
                    time.sleep(0.01); raise StreamTimeout()
                st.read = read
            return st

    r = Stalling(score=0.9)
    d = WakeWordDetector(on_detect=lambda: hits.append(1), model_factory=r.model_factory,
                         stream_factory=r.stream_factory, to_array=lambda b: b,
                         stall_s=0.1, retry_delay_s=0.01, cooldown_s=0.5)
    d.start()
    assert _wait(lambda: len(hits) == 1)
    assert r.open_count >= 2
    d.stop()


def test_transient_read_error_recovers_silently():
    hits, errs = [], []

    class Flaky(Rig):
        def stream_factory(self):
            st = FakeStream(self)
            if self.open_count == 0:
                def read(n): raise RuntimeError("device glitch")
                st.read = read
            return st

    r = Flaky(score=0.9)
    d = WakeWordDetector(on_detect=lambda: hits.append(1), on_error=errs.append, model_factory=r.model_factory,
                         stream_factory=r.stream_factory, to_array=lambda b: b, retry_delay_s=0.01, cooldown_s=0.5)
    d.start()
    assert _wait(lambda: len(hits) == 1)
    d.stop()
    assert errs == []


def test_pause_resume_cycles_keep_working():
    rig, hits = Rig(score=0.0), []
    d = _det(rig, hits); d.start()
    for _ in range(10):
        assert _wait(lambda: rig.open)
        d.pause()
        assert not rig.open
        d.resume()
    assert _wait(lambda: rig.open)
    d.stop()


def test_model_failure_reported():
    errs = []

    def boom(name): raise WakeWordError("no model")

    d = WakeWordDetector(on_detect=lambda: None, on_error=errs.append, model_factory=boom, to_array=lambda b: b)
    d.start(); d._thread.join(2)
    assert errs == ["no model"]
