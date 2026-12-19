"""
Reading web pages found by research: download one politely and get its visible text.

Links come from the open web, so only public addresses are fetched. robots.txt is
respected and a site that refuses us is left alone: the page just stays unread.
"""

import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

HEADERS = {"User-Agent": "Mozilla/5.0"}
MAX_BYTES = 3_000_000
PAUSE = 1.0  # seconds between requests to the same site

_robots: dict[str, RobotFileParser] = {}
_last: dict[str, float] = {}


class _Text(HTMLParser):
    """The visible text of a page."""
    SKIP = {"script", "style", "noscript", "svg", "template", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skipping = [], 0

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.skipping = 0  # whatever a sloppy <head> left open
        elif tag in self.SKIP:
            self.skipping += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1

    def handle_data(self, data):
        if not self.skipping and data.strip():
            self.parts.append(data.strip())


def page_text(markup: str) -> str:
    parser = _Text()
    parser.feed(markup)
    return "\n".join(parser.parts)


def is_public(url: str) -> bool:
    """Only http(s) to a public address: this machine can reach services that
    aren't meant for a link from the web."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443)
    except (OSError, ValueError):
        return False
    return all(ipaddress.ip_address(f[4][0].split("%")[0]).is_global for f in found)


def _allowed(web: httpx.Client, url: str) -> bool:
    """What the site's robots.txt says. No readable file means no rules."""
    parts = urlparse(url)
    site = f"{parts.scheme}://{parts.netloc}"
    if site not in _robots:
        rules = RobotFileParser()
        try:
            r = web.get(site + "/robots.txt")
            rules.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rules.parse([])
        _robots[site] = rules
    return _robots[site].can_fetch("*", url)


def _wait_turn(host: str) -> None:
    wait = _last.get(host, 0) + PAUSE - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last[host] = time.monotonic()


def _decode(body: bytes, header: str) -> str:
    """Text of a page, by the charset it declares (in the header or the markup)."""
    declared = re.search(r"charset=[\"']?([\w-]+)", header + " " + body[:4096].decode("ascii", "ignore"), re.I)
    for charset in ([declared.group(1)] if declared else []) + ["utf-8"]:
        try:
            return body.decode(charset)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("cp1252", "replace")


def is_redirector(url: str) -> bool:
    """A Google search source: a link that only redirects to the real page. Its
    robots.txt keeps crawlers out of the redirector, not out of the page it points
    to, so it's followed like a click and the page's own robots.txt applies."""
    parts = urlparse(url)
    return parts.hostname == "vertexaisearch.cloud.google.com" and \
        parts.path.startswith("/grounding-api-redirect/")


def fetch(url: str) -> dict:
    """{url, html, error}: the final address after redirects and its markup."""
    def failed(why):
        return {"url": url, "html": "", "error": why}

    try:
        with httpx.Client(timeout=20, headers=HEADERS) as web:
            for _ in range(6):
                if not is_public(url):
                    return failed("dirección no permitida")
                if not is_redirector(url) and not _allowed(web, url):
                    return failed("la web no permite leerla (robots.txt)")
                _wait_turn(urlparse(url).netloc)
                with web.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code != 200:
                        return failed(f"HTTP {r.status_code}")
                    kind = r.headers.get("content-type", "")
                    if "html" not in kind:
                        return failed("no es una página web")
                    body = b""
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break
                    return {"url": url, "html": _decode(body, kind), "error": None}
            return failed("demasiadas redirecciones")
    except httpx.HTTPError as e:
        return failed(type(e).__name__)


def read_page(url: str) -> dict:
    """{url, text, error}: a page's visible text."""
    page = fetch(url)
    text = page_text(page["html"])
    return {"url": page["url"], "text": text,
            "error": page["error"] or (None if text else "página vacía")}
