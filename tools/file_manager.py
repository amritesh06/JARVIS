"""File and folder tools, confined to the user's personal folders.

Safety rules enforced here (not left to the model):
- every path is resolved and must lie inside Desktop/Documents/Downloads/Pictures/Music/Videos
- the main folders themselves can't be renamed, moved or deleted
- nothing is ever overwritten
- deletion needs spoken confirmation and goes to the Recycle Bin
- executable/script file types can't be created from a voice command or opened
"""
from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

from core.tool_registry import Tool, ToolRegistry
from utils.logger import get_logger
from utils.validators import (AmbiguousError, ValidationError, allowed_roots, is_within, known_folders,
                              resolve_location, sanitize_name, validate_path, LOCATION_ALIASES)

log = get_logger("files")

DANGEROUS_EXTS = {"exe", "bat", "cmd", "com", "msi", "ps1", "psm1", "vbs", "vbe", "jse", "wsf", "wsh", "scr", "lnk",
                  "reg", "dll", "sys", "hta", "pif", "cpl", "msc", "url", "appx", "msix", "gadget"}
NEVER_OPEN_EXTS = DANGEROUS_EXTS | {"js", "jar"}  # js/jar would execute when opened on Windows
SKIP_DIRS = {"node_modules", "appdata", "$recycle.bin", "__pycache__", "site-packages"}
MAX_SEARCH_DEPTH, MAX_SCANNED, MAX_SECONDS = 4, 30000, 4.0


def _startfile(path: Path) -> None:
    if not hasattr(os, "startfile"):
        raise OSError("Opening files is only supported on Windows")
    os.startfile(str(path))  # noqa: S606 - path is validated and extension-checked


def _recycle(path: Path) -> None:
    """Send to the Windows Recycle Bin (never permanent deletion)."""
    import sys

    if sys.platform != "win32":
        raise OSError("Recycle Bin is only available on Windows")
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path) + "\0"  # ctypes adds the second terminator
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) != 0 or op.fAnyOperationsAborted:
        raise OSError("Could not move the item to the Recycle Bin")


