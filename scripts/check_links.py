"""Broken-link checker for Flask pages (flask_skills/visual-identity).

    from check_links import broken_links
    problems = broken_links(app, "/studio", client.get("/studio").get_data(as_text=True))
    assert problems == [], "\\n".join(problems)

Flags every internal href / form action / img|script src / link href that is not a route (or not for
that HTTP method), every /static/ file that does not exist, and every #anchor with no matching id
(on the same page, or on "/" for links like /#how). External links, mailto:, sms:, tel: are skipped.
"""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from werkzeug.exceptions import MethodNotAllowed, NotFound


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str, str]] = []
        self.ids: set[str] = set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag in ("a", "link") and a.get("href"):
            self.links.append(("href", a["href"], "GET"))
        elif tag == "form" and a.get("action") is not None:
            self.links.append(("action", a["action"], (a.get("method") or "GET").upper()))
        elif tag in ("img", "script") and a.get("src"):
            self.links.append(("src", a["src"], "GET"))


def page_ids(html: str) -> set[str]:
    p = _Links()
    p.feed(html)
    return p.ids


def broken_links(app, path: str, html: str, own_hosts=("localhost",), home_html: str | None = None) -> list[str]:
    parser = _Links()
    parser.feed(html)
    adapter = app.url_map.bind("localhost")
    static_dir = Path(app.static_folder) if app.static_folder else None
    static_prefix = (app.static_url_path or "/static").rstrip("/") + "/"
    problems: list[str] = []
    home_ids: set[str] | None = None
    for attr, value, method in parser.links:
        if "{{" in value or value.startswith(("mailto:", "sms:", "tel:", "javascript:", "data:")):
            continue
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.netloc not in own_hosts:
            continue
        if not parts.path:
            if parts.fragment and parts.fragment not in parser.ids:
                problems.append(f"{path}: {attr}={value} has no element with that id")
            continue
        if parts.path.startswith(static_prefix):
            if static_dir and not (static_dir / parts.path[len(static_prefix):]).is_file():
                problems.append(f"{path}: {attr}={value} static file missing")
            continue
        try:
            adapter.match(parts.path, method=method)
        except MethodNotAllowed:
            problems.append(f"{path}: {attr}={value} does not accept {method}")
        except NotFound:
            problems.append(f"{path}: {attr}={value} is not a route")
        except Exception:  # RequestRedirect etc.: the route exists
            pass
        if parts.path == "/" and parts.fragment:
            if home_ids is None:
                home_ids = page_ids(home_html if home_html is not None else app.test_client().get("/").get_data(as_text=True))
            if parts.fragment not in home_ids:
                problems.append(f"{path}: {attr}={value} anchor missing on the home page")
    return problems
