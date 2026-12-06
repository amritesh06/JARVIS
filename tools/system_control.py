"""Volume, screenshots, lock, shutdown and restart.

Volume uses the Windows Core Audio API through pycaw (exact levels, unlike
simulated media keys). Shutdown/restart are destructive tools, so the registry
requires spoken confirmation, and they start a 30-second countdown that can be
cancelled.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
from datetime import datetime

from core.tool_registry import Tool, ToolRegistry, ToolResult
from utils.logger import get_logger
from utils.validators import ValidationError, known_folders

log = get_logger("system")
SHUTDOWN_DELAY = 30


class PycawVolume:
    """Master volume via pycaw; raises ValidationError with install help if unavailable."""

    def _endpoint(self):
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        except (ImportError, OSError):
            raise ValidationError("Volume control needs the pycaw package. Please run pip install pycaw.") from None
        dev = AudioUtilities.GetSpeakers()
        endpoint = getattr(dev, "EndpointVolume", None)  # newer pycaw
        if endpoint is None:
            from ctypes import POINTER, cast
            endpoint = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        return endpoint

    def _com(self):
        try:
            import comtypes
            comtypes.CoInitialize()  # tools run on a worker thread
        except Exception:
            pass

    def get(self) -> int:
        self._com()
        return round(self._endpoint().GetMasterVolumeLevelScalar() * 100)

    def set(self, level: int) -> None:
        self._com()
        self._endpoint().SetMasterVolumeLevelScalar(max(0, min(100, level)) / 100.0, None)

    def get_mute(self) -> bool:
        self._com()
        return bool(self._endpoint().GetMute())

    def set_mute(self, muted: bool) -> None:
        self._com()
        self._endpoint().SetMute(1 if muted else 0, None)


def _grab():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=True)


def _run(args: list[str]) -> int:
    return subprocess.run(args, capture_output=True, timeout=10, shell=False).returncode  # noqa: S603 - fixed args


def _lock() -> bool:
    if sys.platform != "win32":
        raise OSError("Locking is only supported on Windows")
    return bool(ctypes.windll.user32.LockWorkStation())


class SystemControl:
    def __init__(self, volume=None, grab=_grab, run=_run, lock=_lock, folders=None, now=datetime.now) -> None:
        self.volume = volume or PycawVolume()
        self._grab, self._run, self._lock, self._now = grab, run, lock, now
        self._folders = folders

    # ---- volume ----
    def get_system_volume(self) -> str:
        level = self.volume.get()
        muted = self.volume.get_mute()
        return f"The volume is at {level} percent{' and muted' if muted else ''}."

    def set_system_volume(self, level: int) -> str:
        self.volume.set(level)
        self.volume.set_mute(False)
        return f"Done. Volume set to {level} percent."

    def adjust_system_volume(self, direction: str, amount: int = 10) -> str:
        current = self.volume.get()
        new = max(0, min(100, current + amount if direction == "up" else current - amount))
        self.volume.set(new)
        if direction == "up":
            self.volume.set_mute(False)
        return f"Of course. Volume {'increased' if direction == 'up' else 'decreased'} to {new} percent."

    def mute_volume(self) -> str:
        self.volume.set_mute(True)
        return "Certainly. The volume is muted."

    def unmute_volume(self) -> str:
        self.volume.set_mute(False)
        return "Certainly. The volume is back on."

    # ---- screenshot / lock ----
    def take_screenshot(self) -> ToolResult:
        pictures = (self._folders or known_folders())["Pictures"] / "JARVIS Screenshots"
        pictures.mkdir(parents=True, exist_ok=True)
        path = pictures / f"screenshot_{self._now().strftime('%Y%m%d_%H%M%S')}.png"
        image = self._grab()
        image.save(path, "PNG")
        return ToolResult(True, "Done. I've saved a screenshot in your Pictures folder.")

    def lock_windows(self) -> ToolResult:
        if not self._lock():
            return ToolResult(False, "I'm sorry, I couldn't lock the computer.")
        return ToolResult(True, "Locking your computer.")

    # ---- power ----
    def shutdown_computer(self) -> ToolResult:
        if self._run(["shutdown", "/s", "/t", str(SHUTDOWN_DELAY)]) != 0:
            return ToolResult(False, "I'm sorry, I couldn't start the shutdown.")
        log.warning("Shutdown scheduled")
        return ToolResult(True, f"Shutting down in {SHUTDOWN_DELAY} seconds. Say cancel shutdown to stop it.")

    def restart_computer(self) -> ToolResult:
        if self._run(["shutdown", "/r", "/t", str(SHUTDOWN_DELAY)]) != 0:
            return ToolResult(False, "I'm sorry, I couldn't start the restart.")
        log.warning("Restart scheduled")
        return ToolResult(True, f"Restarting in {SHUTDOWN_DELAY} seconds. Say cancel shutdown to stop it.")

    def cancel_shutdown(self) -> ToolResult:
        if self._run(["shutdown", "/a"]) != 0:
            return ToolResult(False, "There's no shutdown or restart to cancel.")
        return ToolResult(True, "Done. The shutdown has been cancelled.")


def register(registry: ToolRegistry, control: SystemControl | None = None) -> SystemControl:
    sc = control or SystemControl()
    none = {}
    registry.register(Tool("get_system_volume", "Report the current speaker volume.", dict(none), sc.get_system_volume, status="Checking volume"))
    registry.register(Tool("set_system_volume", "Set the speaker volume to an exact percentage.",
                           {"properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100}}, "required": ["level"]},
                           sc.set_system_volume, status="Setting volume"))
    registry.register(Tool("adjust_system_volume", "Increase or decrease the volume by some percent (default 10).",
                           {"properties": {"direction": {"type": "string", "enum": ["up", "down"]},
                                           "amount": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["direction"]},
                           sc.adjust_system_volume, status="Adjusting volume"))
    registry.register(Tool("mute_volume", "Mute the speakers.", dict(none), sc.mute_volume, status="Muting"))
    registry.register(Tool("unmute_volume", "Unmute the speakers.", dict(none), sc.unmute_volume, status="Unmuting"))
    registry.register(Tool("take_screenshot", "Take a screenshot of the whole screen and save it in Pictures.", dict(none),
                           sc.take_screenshot, status="Taking screenshot"))
    registry.register(Tool("lock_windows", "Lock the Windows session.", dict(none), sc.lock_windows, status="Locking"))
    registry.register(Tool("shutdown_computer", "Shut down the computer after a 30 second countdown. The user is asked to confirm.",
                           dict(none), sc.shutdown_computer, destructive=True,
                           confirm=lambda a: "Are you sure you want me to shut down the computer?", status="Shutting down"))
    registry.register(Tool("restart_computer", "Restart the computer after a 30 second countdown. The user is asked to confirm.",
                           dict(none), sc.restart_computer, destructive=True,
                           confirm=lambda a: "Are you sure you want me to restart the computer?", status="Restarting"))
    registry.register(Tool("cancel_shutdown", "Cancel a pending shutdown or restart.", dict(none), sc.cancel_shutdown, status="Cancelling"))
    return sc
