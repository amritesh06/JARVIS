import math
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils import audio as a


def _frame(amp, n=a.FRAME_SAMPLES):
    s = array("h", [int(amp * math.sin(i * 0.3)) for i in range(n)])
    return s.tobytes()


def _run(levels, **kw):
    det = a.SilenceDetector(**kw)
    for lv in levels:
        v = det.feed(lv)
        if v is not a.Verdict.CONTINUE:
            return v, det
    return a.Verdict.CONTINUE, det


def test_rms_silence_and_tone():
    assert a.rms(b"") == 0.0
    assert a.rms(_frame(0)) == 0.0
    assert 1900 < a.rms(_frame(3000)) < 2300


def test_wav_roundtrip():
    import io, wave
    pcm = _frame(1000, 1600)
    with wave.open(io.BytesIO(a.pcm_to_wav(pcm)), "rb") as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, 16000, 2)
        assert w.readframes(w.getnframes()) == pcm


def test_speech_then_silence_is_done():
    levels = [100] * 10 + [3000] * 20 + [100] * 40
    v, det = _run(levels)
    assert v is a.Verdict.DONE and det.heard_speech


def test_only_silence_times_out_as_no_speech():
    v, det = _run([100] * 400)
    assert v is a.Verdict.NO_SPEECH and not det.heard_speech


def test_short_blip_is_not_speech():
    v, det = _run([100] * 10 + [3000] * 2 + [100] * 400)
    assert v is a.Verdict.NO_SPEECH


def test_continuous_speech_hits_max_length():
    v, _ = _run([100] * 10 + [3000] * 1000, max_ms=3000)
    assert v is a.Verdict.TIMEOUT


def test_noisy_room_raises_threshold():
    det = a.SilenceDetector()
    for _ in range(10):
        det.feed(800)
    assert det.threshold > 2000  # 3x noise floor, capped at 2500


def test_missing_sounddevice_gives_friendly_error():
    if "sounddevice" in sys.modules:
        return
    try:
        a.record_utterance()
    except a.MicrophoneError as e:
        assert "sounddevice" in str(e) or "microphone" in str(e).lower()
    except Exception as e:  # sounddevice present but no device
        assert False, e


def test_apply_gain_scales_and_clips():
    from array import array
    src = array("h", [100, -100, 20000, -20000]).tobytes()
    out = array("h"); out.frombytes(a.apply_gain(src, 3.0))
    assert list(out) == [300, -300, 32767, -32768]
    assert a.apply_gain(src, 1.0) is src


def test_parse_device():
    assert a.parse_device(None) is None and a.parse_device("  ") is None
    assert a.parse_device("3") == 3 and a.parse_device("Microphone Array") == "Microphone Array"


# ---- record_utterance with a fake stream (stall protection) ----
import threading as _th
import time as _time


class _FakeStream:
    def __init__(self, frames): self.frames = list(frames)
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, n):
        if self.frames:
            return self.frames.pop(0), False
        _time.sleep(0.01)
        raise a.StreamTimeout()


def test_record_returns_audio_after_speech_then_silence():
    frames = [_frame(100)] * 10 + [_frame(3000)] * 20 + [_frame(100)] * 40
    levels = []
    pcm = a.record_utterance(stream_factory=lambda: _FakeStream(frames), on_level=levels.append)
    assert pcm and len(pcm) >= 20 * a.FRAME_SAMPLES * 2 and max(levels) > 0.2


def test_record_no_speech_returns_none():
    assert a.record_utterance(stream_factory=lambda: _FakeStream([_frame(100)] * 300)) is None


def test_record_stalled_microphone_raises_instead_of_hanging():
    t0 = _time.time()
    try:
        a.record_utterance(stream_factory=lambda: _FakeStream([]), stall_s=0.1)
        assert False
    except a.MicrophoneError as e:
        assert "stopped responding" in str(e)
    assert _time.time() - t0 < 2


def test_record_cancel_and_open_failure():
    ev = _th.Event(); ev.set()
    assert a.record_utterance(cancel=ev, stream_factory=lambda: _FakeStream([_frame(3000)] * 5)) is None

    def boom(): raise a.MicrophoneError("no mic")
    try:
        a.record_utterance(stream_factory=boom)
        assert False
    except a.MicrophoneError as e:
        assert str(e) == "no mic"
