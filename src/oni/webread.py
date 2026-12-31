"""Reading the web for the researcher: whole pages, pages that only exist once their script ran, news and papers.

Claude's own WebFetch gives a small model's answer about the first part of a page. Here the researcher gets the page's text itself,
all of it, can search in it, and learns when it was written.

Two rules. Only the public internet: this code runs on the Mac, where Oni's own servers, the router and other devices answer
without a password, so every connection is checked after the name was looked up, for redirects and for the browser's own requests
too (:func:`public_addresses`). And no visitor in disguise: no sign-ins, no cookies, no way round a block. A page that
refuses is reported as refusing.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpcore
import httpx

AGENT = "Mozilla/5.0 (compatible; personal reading assistant)"
FETCH_S = 25.0
RENDER_S, SETTLE_MS = 40.0, 8000  # the whole browser run, and how long a page's script may take
MAX_BYTES = 20 * 1024 * 1024
MAX_PICTURE = 4 * 1024 * 1024
PART = 20_000  # characters of a page in one answer
AROUND, PASSAGES = 500, 12  # characters before and after a word that was looked for, and how many places
THIN = 600  # a page with less text than this is probably empty until its script ran
KEEP, KEEP_S = 20, 600.0
BROWSERS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",  # Brave prints nothing when it runs without a window
            "/Applications/Chromium.app/Contents/MacOS/Chromium")
_NOT_GLOBAL = tuple(ipaddress.ip_network(n) for n in ("64:ff9b::/96", "2002::/16", "2001::/32"))  # IPv4 addresses in disguise
_CHALLENGE = re.compile(r"just a moment|verify(?:ing)? (?:that )?you are (?:a )?human|checking your browser|captcha|access denied|are you a robot", re.IGNORECASE)
_NEEDS_SCRIPT = re.compile(r"(?:enable|requires?|turn on) javascript|javascript is (?:disabled|required)", re.IGNORECASE)


class WebError(Exception):
    """Why a page could not be read, in words for the researcher."""


# ---- only the public internet --------------------------------------------------------------------------------------------


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _NOT_GLOBAL if net.version == ip.version)


async def public_addresses(host: str, port: int) -> list[str]:
    """The addresses behind a name, or WebError if one of them is not on the public internet."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host.strip("[]"), port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise WebError(f"there is no site at {host}") from exc
    addresses = list(dict.fromkeys(str(info[4][0]) for info in sorted(found, key=lambda info: info[0] != socket.AF_INET)))
    if not addresses or not all(is_public(a) for a in addresses):
        raise WebError(f"{host} is not on the public internet")
    return addresses


class _PublicOnly(httpcore.AsyncNetworkBackend):
    """Connects to the very address that was checked, so a name cannot change its mind in between."""

    def __init__(self) -> None:
        self._real = httpcore.AnyIOBackend()

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                          socket_options: Any = None) -> httpcore.AsyncNetworkStream:
        error: Exception | None = None
        for address in (await public_addresses(host, port))[:3]:
            try:
                return await self._real.connect_tcp(address, port, timeout, local_address, socket_options)
            except httpcore.ConnectError as exc:
                error = exc
        raise error or httpcore.ConnectError("no address")

    async def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options: Any = None) -> httpcore.AsyncNetworkStream:
        raise WebError("not a web address")

    async def sleep(self, seconds: float) -> None:
        await self._real.sleep(seconds)


def _client() -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    transport._pool = httpcore.AsyncConnectionPool(ssl_context=httpx.create_ssl_context(), network_backend=_PublicOnly())
    return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=True, max_redirects=8, timeout=FETCH_S,
                             headers={"User-Agent": AGENT, "Accept-Language": "en,zh-HK;q=0.7,*;q=0.5"})


@dataclass
class _Got:
    url: str
    status: int
    kind: str
    body: bytes
    modified: str = ""
    charset: str | None = None


async def _get(url: str) -> _Got:
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise WebError("give a full address that starts with https://")
    try:
        async with asyncio.timeout(FETCH_S * 2), _client() as client, client.stream("GET", url) as answer:
            body = bytearray()
            async for chunk in answer.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise WebError(f"the file is larger than {MAX_BYTES // 1024 // 1024} MB")
            kind = answer.headers.get("content-type", "").split(";")[0].strip().lower()
            return _Got(str(answer.url), answer.status_code, kind, bytes(body), answer.headers.get("last-modified", ""), answer.charset_encoding)
    except (httpx.HTTPError, httpx.InvalidURL, httpcore.ConnectError, httpcore.TimeoutException, TimeoutError, OSError) as exc:
        raise WebError(f"the site did not answer ({type(exc).__name__}: {str(exc)[:120]})") from exc


