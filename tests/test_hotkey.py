import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.hotkey import GlobalHotkey


def test_start_returns_false_off_windows():
    if sys.platform != "win32":
        h = GlobalHotkey(lambda: None)
        assert h.start() is False
        h.stop()
