import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils import validators as v


def _raises(fn, *a):
    try:
        fn(*a)
    except v.ValidationError:
        return True
    return False


def test_url_adds_https():
    assert v.validate_url("youtube.com") == "https://youtube.com"


def test_url_keeps_valid_http():
    assert v.validate_url("http://example.com/a?b=1") == "http://example.com/a?b=1"


def test_url_blocks_unsafe_schemes():
    for bad in ["file:///C:/Windows/System32", "javascript:alert(1)", "ftp://x.com", "data:text/html,hi", "cmd:calc"]:
        assert _raises(v.validate_url, bad), bad


def test_url_rejects_garbage():
    for bad in ["", "   ", "not a url", "http://"]:
        assert _raises(v.validate_url, bad), bad


def test_sanitize_name():
    assert v.sanitize_name("  AI Projects ") == "AI Projects"
    for bad in ["", "a/b", "..", "CON", "nul.txt", 'x"y', "a" * 200, "q?"]:
        assert _raises(v.sanitize_name, bad), bad


def test_resolve_location_aliases(tmp_path=None):
    home = Path("/home/u")
    assert v.resolve_location("my documents", home) == Path("/home/u/Documents")
    assert v.resolve_location("Desktop", home) == Path("/home/u/Desktop")
    assert v.resolve_location("the downloads folder", home) == Path("/home/u/Downloads")
    assert v.resolve_location(None, home) == Path("/home/u/Desktop")


def test_validate_path_confines_to_roots():
    home = Path("/home/u")
    roots = v.allowed_roots(home)
    assert v.validate_path("/home/u/Desktop/x.txt", roots) == Path("/home/u/Desktop/x.txt").resolve()
    for bad in ["/etc/passwd", "/home/u/.ssh/id_rsa", "/home/u/Desktop/../.ssh", "/home/u"]:
        assert _raises(v.validate_path, bad, roots), bad
