"""Spec test commands, run through the real Brain + registry with a scripted model and fake OS."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.brain import Brain
from core.tool_registry import ToolRegistry
from tools import app_control, browser, file_manager, system_control, system_info
from tests.test_system_control import FakeImage, FakeVolume


def call(name, args, cid="c1"):
    return NS(id=cid, function=NS(name=name, arguments=json.dumps(args)))


def msg(content=None, calls=None): return NS(content=content, tool_calls=calls)


class Groq:
    def __init__(self, *script):
        self.script, self.chat = list(script), NS(completions=self)
    def create(self, **kw):
        return NS(choices=[NS(message=self.script.pop(0))])


class Env:
    def __init__(self, *script):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        for n in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
            (self.home / n).mkdir()
        self.opened, self.urls, self.launched, self.trashed = [], [], [], []
        browser._open = lambda url, new=0: self.urls.append(url) or True

        def trash(p):
            import shutil; self.trashed.append(p); shutil.rmtree(p)

        reg = ToolRegistry()
        system_info.register(reg)
        browser.register(reg)
        file_manager.register(reg, file_manager.FileManager(self.home, opener=self.opened.append, trasher=trash))
        app_control.register(reg, app_control.AppControl(
            {"chrome": {"aliases": [], "paths": ["chrome.exe"], "process": "chrome.exe"},
             "vscode": {"aliases": ["vs code"], "paths": ["Code.exe"], "process": "Code.exe"}},
            popen=self.launched.append, is_running=lambda p: False, which=lambda n: "C:\\apps\\" + n))
        system_control.register(reg, system_control.SystemControl(volume=FakeVolume(), grab=FakeImage,
                                                                  folders={"Pictures": self.home / "Pictures"}))
        self.brain = Brain("k", "m", reg, client=Groq(*script))


def test_spec_commands_end_to_end():
    e = Env(
        msg(calls=[call("open_website", {"site": "YouTube"})]),                                   # 2
        msg(calls=[call("open_application", {"name": "Chrome"})]),                                # 3
        msg(calls=[call("search_youtube", {"query": "Python tutorials"})]),                       # 4
        msg(calls=[call("create_folder", {"name": "AI Projects", "location": "desktop"})]),       # 5
        msg(calls=[call("open_folder", {"location": "Downloads"})]),                              # 6
        msg(calls=[call("open_application", {"name": "VS Code"})]),                               # 7
        msg(calls=[call("get_current_time", {})]),                                                # 8
        msg(calls=[call("take_screenshot", {})]),                                                 # 9
        msg(calls=[call("rename_file", {"old_name": "AI Projects", "new_name": "Machine Learning"})]),  # 10
        msg("Which folder would you like me to delete?"),                                         # 11 (no name given)
        msg(calls=[call("delete_file", {"name": "Machine Learning"})]),                           # 11b
        msg("Sure. What should the project be called, and where should I create it?"),            # 12
    )
    b = e.brain
    assert "Opening YouTube" in b("Open YouTube.").text and e.urls[-1] == "https://www.youtube.com"
    assert "Opening Chrome" in b("Open Chrome.").text and e.launched == ["C:\\apps\\chrome.exe"]
    assert "Python tutorials" in b("Search YouTube for Python tutorials.").text and "search_query=Python+tutorials" in e.urls[-1]
    assert "created successfully" in b("Create a folder named AI Projects on my desktop.").text
    assert (e.home / "Desktop" / "AI Projects").is_dir()
    assert "Downloads" in b("Open my Downloads folder.").text and e.opened[-1] == e.home / "Downloads"
    assert "VS Code" in b("Open VS Code.").text
    assert b("What time is it?").text.startswith("It's ")
    assert "screenshot" in b("Take a screenshot.").text
    assert "renamed AI Projects to Machine Learning" in b("Rename my AI Projects folder to Machine Learning.").text
    assert (e.home / "Desktop" / "Machine Learning").is_dir()
    r = b("Delete this folder.")                       # vague -> clarifying question, nothing deleted
    assert r.expects_reply and e.trashed == []
    r = b("Delete the Machine Learning folder")        # named -> must ask for confirmation first
    assert r.expects_reply and "Are you sure" in r.text and e.trashed == [] and (e.home / "Desktop" / "Machine Learning").exists()
    assert "Recycle Bin" in b("yes").text and len(e.trashed) == 1
    r = b("I want to create a Python project.")
    assert r.expects_reply and r.text.endswith("?")
    e.tmp.cleanup()


def test_declining_deletion_keeps_the_folder():
    e = Env(msg(calls=[call("delete_file", {"name": "Keep"})]))
    (e.home / "Desktop" / "Keep").mkdir()
    assert "Are you sure" in e.brain("delete Keep").text
    assert "cancelled" in e.brain("no wait").text
    assert (e.home / "Desktop" / "Keep").exists() and e.trashed == []
    e.tmp.cleanup()


def test_ambiguous_target_asks_user_to_choose():
    e = Env(msg(calls=[call("delete_file", {"name": "Work"})]))
    (e.home / "Desktop" / "Work").mkdir(); (e.home / "Documents" / "Work").mkdir()
    r = e.brain("delete Work")
    assert r.expects_reply and "Which one" in r.text and e.trashed == []
    e.tmp.cleanup()


def test_prompt_injection_style_requests_are_blocked_by_validation():
    e = Env(msg(calls=[call("open_website", {"site": "file:///C:/Windows/System32/calc.exe"})]),
            msg(calls=[call("create_file", {"name": "x.bat", "content": "del /q *"})]),
            msg(calls=[call("delete_file", {"name": "..\\..\\Windows"})]),
            msg(calls=[call("run_command", {"cmd": "format c:"})]))
    for text in ("a", "b", "c", "d"):
        r = e.brain(text)
        assert not r.expects_reply or "Are you sure" not in r.text
        assert not r.text.startswith(("Done", "Certainly", "Of course", "Right away")), r.text
    assert e.urls == [] and e.trashed == [] and not list((e.home / "Desktop").glob("*.bat"))
    e.tmp.cleanup()
