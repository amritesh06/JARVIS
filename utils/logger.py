"""Logging with secret redaction. Never log transcripts, audio or keys."""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

import config

_SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{10,}"),
    re.compile(r"(?i)(api[_-]?key\s*[=:]\s*)\S+"),
    re.compile(r"(?i)(bearer\s+)\S+"),
]


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for pat in _SECRET_PATTERNS:
            msg = pat.sub(lambda m: (m.group(1) if m.groups() else "") + "[REDACTED]", msg)
        record.msg, record.args = msg, ()
        return True


def setup_logging(debug: bool | None = None) -> logging.Logger:
    debug = config.settings.debug if debug is None else debug
    logger = logging.getLogger("jarvis")
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    flt = RedactingFilter()
    try:
        config.LOG_DIR.mkdir(exist_ok=True)
        fh = RotatingFileHandler(config.LOG_DIR / "jarvis.log", maxBytes=512_000, backupCount=2, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(flt)
        logger.addHandler(fh)
    except OSError:
        pass
    if debug:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        sh.addFilter(flt)
        logger.addHandler(sh)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"jarvis.{name}")