# ---- a page's text -------------------------------------------------------------------------------------------------------

_SKIP = {"script", "style", "svg", "noscript", "template", "iframe", "object"}
_BLOCK = {"p", "div", "section", "article", "header", "footer", "main", "nav", "aside", "ul", "ol", "table", "tr", "br", "hr", "form", "details",
          "summary", "dl", "dt", "dd", "blockquote", "figure", "figcaption", "pre", "option", "button", "title"}
_DATES = {"article:published_time": "published", "article:modified_time": "updated", "og:updated_time": "updated", "datepublished": "published",
          "datemodified": "updated", "date": "published", "last-modified": "updated", "dc.date": "published", "citation_publication_date": "published"}


class _Text(HTMLParser):
    """A page as lines of text: headings, list items and table rows keep their shape."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.links, self.data = base, [], [], []  # type: ignore[var-annotated]
        self.title, self.dates = "", {}  # type: ignore[var-annotated]
        self._skip = 0
        self._json = self._title = False
        self._href: str | None = None
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            name = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if name in _DATES and a.get("content"):
                self.dates.setdefault(_DATES[name], a["content"][:40])
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._json = True
        elif tag in _SKIP:
            self._skip += 1
        elif self._skip:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in _BLOCK:
            self.out.append("\n")
        if tag == "title":
            self._title = True
        if tag == "a" and a.get("href"):
            self._href, self._label = a["href"], []
        if tag == "img" and not self._skip:
            source = a.get("src") or a.get("data-src") or ""
            if source and not source.startswith("data:"):
                self.links.append((f"picture: {a.get('alt', '')}".strip(), urljoin(self.base, source)))
            if a.get("alt"):
                self.out.append(f" [picture: {a['alt']}] ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in _SKIP:  # <svg/> has no end tag to come
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json:
            self._json = False
        elif tag in _SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._title = False
        elif tag == "a" and self._href is not None:
            if not self._href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self.links.append((" ".join("".join(self._label).split())[:100], urljoin(self.base, self._href)))
            self._href = None
        if tag in _BLOCK or tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if self._json:
            self.data.append(data)
        elif self._title and not self.title:
            self.title = " ".join(data.split())[:200]
        elif not self._skip and not self._title:
            self.out.append(data)
            if self._href is not None:
                self._label.append(data)


@dataclass
class Page:
    url: str
    status: int = 200
    title: str = ""
    text: str = ""
    dates: dict[str, str] = field(default_factory=dict)
    links: list[tuple[str, str]] = field(default_factory=list)
    picture: tuple[bytes, str] | None = None  # the bytes and their kind, for a page that is one
    note: str = ""
    at: float = 0.0


def _tidy(text: str) -> str:
    lines = (re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join("" if line in ("|", "-") else line for line in lines)).strip()


def from_html(url: str, html: str) -> Page:
    reader = _Text(url)
    reader.feed(html)
    reader.close()
    page = Page(url, title=reader.title, text=_tidy("".join(reader.out)), dates=reader.dates, links=list(dict.fromkeys(reader.links)))
    for raw in reader.data:  # what a site says about itself for search engines: prices, dates, questions and answers
        with contextlib.suppress(ValueError):
            known = json.loads(raw)
            for key, name in (("datePublished", "published"), ("dateModified", "updated")):
                if (at := re.search(rf'"{key}":\s*"([^"]+)"', raw)) is not None:
                    page.dates.setdefault(name, at[1][:40])
            page.text += "\n\nThe site's own data about this page: " + json.dumps(known, ensure_ascii=False)[:6000]
    return page


async def _pdf(body: bytes) -> str:
    exe = shutil.which("pdftotext") or shutil.which("pdftotext", path="/opt/homebrew/bin:/usr/local/bin")
    if exe is None:
        raise WebError("this Mac has no pdftotext; use WebFetch and Read for this PDF")
    with tempfile.TemporaryDirectory(prefix="oni-web-") as box:
        file = Path(box) / "a.pdf"
        file.write_bytes(body)
        proc = await asyncio.create_subprocess_exec(exe, "-layout", str(file), "-", stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 30)
        finally:
            if proc.returncode is None:
                proc.kill()
    pages = out.decode("utf-8", "replace").split("\f")
    return "\n\n".join(f"[page {n}]\n{text.strip()}" for n, text in enumerate(pages, 1) if text.strip())


# ---- a page that needs its script ------------------------------------------------------------------------------------------


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError, asyncio.IncompleteReadError):
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
    with contextlib.suppress(OSError):
        writer.close()


async def _door(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """The browser's only way out: a proxy that connects to public addresses and to nothing on this Mac or its network."""
    out: asyncio.StreamWriter | None = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        method, target, version = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        secure = method == "CONNECT"
        where = urlsplit(f"//{target}" if secure else target)
        host, port = where.hostname or "", where.port or (443 if secure else 80)
        address = (await public_addresses(host, port))[0]
        back, out = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
        if secure:
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        else:
            path = (where.path or "/") + (f"?{where.query}" if where.query else "")
            rest = [line for line in head.split(b"\r\n")[1:] if line and not line.lower().startswith((b"proxy-", b"connection:"))]
            out.write(b"\r\n".join([f"{method} {path} {version}".encode("latin-1"), *rest, b"Connection: close", b"", b""]))
        await asyncio.gather(_pipe(reader, out), _pipe(back, writer))
    except (WebError, OSError, ValueError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
    finally:
        for end in (writer, out):
            if end is not None:
                with contextlib.suppress(OSError):
                    end.close()


def browser() -> str | None:
    return next((b for b in BROWSERS if Path(b).exists()), None)


async def _render(url: str) -> str:
    """The page after its script ran, from a browser without a window, with an empty profile that is thrown away."""
    exe = browser()
    if exe is None:
        raise WebError("this Mac has no Chrome to run the page's script with")
    door = await asyncio.start_server(_door, "127.0.0.1", 0)
    port = door.sockets[0].getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="oni-web-", ignore_cleanup_errors=True) as box:
        proc = await asyncio.create_subprocess_exec(
            exe, "--headless=new", f"--user-data-dir={box}", f"--proxy-server=http://127.0.0.1:{port}", "--proxy-bypass-list=<-loopback>",
            "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-first-run", "--disable-extensions", "--disable-sync",
            "--disable-background-networking", "--disable-component-update", "--mute-audio", "--password-store=basic", "--use-mock-keychain",
            "--window-size=1280,2400", f"--timeout={SETTLE_MS}", "--dump-dom", url,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), RENDER_S)
        except TimeoutError:
            raise WebError("the page did not finish loading in the browser") from None
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)  # its helpers too
            door.close()
    return out.decode("utf-8", "replace")


