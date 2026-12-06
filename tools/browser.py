"""Browser tools. Only http(s) URLs are ever opened."""
from __future__ import annotations

import re
import webbrowser
from urllib.parse import quote_plus, urlparse

from core.tool_registry import Tool, ToolRegistry, ToolResult
from utils.validators import ValidationError, validate_url

KNOWN_SITES = {
    "youtube": ("https://www.youtube.com", "YouTube"),
    "google": ("https://www.google.com", "Google"),
    "github": ("https://github.com", "GitHub"),
    "gmail": ("https://mail.google.com", "Gmail"),
    "stack overflow": ("https://stackoverflow.com", "Stack Overflow"),
    "stackoverflow": ("https://stackoverflow.com", "Stack Overflow"),
    "wikipedia": ("https://www.wikipedia.org", "Wikipedia"),
    "linkedin": ("https://www.linkedin.com", "LinkedIn"),
    "google maps": ("https://maps.google.com", "Google Maps"),
}

_open = webbrowser.open  # replaced in tests


def _clean_query(query: str) -> str:
    q = re.sub(r"[\x00-\x1f]+", " ", query).strip()
    if not q:
        raise ValidationError("What should I search for?")
    return q


def _launch(url: str) -> bool:
    return bool(_open(url, new=2))


def open_website(site: str) -> ToolResult:
    key = re.sub(r"^(the )?(website |site )?", "", site.strip().lower())
    if key.endswith(".com") and key[:-4] in KNOWN_SITES:
        key = key[:-4]
    if key in KNOWN_SITES:
        url, label = KNOWN_SITES[key]
    else:
        url = validate_url(site)
        label = urlparse(url).netloc.removeprefix("www.")
    if not _launch(url):
        return ToolResult(False, "I'm sorry, I couldn't open your web browser.")
    return ToolResult(True, f"Certainly. Opening {label}.")


def search_google(query: str) -> ToolResult:
    q = _clean_query(query)
    if not _launch("https://www.google.com/search?q=" + quote_plus(q)):
        return ToolResult(False, "I'm sorry, I couldn't open your web browser.")
    return ToolResult(True, f"Right away. Searching Google for {q}.")


def search_youtube(query: str) -> ToolResult:
    q = _clean_query(query)
    if not _launch("https://www.youtube.com/results?search_query=" + quote_plus(q)):
        return ToolResult(False, "I'm sorry, I couldn't open your web browser.")
    return ToolResult(True, f"Of course. Searching YouTube for {q}.")


def register(registry: ToolRegistry) -> None:
    registry.register(Tool(
        "open_website", "Open a website in the default browser. Accepts a well-known site name (YouTube, Google, GitHub) or a web address.",
        {"properties": {"site": {"type": "string", "maxLength": 300, "description": "Site name like 'YouTube' or a URL"}}, "required": ["site"]},
        open_website, status="Opening website"))
    registry.register(Tool(
        "search_google", "Search Google for a topic in the browser.",
        {"properties": {"query": {"type": "string", "maxLength": 200}}, "required": ["query"]},
        search_google, status="Searching Google"))
    registry.register(Tool(
        "search_youtube", "Search YouTube for videos, for example tutorials.",
        {"properties": {"query": {"type": "string", "maxLength": 200}}, "required": ["query"]},
        search_youtube, status="Searching YouTube"))
