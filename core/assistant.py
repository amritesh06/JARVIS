"""Controller: wake/hotkey -> popup -> record -> transcribe -> handle -> speak -> standby.

Concurrency design
- At most one interaction ("run") is active. Each run owns a private cancel Event, so a
  cancelled/abandoned run can never be revived by the next activation.
- Slow work (the Groq/tool handler, speech playback) happens on worker threads that the
  run polls, so ESC frees the assistant immediately instead of waiting for a network call.
- A watchdog abandons any run that exceeds MAX_INTERACTION_S (e.g. a hung device), restores
  standby and the wake word, and ignores whatever the stuck thread does afterwards.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Callable

from core.speech_to_text import Transcriber, TranscriptionError
from core.state import State
from utils.audio import MicrophoneError, record_utterance
from utils.logger import get_logger

log = get_logger("assistant")

ACK_PHRASE = "Yes, I'm listening."
MAX_FOLLOW_UPS = 3
MAX_INTERACTION_S = 150.0
POLL_S = 0.1
EXIT_RE = re.compile(r"^\W*(exit|quit|goodbye|shut ?down|close)\s+jarvis\W*$", re.I)


def echo_handler(text: str) -> str:
    """Fallback handler (the real one is the Groq Brain)."""
    return f"You said: {text}"


class _Run:
    """One interaction. Identity (not equality) distinguishes it from later runs."""
    __slots__ = ("source", "cancel", "started", "timings", "timer")

    def __init__(self, source: str) -> None:
        self.source = source
        self.cancel = threading.Event()
        self.started = time.monotonic()
        self.timings: dict[str, float] = {}
        self.timer: threading.Timer | None = None


class Assistant:
    def __init__(self, popup, detector, transcriber: Transcriber, speaker,
                 handler: Callable[[str], object] = echo_handler,
                 on_exit: Callable[[], None] | None = None,
                 record: Callable = record_utterance, ack: str | None = ACK_PHRASE,
                 max_interaction_s: float = MAX_INTERACTION_S) -> None:
        self.popup, self.detector, self.stt, self.speaker = popup, detector, transcriber, speaker
        self.handler, self._on_exit, self._record, self._ack = handler, on_exit, record, ack
        self._max_s = max_interaction_s
        self._mu = threading.Lock()          # guards _current and run start/finish
        self._current: _Run | None = None
        self._idle = threading.Event()
        self._idle.set()
        self._state = State.STANDBY

    # ---------- observable state ----------
    @property
    def is_busy(self) -> bool:
        return self._current is not None

    @property
    def state(self) -> State:
        return self._state

    def wait_idle(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    # ---------- entry points (any thread) ----------
    def activate(self, source: str = "wake") -> bool:
        """Start an interaction. Returns False if one is already running."""
        run = self._begin(source)
        if run is None:
            log.info("Activation ignored (%s): already active", source)
            return False
        threading.Thread(target=self._interaction, args=(run,), daemon=True, name="jarvis-interaction").start()
        return True

    def cancel(self) -> None:
        """ESC pressed: abort the active interaction (no effect when idle)."""
        run = self._current
        if run is not None:
            run.cancel.set()
        self.speaker.stop()

    def notify(self, message: str) -> None:
        """Show and speak a standalone message (startup errors, watchdog). Skipped if busy."""
        run = self._begin("notify")
        if run is None:
            log.info("Notification skipped: assistant is busy")
            return
        threading.Thread(target=self._notify_run, args=(run, message), daemon=True, name="jarvis-notify").start()

    def show_executing(self, status: str) -> None:
        """Called by the brain when a tool starts running."""
        run = self._current
        if run is not None and not run.cancel.is_set():
            self._set(run, State.EXECUTING, status)

    def shutdown(self, timeout: float = 3.0) -> None:
        """Abort any active interaction and wait briefly for it to unwind."""
        self.cancel()
        self.wait_idle(timeout)

    # ---------- run lifecycle ----------
    def _begin(self, source: str) -> _Run | None:
        with self._mu:
            if self._current is not None:
                return None
            run = _Run(source)
            self._current = run
            self._idle.clear()
            self._state = State.ACTIVATING
        run.timer = threading.Timer(self._max_s, self._watchdog, args=(run,))
        run.timer.daemon = True
        run.timer.start()
        return run

    def _alive(self, run: _Run) -> bool:
        return self._current is run and not run.cancel.is_set()

    def _set(self, run: _Run, state: State, text: str | None = None) -> None:
        if self._current is run:
            self._state = state
            self.popup.set_state(state, text)

    def _cleanup_locked(self) -> None:
        """Return to standby. Everything here is non-blocking; call with _mu held."""
        for fn in (lambda: self.popup.set_level(0.0),
                   lambda: self.popup.set_state(State.STANDBY),
                   self.popup.hide,
                   lambda: getattr(self.handler, "reset", lambda: None)(),  # discard temporary context
                   self.detector.resume):
            try:
                fn()
            except Exception:
                log.exception("Cleanup step failed")
        self._current = None
        self._state = State.STANDBY
        self._idle.set()

    def _finish(self, run: _Run) -> None:
        with self._mu:
            if self._current is not run:
                log.warning("Late finish from an abandoned interaction ignored")
                return
            self._cleanup_locked()
        if run.timer:
            run.timer.cancel()
        t = run.timings
        log.info("Interaction finished; resuming wake word (%s, total %.1fs: listen %.1f, stt %.1f, think %.1f, speak %.1f)",
                 run.source, time.monotonic() - run.started, t.get("listen", 0), t.get("stt", 0), t.get("think", 0), t.get("speak", 0))

    def _watchdog(self, run: _Run) -> None:
        with self._mu:
            if self._current is not run:
                return
            log.error("Interaction exceeded %.0fs; abandoning it (%s)", self._max_s, run.source)
            run.cancel.set()
            self._cleanup_locked()
        self.speaker.stop()
        self.notify("Sorry, that took too long. Please try again.")

    # ---------- interaction ----------
    def _notify_run(self, run: _Run, message: str) -> None:
        try:
            self.popup.show()
            self._say(run, message)
        except Exception:
            log.exception("Notification failed")
        finally:
            self._finish(run)

    def _interaction(self, run: _Run) -> None:
        p = self.popup
        try:
            self.detector.pause()
            self.speaker.stop()
            if not self._alive(run):
                return
            p.set_transcript("")
            self._set(run, State.ACTIVATING)
            p.show()
            if self._ack:
                self._speak(run, self._ack)
            if not self._alive(run):
                return
            text = self._listen(run)
            turns = 0
            while text is not None and self._alive(run):
                p.set_transcript(text)
                if EXIT_RE.match(text):
                    self._say(run, "Goodbye.")
                    if self._on_exit:
                        self._on_exit()
                    return
                out = self._think(run, text)
                if out is None or not self._alive(run):
                    return
                reply, expects_reply = out
                self._say(run, reply)
                if not expects_reply or turns >= MAX_FOLLOW_UPS:
                    break
                turns += 1
                text = self._listen(run)
        except MicrophoneError as exc:
            self._say(run, str(exc))
        except Exception:
            log.exception("Interaction failed")
            self._say(run, "Something went wrong. Please try again.")
        finally:
            self._finish(run)

    def _listen(self, run: _Run) -> str | None:
        """Record and transcribe one utterance. None if cancelled or nothing usable."""
        self._set(run, State.LISTENING)
        t0 = time.monotonic()
        try:
            pcm = self._record(cancel=run.cancel, on_level=lambda v: self._alive(run) and self.popup.set_level(v))
        finally:
            self._tick(run, "listen", t0)
        if self._current is run:
            self.popup.set_level(0.0)
        if not self._alive(run):
            return None
        self._set(run, State.THINKING)
        t0 = time.monotonic()
        try:
            return self.stt.transcribe(pcm)
        except TranscriptionError as exc:
            self._say(run, str(exc))
            return None
        finally:
            self._tick(run, "stt", t0)

    def _think(self, run: _Run, text: str) -> tuple[str, bool] | None:
        """Run the handler on a worker thread; give up immediately if the run is cancelled."""
        box: dict = {}
        done = threading.Event()

        def work() -> None:
            try:
                box["out"] = self.handler(text)
            except Exception as exc:
                box["exc"] = exc
            finally:
                done.set()

        t0 = time.monotonic()
        threading.Thread(target=work, daemon=True, name="jarvis-handler").start()
        try:
            while not done.wait(POLL_S):
                if not self._alive(run):
                    log.info("Handler abandoned (cancelled)")
                    return None
        finally:
            self._tick(run, "think", t0)
        if "exc" in box:
            log.error("Command handler failed", exc_info=box["exc"])
            return "I'm sorry, I couldn't complete that.", False
        out = box["out"]
        if isinstance(out, str) or out is None:
            return out or "Done.", False
        return (getattr(out, "text", "") or "Done."), bool(getattr(out, "expects_reply", False))

    def _say(self, run: _Run, message: str) -> None:
        self._set(run, State.SPEAKING, message)
        self._speak(run, message)

    def _speak(self, run: _Run, message: str, timeout: float = 60.0) -> None:
        """Speak without blocking the run's responsiveness to cancel/abandon."""
        if not self._alive(run):
            return
        t0 = time.monotonic()
        done = threading.Event()
        try:
            self.speaker.speak(message, on_done=lambda ok: done.set())
            while not done.wait(POLL_S):
                if not self._alive(run) or time.monotonic() - t0 > timeout:
                    self.speaker.stop()
                    return
        finally:
            self._tick(run, "speak", t0)

    @staticmethod
    def _tick(run: _Run, key: str, t0: float) -> None:
        run.timings[key] = run.timings.get(key, 0.0) + time.monotonic() - t0
