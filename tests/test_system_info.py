import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import build_default_registry
from tools.system_info import get_current_time, get_system_information


def test_time_format():
    t = get_current_time()
    assert t.startswith("It's ") and ("AM" in t or "PM" in t) and not t.startswith("It's 0")


def test_system_info_with_fake_psutil():
    fake = NS(virtual_memory=lambda: NS(percent=41.0, total=16 * 1024 ** 3), cpu_percent=lambda interval=0: 12.0,
              sensors_battery=lambda: NS(percent=80.0, power_plugged=True))
    sys.modules["psutil"] = fake
    try:
        out = get_system_information()
    finally:
        del sys.modules["psutil"]
    assert "CPU usage is 12 percent" in out and "16 gigabytes" in out and "charging" in out


def test_default_registry():
    reg = build_default_registry()
    assert {"get_current_time", "get_system_information"} <= set(reg.names())
    spec_tools = {"open_application", "close_application", "open_website", "search_google", "search_youtube", "open_folder",
                  "create_folder", "create_file", "rename_file", "move_file", "delete_file", "search_file", "take_screenshot",
                  "get_system_volume", "set_system_volume", "get_current_time", "get_system_information"}
    assert spec_tools <= set(reg.names()), spec_tools - set(reg.names())
