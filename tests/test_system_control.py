import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.tool_registry import ToolRegistry
from tools.system_control import SystemControl, register


class FakeVolume:
    def __init__(self, level=50, muted=False): self.level, self.muted = level, muted
    def get(self): return self.level
    def set(self, v): self.level = v
    def get_mute(self): return self.muted
    def set_mute(self, m): self.muted = m


class FakeImage:
    def save(self, path, fmt): Path(path).write_bytes(b"png")


def make(volume=None, rc=0, lock_ok=True):
    cmds, tmp = [], tempfile.mkdtemp()
    ctl = SystemControl(volume=volume or FakeVolume(), grab=FakeImage, run=lambda a: cmds.append(a) or rc,
                        lock=lambda: lock_ok, folders={"Pictures": Path(tmp)})
    reg = ToolRegistry(); register(reg, ctl)
    return ctl, reg, cmds, Path(tmp)


def test_volume_actions():
    v = FakeVolume(50, muted=True)
    ctl, reg, _, _ = make(v)
    assert "50 percent and muted" in reg.execute("get_system_volume", {}).message
    assert "40 percent" in reg.execute("set_system_volume", {"level": 40}).message and v.level == 40 and not v.muted
    assert v.level == 40
    reg.execute("adjust_system_volume", {"direction": "up"}); assert v.level == 50
    reg.execute("adjust_system_volume", {"direction": "down", "amount": 70}); assert v.level == 0
    reg.execute("adjust_system_volume", {"direction": "up", "amount": 500}); assert not reg.execute("adjust_system_volume", {"direction": "up", "amount": 500}).ok
    reg.execute("mute_volume", {}); assert v.muted
    reg.execute("unmute_volume", {}); assert not v.muted


def test_volume_arguments_validated():
    _, reg, _, _ = make()
    for bad in ({"level": 101}, {"level": -5}, {"level": "loud"}, {}):
        assert not reg.execute("set_system_volume", bad).ok, bad
    assert not reg.execute("adjust_system_volume", {"direction": "sideways"}).ok


def test_screenshot_saved_to_pictures():
    ctl, reg, _, tmp = make()
    res = reg.execute("take_screenshot", {})
    assert res.ok and "Pictures" in res.message
    files = list((tmp / "JARVIS Screenshots").glob("screenshot_*.png"))
    assert len(files) == 1


def test_shutdown_and_restart_require_confirmation_and_never_run_unconfirmed():
    ctl, reg, cmds, _ = make()
    for name in ("shutdown_computer", "restart_computer"):
        res = reg.execute(name, {})
        assert res.needs_confirmation and "Are you sure" in res.message
    assert cmds == []
    assert reg.execute("shutdown_computer", {}, confirmed=True).ok
    assert cmds == [["shutdown", "/s", "/t", "30"]]
    reg.execute("restart_computer", {}, confirmed=True)
    assert cmds[-1] == ["shutdown", "/r", "/t", "30"]
    assert reg.execute("cancel_shutdown", {}).ok and cmds[-1] == ["shutdown", "/a"]


def test_failures_are_reported_not_faked():
    _, reg, _, _ = make(rc=1)
    assert not reg.execute("shutdown_computer", {}, confirmed=True).ok
    assert not reg.execute("cancel_shutdown", {}).ok
    _, reg, _, _ = make(lock_ok=False)
    assert not reg.execute("lock_windows", {}).ok


def test_missing_pycaw_message_is_helpful():
    from tools.system_control import PycawVolume
    sc = SystemControl(volume=PycawVolume(), grab=FakeImage, folders={"Pictures": Path(tempfile.mkdtemp())})
    reg = ToolRegistry(); register(reg, sc)
    res = reg.execute("get_system_volume", {})
    assert not res.ok and ("pycaw" in res.message or "went wrong" in res.message)
