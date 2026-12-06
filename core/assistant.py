"""Controller: wake/hotkey -> popup -> record -> transcribe -> handle -> speak -> standby."""
from __future__ import annotations

import re
import threading
from typing import Callable

from core.speech_to_text import Transcriber, TranscriptionError
from core.state import State
from utils.audio import MicrophoneError, record_utterance
from utils.logger import get_logger

log = get_logger("assistant")

ACK_PHRASE = "Yes, I'm listening."
MAX_FOLLOW_UPS = 3
EXIT_RE = re.compile(r"^\W*(exit|quit|goodbye|shut ?down|close)\s+jarvis\W*$", re.I)


def echo_handler(text: str) -> str:
    """Placeholder until the Groq brain arrives in Phase 4."""
    return f"You said: {text}"


class Assistant:
    def __init__(self, popup, detector, transcriber: Transcriber, speaker,
                 handler: Callable[[str], str] = echo_handler,
                 on_exit: Callable[[], None] | None = None,
                 record: Callable = record_utterance, ack: str | None = ACK_PHRASE) -> None:
        self.popup, self.detector, self.stt, self.speaker = popup, detector, transcriber, speaker
        self.handler, self._on_exit, self._record, self._ack = handler, on_exit, record, ack
        self._busy = threading.Lock()
        self._cancel = threading.Event()

    # ---- entry points (any thread) ----
    def activate(self, source: str = "wake") -> bool:
        """Start an interaction. Returns False if one is already running."""
        if not self._busy.acquire(blocking=False):
            log.info("Activation ignored (%s): already active", source)
            return False
        self._cancel.clear()
        threading.Thread(target=self._interaction, args=(source,), daemon=True, name="jarvis-interaction").start()
        return True

    def cancel(self) -> None:
        """ESC pressed: abort recording / speech."""
        self._cancel.set()
        self.speaker.stop()

    def notify(self, message: str) -> None:
        """Show and speak a standalone message (e.g. startup errors)."""
        def run() -> None:
            self.popup.show()
            self.popup.set_state(State.SPEAKING, message)
            self.speaker.speak_blocking(message)
            self.popup.set_state(State.STANDBY)
            self.popup.hide()
        threading.Thread(target=run, daemon=True).start()

    # ---- interaction ----
    def _interaction(self, source: str) -> None:
        p = self.popup
        try:
            self.detector.pause()
            self.speaker.stop()
            p.set_transcript("")
            p.set_state(State.ACTIVATING)
            p.show()
            if self._ack and not self._cancel.is_set():
                self.speaker.speak_blocking(self._ack)
            if self._cancel.is_set():
                return
            text = self._listen()
            turns = 0
            while text is not None and not self._cancel.is_set():
                p.set_transcript(text)
                if EXIT_RE.match(text):
                    self._say("Goodbye.")
                    if self._on_exit:
                        self._on_exit()
                    return
                reply, expects_reply = self._run_handler(text)
                if self._cancel.is_set():
                    return
                self._say(reply)
                if not expects_reply or turns >= MAX_FOLLOW_UPS:
                    break
                turns += 1
                text = self._listen()
        except MicrophoneError as exc:
            self._say(str(exc))
        except Exception:
            log.exception("Interaction failed")
            self._say("Something went wrong. Please try again.")
        finally:
            self._finish()

    def _listen(self) -> str | None:
        """Record and transcribe one utterance. Returns None if cancelled or nothing usable."""
        p = self.popup
        p.set_state(State.LISTENING)
        pcm = self._record(cancel=self._cancel, on_level=p.set_level)
        p.set_level(0.0)
        if self._cancel.is_set():
            return None
        p.set_state(State.THINKING)
        try:
            return self.stt.transcribe(pcm)
        except TranscriptionError as exc:
            self._say(str(exc))
            return None

    def _run_handler(self, text: str) -> tuple[str, bool]:
        try:
            out = self.handler(text)
        except Exception:
            log.exception("Command handler failed")
            return "I'm sorry, I couldn't complete that.", False
        if isinstance(out, str) or out is None:
            return out or "Done.", False
        return (getattr(out, "text", "") or "Done."), bool(getattr(out, "expects_reply", False))

    def _say(self, message: str) -> None:
        self.popup.set_state(State.SPEAKING, message)
        if not self._cancel.is_set():
            self.speaker.speak_blocking(message)

    def _finish(self) -> None:
        try:
            self.popup.set_level(0.0)
            self.popup.set_state(State.STANDBY)
            self.popup.hide()
        finally:
            self._cancel.clear()
            reset = getattr(self.handler, "reset", None)
            if callable(reset):
                try:
                    reset()  # discard this interaction's temporary context
                except Exception:
                    log.exception("handler reset failed")
            try:
                log.info("Interaction finished; resuming wake word")
                self.detector.resume()
            finally:
                self._busy.release()
