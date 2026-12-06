"""Always-on local wake-word detection with openWakeWord.

Audio never leaves the machine. After a detection the detector pauses itself
(releasing the microphone) and stays paused until resume() is called.
"""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable

from utils.audio import SAMPLE_RATE, MicrophoneError, apply_gain, rms
from utils.logger import get_logger

log = get_logger("wake")

FRAME_SAMPLES = 1280  # 80 ms, the chunk size openWakeWord expects


class WakeWordError(RuntimeError):
    """Message is safe to speak to the user."""


class StreamTimeout(Exception):
    """No audio frame arrived within the read timeout (used by the stall watchdog)."""


class StreamStalled(RuntimeError):
    """The microphone stream stopped delivering audio."""


def sensitivity_to_threshold(sensitivity: float) -> float:
    """Higher sensitivity -> lower score threshold."""
    return min(0.95, max(0.1, 1.0 - float(sensitivity)))


class _QueueStream:
    """Callback-based mic stream whose read() times out instead of blocking forever."""

    def __init__(self, device=None) -> None:
        self._device = device
        self._q: queue.Queue = queue.Queue(maxsize=100)
        self._stream = None

    def _callback(self, indata, frames, time_info, status) -> None:
        try:
            self._q.put_nowait(bytes(indata))
        except queue.Full:
            pass  # drop audio rather than block the audio thread

    def __enter__(self):
        try:
            import sounddevice as sd
        except (ImportError, OSError) as exc:
            raise MicrophoneError("The audio library isn't available. Please run pip install sounddevice.") from exc
        try:
            self._stream = sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                             blocksize=FRAME_SAMPLES, device=self._device,
                                             callback=self._callback)
            self._stream.start()
        except Exception as exc:
            self._close()
            raise MicrophoneError("I couldn't access your microphone. Please check it is connected and allowed in Windows privacy settings.") from exc
        return self

    def read(self, n: int):
        try:
            return self._q.get(timeout=0.25), False
        except queue.Empty:
            raise StreamTimeout() from None

    def _close(self) -> None:
        st, self._stream = self._stream, None
        if st is not None:
            try:
                st.abort()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass

    def __exit__(self, *exc) -> None:
        self._close()


def _default_stream_factory():
    return _QueueStream()


def make_to_array(gain: float = 1.0):
    def to_array(frame: bytes):
        import numpy as np
        return np.frombuffer(apply_gain(frame, gain), dtype=np.int16)
    return to_array


def _default_model_factory(wake_word: str):
    try:
        import openwakeword
        from openwakeword.model import Model
    except ImportError as exc:
        raise WakeWordError("The wake word library isn't installed. Please run pip install openwakeword.") from exc
    try:
        return Model(wakeword_models=[wake_word], inference_framework="onnx")
    except Exception:
        log.info("Wake word model not found locally; downloading")
    try:
        openwakeword.utils.download_models([wake_word] if not wake_word.endswith(".onnx") else [])
        return Model(wakeword_models=[wake_word], inference_framework="onnx")
    except Exception as exc:
        raise WakeWordError("I couldn't load the wake word model. Connect to the internet once so it can download.") from exc


