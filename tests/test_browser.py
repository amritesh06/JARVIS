import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import browser


class Opener:
    def __init__(self, ok=True): self.urls, self.ok = [], ok
    def __call__(self, url, new=0): self.urls.append(url); return self.ok


def _use(ok=True):
    o = Opener(ok); browser._open = o; return o


def test_known_sites_and_urls():
    o = _use()
    assert browser.open_website("YouTube").message == "Certainly. Opening YouTube."
    browser.open_website("github.com"); browser.open_website("the website Google")
    browser.open_website("example.org/path?x=1")
    assert o.urls == ["https://www.youtube.com", "https://github.com", "https://www.google.com", "https://example.org/path?x=1"]


def test_unsafe_urls_never_opened():
    o = _use()
    from core.tool_registry import ToolRegistry
    reg = ToolRegistry(); browser.register(reg)
    for bad in ("file:///C:/Windows/System32/cmd.exe", "javascript:alert(1)", "ftp://x.com", "cmd:calc", "not a url"):
        assert not reg.execute("open_website", {"site": bad}).ok, bad
    assert o.urls == []


def test_searches_encode_queries():
    o = _use()
    assert "Python tutorials" in browser.search_youtube("Python tutorials").message
    browser.search_google("c++ & rust?")
    assert o.urls[0] == "https://www.youtube.com/results?search_query=Python+tutorials"
    assert o.urls[1] == "https://www.google.com/search?q=c%2B%2B+%26+rust%3F"


def test_empty_query_rejected_and_no_browser_reported():
    from core.tool_registry import ToolRegistry
    reg = ToolRegistry(); browser.register(reg)
    _use()
    assert not reg.execute("search_google", {"query": "   "}).ok
    _use(ok=False)
    res = reg.execute("open_website", {"site": "youtube"})
    assert not res.ok and "couldn't open your web browser" in res.message
