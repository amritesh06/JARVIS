"""Speech-to-text via Groq Whisper, with an optional local faster-whisper fallback."""
from __future__ import annotations

from utils.audio import SAMPLE_RATE, pcm_to_wav
from utils.logger import get_logger

log = get_logger("stt")

MIN_AUDIO_BYTES = SAMPLE_RATE * 2 // 4  # 0.25 s of 16-bit audio


class TranscriptionError(RuntimeError):
    """Message is safe to speak to the user."""


class Transcriber:
    def __init__(self, api_key: str = "", model: str = "whisper-large-v3-turbo",
                 client=None, local_fallback: bool = False, language: str | None = None) -> None:
        self.api_key, self.model, self.language = api_key, model, language
        self.local_fallback = local_fallback
        self._client = client
        self._local = None

    def _groq(self):
        if self._client is None:
            if not self.api_key or self.api_key == "your_api_key_here":
                raise TranscriptionError("My Groq API key isn't configured. Please add it to the dot env file.")
            try:
                from groq import Groq
            except ImportError as exc:
                raise TranscriptionError("The Groq library isn't installed.") from exc
            self._client = Groq(api_key=self.api_key, timeout=20.0)
        return self._client

    def transcribe(self, pcm: bytes | None) -> str:
        """Transcribe 16 kHz mono PCM. Empty/too-short audio is never sent."""
        if not pcm or len(pcm) < MIN_AUDIO_BYTES:
            raise TranscriptionError("I didn't catch anything.")
        wav = pcm_to_wav(pcm)
        try:
            text = self._remote(wav)
        except TranscriptionError as exc:
            if not self.local_fallback or "key" in str(exc).lower():
                raise
            log.warning("Groq transcription failed; trying local model")
            text = self._local_transcribe(pcm)
        text = (text or "").strip()
        if not text:
            raise TranscriptionError("I didn't catch that. Could you say it again?")
        return text

    def _remote(self, wav: bytes) -> str:
        client = self._groq()
        kwargs = {"file": ("command.wav", wav), "model": self.model, "response_format": "json", "temperature": 0.0}
        if self.language:
            kwargs["language"] = self.language
        try:
            result = client.audio.transcriptions.create(**kwargs)
        except Exception as exc:
            raise TranscriptionError(self._friendly(exc)) from exc
        return getattr(result, "text", None) or (result.get("text") if isinstance(result, dict) else "") or ""

    @staticmethod
    def _friendly(exc: Exception) -> str:
        name = exc.__class__.__name__
        status = getattr(exc, "status_code", None)
        if status in (401, 403) or name == "AuthenticationError":
            log.error("Groq rejected the API key")
            return "My Groq API key was rejected. Please check the dot env file."
        if status == 429 or name == "RateLimitError":
            return "I've hit the speech service's rate limit. Please try again in a moment."
        if name in ("APIConnectionError", "APITimeoutError", "ConnectError", "TimeoutError") or isinstance(exc, (ConnectionError, TimeoutError)):
            return "I can't reach the internet right now."
        log.error("Transcription failed: %s", name)
        return "I had trouble understanding the audio."

    def _local_transcribe(self, pcm: bytes) -> str:
        try:
            if self._local is None:
                from faster_whisper import WhisperModel
                self._local = WhisperModel("base.en", compute_type="int8")
            from array import array
            samples = array("h"); samples.frombytes(pcm)
            import numpy as np
            audio = np.frombuffer(samples, dtype=np.int16).astype("float32") / 32768.0
            segments, _ = self._local.transcribe(audio, language="en")
            return " ".join(s.text for s in segments)
        except ImportError as exc:
            raise TranscriptionError("I can't reach the speech service, and no offline model is installed.") from exc
        except Exception as exc:
            raise TranscriptionError("Offline transcription failed.") from exc
