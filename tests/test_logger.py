import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.logger import RedactingFilter


def test_redacts_keys():
    rec = logging.LogRecord("x", logging.INFO, "", 0, "key gsk_abcdefghij1234567890 and api_key=hunter2", None, None)
    RedactingFilter().filter(rec)
    assert "gsk_abcdefghij" not in rec.msg and "hunter2" not in rec.msg and "[REDACTED]" in rec.msg
