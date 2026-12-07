import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.assistant import Assistant
from core.speech_to_text import TranscriptionError
from core.state import State
from utils.audio import MicrophoneError


class FakePopup:
    def __init__(self): self.events = []
    def show(self): self.events.append("show")
    def hide(self): self.events.append("hide")
    def quit(self): self.events.append("quit")
    def set_state(self, s, text=None): self.events.append((s, text))
    def set_transcript(self, t): self.events.append(("transcript", t))
    def set_level(self, v): pass
    def states(self): return [e[0] for e in self.events if isinstance(e, tuple) and isinstance(e[0], State)]


class FakeDetector:
    def __init__(self): self.log = []
    def pause(self): self.log.append("pause")
    def resume(self): self.log.append("resume")


class FakeSpeaker:
    def __init__(self): self.said, self.stops = [], 0
    def speak_blocking(self, t, timeout=60): self.said.append(t)
    def speak(self, t, on_done=None):
        self.said.append(t)
        if on_done: on_done(True)
    def stop(self): self.stops += 1


class FakeSTT:
    def __init__(self, text="open youtube", exc=None): self.text, self.exc = text, exc
    def transcribe(self, pcm):
        if self.exc: raise self.exc
        return self.text


def _rig(stt=None, record=None, handler=None, ack="Yes, I'm listening.", on_exit=None):
    p, d, s = FakePopup(), FakeDetector(), FakeSpeaker()
    kw = {"handler": handler} if handler else {}
    a = Assistant(p, d, stt or FakeSTT(), s, record=record or (lambda **k: b"pcm"), ack=ack, on_exit=on_exit, **kw)
    return a, p, d, s


def _run(a):
    assert a.activate()
    assert _wait(lambda: not a.is_busy)


def _wait(cond, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if cond(): return True
        time.sleep(0.01)
    return False


def test_full_flow_states_and_detector_lifecycle():
    a, p, d, s = _rig()
    _run(a)
    assert p.states() == [State.ACTIVATING, State.LISTENING, State.THINKING, State.SPEAKING, State.STANDBY]
    assert s.said == ["Yes, I'm listening.", "You said: open youtube"]
    assert d.log == ["pause", "resume"]
    assert p.events[-1] == "hide"


def test_repeated_activation_ignored_while_busy():
    gate = threading.Event()
    a, p, d, s = _rig(record=lambda **k: (gate.wait(2), b"pcm")[1])
    assert a.activate()
    assert _wait(lambda: State.LISTENING in p.states())
    assert not a.activate() and not a.activate()
    gate.set()
    assert _wait(lambda: not a.is_busy)
    assert d.log == ["pause", "resume"]
    assert a.activate()  # works again afterwards
    assert _wait(lambda: not a.is_busy)


def test_silence_after_activation_speaks_error_and_returns_to_standby():
    a, p, d, s = _rig(stt=FakeSTT(exc=TranscriptionError("I didn't catch anything.")), record=lambda **k: None)
    _run(a)
    assert s.said[-1] == "I didn't catch anything." and d.log[-1] == "resume"


def test_mic_error_is_spoken_and_detector_resumes():
    def rec(**k): raise MicrophoneError("no mic")
    a, p, d, s = _rig(record=rec)
    _run(a)
    assert s.said[-1] == "no mic" and d.log == ["pause", "resume"]


def test_escape_while_listening_aborts_without_speaking_result():
    started = threading.Event()

    def rec(cancel, **k):
        started.set()
        cancel.wait(3)
        return None

    a, p, d, s = _rig(record=rec)
    assert a.activate()
    assert started.wait(2)
    a.cancel()
    assert _wait(lambda: not a.is_busy)
    assert s.said == ["Yes, I'm listening."] and d.log == ["pause", "resume"]
    assert p.events[-1] == "hide"


def test_handler_exception_gives_apology():
    def bad(text): raise RuntimeError("boom")
    a, p, d, s = _rig(handler=bad)
    _run(a)
    assert "couldn't complete" in s.said[-1]


def test_exit_command():
    exits = []
    a, p, d, s = _rig(stt=FakeSTT("Goodbye Jarvis."), on_exit=lambda: exits.append(1))
    _run(a)
    assert exits == [1] and s.said[-1] == "Goodbye."


def test_cancel_with_no_interaction_does_not_break_next_activation():
    a, p, d, s = _rig()
    a.cancel()
    _run(a)
    assert s.said[-1] == "You said: open youtube"


def test_notify_shows_and_hides():
    a, p, d, s = _rig()
    a.notify("Microphone problem")
    assert _wait(lambda: p.events and p.events[-1] == "hide")
    assert s.said == ["Microphone problem"]


class FakeBrain:
    """Handler returning Reply-like objects, with reset tracking."""
    def __init__(self, replies):
        self.replies, self.inputs, self.resets = list(replies), [], 0
    def __call__(self, text):
        self.inputs.append(text)
        return self.replies.pop(0)
    def reset(self): self.resets += 1


class R:
    def __init__(self, text, expects_reply=False): self.text, self.expects_reply = text, expects_reply


def test_follow_up_listening_for_confirmation_and_reset_at_end():
    texts = iter(["delete old.txt", "yes"])

    class Seq(FakeSTT):
        def transcribe(self, pcm): return next(texts)

    brain = FakeBrain([R("Are you sure?", True), R("Deleted.")])
    recs = []
    a, p, d, s = _rig(stt=Seq(), handler=brain, record=lambda **k: recs.append(1) or b"pcm")
    _run(a)
    assert brain.inputs == ["delete old.txt", "yes"] and len(recs) == 2
    assert s.said == ["Yes, I'm listening.", "Are you sure?", "Deleted."]
    assert brain.resets == 1 and d.log == ["pause", "resume"]


def test_follow_up_with_silence_ends_politely():
    seq = iter(["delete it"])

    class Seq(FakeSTT):
        def transcribe(self, pcm):
            try: return next(seq)
            except StopIteration: raise TranscriptionError("I didn't catch anything.")

    brain = FakeBrain([R("Which file?", True)])
    a, p, d, s = _rig(stt=Seq(), handler=brain)
    _run(a)
    assert s.said[-2:] == ["Which file?", "I didn't catch anything."] and brain.resets == 1


def test_follow_ups_are_capped():
    brain = FakeBrain([R("Q?", True)] * 10)
    a, p, d, s = _rig(handler=brain)
    _run(a)
    assert len(brain.inputs) == 4  # first turn + 3 follow-ups
