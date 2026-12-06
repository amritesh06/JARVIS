"""System-wide Ctrl+Space hotkey (Windows RegisterHotKey via ctypes; no extra dependency)."""
from __future__ import annotations

import sys
import threading
from typing import Callable

from utils.logger import get_logger

log = get_logger("hotkey")

MOD_CONTROL, MOD_NOREPEAT = 0x0002, 0x4000
VK_SPACE = 0x20
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_HOTKEY_ID = 0x4A52  # arbitrary


class GlobalHotkey:
    def __init__(self, callback: Callable[[], None], modifiers: int = MOD_CONTROL, vk: int = VK_SPACE) -> None:
        self._cb, self._mods, self._vk = callback, modifiers | MOD_NOREPEAT, vk
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self.registered = False

    def start(self) -> bool:
        """Return True if the hotkey is active. False on non-Windows or if another app owns it."""
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, daemon=True, name="jarvis-hotkey")
        self._thread.start()
        self._ready.wait(2.0)
        return self.registered

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        self.registered = bool(user32.RegisterHotKey(None, _HOTKEY_ID, self._mods, self._vk))
        self._ready.set()
        if not self.registered:
            log.warning("Ctrl+Space is already in use by another program")
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    try:
                        self._cb()
                    except Exception:
                        log.exception("Hotkey callback failed")
        finally:
            user32.UnregisterHotKey(None, _HOTKEY_ID)
            self.registered = False

    def stop(self) -> None:
        if sys.platform == "win32" and self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
