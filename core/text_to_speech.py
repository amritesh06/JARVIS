"""Edge TTS speech output, played with pygame without blocking the UI."""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
from typing import Callable

from utils.logger import get_logger

log = get_logger("tts")
SYNTH_TIMEOUT_S = 15.0


class TTSError(RuntimeError):
    pass


def _edge_synthesize(text: str, voice: str, rate: str, path: str) -> None:
    try:
        import edge_tts
    except ImportError as exc:
        raise TTSError("edge-tts isn't installed.") from exc

    async def _go() -> None:
        await asyncio.wait_for(edge_tts.Communicate(text, voice, rate=rate).save(path), timeout=SYNTH_TIMEOUT_S)

    try:
        asyncio.run(_go())
    except Exception as exc:  # network failures surface as aiohttp errors
        raise TTSError("Speech synthesis failed (network?)") from exc


class PygamePlayer:
    """Plays an audio file; stop() interrupts immediately."""

    def __init__(self) -> None:
        self._mixer = None

    def _init(self):
        if self._mixer is None:
            os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
            try:
                import pygame
                pygame.mixer.init()
            except ImportError as exc:
                raise TTSError("pygame isn't installed.") from exc
            except Exception as exc:
                raise TTSError("No audio output device is available.") from exc
            self._mixer = pygame.mixer
        return self._mixer

    def play(self, path: str, stop_event: threading.Event) -> None:
        mixer = self._init()
        mixer.music.load(path)
        mixer.music.play()
        while mixer.music.get_busy() and not stop_event.is_set():
            time.sleep(0.05)
        mixer.music.stop()
        mixer.music.unload()

    def close(self) -> None:
        if self._mixer is not None:
            try:
                self._mixer.quit()
            except Exception:
                pass
            self._mixer = None


class Speaker:
    """speak() returns immediately; speech runs on a worker thread."""

    def __init__(self, voice: str = "en-GB-RyanNeural", rate: str = "+0%",
                 synthesize: Callable[[str, str, str, str], None] = _edge_synthesize,
                 player: PygamePlayer | None = None) -> None:
        self.voice, self.rate = voice, rate
        self._synth = synthesize
        self._player = player or PygamePlayer()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def is_speaking(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def speak(self, text: str, on_done: Callable[[bool], None] | None = None) -> None:
        """Speak text. on_done(ok) is called from the worker thread when finished."""
        text = (text or "").strip()
        if not text:
            if on_done:
                on_done(True)
            return
        self.stop()
        with self._lock:
            self._stop = threading.Event()
            stop = self._stop
            self._thread = threading.Thread(target=self._run, args=(text, stop, on_done), daemon=True, name="jarvis-tts")
            self._thread.start()

    def speak_blocking(self, text: str, timeout: float = 60.0) -> None:
        done = threading.Event()
        self.speak(text, on_done=lambda ok: done.set())
        done.wait(timeout)

    def _run(self, text: str, stop: threading.Event, on_done) -> None:
        ok = False
        path = None
        try:
            fd, path = tempfile.mkstemp(suffix=".mp3", prefix="jarvis_")
            os.close(fd)
            self._synth(text, self.voice, self.rate, path)
            if not stop.is_set():
                self._player.play(path, stop)
            ok = not stop.is_set()
        except TTSError as exc:
            log.error("TTS failed: %s", exc)
        except Exception:
            log.exception("Unexpected TTS error")
        finally:
            if path:
                try:
                    os.remove(path)  # never keep generated audio
                except OSError:
                    pass
            if on_done:
                try:
                    on_done(ok)
                except Exception:
                    log.exception("TTS on_done failed")

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)

    def shutdown(self) -> None:
        self.stop()
        self._player.close()
