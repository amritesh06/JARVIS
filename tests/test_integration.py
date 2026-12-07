"""End-to-end integration: wake word -> assistant -> STT -> brain -> tools -> speech -> standby.

Real: WakeWordDetector, Assistant, Brain, Transcriber, ToolRegistry, FileManager, AppControl.
Faked: microphone/model, Groq, speakers, popup window, Windows shell.
"""
import functools
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.assistant import Assistant
from core.brain import Brain
from core.speech_to_text import MIN_AUDIO_BYTES, Transcriber, TranscriptionError
from core.state import State
from core.wake_word import WakeWordDetector
from tests.test_wake_word import Rig
from tools import app_control, browser, file_manager, system_info
from core.tool_registry import ToolRegistry
from utils import audio

PCM = b"\x10\x00" * MIN_AUDIO_BYTES


def wait(cond, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def call(name, args, cid="c1"):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


def msg(content=None, calls=None):
    return NS(content=content, tool_calls=calls)


# ---------------- fakes ----------------
class Popup:
    def __init__(self): self.events, self._lock = [], threading.Lock()
    def _add(self, e):
        with self._lock: self.events.append(e)
    def show(self): self._add("show")
    def hide(self): self._add("hide")
    def quit(self): self._add("quit")
    def set_state(self, s, text=None): self._add((s, text))
    def set_transcript(self, t): self._add(("transcript", t))
    def set_level(self, v): pass
    def states(self):
        with self._lock: return [e[0] for e in self.events if isinstance(e, tuple) and isinstance(e[0], State)]
    def last_state(self):
        s = self.states(); return s[-1] if s else None


class Speaker:
    """speak() completes instantly unless block_when(text) is true; stop() releases a blocked one."""
    def __init__(self): self.said, self.block_when, self._stop = [], None, threading.Event()
    def speak(self, text, on_done=None):
        self.said.append(text)
        self._stop = stop = threading.Event()
        if self.block_when and self.block_when(text):
            def run():
                stop.wait(5)
                if on_done: on_done(False)
            threading.Thread(target=run, daemon=True).start()
        elif on_done:
            on_done(True)
    def speak_blocking(self, text, timeout=60): self.speak(text, None)
    def stop(self): self._stop.set()


class Detector:
    def __init__(self): self.pauses = self.resumes = 0
    def pause(self): self.pauses += 1
    def resume(self): self.resumes += 1


class Groq:
    """Scripted chat client. Items: message | Exception | callable(request_index)->message. default repeats forever."""
    def __init__(self, *script, default=None):
        self.script, self.default, self.n, self._lock = list(script), default, 0, threading.Lock()
        self.chat = NS(completions=self)
    def create(self, **kw):
        with self._lock:
            i = self.n; self.n += 1
            item = self.script.pop(0) if self.script else self.default
        if callable(item): item = item(i)
        if isinstance(item, Exception): raise item
        return NS(choices=[NS(message=item)])


class ScriptSTT:
    def __init__(self, *items, default="what time is it"): self.items, self.default = list(items), default
    def transcribe(self, pcm):
        if pcm is None: raise TranscriptionError("I didn't catch anything.")
        item = self.items.pop(0) if self.items else self.default
        if isinstance(item, Exception): raise item
        return item


class APIConnectionError(Exception): pass
class RateLimitError(Exception): status_code = 429
class AuthenticationError(Exception): status_code = 401


class App:
    def __init__(self, groq=None, stt=None, record=None, detector=None, ack="Yes, I'm listening.", max_s=30.0,
                 apps=None, on_exit=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        for n in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
            (self.home / n).mkdir()
        self.trashed, self.launched = [], []
        browser._open = lambda url, new=0: True

        def trash(p):
            import shutil
            self.trashed.append(p); shutil.rmtree(p) if p.is_dir() else p.unlink()

        reg = ToolRegistry()
        system_info.register(reg)
        file_manager.register(reg, file_manager.FileManager(self.home, opener=lambda p: None, trasher=trash))
        app_control.register(reg, app_control.AppControl(
            apps or {"chrome": {"aliases": [], "paths": ["chrome.exe"], "process": "chrome.exe"}},
            popen=self.launched.append, shell_start=self._missing, is_running=lambda p: False, which=lambda n: None))
        self.popup, self.speaker = Popup(), Speaker()
        self.detector = detector or Detector()
        self.record_calls = 0
        base_record = record or (lambda **k: PCM)

        def counting_record(**k):
            self.record_calls += 1
            return base_record(**k)

        self.brain = Brain("k", "m", reg, client=groq or Groq(default=msg(calls=[call("get_current_time", {})])),
                           on_execute=lambda m: self.assistant.show_executing(m), sleep=lambda s: None)
        self.assistant = Assistant(self.popup, self.detector, stt or ScriptSTT(), self.speaker, handler=self.brain,
                                   record=counting_record, ack=ack, max_interaction_s=max_s, on_exit=on_exit)

    @staticmethod
    def _missing(name): raise FileNotFoundError(name)

    def run_once(self, timeout=5.0):
        assert self.assistant.activate("test")
        assert self.assistant.wait_idle(timeout), "interaction did not finish"

    def close(self):
        self.assistant.shutdown(1.0); self.tmp.cleanup()


# ---------------- wake word -> spoken result ----------------
def test_wake_word_through_to_spoken_answer_and_back_to_listening():
    rig = Rig(score=0.0)
    holder = {}
    det = WakeWordDetector(on_detect=lambda: holder["app"].assistant.activate("wake"), model_factory=rig.model_factory,
                           stream_factory=rig.stream_factory, to_array=lambda b: b, cooldown_s=0.2)
    app = App(detector=det)
    holder["app"] = app
    det.start()
    assert wait(lambda: rig.open)
    rig.score = 0.9                                      # "Hey Jarvis"
    assert wait(lambda: app.record_calls >= 1)
    rig.score = 0.0
    assert wait(lambda: app.assistant.wait_idle(0.01) and any(t.startswith("It's ") for t in app.speaker.said))
    states = app.popup.states()
    for s in (State.ACTIVATING, State.LISTENING, State.THINKING, State.EXECUTING, State.SPEAKING, State.STANDBY):
        assert s in states, s
    assert states.index(State.LISTENING) < states.index(State.THINKING) < states.index(State.SPEAKING)
    assert app.speaker.said[0] == "Yes, I'm listening."
    assert app.popup.events[-1] == "hide" and app.assistant.state is State.STANDBY
    assert wait(lambda: rig.open)                        # wake-word listening resumed
    det.stop(); app.close()


def test_repeated_wake_word_never_overlaps_and_always_recovers():
    rig, holder = Rig(score=0.9), {}
    active, peak, done = [0], [0], [0]
    lock = threading.Lock()

    def record(**k):
        with lock:
            active[0] += 1; peak[0] = max(peak[0], active[0])
        time.sleep(0.03)
        with lock:
            active[0] -= 1; done[0] += 1
        return PCM

    det = WakeWordDetector(on_detect=lambda: holder["app"].assistant.activate("wake"), model_factory=rig.model_factory,
                           stream_factory=rig.stream_factory, to_array=lambda b: b, cooldown_s=0.1)
    app = App(detector=det, record=record)
    holder["app"] = app
    det.start()
    assert wait(lambda: done[0] >= 3, 8)
    rig.score = 0.0
    assert app.assistant.wait_idle(3)
    det.stop()
    assert peak[0] == 1
    assert sum(t.startswith("It's ") for t in app.speaker.said) >= 3
    app.close()


def test_activation_storm_starts_exactly_one_interaction():
    app = App(record=lambda **k: (time.sleep(0.2), PCM)[1])
    results, barrier = [], threading.Barrier(40)

    def hit():
        barrier.wait(); results.append(app.assistant.activate("storm"))

    ts = [threading.Thread(target=hit) for _ in range(40)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count(True) == 1 and results.count(False) == 39
    assert app.assistant.wait_idle(5) and app.record_calls == 1
    app.run_once()                                        # and it works again afterwards
    assert app.record_calls == 2
    app.close()


# ---------------- ESC in every phase ----------------
def _esc_recovers(app, reached):
    assert app.assistant.activate("esc")
    assert wait(reached), "phase never reached"
    t0 = time.time()
    app.assistant.cancel()
    assert app.assistant.wait_idle(2.0), "assistant stayed busy after ESC"
    assert time.time() - t0 < 1.5
    assert app.assistant.state is State.STANDBY and app.popup.events[-1] == "hide"
    assert app.detector.resumes == app.detector.pauses == 1
    app.speaker.block_when = None
    app.run_once()                                        # next activation works normally
    assert app.speaker.said[-1].startswith("It's ")
    app.close()


def test_esc_while_acknowledging():
    app = App()
    app.speaker.block_when = lambda t: t == "Yes, I'm listening."
    _esc_recovers(app, lambda: app.speaker.said)


def test_esc_while_listening():
    app = App(record=lambda cancel, **k: (cancel.wait(5), None)[1])
    first = [True]
    base = app.assistant._record

    def rec(**k):
        if first[0]:
            first[0] = False
            return base(**k)
        return PCM
    app.assistant._record = rec
    _esc_recovers(app, lambda: app.popup.last_state() is State.LISTENING)


def test_esc_while_model_is_thinking_cancels_without_side_effects():
    gate = threading.Event()
    late = msg(calls=[call("create_folder", {"name": "ZZ", "location": "desktop"})])
    groq = Groq(lambda i: (gate.wait(5), late)[1], default=msg(calls=[call("get_current_time", {})]))
    app = App(groq=groq)
    assert app.assistant.activate("esc")
    assert wait(lambda: app.popup.last_state() is State.THINKING)
    t0 = time.time()
    app.assistant.cancel()
    assert app.assistant.wait_idle(2.0) and time.time() - t0 < 1.5   # didn't wait for the 5 s model call
    n = len(app.popup.events)
    gate.set(); time.sleep(0.4)                                      # the abandoned model reply arrives late
    assert not (app.home / "Desktop" / "ZZ").exists()                # ...and must not act
    assert len(app.popup.events) == n and not any("ZZ" in str(t) for t in app.speaker.said)
    app.run_once()
    assert app.speaker.said[-1].startswith("It's ")
    app.close()


def test_esc_while_speaking_the_answer():
    app = App()
    app.speaker.block_when = lambda t: t.startswith("It's ")
    _esc_recovers(app, lambda: any(t.startswith("It's ") for t in app.speaker.said))


# ---------------- watchdog / hung devices ----------------
def test_watchdog_recovers_from_a_hung_microphone_and_ignores_the_zombie():
    stuck, first = threading.Event(), [True]

    def record(**k):
        if first[0]:
            first[0] = False
            stuck.wait(5)                                # hung driver: ignores cancel
        return PCM

    app = App(record=record, max_s=0.4)
    assert app.assistant.activate("hang")
    assert wait(lambda: any("took too long" in t for t in app.speaker.said), 3)
    assert app.assistant.wait_idle(2) and app.detector.resumes >= 1
    app.run_once()                                       # fully usable again
    assert app.speaker.said[-1].startswith("It's ")
    n, said = len(app.popup.events), list(app.speaker.said)
    stuck.set(); time.sleep(0.4)                         # the zombie thread wakes up
    assert len(app.popup.events) == n and app.speaker.said == said and not app.assistant.is_busy
    app.close()


def test_stalled_microphone_gives_a_spoken_error_not_a_hang():
    class Dead:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n): time.sleep(0.01); raise audio.StreamTimeout()

    rec = functools.partial(audio.record_utterance, stream_factory=Dead, stall_s=0.1)
    app = App(record=rec)
    app.run_once()
    assert "stopped responding" in app.speaker.said[-1] and app.detector.resumes == 1
    app.close()


# ---------------- spec edge cases ----------------
def test_no_microphone_available():
    def rec(**k): raise audio.MicrophoneError("I couldn't access your microphone.")
    app = App(record=rec)
    app.run_once()
    assert app.speaker.said[-1] == "I couldn't access your microphone." and app.detector.resumes == 1
    app.close()


def test_user_says_nothing_after_activation():
    app = App(record=lambda **k: None, stt=Transcriber(client=NS()))   # real Transcriber refuses empty audio
    app.run_once()
    assert app.speaker.said[-1] == "I didn't catch anything." and app.popup.last_state() is State.STANDBY
    app.close()


def test_api_failures_are_spoken_plainly():
    cases = [(AuthenticationError(), "key was rejected"), (RateLimitError(), "usage limit"),
             (APIConnectionError(), "internet")]
    for exc, expected in cases:
        app = App(groq=Groq(default=exc))
        app.run_once()
        assert expected in app.speaker.said[-1], (exc, app.speaker.said)
        app.close()


def test_speech_recognition_api_failures_are_spoken():
    class Client:
        def __init__(self, exc): self.exc, self.audio = exc, NS(transcriptions=self)
        def create(self, **kw): raise self.exc

    for exc, expected in [(AuthenticationError(), "key was rejected"), (RateLimitError(), "rate limit"),
                          (APIConnectionError(), "internet")]:
        app = App(stt=Transcriber(client=Client(exc)))
        app.run_once()
        assert expected in app.speaker.said[-1], app.speaker.said
        app.close()


def test_invalid_folder_and_app_not_installed():
    groq = Groq(msg(calls=[call("create_folder", {"name": "X", "location": "C:\\Windows\\System32"})]),
                msg(calls=[call("open_application", {"name": "chrome"})]))
    app = App(groq=groq, stt=ScriptSTT("make x", "open chrome"))
    app.run_once()
    assert "only permitted to work inside" in app.speaker.said[-1]
    assert not (app.home / "Desktop" / "X").exists()
    app.run_once()
    assert "couldn't find Chrome" in app.speaker.said[-1] and app.launched == []
    app.close()


def test_goodbye_exits_cleanly():
    exits = []
    app = App(stt=ScriptSTT("Goodbye Jarvis"), on_exit=lambda: exits.append(1))
    app.run_once()
    assert exits == [1] and app.speaker.said[-1] == "Goodbye." and app.detector.resumes == 1
    app.close()


# ---------------- privacy / no memory ----------------
def test_pending_confirmation_never_survives_into_the_next_interaction():
    groq = Groq(msg(calls=[call("delete_file", {"name": "Keep"})]), msg("How can I help?"))
    records = [PCM, None]                                 # follow-up: user says nothing
    app = App(groq=groq, stt=ScriptSTT("delete Keep", "yes"), record=lambda **k: records.pop(0) if records else PCM)
    (app.home / "Desktop" / "Keep").mkdir()
    app.run_once()
    assert "Are you sure" in " ".join(app.speaker.said) and (app.home / "Desktop" / "Keep").exists()
    app.run_once()                                        # a bare "yes" later must not resurrect the deletion
    assert (app.home / "Desktop" / "Keep").exists() and app.trashed == []
    assert app.brain._history == [] and app.brain._pending is None   # context discarded at interaction end
    app.close()


def test_confirmed_delete_by_voice_in_one_interaction():
    groq = Groq(msg(calls=[call("delete_file", {"name": "Old"})]))
    app = App(groq=groq, stt=ScriptSTT("delete Old", "yes please"))
    (app.home / "Desktop" / "Old").mkdir()
    app.run_once()
    assert len(app.trashed) == 1 and not (app.home / "Desktop" / "Old").exists()
    assert any("Are you sure" in t for t in app.speaker.said) and "Recycle Bin" in app.speaker.said[-1]
    app.close()


def test_logs_contain_no_conversation_content():
    import logging
    secret = "my secret project phoenix"
    records = []

    class H(logging.Handler):
        def emit(self, r): records.append(r.getMessage())

    h = H(); lg = logging.getLogger("jarvis"); lg.addHandler(h); lg.setLevel(logging.DEBUG)
    app = App(groq=Groq(msg("Sure thing.")), stt=ScriptSTT(secret))
    try:
        app.run_once()
    finally:
        lg.removeHandler(h); app.close()
    assert not any(secret in r for r in records)