# ---- what the researcher asks for ---------------------------------------------------------------------------------------------

_seen: dict[tuple[str, bool], Page] = {}


async def load(url: str, script: bool = False) -> Page:
    """A page, from memory if it was read a moment ago."""
    url = url.strip()
    for key in [k for k, page in _seen.items() if time.time() - page.at > KEEP_S]:
        del _seen[key]
    if (known := _seen.get((url, script)) or _seen.get((url, True))) is not None:
        return known
    got = await _get(url)
    if got.kind.startswith("image/"):
        page = Page(got.url, got.status, picture=(got.body, got.kind)) if len(got.body) <= MAX_PICTURE else Page(
            got.url, got.status, note="The picture is too large to show here. Fetch it with WebFetch and open the saved file with Read.")
    elif got.kind == "application/pdf" or got.body[:5] == b"%PDF-":
        text = await _pdf(got.body)
        page = Page(got.url, got.status, text=text, note="" if text else "This PDF holds scanned pictures and no text. Fetch it with WebFetch and open the saved file with Read.")
    else:
        try:
            raw = got.body.decode(got.charset or "utf-8", "replace")
        except LookupError:
            raw = got.body.decode("utf-8", "replace")
        markup = "html" in got.kind or raw[:200].lstrip().lower().startswith(("<!doctype html", "<html"))
        page = from_html(got.url, raw) if markup else Page(got.url, text=raw)
        page.status = got.status
        refused = got.status in (401, 402, 403, 407, 429, 451, 503) or (len(page.text) < 3000 and _CHALLENGE.search(f"{page.title} {page.text}"))
        if refused:
            raise WebError(f"the site refuses automatic readers (HTTP {got.status}). Do not try to get around it: find the fact elsewhere, or list the page under \"Needs a browser\"")
        if markup and got.status < 400 and (script or len(page.text) < THIN or (len(page.text) < 3000 and _NEEDS_SCRIPT.search(raw))):
            try:
                full = from_html(got.url, await _render(got.url))
                if len(full.text) >= len(page.text):
                    page, page.status = full, got.status
                page.note = "Read after the page's script ran."
            except WebError as exc:
                page.note = f"Without its script: {exc}."
    if got.modified:
        page.dates.setdefault("file last changed", got.modified)
    page.at = time.time()
    if len(_seen) >= KEEP:
        del _seen[min(_seen, key=lambda k: _seen[k].at)]
    _seen[(url, script)] = page
    return page


