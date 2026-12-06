import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.text_to_speech import Speaker, TTSError


class FakePlayer:
    def __init__(self, duration=0.05):
        self.played, self.duration, self.closed = [], duration, False

    def play(self, path, stop_event):
        assert os.path.exists(path)
        self.played.append(path)
        end = time.time() + self.duration
        while time.time() < end and not stop_event.is_set():
            time.sleep(0.01)

    def close(self): self.closed = True


def _synth(text, voice, rate, path):
    Path(path).write_bytes(b"mp3")


def test_speaks_and_cleans_up_temp_file():
    p = FakePlayer()
    s = Speaker(synthesize=_synth, player=p)
    s.speak_blocking("Certainly.")
    assert len(p.played) == 1 and not os.path.exists(p.played[0])


def test_speak_does_not_block():
    s = Speaker(synthesize=_synth, player=FakePlayer(duration=0.3))
    t0 = time.time()
    s.speak("hello")
    assert time.time() - t0 < 0.15
    s.stop()


def test_stop_interrupts_playback():
    results = []
    s = Speaker(synthesize=_synth, player=FakePlayer(duration=5))
    s.speak("long", on_done=results.append)
    time.sleep(0.1)
    t0 = time.time()
    s.stop()
    assert time.time() - t0 < 1.0 and results == [False]


def test_synth_failure_reports_not_ok_and_cleans_up():
    seen = {}

    def bad(text, voice, rate, path):
        seen["path"] = path
        raise TTSError("network")

    results = []
    s = Speaker(synthesize=bad, player=FakePlayer())
    s.speak_blocking("hi")
    s.speak("hi", on_done=results.append)
    s._thread.join(2)
    assert results == [False] and not os.path.exists(seen["path"])


def test_new_speech_replaces_old():
    p = FakePlayer(duration=3)
    s = Speaker(synthesize=_synth, player=p)
    s.speak("first")
    time.sleep(0.1)
    p.duration = 0.05
    s.speak("second")
    s._thread.join(2)
    assert len(p.played) == 2


def test_empty_text_calls_done():
    r = []
    Speaker(synthesize=_synth, player=FakePlayer()).speak("  ", on_done=r.append)
    assert r == [True]


def test_shutdown_closes_player():
    p = FakePlayer()
    Speaker(synthesize=_synth, player=p).shutdown()
    assert p.closed
