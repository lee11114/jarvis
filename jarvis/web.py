"""Read-only web access for Jarvis: search and open pages. Never logs in, never submits anything.

Guardrails: only http(s) on ports 80/443, every hop (including redirects) must resolve to a public
address, size and time caps, a daily budget, and every search and page opened is written to the
Activity log for the master to see.
"""
import ipaddress
import re
import socket
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import parse_qs, urljoin, urlparse

import httpx

from .config import _env, settings
from .db import db, log, now_iso

UA = "Mozilla/5.0 (compatible; JarvisAssistant/1.0; personal assistant, read-only)"
MAX_BYTES = 1_500_000
MAX_CHARS = 8000


class WebError(Exception):
    pass


def enabled() -> bool:
    return settings.web_on


# ---------------------------------------------------------------- safety ----
def _resolve(host: str, port: int) -> list[str]:
    try:
        return [ai[4][0] for ai in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]
    except OSError:
        raise WebError("Could not find that website.")


def _blocked(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return (not addr.is_global) or addr.is_multicast


def check_url(url: str) -> str:
    u = urlparse((url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise WebError("Only http and https links can be opened.")
    if u.username or u.password:
        raise WebError("Links with embedded logins are not allowed.")
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise WebError("That link has an invalid port.")
    if port not in (80, 443):
        raise WebError("Only the standard web ports (80 and 443) are allowed.")
    try:
        ips = [str(ipaddress.ip_address(u.hostname))]       # a raw IP is judged directly, never via DNS
    except ValueError:
        ips = _resolve(u.hostname, port)
    if any(_blocked(ip) for ip in ips):
        raise WebError("That address is on a private or internal network, so I will not open it.")
    return u.geturl()


def count_today() -> int:
    with db() as c:
        return c.execute("SELECT COUNT(*) n FROM log WHERE event IN ('web_search','web_open') AND ts>=?", (now_iso()[:10],)).fetchone()["n"]


def _budget() -> None:
    n = count_today()
    if settings.web_limit and n >= settings.web_limit:
        raise WebError(f"Daily web limit of {settings.web_limit} reached. Raise JARVIS_WEB_LIMIT if you want more.")


# --------------------------------------------------------------- reading ----
def _fetch(url: str):
    try:
        with httpx.Client(follow_redirects=False, timeout=15, headers={"User-Agent": UA, "Accept": "text/html,text/plain;q=0.9"}) as c:
            with c.stream("GET", url) as r:
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                return SimpleNamespace(status=r.status_code, headers={k.lower(): v for k, v in r.headers.items()}, body=bytes(body))
    except httpx.HTTPError:
        raise WebError("Could not reach that website.")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "ul", "ol", "table", "blockquote", "pre", "header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip, self.parts, self.title, self.in_title = 0, [], "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def extract(html: str, max_chars: int = MAX_CHARS) -> tuple[str, str]:
    p = _Text()
    p.feed(html)
    lines = [" ".join(l.split()) for l in "".join(p.parts).split("\n")]
    text = "\n".join(l for l in lines if l)
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + " ... [truncated]"
    return " ".join(p.title.split())[:200], text


def read(url: str) -> dict:
    _budget()
    cur = check_url(url)
    log("web_open", cur)
    for _ in range(5):
        r = _fetch(cur)
        loc = r.headers.get("location")
        if r.status in (301, 302, 303, 307, 308) and loc:
            cur = check_url(urljoin(cur, loc))      # every redirect hop is checked again
            continue
        break
    else:
        raise WebError("Too many redirects.")
    if r.status >= 400:
        raise WebError(f"The site answered with an error ({r.status}).")
    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype not in ("text/html", "application/xhtml+xml", "text/plain", ""):
        raise WebError(f"I can only read web pages and text, not {ctype}.")
    m = re.search(r"charset=([\w-]+)", r.headers.get("content-type", ""), re.I)
    try:
        html = r.body.decode(m.group(1) if m else "utf-8", "replace")
    except LookupError:
        html = r.body.decode("utf-8", "replace")
    title, text = extract(html) if ctype != "text/plain" else ("", " ".join(html.split())[:MAX_CHARS])
    if not text:
        raise WebError("That page had no readable text.")
    return {"title": title, "url": cur, "text": text}


# ------------------------------------------------------------- searching ----
def _unwrap(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    u = urlparse(href)
    if u.netloc.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        return parse_qs(u.query).get("uddg", [""])[0]
    return href


class _DDG(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results, self.cur, self.mode = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "a" and "result__a" in cls:
            self.cur = {"title": "", "url": _unwrap(a.get("href") or ""), "snippet": ""}
            self.results.append(self.cur)
            self.mode = "title"
        elif tag in ("a", "div") and "result__snippet" in cls and self.cur:
            self.mode = "snippet"

    def handle_endtag(self, tag):
        if (self.mode == "title" and tag == "a") or (self.mode == "snippet" and tag in ("a", "div")):
            self.mode = None

    def handle_data(self, data):
        if self.mode and self.cur is not None:
            self.cur[self.mode] += data


def parse_duckduckgo(html: str) -> list[dict]:
    p = _DDG()
    p.feed(html)
    out = []
    for r in p.results:
        if urlparse(r["url"]).scheme in ("http", "https") and "duckduckgo.com" not in urlparse(r["url"]).netloc:
            out.append({"title": " ".join(r["title"].split())[:120], "url": r["url"], "snippet": " ".join(r["snippet"].split())[:300]})
    return out[:6]


def search(query: str) -> list[dict]:
    q = " ".join((query or "").split())[:200]
    if not q:
        raise WebError("Empty search.")
    _budget()
    log("web_search", q)
    try:
        if settings.search_provider == "brave":
            r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": q, "count": 6}, timeout=15,
                          headers={"X-Subscription-Token": _env("BRAVE_API_KEY"), "Accept": "application/json", "User-Agent": UA})
            if r.status_code >= 300:
                raise WebError(f"The search service answered with an error ({r.status_code}). Check BRAVE_API_KEY.")
            items = (r.json().get("web") or {}).get("results") or []
            out = [{"title": (i.get("title") or "")[:120], "url": i.get("url") or "", "snippet": " ".join((i.get("description") or "").split())[:300]} for i in items]
            out = [o for o in out if o["url"].startswith(("http://", "https://"))][:6]
        else:
            r = httpx.post("https://html.duckduckgo.com/html/", data={"q": q}, headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
            out = parse_duckduckgo(r.text)
    except httpx.HTTPError:
        raise WebError("Could not reach the search service.")
    if not out:
        raise WebError("The search returned nothing (it may be blocked or rate-limited). A BRAVE_API_KEY gives reliable search.")
    return out
