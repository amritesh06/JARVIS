import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.app_control import AppControl, register
from core.tool_registry import ToolRegistry

APPS = {
    "chrome": {"aliases": ["google chrome"], "paths": ["C:\\nope\\chrome.exe"], "process": "chrome.exe"},
    "vscode": {"aliases": ["vs code", "code"], "paths": ["code.exe"], "process": "Code.exe"},
    "spotify": {"aliases": [], "paths": ["C:\\nope\\Spotify.exe"], "process": "Spotify.exe", "single_instance": True},
    "file explorer": {"aliases": ["explorer"], "paths": ["explorer.exe"], "process": "explorer.exe", "closable": False},
}


def make(running=(), which=None, startfile_fails=False):
    launched, started, closed = [], [], []

    def shell_start(name):
        if startfile_fails: raise FileNotFoundError(name)
        started.append(name)

    ctl = AppControl(APPS, popen=launched.append, shell_start=shell_start,
                     is_running=lambda p: p in running,
                     closer=lambda p: closed.append(p) or 0,
                     which=lambda n: (which or {}).get(n))
    return ctl, launched, started, closed


def test_open_by_alias_uses_configured_path():
    ctl, launched, _, _ = make(which={"code.exe": "C:\\x\\code.exe"})
    assert ctl.open_application("VS Code").message == "Certainly. Opening VS Code."
    assert launched == ["C:\\x\\code.exe"]


def test_speech_slips_resolved_fuzzily():
    ctl, launched, started, _ = make()
    assert ctl.open_application("google crome").ok and started == ["chrome.exe"]


def test_missing_install_falls_back_to_shell_then_reports():
    ctl, _, started, _ = make()
    assert ctl.open_application("chrome").ok and started == ["chrome.exe"]   # App Paths fallback
    ctl, _, _, _ = make(startfile_fails=True)
    res = ctl.open_application("chrome")
    assert not res.ok and "couldn't find Chrome" in res.message


def test_unknown_app_refused_and_nothing_launched():
    ctl, launched, started, _ = make()
    reg = ToolRegistry(); register(reg, ctl)
    res = reg.execute("open_application", {"name": "totally unknown app xyz"})
    assert not res.ok and "don't have" in res.message and launched == [] and started == []


def test_single_instance_app_not_relaunched():
    ctl, launched, started, _ = make(running={"Spotify.exe"})
    assert ctl.open_application("spotify").message == "Spotify is already running."
    assert launched == [] and started == []


def test_close_only_configured_running_apps_gracefully():
    ctl, _, _, closed = make(running={"chrome.exe"})
    assert "asked Chrome to close" in ctl.close_application("chrome").message
    assert closed == ["chrome.exe"]
    ctl, _, _, closed = make(running=set())
    assert ctl.close_application("chrome").message == "Chrome isn't running."
    assert closed == []


def test_explorer_cannot_be_closed_and_arbitrary_process_names_rejected():
    ctl, _, _, closed = make(running={"explorer.exe"})
    assert not ctl.close_application("explorer").ok
    reg = ToolRegistry(); register(reg, ctl)
    assert not reg.execute("close_application", {"name": "lsass.exe"}).ok
    assert not reg.execute("close_application", {"name": "winlogon"}).ok
    assert closed == []


def test_real_config_loads():
    ctl = AppControl()
    assert {"chrome", "vscode", "notepad", "calculator", "spotify"} <= set(ctl.apps)
    assert ctl._resolve("vs code") == "vscode" and ctl._resolve("cmd") == "command prompt"
