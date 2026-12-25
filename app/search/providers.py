"""Buscadores de torrents. Cada uno devuelve una lista de `Result` y falla de forma aislada.

Integrados (vienen activados, sin API key):  tpb (apibay), yts, nyaa, knaben, torrentscsv, limetorrents, eztv, 1337x, torlock, magnetdl, torrentdownloads
Integrado experimental (apagado por defecto): torbox (buscador público de TorBox)
Personalizados (los añade el administrador desde /admin → Buscadores):
  · Torznab / Jackett  -> URL del endpoint Torznab + API key
  · URL genérica       -> cualquier URL con {q} que devuelva JSON o RSS/XML

Cada buscador integrado admite además un espejo/URL alternativa (por si su web principal está bloqueada).
Los parsers son tolerantes: si un campo falta se ignora ese resultado, nunca se rompe la búsqueda completa.
"""
from __future__ import annotations

import asyncio
import email.utils
import html as html_lib
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote

from .models import Result, category_from_text, category_from_torznab, normalize_hash, parse_magnet

log = logging.getLogger(__name__)


class ProviderError(Exception):
    pass


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _ts(value: Any) -> Optional[int]:
    """Convierte fechas variadas (unix, ISO-8601, RFC-822) a timestamp unix."""
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        n = int(value)
        return n // 1000 if n > 10**11 else n
    text = str(value).strip()
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp())
    except ValueError:
        pass
    try:
        return int(email.utils.parsedate_to_datetime(text).timestamp())
    except (TypeError, ValueError):
        return None


_SIZE_RX = re.compile(r"([\d.,]+)\s*([KMGTP]?i?B)", re.I)
_MULT = {"B": 1, "KB": 1024, "KIB": 1024, "MB": 1024**2, "MIB": 1024**2, "GB": 1024**3, "GIB": 1024**3, "TB": 1024**4, "TIB": 1024**4}


def parse_size(text: str) -> int:
    m = _SIZE_RX.search(text or "")
    if not m:
        return 0
    try:
        return int(float(m.group(1).replace(",", "")) * _MULT.get(m.group(2).upper(), 1))
    except ValueError:
        return 0


def _env_url(name: str, default: str) -> str:
    return os.getenv(f"PROVIDER_{name.upper()}_URL", default).rstrip("/")


def friendly_error(exc: BaseException) -> str:
    """Mensaje corto y entendible para errores de red."""
    import aiohttp

    if isinstance(exc, asyncio.TimeoutError):
        return "tiempo agotado"
    if isinstance(exc, aiohttp.ClientConnectorError):
        host = getattr(exc, "host", "") or ""
        return f"no se puede conectar con {host} (DNS o red bloqueada)".replace("  ", " ")
    if isinstance(exc, aiohttp.ClientResponseError):
        return f"HTTP {exc.status}"
    return str(exc) or exc.__class__.__name__


_GOOD: dict[str, str] = {}  # último espejo que respondió bien, por buscador (en memoria)
MAX_TRIES = 5
STAGGER = 2.0  # si un espejo tarda más de esto, se lanza el siguiente sin esperar (el primero que responda bien gana)


def split_urls(text: str) -> list[str]:
    """Varias URLs separadas por espacios, comas o saltos de línea."""
    return [u.strip().rstrip("/") for u in re.split(r"[\s,;]+", text or "") if u.strip()]


