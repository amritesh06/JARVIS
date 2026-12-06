import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.tool_registry import Tool, ToolRegistry
from tools.file_manager import FileManager, register
from utils.validators import AmbiguousError, ValidationError


class Rig:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        for n in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
            (self.home / n).mkdir()
        self.opened, self.trashed = [], []
        self.fm = FileManager(self.home, opener=self.opened.append, trasher=self._trash)

    def _trash(self, p):
        self.trashed.append(p)
        import shutil
        shutil.rmtree(p) if p.is_dir() else p.unlink()

    def close(self): self._tmp.cleanup()
    def d(self, n): return self.home / n


def raises(fn, exc=ValidationError, *a, **k):
    try:
        fn(*a, **k)
    except exc as e:
        return e
    raise AssertionError(f"expected {exc.__name__}")


def test_create_folder_on_desktop_default_and_documents():
    r = Rig()
    assert "created successfully" in r.fm.create_folder("AI Projects")
    assert (r.d("Desktop") / "AI Projects").is_dir()
    r.fm.create_folder("Machine Learning", "my Documents")
    assert (r.d("Documents") / "Machine Learning").is_dir()
    r.fm.create_folder("Week 1", "Documents/Machine Learning")
    assert (r.d("Documents") / "Machine Learning" / "Week 1").is_dir()
    r.close()


def test_create_never_overwrites():
    r = Rig()
    r.fm.create_folder("X")
    assert "already exists" in str(raises(r.fm.create_folder, ValidationError, "X"))
    r.fm.create_file("notes.txt", content="hello")
    raises(r.fm.create_file, ValidationError, "notes.txt", None, "overwrite")
    assert (r.d("Desktop") / "notes.txt").read_text() == "hello"
    r.close()


def test_create_file_adds_txt_and_blocks_scripts():
    r = Rig()
    r.fm.create_file("todo")
    assert (r.d("Desktop") / "todo.txt").exists()
    for bad in ("run.bat", "x.EXE", "s.ps1", "a.vbs", "l.lnk"):
        raises(r.fm.create_file, ValidationError, bad)
    r.fm.create_file("main.py", content="print(1)")
    r.close()


def test_rejects_bad_names_and_locations():
    r = Rig()
    for bad in ("..", "a/b", "CON", 'x"y', ""):
        raises(r.fm.create_folder, ValidationError, bad)
    raises(r.fm.create_folder, ValidationError, "ok", "C:\\Windows")
    raises(r.fm.create_folder, ValidationError, "ok", "/etc")
    raises(r.fm.create_folder, ValidationError, "ok", "Documents/../../etc")
    raises(r.fm.create_folder, ValidationError, "ok", "nowhere-land")
    r.close()


def test_rename_finds_item_across_folders_and_keeps_extension():
    r = Rig()
    (r.d("Desktop") / "AI Projects").mkdir()
    assert "renamed AI Projects to Machine Learning" in r.fm.rename_file("AI Projects", "Machine Learning")
    (r.d("Documents") / "report.docx").write_text("x")
    assert "report.docx to final.docx" in r.fm.rename_file("report", "final")
    assert (r.d("Documents") / "final.docx").exists()
    r.close()


def test_rename_ambiguous_asks_which_and_location_resolves_it():
    r = Rig()
    (r.d("Desktop") / "Work").mkdir(); (r.d("Documents") / "Work").mkdir()
    e = raises(r.fm.rename_file, AmbiguousError, "Work", "Job")
    assert "Which one" in str(e)
    r.fm.rename_file("Work", "Job", "Documents")
    assert (r.d("Documents") / "Job").is_dir() and (r.d("Desktop") / "Work").is_dir()
    r.close()


def test_rename_no_overwrite_and_dangerous_ext_and_roots_protected():
    r = Rig()
    (r.d("Desktop") / "a.txt").write_text("a"); (r.d("Desktop") / "b.txt").write_text("b")
    assert "already exists" in str(raises(r.fm.rename_file, ValidationError, "a.txt", "b.txt"))
    assert (r.d("Desktop") / "b.txt").read_text() == "b"
    raises(r.fm.rename_file, ValidationError, "a.txt", "a.bat")
    raises(r.fm.rename_file, ValidationError, "Desktop", "Stuff", "Documents")  # not found there
    r.close()


