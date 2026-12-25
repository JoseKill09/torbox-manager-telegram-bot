"""Modelo de resultado de búsqueda y utilidades de magnets/hashes."""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://open.stealth.si:80/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
]

_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
_B32 = re.compile(r"^[A-Za-z2-7]{32}$")


def normalize_hash(value: Optional[str]) -> Optional[str]:
    """Devuelve el infohash en hexadecimal minúsculas (40 caracteres) o None."""
    if not value:
        return None
    value = str(value).strip()
    if _HEX40.match(value):
        return value.lower()
    if _B32.match(value):
        try:
            return base64.b32decode(value.upper()).hex()
        except Exception:
            return None
    return None


def parse_magnet(magnet: str) -> tuple[Optional[str], Optional[str]]:
    """(infohash, nombre) de un enlace magnet."""
    try:
        query = parse_qs(urlparse(magnet.strip()).query)
    except Exception:
        return None, None
    xt = next((v for v in query.get("xt", []) if v.lower().startswith("urn:btih:")), None)
    h = normalize_hash(xt.split(":")[-1]) if xt else None
    dn = query.get("dn", [None])[0]
    return h, unquote(dn) if dn else None


def build_magnet(info_hash: str, title: str = "") -> str:
    parts = [f"magnet:?xt=urn:btih:{info_hash}"]
    if title:
        parts.append("dn=" + quote(title[:150]))
    parts += ["tr=" + quote(t, safe="") for t in TRACKERS]
    return "&".join(parts)


_QUALITY = [
    ("2160", re.compile(r"(2160p|\b4k\b|\buhd\b)", re.I)),
    ("1080", re.compile(r"1080[pi]", re.I)),
    ("720", re.compile(r"720p", re.I)),
    ("480", re.compile(r"(480p|576p|\bdvdrip\b|\bdvd\b)", re.I)),
]
_TAGS = [
    ("HDR", re.compile(r"\bhdr(10)?\b|dolby.?vision|\bdv\b", re.I)),
    ("x265", re.compile(r"x265|hevc|h\.?265", re.I)),
    ("x264", re.compile(r"x264|h\.?264|\bavc\b", re.I)),
    ("AV1", re.compile(r"\bav1\b", re.I)),
    ("BluRay", re.compile(r"blu-?ray|bdrip|brrip|remux", re.I)),
    ("WEB", re.compile(r"web-?dl|web-?rip|\bwebrip\b|\bweb\b", re.I)),
    ("CAM", re.compile(r"\b(cam|hdcam|telesync|\bts\b|hdts)\b", re.I)),
]
_ESP = re.compile(r"(castellano|espa[ñn]ol|latino|\bspa\b|\bspanish\b|\besp\b|dual)", re.I)


def detect_quality(title: str) -> Optional[str]:
    for q, rx in _QUALITY:
        if rx.search(title):
            return q
    return None


_CODEC = [("h265", re.compile(r"x\.?265|hevc|h[.\s-]?265", re.I)), ("h264", re.compile(r"x\.?264|h[.\s-]?264|\bavc\b", re.I))]


def detect_codec(title: str) -> Optional[str]:
    for c, rx in _CODEC:
        if rx.search(title):
            return c
    return None


def detect_tags(title: str) -> list[str]:
    return [name for name, rx in _TAGS if rx.search(title)][:3]


def has_spanish(title: str) -> bool:
    return bool(_ESP.search(title))


_ADULT_WORDS = re.compile(r"\b(xxx|porn|18\+|hentai|brazzers|onlyfans|jav|erotic)\b", re.I)


def looks_adult(title: str) -> bool:
    return bool(_ADULT_WORDS.search(title))


def category_from_text(text: str) -> str:
    t = (text or "").lower()
    if not t:
        return "other"
    if any(w in t for w in ("xxx", "porn", "adult", "hentai")):
        return "adult"
    if "anime" in t:
        return "anime"
    if any(w in t for w in ("movie", "film", "pelic", "video/hd", "dvdr", "bluray")):
        return "movies"
    if any(w in t for w in ("tv", "serie", "show", "episod")):
        return "tv"
    if any(w in t for w in ("audio", "music", "mp3", "flac", "lossless", "música")):
        return "music"
    if any(w in t for w in ("game", "juego", "pc/games", "console", "xbox", "playstation", "nintendo")):
        return "games"
    if any(w in t for w in ("book", "ebook", "comic", "libro", "magazine", "literature")):
        return "books"
    if any(w in t for w in ("software", "app", "program", "pc/0day", "windows", "mac", "linux")):
        return "software"
    return "other"


def category_from_torznab(ids: list[int]) -> str:
    for cid in ids:
        if 5070 == cid:
            return "anime"
        if 6000 <= cid < 7000:
            return "adult"
        if 2000 <= cid < 3000:
            return "movies"
        if 5000 <= cid < 6000:
            return "tv"
        if 3000 <= cid < 4000:
            return "music"
        if 4000 <= cid < 5000:
            return "software"
        if 1000 <= cid < 2000:
            return "games"
        if 7000 <= cid < 8000:
            return "books"
    return "other"


@dataclass
class Result:
    title: str
    hash: str
    size: int = 0
    seeds: int = 0
    peers: int = 0
    source: str = ""
    magnet: Optional[str] = None
    date: Optional[int] = None
    category: str = "other"
    cached: Optional[bool] = None
    sources: list[str] = field(default_factory=list)
    quality: Optional[str] = None
    tags: list[str] = field(default_factory=list)
    codec: Optional[str] = None

    def __post_init__(self) -> None:
        self.title = " ".join(str(self.title or "").split())
        self.hash = (normalize_hash(self.hash) or "").lower()
        if self.source and self.source not in self.sources:
            self.sources.append(self.source)
        if self.quality is None:
            self.quality = detect_quality(self.title)
        if not self.tags:
            self.tags = detect_tags(self.title)
        if self.codec is None:
            self.codec = detect_codec(self.title)

    def get_magnet(self) -> str:
        return self.magnet or build_magnet(self.hash, self.title)