class FileManager:
    def __init__(self, home: Path | None = None, opener=_startfile, trasher=_recycle, clock=time.monotonic) -> None:
        self._home = home
        self.folders = known_folders(home)
        self.roots = allowed_roots(home)
        self._open, self._trash, self._clock = opener, trasher, clock

    # ---------- path helpers ----------
    def _is_root(self, path: Path) -> bool:
        return path in self.roots

    def _label(self, path: Path) -> str:
        for root in self.roots:
            if path == root:
                return f"your {root.name}"
            if root in path.parents:
                return f"{root.name}/{path.relative_to(root).as_posix()}"
        return path.name

    def _base(self, location: str | None, default: str = "desktop") -> Path:
        """Resolve a spoken location ('my documents', 'Documents/ML') to an existing allowed folder."""
        loc = (location or default).strip()
        if os.path.isabs(loc) or re.match(r"^[A-Za-z]:", loc):
            base = validate_path(loc, self.roots)
        else:
            parts = [x for x in re.split(r"[\\/]+", loc) if x]
            if not parts:
                raise ValidationError("I'm sorry, I didn't catch the location.")
            first = re.sub(r"^(my|the|on|in|inside)\s+", "", parts[0].strip().lower())
            first = re.sub(r"\s+(folder|directory)$", "", first)
            if first in LOCATION_ALIASES and LOCATION_ALIASES[first]:
                base = resolve_location(first, self._home)
            else:
                base = self._find_top_level_dir(parts[0])
            for part in parts[1:]:
                base = base / sanitize_name(part)
            base = validate_path(base, self.roots)
        if not base.is_dir():
            raise ValidationError(f"I'm sorry, I couldn't find the folder {self._label(base)}.")
        return base

    def _find_top_level_dir(self, name: str) -> Path:
        matches = []
        for root in self.roots:
            hit = self._match_child(root, sanitize_name(name), want="dir")
            if hit and hit not in matches:
                matches.append(hit)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise AmbiguousError(f"I found a folder called {name} in more than one place. Which one do you mean?")
        raise ValidationError("I'm sorry, I only work in your Desktop, Documents, Downloads, Pictures, Music and Videos folders.")

    @staticmethod
    def _match_child(base: Path, name: str, want: str | None = None) -> Path | None:
        """Exact (case-insensitive) match first, then match ignoring the file extension."""
        target, stem_hit = name.casefold(), None
        try:
            with os.scandir(base) as it:
                for entry in it:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    if want == "dir" and not is_dir or want == "file" and is_dir:
                        continue
                    if entry.name.casefold() == target:
                        return Path(entry.path)
                    if not is_dir and Path(entry.name).stem.casefold() == target and stem_hit is None:
                        stem_hit = Path(entry.path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        return stem_hit

    def _find_item(self, name: str, location: str | None = None, want: str | None = None) -> Path:
        name = sanitize_name(name)
        if location:
            base = self._base(location)
            hit = self._match_child(base, name, want)
            if hit is None:
                raise ValidationError(f"I'm sorry, I couldn't find {name} in {self._label(base)}.")
            return validate_path(hit, self.roots)
        matches: list[Path] = []
        for root in self.roots:
            if root.is_dir():
                hit = self._match_child(root, name, want)
                if hit and hit not in matches:
                    matches.append(hit)
        if not matches:
            matches = self._deep_find(name, want)
        if not matches:
            raise ValidationError(f"I'm sorry, I couldn't find {name}.")
        if len(matches) > 1:
            places = " and ".join(self._label(m.parent) for m in matches[:3])
            raise AmbiguousError(f"I found {name} in {places}. Which one do you mean?")
        return validate_path(matches[0], self.roots)

    def _deep_find(self, name: str, want: str | None) -> list[Path]:
        target, found = name.casefold(), []
        for hit in self._walk(list(self.roots), lambda n, d: n.casefold() == target and (want != "dir" or d) and (want != "file" or not d)):
            if hit not in found:
                found.append(hit)
            if len(found) > 3:
                break
        return found

    def _walk(self, bases, match):
        """Bounded breadth-first walk yielding Paths whose (name, is_dir) satisfies `match`."""
        deadline, scanned = self._clock() + MAX_SECONDS, 0
        queue = [(b, 0) for b in bases if b.is_dir()]
        while queue:
            base, depth = queue.pop(0)
            try:
                entries = list(os.scandir(base))
            except OSError:
                continue
            for e in entries:
                scanned += 1
                if scanned > MAX_SCANNED or self._clock() > deadline:
                    return
                if e.name.startswith(".") or e.name.casefold() in SKIP_DIRS:
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
                if match(e.name, is_dir):
                    yield Path(e.path)
                if is_dir and depth + 1 < MAX_SEARCH_DEPTH:
                    queue.append((Path(e.path), depth + 1))

    def _guard_root(self, path: Path) -> None:
        if self._is_root(path):
            raise ValidationError("I can't change one of your main folders.")

    @staticmethod
    def _kind(path: Path) -> str:
        return "folder" if path.is_dir() else "file"

    # ---------- tools ----------
    def open_folder(self, location: str) -> str:
        base = self._base(location)
        self._open(base)
        return f"Certainly. Opening {self._label(base)}."

    def open_file(self, name: str, location: str | None = None) -> str:
        item = self._find_item(name, location, want="file")
        if item.suffix.lower().lstrip(".") in NEVER_OPEN_EXTS:
            raise ValidationError("For safety, I won't open programs or scripts. Please open that one yourself.")
        self._open(item)
        return f"Of course. Opening {item.name}."

    def create_folder(self, name: str, location: str | None = None) -> str:
        name = sanitize_name(name)
        base = self._base(location)
        target = validate_path(base / name, self.roots)
        if target.exists():
            raise ValidationError(f"{name} already exists in {self._label(base)}. I haven't changed anything.")
        target.mkdir()
        return f"Your folder {name} has been created successfully in {self._label(base)}."

    def create_file(self, name: str, location: str | None = None, content: str = "") -> str:
        name = sanitize_name(name)
        if "." not in name:
            name += ".txt"
        if Path(name).suffix.lower().lstrip(".") in DANGEROUS_EXTS:
            raise ValidationError("For safety, I can't create programs or scripts of that type.")
        base = self._base(location)
        target = validate_path(base / name, self.roots)
        if target.exists():
            raise ValidationError(f"{name} already exists in {self._label(base)}. I haven't changed anything.")
        with open(target, "x", encoding="utf-8") as fh:  # "x": fail rather than overwrite
            fh.write(content)
        return f"Done. I've created {name} in {self._label(base)}."

    def rename_file(self, old_name: str, new_name: str, location: str | None = None) -> str:
        src = self._find_item(old_name, location)
        self._guard_root(src)
        new_name = sanitize_name(new_name)
        if src.is_file() and "." not in new_name and src.suffix:
            new_name += src.suffix  # keep the extension if the user didn't say one
        new_ext = Path(new_name).suffix.lower().lstrip(".")
        if src.is_file() and new_ext in DANGEROUS_EXTS and new_ext != src.suffix.lower().lstrip("."):
            raise ValidationError("For safety, I can't rename a file into a program or script type.")
        dest = validate_path(src.parent / new_name, self.roots)
        if dest.exists() and not (dest.samefile(src) and dest.name != src.name):
            raise ValidationError(f"{new_name} already exists in {self._label(src.parent)}. I haven't changed anything.")
        old = src.name
        src.rename(dest)
        return f"Done. I've renamed {old} to {dest.name}."

    def move_file(self, name: str, destination: str, source_location: str | None = None) -> str:
        src = self._find_item(name, source_location)
        self._guard_root(src)
        dest_dir = self._base(destination)
        if dest_dir == src or src in dest_dir.parents:
            raise ValidationError("I can't move a folder into itself.")
        dest = validate_path(dest_dir / src.name, self.roots)
        if dest.exists():
            raise ValidationError(f"{src.name} already exists in {self._label(dest_dir)}. I haven't moved anything.")
        shutil.move(str(src), str(dest))
        return f"Done. I've moved {src.name} to {self._label(dest_dir)}."

    def confirm_delete(self, args: dict) -> str:
        item = self._find_item(args["name"], args.get("location"))
        self._guard_root(item)
        return (f"Are you sure you want to delete the {self._kind(item)} {item.name} in {self._label(item.parent)}? "
                f"It will be moved to the Recycle Bin.")

    def delete_file(self, name: str, location: str | None = None) -> str:
        item = self._find_item(name, location)
        self._guard_root(item)
        kind = self._kind(item)
        self._trash(item)
        log.info("Moved a %s to the Recycle Bin", kind)
        return f"Done. The {kind} {item.name} has been moved to the Recycle Bin."

    def search_file(self, query: str, location: str | None = None) -> str:
        q = query.strip().casefold()
        if len(q) < 2:
            raise ValidationError("What should I search for?")
        bases = [self._base(location)] if location else [r for r in self.roots if r.is_dir()]
        hits = list(self._take(self._walk(bases, lambda n, d: q in n.casefold()), 25))
        if not hits:
            return f"I'm sorry, I couldn't find anything matching {query}."
        hits.sort(key=lambda p: (Path(p).stem.casefold() != q, len(Path(p).parts)))
        shown = hits[:5]
        listing = "; ".join(f"{p.name} in {self._label(p.parent)}" for p in shown)
        more = f" and {len(hits) - 5} more" if len(hits) > 5 else ""
        count = "one match" if len(hits) == 1 else f"{len(hits)} matches"
        return f"I found {count}: {listing}{more}."

    @staticmethod
    def _take(it, n):
        for i, x in enumerate(it):
            if i >= n:
                return
            yield x


_LOC = {"type": "string", "maxLength": 200,
        "description": "Folder to use: Desktop, Documents, Downloads, Pictures, Music or Videos, optionally with subfolders like 'Documents/Work'"}


def register(registry: ToolRegistry, manager: FileManager | None = None) -> FileManager:
    fm = manager or FileManager()
    name = {"type": "string", "maxLength": 150}
    registry.register(Tool("open_folder", "Open a folder in File Explorer (for example Desktop or Downloads).",
                           {"properties": {"location": _LOC}, "required": ["location"]}, fm.open_folder, status="Opening folder"))
    registry.register(Tool("open_file", "Open an existing file with its default program. Omit location to search the user's folders.",
                           {"properties": {"name": name, "location": _LOC}, "required": ["name"]}, fm.open_file, status="Opening file"))
    registry.register(Tool("create_folder", "Create a new folder. Location defaults to the Desktop.",
                           {"properties": {"name": name, "location": _LOC}, "required": ["name"]}, fm.create_folder, status="Creating folder"))
    registry.register(Tool("create_file", "Create a new text or code file (never programs or scripts). Location defaults to the Desktop.",
                           {"properties": {"name": name, "location": _LOC, "content": {"type": "string", "maxLength": 5000}}, "required": ["name"]},
                           fm.create_file, status="Creating file"))
    registry.register(Tool("rename_file", "Rename an existing file or folder. Omit location unless the user said where it is.",
                           {"properties": {"old_name": name, "new_name": name, "location": _LOC}, "required": ["old_name", "new_name"]},
                           fm.rename_file, status="Renaming"))
    registry.register(Tool("move_file", "Move an existing file or folder into another folder. Omit source_location unless the user said where it is.",
                           {"properties": {"name": name, "destination": _LOC, "source_location": _LOC}, "required": ["name", "destination"]},
                           fm.move_file, status="Moving"))
    registry.register(Tool("delete_file", "Delete a file or folder by moving it to the Recycle Bin. The user is asked to confirm. Requires the exact name.",
                           {"properties": {"name": name, "location": _LOC}, "required": ["name"]},
                           fm.delete_file, destructive=True, confirm=fm.confirm_delete, status="Deleting"))
    registry.register(Tool("search_file", "Search the user's personal folders for files or folders whose name contains some text.",
                           {"properties": {"query": {"type": "string", "maxLength": 100}, "location": _LOC}, "required": ["query"]},
                           fm.search_file, status="Searching files"))
    return fm
