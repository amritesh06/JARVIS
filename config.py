"""Central configuration. Secrets come only from the environment / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv is a declared requirement
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
APPS_CONFIG = BASE_DIR / "config" / "applications.json"

if load_dotenv:
    load_dotenv(BASE_DIR / ".env")


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _float(value: str | None, default: float, lo: float, hi: float) -> float:
    try:
        return min(hi, max(lo, float(value)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    groq_api_key: str
    groq_model: str
    wake_word: str
    wake_sensitivity: float
    wake_gain: float
    input_device: str
    voice_name: str
    voice_rate: str
    debug: bool

    @property
    def has_api_key(self) -> bool:
        return bool(self.groq_api_key) and self.groq_api_key != "your_api_key_here"

    def __repr__(self) -> str:  # never leak the key
        return f"Settings(model={self.groq_model!r}, wake_word={self.wake_word!r}, debug={self.debug})"


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        groq_api_key=env.get("GROQ_API_KEY", "").strip(),
        groq_model=env.get("GROQ_MODEL", "openai/gpt-oss-20b").strip(),
        wake_word=env.get("WAKE_WORD", "hey_jarvis").strip(),
        wake_sensitivity=_float(env.get("WAKE_SENSITIVITY"), 0.5, 0.05, 0.99),
        wake_gain=_float(env.get("WAKE_GAIN"), 1.0, 0.5, 10.0),
        input_device=env.get("AUDIO_INPUT_DEVICE", "").strip(),
        voice_name=env.get("VOICE_NAME", "en-GB-RyanNeural").strip(),
        voice_rate=env.get("VOICE_RATE", "+0%").strip(),
        debug=_bool(env.get("DEBUG_MODE")),
    )


settings = load_settings()