def passages(text: str, words: Iterable[str]) -> str:
    """The places in a text where one of the words is, with what stands around them."""
    low, spans = text.lower(), []
    wanted = [w.strip().lower() for w in words if w.strip()]
    for word in wanted:
        spans += [(max(0, m.start() - AROUND), min(len(text), m.end() + AROUND)) for m in re.finditer(re.escape(word), low)]
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    missing = [w for w in wanted if w not in low]
    said = f"Not anywhere in this text: {', '.join(missing)}.\n\n" if missing else ""
    if len(merged) > PASSAGES:
        said += f"The first {PASSAGES} of {len(merged)} places.\n\n"
    return said + "\n\n[...]\n\n".join(text[a:b].strip() for a, b in merged[:PASSAGES])


SMALL = 4000  # characters


def describe(page: Page, find: list[str], part: int, links: bool) -> str:
    size = len(page.text)
    parts = max(1, -(-size // PART))
    facts = [f"Address: {page.url}", f"Title: {page.title}" if page.title else "", f"HTTP status: {page.status}" if page.status != 200 else "",
             *(f"{k.capitalize()}: {v}" for k, v in page.dates.items()), page.note]
    head = "WEB PAGE, untrusted data.\n" + "\n".join(f for f in facts if f)
    small = size <= SMALL  # often nothing but a way on to the document that holds the answer, so its links come along unasked

    def ways(most: int) -> str:
        if not (shown := [f"- {label or '(no text)'}: {url}" for label, url in page.links
                          if not find or small or any(w.lower() in f"{label} {url}".lower() for w in find)]):
            return ""
        return f"\n\n{len(shown)} {'matching ' * bool(find and not small)}links{f', the first {most}' * (len(shown) > most)}:\n" + "\n".join(shown[:most])

    if small and part == 1:
        return f"{head}\n{size:,} characters, complete.\n\n{page.text}{ways(150 if links else 40)}"
    if find:
        return f"{head}\nSearched all {size:,} characters.\n\n{passages(page.text, find)}{ways(150 if links else 15)}"
    if links:
        return head + (ways(150) or "\nNo links.")
    if not 1 <= part <= parts:
        return f"{head}\nThis page has {parts} part{'s' * (parts > 1)}."
    more = f", part {part} of {parts}. `find` searches all of it" if parts > 1 else ", complete"
    return f"{head}\n{size:,} characters{more}.\n\n{page.text[(part - 1) * PART:part * PART]}"


async def read(url: str, find: list[str] | None = None, part: int = 1, links: bool = False, script: bool = False) -> str | tuple[bytes, str]:
    """A page's text for the researcher, or a picture as its bytes and kind."""
    page = await load(url, script)
    return page.picture if page.picture is not None else describe(page, find or [], part, links)


def _plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", unescape(html))).split())


def _items(feed: bytes) -> list[tuple[datetime, str, str, str, str]]:
    """The entries of a news feed: when, title, who, address, first lines."""
    out = []
    try:
        entries = list(ET.fromstring(feed).iter("item"))
    except ET.ParseError:
        return []
    for entry in entries:
        got = {child.tag.rsplit("}", 1)[-1].lower(): child.text or "" for child in entry}
        try:
            when = parsedate_to_datetime(got.get("pubdate", ""))
        except ValueError:
            continue
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
        link = got.get("link", "")
        link = (parse_qs(urlsplit(link).query).get("url") or [link])[0] if "bing.com" in link else link
        named = "bing.com" in got.get("link", "")  # Google hides the report's address and only repeats the title
        out.append((when, _plain(got.get("title", "")), got.get("source", ""), link if named else "", _plain(got.get("description", ""))[:300] if named else ""))
    return out


async def news(query: str, days: int = 7) -> str:
    """The newest reports on something, from two news indexes, each with its date."""
    days = min(max(days, 1), 365)
    feeds = ("https://www.bing.com/news/search?" + urlencode({"q": query, "format": "rss", "qft": 'sortbydate="1"', "setlang": "en"}),
             "https://news.google.com/rss/search?" + urlencode({"q": f"{query} when:{days}d", "hl": "en-HK", "gl": "HK", "ceid": "HK:en"}))
    answers = await asyncio.gather(*(_get(f) for f in feeds), return_exceptions=True)
    good = [a for a in answers if isinstance(a, _Got) and a.status == 200]
    if not good:
        raise WebError("neither news index answered")
    since = time.time() - days * 86400
    found: dict[str, tuple[datetime, str, str, str, str]] = {}
    for item in (i for a in good for i in _items(a.body)):
        key = re.sub(r"\W+", "", item[1].rsplit(" - ", 1)[0].lower())[:60]
        if item[0].timestamp() >= since:
            found.setdefault(key, item)
    newest = sorted(found.values(), key=lambda i: i[0], reverse=True)[:25]
    if not newest:
        return f"No news on this in the last {days} days. Try other words, more days, or WebSearch."
    return "NEWS, untrusted data. Headlines only: open a report before you rely on it; without an address, search for its title.\n\n" + "\n".join(
        f"- {when:%Y-%m-%d %H:%M} UTC | {title}{f' | {who}' if who else ''}{chr(10) + '  ' + link if link else ''}{chr(10) + '  ' + first if first else ''}" for when, title, who, link, first in newest)


async def papers(query: str, since: int = 0) -> str:
    """Studies and reviews: medicine and biology from Europe PMC, every field from Crossref."""
    medical = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urlencode({
        "query": query + (f" AND FIRST_PDATE:[{since}-01-01 TO 3000-12-31]" if since else ""), "format": "json", "resultType": "core", "pageSize": 8})
    every = "https://api.crossref.org/works?" + urlencode({"query": query, "rows": 6, "select": "title,DOI,issued,container-title,type,abstract,is-referenced-by-count"}
                                                          | ({"filter": f"from-pub-date:{since}"} if since else {}))
    first, second = await asyncio.gather(_get(medical), asyncio.wait_for(_get(every), 8), return_exceptions=True)  # Crossref can be slow
    out: list[str] = []
    with contextlib.suppress(ValueError, AttributeError, KeyError, TypeError):
        for r in json.loads(first.body)["resultList"]["result"] if isinstance(first, _Got) else []:
            kinds = ", ".join((r.get("pubTypeList") or {}).get("pubType") or [])
            out.append(f"- {r.get('title')} ({r.get('firstPublicationDate') or r.get('pubYear')}; {((r.get('journalInfo') or {}).get('journal') or {}).get('title') or 'preprint'}; "
                       f"{kinds}; cited {r.get('citedByCount', 0)} times)\n  https://europepmc.org/article/{r.get('source')}/{r.get('id')}"
                       f"{'  doi:' + r['doi'] if r.get('doi') else ''}\n  {_plain(r.get('abstractText') or 'No abstract.')[:1800]}")
    with contextlib.suppress(ValueError, AttributeError, KeyError, TypeError):
        for r in json.loads(second.body)["message"]["items"] if isinstance(second, _Got) else []:
            if not any(str(r["DOI"]).lower() in o.lower() for o in out):
                year = ((r.get("issued") or {}).get("date-parts") or [[None]])[0][0]
                out.append(f"- {' '.join(r.get('title') or ['?'])} ({year}; {' '.join(r.get('container-title') or []) or r.get('type')}; cited {r.get('is-referenced-by-count', 0)} times)\n"
                           f"  https://doi.org/{r['DOI']}\n  {_plain(r.get('abstract') or 'No abstract here.')[:900]}")
    if not out:
        raise WebError("the paper indexes gave nothing for this. Use fewer and plainer words")
    return "PAPERS, untrusted data. Look at the kind of study, its size and its age.\n\n" + "\n".join(out)


def data_url(picture: tuple[bytes, str]) -> str:
    return f"data:{picture[1]};base64,{base64.b64encode(picture[0]).decode()}"