def test_move_file_and_folder_rules():
    r = Rig()
    (r.d("Desktop") / "f.txt").write_text("1")
    (r.d("Desktop") / "Proj").mkdir()
    assert "moved f.txt to your Documents" in r.fm.move_file("f.txt", "Documents")
    assert (r.d("Documents") / "f.txt").exists() and not (r.d("Desktop") / "f.txt").exists()
    (r.d("Desktop") / "f.txt").write_text("2")
    assert "already exists" in str(raises(r.fm.move_file, ValidationError, "f.txt", "Documents", "Desktop"))
    (r.d("Desktop") / "Proj" / "sub").mkdir()
    raises(r.fm.move_file, ValidationError, "Proj", "Desktop/Proj/sub", "Desktop")
    r.close()


def test_delete_needs_confirm_text_then_recycles():
    r = Rig()
    (r.d("Desktop") / "AI Projects").mkdir()
    msg = r.fm.confirm_delete({"name": "AI Projects"})
    assert "Are you sure" in msg and "Recycle Bin" in msg and "folder AI Projects" in msg
    assert (r.d("Desktop") / "AI Projects").exists() and r.trashed == []
    assert "moved to the Recycle Bin" in r.fm.delete_file("AI Projects")
    assert len(r.trashed) == 1 and not (r.d("Desktop") / "AI Projects").exists()
    r.close()


def test_delete_never_touches_main_folders_or_missing_items():
    r = Rig()
    raises(r.fm.confirm_delete, ValidationError, {"name": "Desktop"})   # exists only as a root's child? not found by name
    raises(r.fm.delete_file, ValidationError, "ghost")
    assert r.trashed == []
    r.close()


def test_symlink_escape_is_blocked():
    r = Rig()
    outside = Path(tempfile.mkdtemp())
    (outside / "secret.txt").write_text("s")
    try:
        os.symlink(outside, r.d("Desktop") / "link")
    except (OSError, NotImplementedError):
        r.close(); return
    raises(r.fm.delete_file, ValidationError, "link")
    raises(r.fm.open_folder, ValidationError, "Desktop/link")
    assert (outside / "secret.txt").exists() and r.trashed == []
    r.close()


def test_open_folder_and_file():
    r = Rig()
    assert "your Downloads" in r.fm.open_folder("my downloads folder")
    assert r.opened[-1] == r.d("Downloads")
    (r.d("Documents") / "cv.pdf").write_text("x")
    assert "Opening cv.pdf" in r.fm.open_file("cv")
    for bad in ("tool.exe", "x.bat", "s.js", "run.ps1"):
        (r.d("Downloads") / bad).write_text("x")
        raises(r.fm.open_file, ValidationError, bad)
    assert len(r.opened) == 2
    r.close()


def test_search_file():
    r = Rig()
    (r.d("Documents") / "Work").mkdir()
    (r.d("Documents") / "Work" / "Quarterly Report.docx").write_text("x")
    (r.d("Downloads") / "report_old.pdf").write_text("x")
    out = r.fm.search_file("report")
    assert "2 matches" in out and "Quarterly Report.docx in Documents/Work" in out
    assert "couldn't find anything" in r.fm.search_file("zzzz")
    assert "one match" in r.fm.search_file("report", "Downloads")
    raises(r.fm.search_file, ValidationError, "a")
    r.close()


def test_search_respects_time_budget():
    r = Rig()
    for i in range(50):
        (r.d("Documents") / f"f{i}.txt").write_text("x")
    ticks = iter(range(0, 10**6, 3))
    fm = FileManager(r.home, opener=r.opened.append, trasher=r._trash, clock=lambda: next(ticks))
    out = fm.search_file("txt")  # clock jumps past the deadline quickly; must still return cleanly
    assert isinstance(out, str)
    r.close()


def test_registered_tools_schemas_and_registry_flow():
    r = Rig()
    reg = ToolRegistry()
    register(reg, r.fm)
    assert {"create_folder", "rename_file", "delete_file", "search_file", "open_folder"} <= set(reg.names())
    res = reg.execute("delete_file", {"name": "ghost"})
    assert not res.ok and not res.needs_confirmation and "couldn't find" in res.message
    (r.d("Desktop") / "Work").mkdir(); (r.d("Documents") / "Work").mkdir()
    res = reg.execute("delete_file", {"name": "Work"})
    assert res.clarify and not res.needs_confirmation
    res = reg.execute("delete_file", {"name": "Work", "location": "Desktop"})
    assert res.needs_confirmation and r.trashed == []
    assert reg.execute("delete_file", {"name": "Work", "location": "Desktop"}, confirmed=True).ok
    r.close()
