"""Read-only information tools."""
from __future__ import annotations

import platform
from datetime import datetime

from core.tool_registry import Tool, ToolRegistry


def get_current_time() -> str:
    now = datetime.now()
    clock = now.strftime("%I:%M %p").lstrip("0")
    return f"It's {clock} on {now.strftime('%A')}, {now.strftime('%B')} {now.day}."


def get_system_information() -> str:
    try:
        import psutil
    except ImportError:
        return f"You're running {platform.system()} {platform.release()}."
    mem = psutil.virtual_memory()
    parts = [f"You're running {platform.system()} {platform.release()}",
             f"CPU usage is {psutil.cpu_percent(interval=0.3):.0f} percent",
             f"memory usage is {mem.percent:.0f} percent of {mem.total / 1024 ** 3:.0f} gigabytes"]
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if battery is not None:
        state = "charging" if battery.power_plugged else "on battery"
        parts.append(f"battery is at {battery.percent:.0f} percent and {state}")
    return ", ".join(parts) + "."


def register(registry: ToolRegistry) -> None:
    registry.register(Tool("get_current_time", "Get the current local time and date.", {},
                           get_current_time, status="Checking the time"))
    registry.register(Tool("get_system_information",
                           "Report operating system, CPU and memory usage, and battery status.", {},
                           get_system_information, status="Checking system status"))
