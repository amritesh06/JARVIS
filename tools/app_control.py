"""Open and close the applications listed in config/applications.json.

Only apps in that file can be launched or closed; the model never supplies an
executable path or process name, so it can't terminate arbitrary processes.
"""
from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import config
from core.tool_registry import Tool, ToolRegistry, ToolResult
from utils.logger import get_logger
from utils.validators import ValidationError

log = get_logger("apps")


def _popen(exe: str) -> None:
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([exe], shell=False, close_fds=True, creationflags=flags)  # noqa: S603 - exe comes from config


def _shell_start(name: str) -> None:
    """Let Windows resolve the program via its App Paths registry (e.g. chrome.exe in a custom folder)."""
    if not hasattr(os, "startfile"):
        raise FileNotFoundError(name)
    os.startfile(name)  # noqa: S606 - name comes from config


def _is_running(process: str) -> bool:
    try:
        import psutil

        target = process.lower()
        return any((p.info.get("name") or "").lower() == target for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def _taskkill(process: str) -> int:
    """Graceful close request (no /F), so apps can prompt about unsaved work."""
    if sys.platform != "win32":
        raise OSError("Closing apps is only supported on Windows")
    res = subprocess.run(["taskkill", "/IM", process], capture_output=True, text=True, timeout=10, shell=False)  # noqa: S603
    return res.returncode


class AppControl:
    def __init__(self, apps: dict | None = None, popen=_popen, shell_start=_shell_start,
                 is_running=_is_running, closer=_taskkill, which=shutil.which) -> None:
        self.apps = apps if apps is not None else self._load()
        self._popen, self._shell_start, self._is_running, self._close, self._which = popen, shell_start, is_running, closer, which
        self._aliases: dict[str, str] = {}
        for key, spec in self.apps.items():
            self._aliases[key.lower()] = key
            for alias in spec.get("aliases", []):
                self._aliases[alias.lower()] = key

    @staticmethod
    def _load() -> dict:
        try:
            return json.loads(Path(config.APPS_CONFIG).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.error("Could not read applications.json")
            return {}

    def _resolve(self, name: str) -> str:
        text = name.strip().lower()
        for prefix in ("the ", "my "):
            text = text.removeprefix(prefix)
        if text in self._aliases:
            return self._aliases[text]
        close = difflib.get_close_matches(text, list(self._aliases), n=1, cutoff=0.75)  # tolerate speech-to-text slips
        if close:
            return self._aliases[close[0]]
        raise ValidationError(f"I'm sorry, I don't have {name.strip()} set up. You can add it to the applications file.")

    def _find_exe(self, spec: dict) -> str | None:
        for raw in spec.get("paths", []):
            path = os.path.expandvars(raw)
            if os.path.isabs(path):
                if os.path.exists(path):
                    return path
            else:
                found = self._which(path)
                if found:
                    return found
        return None

    def open_application(self, name: str) -> ToolResult:
        key = self._resolve(name)
        spec = self.apps[key]
        label = key.title() if key.islower() and key != "vscode" else ("VS Code" if key == "vscode" else key)
        process = spec.get("process", "")
        if spec.get("single_instance") and process and self._is_running(process):
            return ToolResult(True, f"{label} is already running.")
        exe = self._find_exe(spec)
        try:
            if exe:
                self._popen(exe)
            else:
                self._shell_start(process or key)
        except (FileNotFoundError, OSError):
            return ToolResult(False, f"I'm sorry, I couldn't find {label} on this computer.")
        return ToolResult(True, f"Certainly. Opening {label}.")

    def close_application(self, name: str) -> ToolResult:
        key = self._resolve(name)
        spec = self.apps[key]
        label = key.title() if key != "vscode" else "VS Code"
        process = spec.get("process", "")
        if not process or spec.get("closable") is False:
            return ToolResult(False, f"I'm sorry, I won't close {label}.")
        if not self._is_running(process):
            return ToolResult(True, f"{label} isn't running.")
        if self._close(process) != 0:
            return ToolResult(False, f"I'm sorry, I couldn't close {label}.")
        return ToolResult(True, f"Of course. I've asked {label} to close.")


def register(registry: ToolRegistry, control: AppControl | None = None) -> AppControl:
    ctl = control or AppControl()
    names = ", ".join(sorted(ctl.apps)) or "none configured"
    schema = {"properties": {"name": {"type": "string", "maxLength": 60}}, "required": ["name"]}
    registry.register(Tool("open_application", f"Launch a desktop application. Available: {names}.",
                           dict(schema), ctl.open_application, status="Opening application"))
    registry.register(Tool("close_application", f"Politely close a running desktop application. Available: {names}.",
                           dict(schema), ctl.close_application, status="Closing application"))
    return ctl