class WakeWordDetector:
    def __init__(self, on_detect: Callable[[], None], wake_word: str = "hey_jarvis",
                 sensitivity: float = 0.5, cooldown_s: float = 3.0,
                 on_error: Callable[[str], None] | None = None,
                 stall_s: float = 2.0, retry_delay_s: float = 1.0, max_delay_s: float = 5.0,
                 model_factory=_default_model_factory, stream_factory=None,
                 to_array=None, gain: float = 1.0, device=None) -> None:
        self._on_detect, self._on_error = on_detect, on_error
        self.wake_word = wake_word
        self._stem = Path(wake_word).stem
        self.threshold = sensitivity_to_threshold(sensitivity)
        self.cooldown_s = cooldown_s
        self.stall_s, self.retry_delay_s, self.max_delay_s = stall_s, retry_delay_s, max_delay_s
        self._model_factory = model_factory
        self._stream_factory = stream_factory or (lambda: _QueueStream(device))
        self._to_array = to_array or make_to_array(gain)
        self._last_miss = 0.0
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._released = threading.Event()
        self._released.set()
        self._thread: threading.Thread | None = None
        self._last_detect = -1e9

    # ---- pure detection logic ----
    def _score(self, scores: dict) -> float:
        if not scores:
            return 0.0
        matched = [float(v) for k, v in scores.items() if str(k).startswith(self._stem)]
        return max(matched) if matched else max(float(v) for v in scores.values())

    def _check(self, scores: dict, now: float) -> bool:
        if self._score(scores) < self.threshold or now - self._last_detect < self.cooldown_s:
            return False
        self._last_detect = now
        return True

    # ---- lifecycle ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._paused.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="jarvis-wake")
        self._thread.start()

    def pause(self, timeout: float = 2.0) -> None:
        """Stop listening and release the microphone (blocks until released)."""
        self._paused.set()
        self._released.wait(timeout)

    def resume(self) -> None:
        self._paused.clear()

    def stop(self) -> None:
        self._stop.set()
        self._paused.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3.0)

    @property
    def is_listening(self) -> bool:
        return bool(self._thread and self._thread.is_alive()) and not self._paused.is_set()

    def _fail(self, message: str) -> None:
        log.error("Wake word problem: %s", message)
        if self._on_error:
            try:
                self._on_error(message)
            except Exception:
                log.exception("on_error failed")

    def _loop(self) -> None:
        try:
            model = self._model_factory(self.wake_word)
        except WakeWordError as exc:
            self._fail(str(exc))
            return
        except Exception:
            log.exception("Wake word model load failed")
            self._fail("I couldn't start wake word detection.")
            return
        log.info("Wake word detection ready (threshold %.2f)", self.threshold)
        failures, reported = 0, False
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(0.05)
                continue
            self._released.clear()
            detected, got_audio = False, False
            try:
                with self._stream_factory() as stream:
                    log.info("Listening for wake word")
                    last_frame = time.monotonic()
                    while not (self._stop.is_set() or self._paused.is_set()):
                        try:
                            data, _overflow = stream.read(FRAME_SAMPLES)
                        except StreamTimeout:
                            if time.monotonic() - last_frame > self.stall_s:
                                raise StreamStalled("microphone stopped delivering audio") from None
                            continue
                        last_frame = time.monotonic()
                        got_audio = True
                        scores = model.predict(self._to_array(bytes(data)))
                        if self._check(scores, last_frame):
                            log.info("Wake word detected (score %.2f)", self._score(scores))
                            detected = True
                            self._paused.set()  # release the mic before anything else happens
                            try:
                                model.reset()
                            except Exception:
                                pass
                            break
                        sc = self._score(scores)
                        if 0.1 <= sc < self.threshold and last_frame - self._last_miss > 1.0:
                            self._last_miss = last_frame
                            log.debug("Near miss: score %.2f (needs %.2f)", sc, self.threshold)
            except Exception as exc:
                self._released.set()
                failures += 1
                if isinstance(exc, (MicrophoneError, StreamStalled)):
                    log.warning("Microphone stream problem (%d): %s", failures, exc)
                else:
                    log.exception("Wake word loop error (%d)", failures)
                if failures >= 3 and not reported:
                    reported = True
                    self._fail(str(exc) if isinstance(exc, MicrophoneError)
                               else "I keep losing the microphone, so I may not hear my wake word. You can still press Control Space.")
                self._stop.wait(min(self.max_delay_s, self.retry_delay_s * 2 ** (failures - 1)))
                continue
            self._released.set()
            if got_audio:
                failures, reported = 0, False
            if detected and not self._stop.is_set():
                try:
                    self._on_detect()
                except Exception:
                    log.exception("on_detect failed")
        self._released.set()


def run_diagnostic(wake_word: str = "hey_jarvis", gain: float = 1.0, seconds: int = 30, out=print, device=None) -> None:
    """Live mic level + wake-word score so you can tune gain/sensitivity."""
    model = _default_model_factory(wake_word)
    to_array, stem = make_to_array(gain), Path(wake_word).stem
    out(f"Say 'Hey Jarvis' a few times ({seconds}s). gain={gain}\n")
    best, win_level, win_score, win_start = 0.0, 0.0, 0.0, time.monotonic()
    end = win_start + seconds
    with _QueueStream(device) as stream:
        while time.monotonic() < end:
            try:
                data, _ = stream.read(FRAME_SAMPLES)
            except StreamTimeout:
                continue
            win_level = max(win_level, rms(apply_gain(data, gain)))
            scores = model.predict(to_array(data))
            matched = [float(v) for k, v in scores.items() if str(k).startswith(stem)] or [float(v) for v in scores.values()]
            win_score = max(win_score, max(matched, default=0.0))
            now = time.monotonic()
            if now - win_start >= 0.5:
                best = max(best, win_score)
                lvl_bar = "#" * min(20, int(win_level / 300))
                sc_bar = "#" * int(win_score * 20)
                out(f"mic {lvl_bar:<20} {win_level:6.0f} | score {sc_bar:<20} {win_score:4.2f}{'  <-- DETECT' if win_score >= 0.5 else ''}")
                win_level = win_score = 0.0
                win_start = now
    out(f"\nBest score: {best:.2f}  (clear 'Hey Jarvis' should reach 0.5+; if mic bars stay tiny, raise WAKE_GAIN)")
