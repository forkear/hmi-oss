"""Bajar algo de internet de parte de una persona: solo de internet (nunca de adentro de la red), con tope de tamaño y de tiempo."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse

import httpx

from .i18n import T


class FetchError(Exception):
    """Por qué no se pudo, para la persona."""


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "table", "option"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.off = [], 0

    def handle_starttag(self, tag, attrs):
        self.off += tag in self.SKIP
        if tag in self.BREAK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.off:
            self.off -= 1

    def handle_data(self, data):
        if not self.off:
            self.out.append(data)


def plain(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    text = re.sub(r"[ \t\xa0]+", " ", html.unescape("".join(p.out)))
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def title_of(raw: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    return re.sub(r"\s+", " ", html.unescape(m[1])).strip()[:120] if m else ""


def public(host: str, port: int) -> bool:
    """Nadie usa esto para asomarse a lo que hay dentro de la red de la casa."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return bool(found) and all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found)
    except (OSError, ValueError, UnicodeError):
        return False


def clean_url(url: str) -> str:
    """La dirección, completa, o "" si no es una."""
    url = (url or "").strip()
    url = url if "://" in url else f"https://{url}"
    try:
        u = urlparse(url)
        return url if u.scheme in ("http", "https") and u.hostname and "." in u.hostname and len(url) <= 1000 and not re.search(r"\s", url) else ""
    except ValueError:
        return ""


async def get(url: str, most: int, cut: bool = False) -> tuple[bytes, str, str]:
    """(lo que hay, su tipo, su nombre). `cut`: si es más grande que `most`, el principio alcanza."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=False, trust_env=False,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; HMI)", "Accept": "text/html,application/json,application/pdf,text/plain,*/*;q=0.5"}) as c:
            for _ in range(6):
                u = urlparse(url)
                if u.scheme not in ("http", "https") or not u.hostname or not await asyncio.to_thread(public, u.hostname, u.port or (443 if u.scheme == "https" else 80)):
                    raise FetchError(T("esa página no está en internet, o no existe"))
                async with c.stream("GET", url) as r:
                    peer = r.extensions.get("network_stream")
                    addr = peer.get_extra_info("server_addr") if peer else None
                    if addr and not ipaddress.ip_address(addr[0].split("%")[0]).is_global:        # el nombre cambió de dirección entre medio
                        raise FetchError(T("esa página no está en internet, o no existe"))
                    if r.is_redirect:
                        url = urljoin(url, r.headers.get("location", ""))
                        continue
                    if r.status_code != 200:
                        raise FetchError(T("la página contestó con un error ({0})", r.status_code))
                    raw = bytearray()
                    async for part in r.aiter_bytes():
                        raw += part
                        if len(raw) > most:
                            if cut:
                                break
                            raise FetchError(T("el archivo es muy grande: hasta {0} MB", most // 1_000_000))
                    said = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", r.headers.get("content-disposition", ""))
                    return bytes(raw), f"{r.headers.get('content-type', '')}; {r.encoding or 'utf-8'}".lower(), unquote(said[1] if said else urlparse(url).path.rsplit("/", 1)[-1])
    except httpx.HTTPError as e:
        raise FetchError(T("la página no responde")) from e
    raise FetchError(T("la página da vueltas y no se abre"))


def decode(raw: bytes, kind: str) -> str:
    try:
        return raw.decode(kind.rsplit("; ", 1)[-1] or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")