class Provider:
    name = ""
    label = ""
    builtin = True
    default_on = True
    experimental = False
    site = ""  # página principal (informativo, se muestra en /admin)
    default_url = ""
    MIRRORS: list[str] = []  # espejos de respaldo (misma web/API en otro dominio)

    def __init__(self, http, config: Optional[dict] = None):
        self.http = http  # objeto con get_json/get_text/post_json (ver app.http.Http)
        self.config = config or {}
        self.used_base = ""

    def ordered_bases(self) -> list[str]:
        """Orden de prueba: URLs del admin > último espejo que funcionó > variable de entorno (o URL de fábrica + espejos)."""
        env = os.getenv(f"PROVIDER_{self.name.upper()}_URL")
        rest = [env.rstrip("/")] if env else [self.default_url.rstrip("/"), *[m.rstrip("/") for m in self.MIRRORS]]
        admin = split_urls(self.config.get("url") or "")
        good = _GOOD.get(self.name)
        out: list[str] = []
        for u in [*admin, *([good] if good else []), *rest]:
            if u and u not in out:
                out.append(u)
        return out[:MAX_TRIES + len(admin)]

    async def fetch(self, path: str, *, kind: str = "text", post: Any = None, validate=None, timeout: float = 6, stagger: Optional[float] = None) -> Any:
        """Pide `path` a la web principal y, si falla o devuelve algo que no sirve, a los espejos de respaldo."""
        bases = self.ordered_bases()
        if not bases:
            raise ProviderError("sin URL configurada")
        stagger = STAGGER if stagger is None else stagger

        async def attempt(base: str):
            url = base + path
            if post is not None:
                data = await self.http.post_json(url, post, timeout=timeout)
            elif kind == "json":
                data = await self.http.get_json(url, timeout=timeout)
            else:
                data = await self.http.get_text(url, timeout=timeout)
            if validate:
                validate(data)
            return base, data

        pending: set = set()
        idx, last, due = 0, None, False
        try:
            while True:
                if idx < len(bases) and (not pending or due):
                    pending.add(asyncio.ensure_future(attempt(bases[idx])))
                    idx += 1
                if not pending:
                    break
                done, pending = await asyncio.wait(pending, timeout=stagger if idx < len(bases) else None, return_when=asyncio.FIRST_COMPLETED)
                due = not done
                for t in done:
                    if t.exception() is None:
                        base, data = t.result()
                        self.used_base = base
                        _GOOD[self.name] = base
                        return data
                    last = t.exception()
        finally:
            for t in pending:
                t.cancel()
        tried = idx
        msg = friendly_error(last)
        raise ProviderError(msg if tried == 1 else f"{tried} espejos probados, todos fallan (último: {msg})")

    def base(self, env_name: str, default: str) -> str:
        """(compatibilidad) primera URL en orden de prueba."""
        return (self.ordered_bases() or [default])[0]

    async def search(self, query: str, limit: int = 40) -> list[Result]:  # pragma: no cover
        raise NotImplementedError


