"""Microphone capture with silence detection. Audio lives only in memory."""
from __future__ import annotations

import io
import queue
import threading
import time
import wave
from array import array
from enum import Enum
from typing import Callable

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480


class MicrophoneError(RuntimeError):
    """Raised with a message that is safe to speak to the user."""


def rms(frame: bytes) -> float:
    """Root-mean-square of 16-bit mono PCM."""
    samples = array("h")
    samples.frombytes(frame[: len(frame) // 2 * 2])
    if not samples:
        return 0.0
    return (sum(s * s for s in samples) / len(samples)) ** 0.5


def apply_gain(frame: bytes, gain: float) -> bytes:
    """Scale 16-bit mono PCM by `gain`, clipping instead of wrapping."""
    if gain == 1.0:
        return frame
    samples = array("h")
    samples.frombytes(frame[: len(frame) // 2 * 2])
    out = array("h", (max(-32768, min(32767, int(x * gain))) for x in samples))
    return out.tobytes()


def pcm_to_wav(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class Verdict(Enum):
    CONTINUE = "continue"
    DONE = "done"            # user spoke, then went quiet
    NO_SPEECH = "no_speech"  # nothing said within the allowed time
    TIMEOUT = "timeout"      # hit the maximum length


class SilenceDetector:
    """Energy-based end-of-speech detector with a short noise calibration."""

    def __init__(self, frame_ms: int = FRAME_MS, silence_ms: int = 900, min_speech_ms: int = 250,
                 max_ms: int = 15000, no_speech_ms: int = 6000, min_threshold: float = 350.0,
                 max_threshold: float = 2500.0, calib_ms: int = 240, factor: float = 3.0) -> None:
        self.frame_ms = frame_ms
        self.silence_ms, self.min_speech_ms = silence_ms, min_speech_ms
        self.max_ms, self.no_speech_ms = max_ms, no_speech_ms
        self.min_threshold, self.max_threshold = min_threshold, max_threshold
        self.calib_ms, self.factor = calib_ms, factor
        self.threshold = min_threshold
        self.elapsed = self.speech_ms = self.silence_run = 0
        self._noise: list[float] = []

    @property
    def heard_speech(self) -> bool:
        return self.speech_ms >= self.min_speech_ms

    def feed(self, level: float) -> Verdict:
        self.elapsed += self.frame_ms
        if self.elapsed <= self.calib_ms:
            self._noise.append(level)
            if self.elapsed + self.frame_ms > self.calib_ms:
                avg = sum(self._noise) / len(self._noise)
                self.threshold = min(self.max_threshold, max(self.min_threshold, avg * self.factor))
            return Verdict.CONTINUE
        if level > self.threshold:
            self.speech_ms += self.frame_ms
            self.silence_run = 0
        else:
            self.silence_run += self.frame_ms
        if self.heard_speech and self.silence_run >= self.silence_ms:
            return Verdict.DONE
        if self.elapsed >= self.max_ms:
            return Verdict.TIMEOUT
        if not self.heard_speech and self.elapsed >= self.no_speech_ms:
            return Verdict.NO_SPEECH
        return Verdict.CONTINUE


class StreamTimeout(Exception):
    """No audio frame arrived within the read timeout."""


class StreamStalled(RuntimeError):
    """The microphone stream stopped delivering audio."""


class QueueStream:
    """Callback-based mic stream whose read() times out instead of blocking forever."""

    def __init__(self, device=None, read_timeout: float = 0.25) -> None:
        self._device, self._read_timeout = device, read_timeout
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
        except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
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
            return self._q.get(timeout=self._read_timeout), False
        except queue.Empty:
            raise StreamTimeout() from None

    def _close(self) -> None:
        st, self._stream = self._stream, None
        if st is not None:
            for fn in (st.abort, st.close):
                try:
                    fn()
                except Exception:
                    pass

    def __exit__(self, *exc) -> None:
        self._close()


def record_utterance(cancel: threading.Event | None = None,
                     on_level: Callable[[float], None] | None = None,
                     detector: SilenceDetector | None = None,
                     device: int | str | None = None,
                     stream_factory: Callable[[], object] | None = None,
                     stall_s: float = 2.0) -> bytes | None:
    """Record until the user stops speaking.

    Returns 16 kHz mono PCM, or None if nothing was said / cancelled.
    Raises MicrophoneError if there is no usable microphone or it stops responding.
    """
    det = detector or SilenceDetector()
    chunks: list[bytes] = []
    factory = stream_factory or (lambda: QueueStream(device))
    try:
        with factory() as stream:
            last_frame = time.monotonic()
            while not (cancel and cancel.is_set()):
                try:
                    data, _overflow = stream.read(FRAME_SAMPLES)
                except StreamTimeout:
                    if time.monotonic() - last_frame > stall_s:
                        raise MicrophoneError("My microphone stopped responding. Please check it and try again.") from None
                    continue
                last_frame = time.monotonic()
                frame = bytes(data)
                chunks.append(frame)
                level = rms(frame)
                if on_level:
                    on_level(min(1.0, level / 6000.0))
                verdict = det.feed(level)
                if verdict is Verdict.NO_SPEECH:
                    return None
                if verdict in (Verdict.DONE, Verdict.TIMEOUT):
                    return b"".join(chunks) if det.heard_speech else None
    except MicrophoneError:
        raise
    except Exception as exc:
        if exc.__class__.__name__ == "PortAudioError":
            raise MicrophoneError("I couldn't access your microphone.") from exc
        raise
    return None  # cancelled


def parse_device(value: str | None):
    """AUDIO_INPUT_DEVICE: blank -> default, digits -> device index, else a name substring."""
    if value is None or not str(value).strip():
        return None
    value = str(value).strip()
    return int(value) if value.isdigit() else value


def list_input_devices() -> list[str]:
    """Human-readable list of input devices for choosing AUDIO_INPUT_DEVICE."""
    try:
        import sounddevice as sd
        devices, apis = sd.query_devices(), sd.query_hostapis()
        default_in = sd.default.device[0]
    except (ImportError, OSError, Exception) as exc:
        raise MicrophoneError("I couldn't list audio devices.") from exc
    out = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] > 0:
            mark = "  (default)" if i == default_in else ""
            out.append(f"[{i}] {d['name']}  -  {apis[d['hostapi']]['name']}{mark}")
    return out
