"""Input validation: URLs, file names and paths restricted to user directories."""
from __future__ import annotations

import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"http", "https"}
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DOMAIN_LIKE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(:\d+)?(/.*)?$")

# natural-language location -> folder name under the user's home
LOCATION_ALIASES = {
    "desktop": "Desktop",
    "documents": "Documents",
    "document": "Documents",
    "downloads": "Downloads",
    "download": "Downloads",
    "pictures": "Pictures",
    "photos": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "home": "",
}
DEFAULT_ROOT_NAMES = ["Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"]


class ValidationError(ValueError):
    """Raised with a message that is safe to speak to the user."""


class AmbiguousError(ValidationError):
    """The request matched several things; the message asks the user which one."""


def validate_url(url: str) -> str:
    """Return a normalised http(s) URL or raise ValidationError."""
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("That web address is empty.")
    url = url.strip()
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", url) and "://" not in url and not _DOMAIN_LIKE.match(url):
        raise ValidationError("That type of link isn't allowed.")
    if "://" not in url:
        if not _DOMAIN_LIKE.match(url):
            raise ValidationError("That doesn't look like a valid web address.")
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValidationError("Only web addresses starting with http or https are allowed.")
    if not parsed.netloc or " " in parsed.netloc:
        raise ValidationError("That doesn't look like a valid web address.")
    return url


def sanitize_name(name: str) -> str:
    """Validate a single file/folder name (no path components)."""
    if not isinstance(name, str):
        raise ValidationError("That name isn't valid.")
    name = name.strip().rstrip(". ")
    if not name:
        raise ValidationError("The name is empty.")
    if len(name) > 150:
        raise ValidationError("That name is too long.")
    if _ILLEGAL_CHARS.search(name) or name in {".", ".."}:
        raise ValidationError("That name contains characters Windows doesn't allow.")
    if name.split(".")[0].upper() in _RESERVED:
        raise ValidationError("That name is reserved by Windows.")
    return name


# Windows registry names for the user's shell folders (handles OneDrive redirection)
_REG_NAMES = {"Desktop": "Desktop", "Documents": "Personal", "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
              "Pictures": "My Pictures", "Music": "My Music", "Videos": "My Video"}


@lru_cache(maxsize=1)
def _system_folders() -> dict:
    """Real shell folder locations on this Windows account; empty elsewhere."""
    found: dict = {}
    if sys.platform != "win32":
        return found
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            for name, reg in _REG_NAMES.items():
                try:
                    raw, _ = winreg.QueryValueEx(key, reg)
                    found[name] = Path(os.path.expandvars(raw)).resolve()
                except OSError:
                    pass
    except Exception:
        pass
    return found


def known_folders(home: Path | None = None) -> dict:
    """Map 'Desktop' etc. to real paths. An explicit `home` uses plain <home>/<name> (for tests)."""
    base = (home or Path.home()).resolve()
    out = {n: (base / n).resolve() for n in DEFAULT_ROOT_NAMES}
    if home is None:
        out.update(_system_folders())
    return out


def allowed_roots(home: Path | None = None) -> list[Path]:
    base = (home or Path.home()).resolve()
    roots = list(known_folders(home).values()) + [(base / n).resolve() for n in DEFAULT_ROOT_NAMES]
    seen, unique = set(), []
    for r in roots:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


def is_within(path: Path, roots: list[Path]) -> bool:
    try:
        p = path.resolve()
    except OSError:
        return False
    return any(p == r or r in p.parents for r in roots)


def resolve_location(location: str | None, home: Path | None = None) -> Path:
    """Turn 'my documents', 'Desktop', or a path into an absolute Path."""
    folders = known_folders(home)
    base = (home or Path.home()).resolve()
    if not location or not location.strip():
        return folders["Desktop"]
    text = re.sub(r"^(my|the|on|in|inside)\s+", "", location.strip().lower())
    text = re.sub(r"\s+(folder|directory)$", "", text)
    if text in LOCATION_ALIASES:
        name = LOCATION_ALIASES[text]
        return base if not name else folders[name]
    return Path(location.strip()).expanduser()


def validate_path(path: str | Path, roots: list[Path] | None = None) -> Path:
    """Resolve a path and ensure it lies inside the permitted user folders."""
    roots = roots if roots is not None else allowed_roots()
    try:
        p = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        raise ValidationError("That path isn't valid.")
    if not is_within(p, roots):
        raise ValidationError("I'm only permitted to work inside your Desktop, Documents, Downloads, Pictures, Music and Videos folders.")
    return p