# ----------------------------------------------------------------------- TPB
class Tpb(Provider):
    """The Pirate Bay vía apibay.org  ·  GET /q.php?q=<texto>&cat=0
    -> [{"name","info_hash","seeders","leechers","size","added","category",...}]
    Sin resultados devuelve un único elemento con info_hash 000…0."""

    name, label = "tpb", "TPB"
    site, default_url = "thepiratebay.org", "https://apibay.org"
    MIRRORS = ["https://apibay.ink", "https://apibay.live"]

    def parse(self, data: Any) -> list[Result]:
        out: list[Result] = []
        for d in data if isinstance(data, list) else []:
            h = normalize_hash(d.get("info_hash"))
            if not h or set(h) == {"0"}:
                continue
            cat = _int(d.get("category"))
            if cat in (201, 202, 207, 209):
                category = "movies"
            elif cat in (205, 208):
                category = "tv"
            elif 100 <= cat < 200:
                category = "music"
            elif 300 <= cat < 400:
                category = "software"
            elif 400 <= cat < 500:
                category = "games"
            elif 500 <= cat < 600:
                category = "adult"
            elif cat == 601:
                category = "books"
            else:
                category = "other"
            out.append(
                Result(
                    title=d.get("name", ""),
                    hash=h,
                    size=_int(d.get("size")),
                    seeds=_int(d.get("seeders")),
                    peers=_int(d.get("leechers")),
                    date=_ts(d.get("added")),
                    category=category,
                    source=self.label,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        def ok(d):
            if not isinstance(d, list):
                raise ProviderError("respuesta inesperada")

        data = await self.fetch(f"/q.php?q={quote(query)}&cat=0", kind="json", validate=ok)
        return self.parse(data)[:limit]


# ----------------------------------------------------------------------- YTS
class Yts(Provider):
    """YTS (películas)  ·  GET /api/v2/list_movies.json?query_term=<texto>&limit=20&sort_by=seeds
    -> {"data":{"movies":[{"title_long","year","torrents":[{"hash","quality","type","seeds","peers","size_bytes","date_uploaded_unix"}]}]}}"""

    name, label = "yts", "YTS"
    site, default_url = "yts.mx · solo películas", "https://yts.mx"
    MIRRORS = ["https://movies-api.accel.li", "https://yts.bz", "https://yts.lt", "https://yts.am"]

    def parse(self, data: Any) -> list[Result]:
        out: list[Result] = []
        movies = ((data or {}).get("data") or {}).get("movies") or [] if isinstance(data, dict) else []
        for m in movies:
            for t in m.get("torrents") or []:
                h = normalize_hash(t.get("hash"))
                if not h:
                    continue
                title = f"{m.get('title_long') or m.get('title')} [{t.get('quality', '')}] [{t.get('type', '')}] [YTS]"
                out.append(
                    Result(
                        title=title.replace("[] ", ""),
                        hash=h,
                        size=_int(t.get("size_bytes")),
                        seeds=_int(t.get("seeds")),
                        peers=_int(t.get("peers")),
                        date=_ts(t.get("date_uploaded_unix")),
                        category="movies",
                        source=self.label,
                    )
                )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        def ok(d):
            if not isinstance(d, dict) or "data" not in d:
                raise ProviderError("respuesta inesperada")

        data = await self.fetch(f"/api/v2/list_movies.json?query_term={quote(query)}&limit=20&sort_by=seeds", kind="json", validate=ok)
        return self.parse(data)[:limit]


# ---------------------------------------------------------------------- Nyaa
class Nyaa(Provider):
    """Nyaa (anime)  ·  GET /?page=rss&q=<texto>&c=0_0&f=0  -> RSS con el espacio de nombres nyaa:"""

    name, label = "nyaa", "Nyaa"
    site, default_url = "nyaa.si · anime y manga", "https://nyaa.si"
    MIRRORS = ["https://nyaa.iss.one", "https://nyaa.land"]
    NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}
    CATS = {"1": "anime", "2": "music", "3": "books", "4": "tv", "5": "other", "6": "software"}

    def parse(self, xml_text: str) -> list[Result]:
        out: list[Result] = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise ProviderError(f"RSS inválido: {exc}")
        for item in root.iter("item"):
            g = lambda tag: (item.findtext(tag, namespaces=self.NS) or "").strip()  # noqa: E731
            h = normalize_hash(g("nyaa:infoHash"))
            if not h:
                continue
            out.append(
                Result(
                    title=g("title"),
                    hash=h,
                    size=parse_size(g("nyaa:size")),
                    seeds=_int(g("nyaa:seeders")),
                    peers=_int(g("nyaa:leechers")),
                    date=_ts(g("pubDate")),
                    category=self.CATS.get(g("nyaa:categoryId").split("_")[0], "anime"),
                    source=self.label,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        text = await self.fetch(f"/?page=rss&q={quote(query)}&c=0_0&f=0", validate=lambda t: _guard_html(t, "Nyaa") or _need_xml(t))
        return self.parse(text)[:limit]


# -------------------------------------------------------------------- Knaben
class Knaben(Provider):
    """Knaben (agregador)  ·  POST https://api.knaben.org/v1  con JSON
    {"search_type":"100%","search_field":"title","query":...,"order_by":"seeders","order_direction":"desc","size":50,"hide_unsafe":true}
    -> {"hits":[{"title","hash","magnetUrl","seeders","peers","bytes","date","category","tracker"}]}"""

    name, label = "knaben", "Knaben"
    site, default_url = "knaben.org · agregador de muchos sitios", "https://api.knaben.org/v1"
    MIRRORS = ["https://knaben.org/api/v1", "https://api.knaben.eu/v1"]

    def parse(self, data: Any) -> list[Result]:
        out: list[Result] = []
        hits = data.get("hits") if isinstance(data, dict) else None
        for d in hits or []:
            magnet = d.get("magnetUrl") or d.get("magnet") or (d.get("link") if str(d.get("link", "")).startswith("magnet:") else None)
            h = normalize_hash(d.get("hash")) or (parse_magnet(magnet)[0] if magnet else None)
            if not h:
                continue
            cat = d.get("category")
            out.append(
                Result(
                    title=d.get("title", ""),
                    hash=h,
                    size=_int(d.get("bytes") or d.get("size")),
                    seeds=_int(d.get("seeders")),
                    peers=_int(d.get("peers") or d.get("leechers")),
                    date=_ts(d.get("date")),
                    category=category_from_text(" ".join(cat) if isinstance(cat, list) else str(cat or "")),
                    source=self.label,
                    magnet=magnet if magnet and str(magnet).startswith("magnet:") else None,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        body = {
            "search_type": "100%",
            "search_field": "title",
            "query": query,
            "order_by": "seeders",
            "order_direction": "desc",
            "from": 0,
            "size": min(50, limit),
            "hide_unsafe": True,
        }
        def ok(d):
            if not isinstance(d, dict) or "hits" not in d:
                raise ProviderError("respuesta inesperada")

        return self.parse(await self.fetch("", post=body, validate=ok))[:limit]


# -------------------------------------------------------------------- TorBox
class TorBoxSearch(Provider):
    """Buscador público de TorBox (Meilisearch)  ·  GET search-api.torbox.app/torrents/search/<texto>
    Respuesta tolerante: data puede ser lista o {"torrents":[...]}; campos name/title/raw_title,
    hash, magnet, size, seeders/last_known_seeders, peers."""

    name, label = "torbox", "TorBox"
    site, default_url = "torbox.app · experimental", "https://search-api.torbox.app"
    default_on = False
    experimental = True

    def parse(self, data: Any) -> list[Result]:
        out: list[Result] = []
        items = data.get("data") if isinstance(data, dict) else data
        if isinstance(items, dict):
            items = items.get("torrents") or items.get("results") or []
        for d in items or []:
            if not isinstance(d, dict):
                continue
            magnet = d.get("magnet")
            h = normalize_hash(d.get("hash")) or (parse_magnet(magnet)[0] if magnet else None)
            if not h:
                continue
            cats = d.get("categories") or d.get("category") or ""
            out.append(
                Result(
                    title=d.get("title") or d.get("raw_title") or d.get("name") or "",
                    hash=h,
                    size=_int(d.get("size")),
                    seeds=_int(d.get("last_known_seeders", d.get("seeders"))),
                    peers=_int(d.get("last_known_peers", d.get("peers"))),
                    date=_ts(d.get("updated_at") or d.get("date")),
                    category=category_from_text(" ".join(cats) if isinstance(cats, list) else str(cats)),
                    source=self.label,
                    magnet=magnet if magnet and str(magnet).startswith("magnet:") else None,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        data = await self.fetch(f"/torrents/search/{quote(query, safe='')}?metadata=false&check_cache=false", kind="json")
        return self.parse(data)[:limit]


# ------------------------------------------------------------- Torrents-CSV
class TorrentsCsv(Provider):
    """Torrents-CSV (base de datos abierta, mucha variedad)  ·  GET /service/search?q=<texto>&size=40
    -> {"torrents":[{"infohash","name","size_bytes","created_unix","seeders","leechers","completed"}]}  (o directamente una lista)"""

    name, label = "torrentscsv", "Torrents-CSV"
    site, default_url = "torrents-csv.com · base abierta", "https://torrents-csv.com"
    MIRRORS = ["https://torrents-csv.ml", "https://www.torrents-csv.com"]

    def parse(self, data: Any) -> list[Result]:
        items = data.get("torrents") if isinstance(data, dict) else data
        out: list[Result] = []
        for d in items if isinstance(items, list) else []:
            if not isinstance(d, dict):
                continue
            h = normalize_hash(d.get("infohash") or d.get("info_hash") or d.get("hash"))
            if not h:
                continue
            out.append(
                Result(
                    title=d.get("name", ""),
                    hash=h,
                    size=_int(d.get("size_bytes") or d.get("size")),
                    seeds=_int(d.get("seeders")),
                    peers=_int(d.get("leechers")),
                    date=_ts(d.get("created_unix")),
                    category=category_from_text(d.get("name", "")),
                    source=self.label,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        def ok(d):
            if not isinstance(d, dict):
                raise ProviderError("respuesta inesperada")

        data = await self.fetch(f"/service/search?q={quote(query)}&size={min(limit, 50)}", kind="json", validate=ok)
        return self.parse(data)[:limit]


# ------------------------------------------------- lectores genéricos (JSON / RSS)
def _pick(d: dict, *names: str) -> Any:
    low = {str(k).lower(): v for k, v in d.items()}
    for n in names:
        v = low.get(n.lower())
        if v not in (None, "", []):
            return v
    return None


def _magnet_of(*values: Any) -> Optional[str]:
    for v in values:
        if isinstance(v, str) and v.lower().startswith("magnet:"):
            return v
    return None


_HASH_IN_TEXT = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{40})(?![0-9a-fA-F])")


def _hash_from(*values: Any) -> Optional[str]:
    for v in values:
        if isinstance(v, str):
            m = _HASH_IN_TEXT.search(v)
            if m:
                return m.group(1).lower()
    return None


def _size_of(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if text.replace(".", "", 1).isdigit():
        return int(float(text))
    return parse_size(text)


def parse_json_generic(data: Any, label: str) -> list[Result]:
    """Busca una lista de objetos en cualquier JSON y reconoce los nombres de campo más habituales."""
    items: Any = data
    if isinstance(data, dict):
        items = None
        for k in ("results", "Results", "torrents", "hits", "items", "data", "response", "result"):
            v = data.get(k)
            if isinstance(v, dict):  # {"data": {"torrents": [...]}}
                for k2 in ("torrents", "results", "items", "movies"):
                    if isinstance(v.get(k2), list):
                        v = v[k2]
                        break
            if isinstance(v, list):
                items = v
                break
        if items is None:
            items = next((v for v in data.values() if isinstance(v, list)), [])
    out: list[Result] = []
    for d in items if isinstance(items, list) else []:
        if not isinstance(d, dict):
            continue
        magnet = _magnet_of(_pick(d, "magnet", "magnet_link", "magnetlink", "magneturl", "magneturi", "link", "url", "guid"))
        h = (
            normalize_hash(_pick(d, "infohash", "info_hash", "hash", "btih"))
            or (parse_magnet(magnet)[0] if magnet else None)
            or _hash_from(_pick(d, "link", "url", "guid", "download", "torrent"))
        )
        title = _pick(d, "title", "name", "raw_title", "filename")
        if not h or not title:
            continue
        cat = _pick(d, "category", "categories", "cat", "type")
        out.append(
            Result(
                title=str(title),
                hash=h,
                size=_size_of(_pick(d, "size", "size_bytes", "bytes", "length", "filesize")),
                seeds=_int(_pick(d, "seeders", "seeds", "seeder", "last_known_seeders")),
                peers=_int(_pick(d, "leechers", "leeches", "peers", "leecher")),
                date=_ts(_pick(d, "publishdate", "pubdate", "date", "added", "created_unix", "uploaded", "date_uploaded_unix", "created_at")),
                category=category_from_text(" ".join(map(str, cat)) if isinstance(cat, list) else str(cat or "")),
                source=label,
                magnet=magnet,
            )
        )
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def parse_feed_generic(xml_text: str, label: str) -> list[Result]:
    """RSS/Atom y Torznab: reconoce <torznab:attr name=… value=…>, campos tipo nyaa:infoHash, magnets y enlaces .torrent."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ProviderError(f"RSS/XML inválido: {exc}")
    if _local(root.tag) == "error":
        raise ProviderError(root.attrib.get("description") or "error del indexador")
    out: list[Result] = []
    for item in root.iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        f: dict[str, str] = {}
        attrs: dict[str, list[str]] = {}
        enclosure = ""
        enc_len = ""
        for ch in item:
            n = _local(ch.tag)
            if n == "attr":
                attrs.setdefault((ch.attrib.get("name") or "").lower(), []).append(ch.attrib.get("value") or "")
            elif n == "enclosure":
                enclosure, enc_len = ch.attrib.get("url", ""), ch.attrib.get("length", "")
            elif n == "link" and not (ch.text or "").strip():
                f.setdefault("link", ch.attrib.get("href", ""))
            else:
                f.setdefault(n, (ch.text or "").strip())
        a1 = lambda k: (attrs.get(k) or [""])[0]  # noqa: E731
        magnet = _magnet_of(a1("magneturl"), f.get("magneturl"), f.get("magneturi"), f.get("link"), f.get("guid"), enclosure)
        h = normalize_hash(a1("infohash") or f.get("infohash") or f.get("info_hash")) or (parse_magnet(magnet)[0] if magnet else None) or _hash_from(f.get("link"), f.get("guid"), enclosure)
        title = f.get("title")
        if not h or not title:
            continue
        seeds = _int(a1("seeders") or f.get("seeders") or f.get("seeds"))
        if a1("leechers") or f.get("leechers"):
            peers = _int(a1("leechers") or f.get("leechers"))
        else:
            peers = max(_int(a1("peers") or f.get("peers")) - seeds, 0)
        cats = attrs.get("category") or []
        ids = [_int(c) for c in cats if str(c).isdigit()]
        category = category_from_torznab(ids) if ids else category_from_text(f.get("category", "") or title)
        out.append(
            Result(
                title=title,
                hash=h,
                size=_size_of(a1("size") or f.get("size") or enc_len),
                seeds=seeds,
                peers=peers,
                date=_ts(f.get("pubdate") or f.get("published") or f.get("updated")),
                category=category,
                source=label,
                magnet=magnet,
            )
        )
    return out


# ============================================================ sitios web (HTML/RSS)
# Estos sitios no tienen API: se lee su web. Si cambian el diseño o bloquean (Cloudflare), el buscador
# falla de forma aislada y el admin puede apagarlo o poner otro espejo desde /admin → Buscadores.
_TAG_RX = re.compile(r"<[^>]+>")
_MAGNET_RX = re.compile(r"magnet:\?[^\"'<>\s]+", re.I)
_HEX40_RX = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{40}(?![0-9a-fA-F])")


def _txt(fragment: str) -> str:
    return " ".join(html_lib.unescape(_TAG_RX.sub(" ", fragment or "")).replace("\xa0", " ").split())


def _rows(html: str) -> list[str]:
    """Trozos <tr>…</tr> de una página."""
    return re.findall(r"<tr\b.*?</tr>", html or "", re.S | re.I)


def _cells(row: str) -> list[str]:
    return re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)


def _cell_by_class(row: str, cls: str) -> str:
    m = re.search(r'<td\b[^>]*class="[^"]*\b' + re.escape(cls) + r'\b[^"]*"[^>]*>(.*?)</td>', row, re.S | re.I)
    return m.group(1) if m else ""


def _guard_html(html: str, site: str) -> None:
    """Detecta páginas de protección (Cloudflare, captcha) para dar un error claro."""
    head = (html or "")[:4000].lower()
    if "just a moment" in head or "cf-browser-verification" in head or "attention required" in head or "challenge-platform" in head:
        raise ProviderError(f"{site} pide verificación anti-bots (Cloudflare); prueba un espejo o apágalo")


def _need_xml(text: str) -> None:
    if "<item" not in (text or "")[:200000] and "<rss" not in (text or "")[:2000] and "<feed" not in (text or "")[:2000]:
        raise ProviderError("no es un RSS válido")


async def _gather_limited(coros: list, limit: int = 4) -> list:
    sem = asyncio.Semaphore(limit)

    async def run(c):
        async with sem:
            try:
                return await c
            except Exception as exc:  # un detalle que falla no tumba el buscador
                log.debug("detalle falló: %s", exc)
                return None

    return await asyncio.gather(*(run(c) for c in coros))


class DetailProvider(Provider):
    """Sitios cuya lista no trae el hash: se lee la página de detalle de los mejores resultados."""

    MAX_DETAILS = 8

    async def fill_hashes(self, entries: list[dict], base: str) -> list[Result]:
        entries = sorted(entries, key=lambda e: e["seeds"], reverse=True)[: self.MAX_DETAILS]

        async def one(e: dict) -> Optional[Result]:
            page = await self.http.get_text(e["url"] if e["url"].startswith("http") else base + e["url"], timeout=7)
            mg = _MAGNET_RX.search(page)
            magnet = html_lib.unescape(mg.group(0)) if mg else None
            h = parse_magnet(magnet)[0] if magnet else None
            if not h:
                hx = _HEX40_RX.search(page)
                h = normalize_hash(hx.group(0)) if hx else None
            if not h:
                return None
            return Result(
                title=e["title"], hash=h, size=e["size"], seeds=e["seeds"], peers=e["peers"], date=e.get("date"),
                category=e.get("category") or category_from_text(e["title"]), source=self.label, magnet=magnet,
            )

        done = await _gather_limited([one(e) for e in entries])
        return [r for r in done if r]


# ---------------------------------------------------------------- 1337x
class X1337(DetailProvider):
    """1337x  ·  GET /search/<texto>/1/  (lista HTML)  +  página de cada torrent para sacar el magnet."""

    name, label = "1337x", "1337x"
    site, default_url = "1337x.to · general (puede pedir Cloudflare)", "https://1337x.to"
    MIRRORS = ["https://1337x.st", "https://x1337x.ws", "https://x1337x.eu", "https://1337xx.to"]

    def parse(self, html: str) -> list[dict]:
        out: list[dict] = []
        for row in _rows(html):
            name_cell = _cell_by_class(row, "name")
            links = re.findall(r'<a\s+href="(/torrent/\d+/[^"]*)"[^>]*>(.*?)</a>', name_cell, re.S | re.I)
            if not links:
                continue
            href, inner = links[-1]  # el último enlace /torrent/ es el del título (el primero es el icono)
            title = _txt(inner)
            if not title:
                continue
            out.append(
                {
                    "title": title, "url": href,
                    "seeds": _int(_txt(_cell_by_class(row, "seeds"))), "peers": _int(_txt(_cell_by_class(row, "leeches"))),
                    "size": parse_size(_txt(_cell_by_class(row, "size")).replace(",", "")),
                    "date": None,
                }
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        def ok(t):
            _guard_html(t, "1337x")
            if "/torrent/" not in t and "No results" not in t and "table-list" not in t:
                raise ProviderError("página inesperada")

        html = await self.fetch(f"/search/{quote(query)}/1/", validate=ok)
        return (await self.fill_hashes(self.parse(html), self.used_base))[:limit]


# --------------------------------------------------------------- Torlock
class Torlock(DetailProvider):
    """Torlock  ·  GET /all/torrents/<texto>.html (lista HTML) + página de detalle para el magnet."""

    name, label = "torlock", "Torlock"
    site, default_url = "torlock.com · general, torrents verificados", "https://www.torlock.com"
    MIRRORS = ["https://www.torlock2.com", "https://torlock.com", "https://www.torlock.unblockit.ltd"]

    def parse(self, html: str) -> list[dict]:
        out: list[dict] = []
        for row in _rows(html):
            m = re.search(r'<a\s+href="(/torrent/\d+/[^"]*\.html)"[^>]*>(.*?)</a>', row, re.S | re.I)
            if not m:
                continue
            title = _txt(m.group(2))
            if not title:
                continue
            out.append(
                {
                    "title": title, "url": m.group(1),
                    "size": parse_size(_txt(_cell_by_class(row, "ts"))),
                    "seeds": _int(_txt(_cell_by_class(row, "tul"))), "peers": _int(_txt(_cell_by_class(row, "tdl"))),
                    "date": None,
                }
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        slug = quote(query.strip().replace(" ", "-"))
        html = await self.fetch(f"/all/torrents/{slug}.html", validate=lambda t: _guard_html(t, "Torlock"))
        return (await self.fill_hashes(self.parse(html), self.used_base))[:limit]


# ------------------------------------------------------------ LimeTorrents
class LimeTorrents(Provider):
    """LimeTorrents  ·  GET /searchrss/<texto>/  -> RSS (hash dentro de la URL del enclosure)."""

    name, label = "limetorrents", "LimeTorrents"
    site, default_url = "limetorrents.lol · general", "https://www.limetorrents.lol"
    MIRRORS = ["https://www.limetorrents.info", "https://limetor.com", "https://limetor.net", "https://www.limetorrents.asia"]

    def parse(self, xml_text: str) -> list[Result]:
        try:
            root = ET.fromstring(xml_text.strip())
        except ET.ParseError as exc:
            raise ProviderError(f"RSS inválido: {exc}")
        out: list[Result] = []
        for item in root.iter("item"):
            g = lambda t: (item.findtext(t) or "").strip()  # noqa: E731
            enc = item.find("enclosure")
            h = _hash_from(enc.attrib.get("url") if enc is not None else "", g("link"), g("guid"))
            title = g("title")
            if not h or not title:
                continue
            desc = g("description")
            sm = re.search(r"Seeds?:?\s*(\d+)", desc, re.I)
            lm = re.search(r"Leechers?:?\s*(\d+)", desc, re.I)
            size = _size_of(g("size") or (enc.attrib.get("length") if enc is not None else ""))
            out.append(
                Result(
                    title=title, hash=h, size=size, seeds=_int(sm.group(1)) if sm else 0, peers=_int(lm.group(1)) if lm else 0,
                    date=_ts(g("pubDate")), category=category_from_text(g("category") or title), source=self.label,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        text = await self.fetch(f"/searchrss/{quote(query.strip())}/", validate=lambda t: _guard_html(t, "LimeTorrents") or _need_xml(t))
        return self.parse(text)[:limit]


# ------------------------------------------------------------------ EZTV
class Eztv(Provider):
    """EZTV (series)  ·  GET /search/<texto>  (HTML con magnets en la propia lista)."""

    name, label = "eztv", "EZTV"
    site, default_url = "eztvx.to · series de TV", "https://eztvx.to"
    MIRRORS = ["https://eztv.re", "https://eztv.wf", "https://eztv.tf", "https://eztv.yt", "https://eztv.ag"]

    def parse(self, html: str) -> list[Result]:
        out: list[Result] = []
        for row in _rows(html):
            mg = _MAGNET_RX.search(row)
            if not mg:
                continue
            magnet = html_lib.unescape(mg.group(0))
            h, dn = parse_magnet(magnet)
            if not h:
                continue
            tm = re.search(r'class="epinfo"[^>]*title="([^"]+)"', row, re.I) or re.search(r'<a[^>]*class="epinfo"[^>]*>(.*?)</a>', row, re.S | re.I)
            title = _txt(tm.group(1)) if tm else (dn or "")
            title = re.sub(r"\s*\[eztv\]\s*$", "", title, flags=re.I).strip() or (dn or "")
            if not title:
                continue
            cells = [_txt(c) for c in _cells(row)]
            size = next((parse_size(c) for c in cells if _SIZE_RX.search(c)), 0)
            seeds_m = re.search(r"<font[^>]*>\s*([\d,]+)\s*</font>", row, re.I)
            out.append(
                Result(
                    title=title, hash=h, size=size, seeds=_int(seeds_m.group(1).replace(",", "")) if seeds_m else 0, peers=0,
                    date=None, category="tv", source=self.label, magnet=magnet,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        slug = quote(re.sub(r"\s+", "-", query.strip()))
        html = await self.fetch(f"/search/{slug}", validate=lambda t: _guard_html(t, "EZTV"))
        return self.parse(html)[:limit]


# --------------------------------------------------------------- MagnetDL
class MagnetDL(Provider):
    """MagnetDL  ·  GET /<inicial>/<texto-con-guiones>/  (HTML con magnets en la lista)."""

    name, label = "magnetdl", "MagnetDL"
    site, default_url = "magnetdl.com · general", "https://www.magnetdl.com"
    MIRRORS = ["https://magnetdl.com", "https://magnetdl.hair", "https://www.magnetdl.unblockit.ltd"]

    def parse(self, html: str) -> list[Result]:
        out: list[Result] = []
        for row in _rows(html):
            mg = _MAGNET_RX.search(row)
            if not mg:
                continue
            magnet = html_lib.unescape(mg.group(0))
            h, dn = parse_magnet(magnet)
            if not h:
                continue
            tm = re.search(r'<td class="n">.*?<a[^>]*title="([^"]+)"', row, re.S | re.I)
            title = _txt(tm.group(1)) if tm else (dn or "")
            if not title:
                continue
            cells = _cells(row)
            out.append(
                Result(
                    title=title, hash=h, size=parse_size(_txt(cells[5])) if len(cells) > 5 else 0,
                    seeds=_int(_txt(_cell_by_class(row, "s"))), peers=_int(_txt(_cell_by_class(row, "l"))),
                    date=None, category=category_from_text(_txt(cells[3]) if len(cells) > 3 else title), source=self.label, magnet=magnet,
                )
            )
        return out

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
        if not slug:
            return []
        html = await self.fetch(f"/{slug[0]}/{quote(slug)}/", validate=lambda t: _guard_html(t, "MagnetDL"))
        return self.parse(html)[:limit]


# ------------------------------------------------------- TorrentDownloads
class TorrentDownloads(Provider):
    """TorrentDownloads  ·  GET /rss.xml?type=search&search=<texto>  -> RSS con <info_hash>, <seeders>, <leechers>, <size>."""

    name, label = "torrentdownloads", "TorrentDownloads"
    site, default_url = "torrentdownloads.pro · general", "https://www.torrentdownloads.pro"
    MIRRORS = ["https://www.torrentdownloads.me", "https://torrentdownloads.pro", "https://www.torrentdownloads.info"]

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        text = await self.fetch(f"/rss.xml?type=search&search={quote(query.strip())}", validate=lambda t: _guard_html(t, "TorrentDownloads") or _need_xml(t))
        return parse_feed_generic(text.strip(), self.label)[:limit]


def parse_html_magnets(html: str, label: str) -> list[Result]:
    """Página HTML cualquiera: saca cada enlace magnet (título = dn). Si hay filas <tr>, intenta leer tamaño y semillas de la fila."""
    out: dict[str, Result] = {}
    chunks = _rows(html) or [html]
    for chunk in chunks:
        for mg in _MAGNET_RX.findall(chunk):
            magnet = html_lib.unescape(mg)
            h, dn = parse_magnet(magnet)
            if not h or h in out or not dn:
                continue
            nums = [_int(_txt(c).replace(",", "")) for c in _cells(chunk) if _txt(c).replace(",", "").isdigit()]
            size = next((parse_size(_txt(c)) for c in _cells(chunk) if _SIZE_RX.search(_txt(c))), 0)
            out[h] = Result(title=dn, hash=h, size=size, seeds=nums[0] if nums else 0, peers=nums[1] if len(nums) > 1 else 0, date=None, category=category_from_text(dn), source=label, magnet=magnet)
    return list(out.values())


# -------------------------------------------------------- Torznab / Jackett
class Torznab(Provider):
    """Cualquier endpoint Torznab (Jackett, etc.)  ·  GET {url}?apikey=<key>&t=search&q=<texto>
    Ejemplo Jackett (todos tus indexadores):  http://192.168.1.50:9117/api/v2.0/indexers/all/results/torznab/"""

    builtin = False
    kind = "torznab"

    def parse(self, text: str) -> list[Result]:
        return parse_feed_generic(text, self.label)

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        url, key = (self.config.get("url") or "").strip(), (self.config.get("key") or "").strip()
        if not url:
            raise ProviderError("Falta la URL")
        sep = "&" if "?" in url else "?"
        full = f"{url}{sep}t=search&q={quote(query)}" + (f"&apikey={quote(key)}" if key else "")
        return self.parse(await self.http.get_text(full, timeout=15))[: max(limit, 60)]


# --------------------------------------------------------------- URL genérica
class GenericUrl(Provider):
    """URL con {q} (y opcionalmente {key}) que devuelve JSON, RSS/XML o una página HTML con magnets; el formato se detecta solo.
    Ejemplo:  https://mi-servidor/api/search?q={q}"""

    builtin = False
    kind = "url"

    def parse(self, text: str) -> list[Result]:
        stripped = text.lstrip()
        if stripped.startswith("<") and not re.match(r"<!doctype html|<html", stripped[:20], re.I):
            return parse_feed_generic(text, self.label)
        if stripped.startswith("<"):
            return parse_html_magnets(text, self.label)
        try:
            data = json.loads(text)
        except ValueError:
            raise ProviderError("La respuesta no es JSON ni RSS")
        return parse_json_generic(data, self.label)

    async def search(self, query: str, limit: int = 40) -> list[Result]:
        tpl = (self.config.get("url") or "").strip()
        if "{q}" not in tpl:
            raise ProviderError("La URL debe contener {q}")
        url = tpl.replace("{q}", quote(query)).replace("{key}", quote(self.config.get("key") or ""))
        return self.parse(await self.http.get_text(url, timeout=15))[: max(limit, 60)]


# Orden = orden en el que aparecen en pantalla
BUILTIN_CLASSES: dict[str, type[Provider]] = {c.name: c for c in (Tpb, Yts, Nyaa, Knaben, TorrentsCsv, LimeTorrents, Eztv, X1337, Torlock, MagnetDL, TorrentDownloads, TorBoxSearch)}
CUSTOM_KINDS: dict[str, type[Provider]] = {Torznab.kind: Torznab, GenericUrl.kind: GenericUrl}
