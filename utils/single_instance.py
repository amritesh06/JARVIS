"""Prevent multiple JARVIS instances (Windows named mutex; lock-file fallback)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_handle = None
_lock_fh = None


def acquire(name: str = "JARVIS_Assistant_SingleInstance") -> bool:
    """Return True if this process is the only instance."""
    global _handle, _lock_fh
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        _handle = kernel32.CreateMutexW(None, False, name)
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    path = Path(tempfile.gettempdir()) / f"{name}.lock"
    try:
        import fcntl

        _lock_fh = open(path, "w")
        fcntl.flock(_lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _lock_fh.write(str(os.getpid()))
        return True
    except (OSError, ImportError):
        return False


def release() -> None:
    global _handle, _lock_fh
    if _handle and sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.CloseHandle(_handle)
    if _lock_fh:
        _lock_fh.close()
    _handle = _lock_fh = None
