"""Lógica de negocio compartida por los handlers y el tracker (sin dependencias de aiogram UI)."""
from __future__ import annotations

import dataclasses
import logging
import time
from dataclasses import dataclass
from typing import Optional

from .context import Ctx
from .search.models import normalize_hash, parse_magnet
from .state import SearchSession
from . import guests
from .torbox import ScopedKey, TorBoxError, torrent_status, unscoped

log = logging.getLogger(__name__)

SEARCH_COOLDOWN = 1.5  # segundos entre búsquedas del mismo usuario


class Busy(Exception):
    """Ya se está enviando ese mismo torrent."""


class NoSources(Exception):
    """No hay ningún buscador activo."""


class TooFast(Exception):
    pass


@dataclass
class Submitted:
    tb_id: Optional[int]
    name: str
    hash: Optional[str]
    done: bool
    queued: bool
    info: Optional[dict]
    duplicate: bool = False
    kind: str = "d"  # d = torrent, w = enlace web


# --------------------------------------------------------------------- cuenta
async def account_info(ctx: Ctx, uid: int, key: str, force: bool = False):
    """Datos de la cuenta con caché de 5 min. Devuelve dict, o False si la consulta falló."""
    cached = ctx.account_cache.get(uid)
    if cached and not force and time.time() - cached[0] < 300:
        return cached[1]
    try:
        info = await ctx.tb.me(key)
    except TorBoxError as exc:
        if exc.is_auth:
            raise
        return cached[1] if cached else False
    ctx.account_cache[uid] = (time.time(), info)
    return info


# ------------------------------------------------------------------- búsqueda
async def run_search(ctx: Ctx, uid: int, query: str, force: bool = False) -> SearchSession:
    now = time.time()
    if now - ctx.state.last_search.get(uid, 0) < SEARCH_COOLDOWN:
        raise TooFast()
    ctx.state.last_search[uid] = now

    query = " ".join(query.split())[:100]
    prefs = ctx.db.get_prefs(uid)
    enabled = ctx.engine.enabled_for(prefs)
    if not enabled:
        raise NoSources()
    outcome = await ctx.engine.search(query, enabled, use_cache=not force)
    # copia por usuario: el flag `cached` es personal y la caché del motor se comparte
    results = [dataclasses.replace(r, sources=list(r.sources), tags=list(r.tags)) for r in outcome.results]
    results.sort(key=lambda r: (-r.seeds, -r.peers))
    results = results[:200]

    key = ctx.key_of(uid)
    has_key = bool(key)
    if key and results:
        top = results[:120]
        try:
            cached = await ctx.tb.check_cached(key, [r.hash for r in top])
            for r in top:
                r.cached = r.hash in cached
        except TorBoxError as exc:
            if exc.is_auth:
                ctx.db.clear_key(uid)
                has_key = False
            else:
                log.warning("check_cached falló: %s", exc)

    return ctx.state.new_session(uid, query, results, outcome.statuses, has_key)


# ---------------------------------------------------------------------- envío
async def _find_by_hash(ctx: Ctx, key: str, h: Optional[str]) -> Optional[dict]:
    if not h:
        return None
    for t in await ctx.tb.mylist(unscoped(key)):  # en la cuenta completa: el duplicado puede ser de otro
        if normalize_hash(t.get("hash")) == h:
            return t
    return None


async def _finish(ctx: Ctx, uid: int, key: str, data: dict, h: Optional[str], name: str, source: str, notify: bool) -> Submitted:
    tb_id = data.get("torrent_id")
    queued_id = data.get("queued_id")
    name = data.get("name") or name or h or "Torrent"
    info = None
    if tb_id:
        try:
            lst = await ctx.tb.mylist(unscoped(key), int(tb_id))
            info = lst[0] if lst else None
        except TorBoxError as exc:
            log.info("No se pudo leer el estado inicial: %s", exc)
    done = bool(info) and torrent_status(info) == "done"
    ref_id = int(tb_id) if tb_id else (-int(queued_id) if queued_id else None)
    if ref_id and isinstance(key, ScopedKey):
        guests.claim(ctx, uid, "d", ref_id, created=True)
        await guests.enforce_size(ctx, uid, key, "d", info)
    if ref_id and not done and notify:
        ctx.db.add_tracked(uid, ref_id, h)
    return Submitted(int(tb_id) if tb_id else None, name, h, done, bool(queued_id and not tb_id), info)


async def submit_magnet(ctx: Ctx, uid: int, key: str, magnet: str, name: Optional[str] = None, source: str = "manual") -> Submitted:
    h, dn = parse_magnet(magnet)
    guard = (uid, h or magnet[:80])
    if guard in ctx.state.inflight:
        raise Busy()
    ctx.state.inflight.add(guard)
    prefs = ctx.db.get_prefs(uid)
    try:
        await guests.check_quota(ctx, uid, key, "d")
        try:
            data = await ctx.tb.create_magnet(key, magnet, name=name or dn)
        except TorBoxError as exc:
            if exc.code == "ACTIVE_LIMIT":
                data = await ctx.tb.create_magnet(key, magnet, name=name or dn, as_queued=True)
            elif exc.code == "DUPLICATE_ITEM":
                existing = await _find_by_hash(ctx, key, h)
                if not existing:
                    raise
                sub = Submitted(int(existing["id"]), existing.get("name") or name or dn or "Torrent", h, torrent_status(existing) == "done", False, existing, duplicate=True)
                if isinstance(key, ScopedKey):
                    guests.claim(ctx, uid, "d", int(existing["id"]), created=False)
                return sub
            else:
                raise
        return await _finish(ctx, uid, key, data, h, name or dn or "", source, bool(prefs["notify"]))
    finally:
        ctx.state.inflight.discard(guard)


async def submit_file(ctx: Ctx, uid: int, key: str, filename: str, content: bytes) -> Submitted:
    prefs = ctx.db.get_prefs(uid)
    await guests.check_quota(ctx, uid, key, "d")
    try:
        data = await ctx.tb.create_file(key, filename, content)
    except TorBoxError as exc:
        if exc.code != "ACTIVE_LIMIT":
            raise
        data = await ctx.tb.create_file(key, filename, content, as_queued=True)
    return await _finish(ctx, uid, key, data, data.get("hash"), filename.rsplit(".", 1)[0], "archivo", bool(prefs["notify"]))


async def submit_link(ctx: Ctx, uid: int, key: str, url: str) -> Submitted:
    """Envía un enlace web (hoster) a TorBox como descarga web."""
    from urllib.parse import urlparse

    guard = (uid, url[:80])
    if guard in ctx.state.inflight:
        raise Busy()
    ctx.state.inflight.add(guard)
    prefs = ctx.db.get_prefs(uid)
    try:
        await guests.check_quota(ctx, uid, key, "w")
        try:
            data = await ctx.tb.create_webdl(key, url)
        except TorBoxError as exc:
            if exc.code != "ACTIVE_LIMIT":
                raise
            data = await ctx.tb.create_webdl(key, url, as_queued=True)
        wid = data.get("webdownload_id") or data.get("web_id") or data.get("id")
        queued_id = data.get("queued_id")
        p = urlparse(url)
        name = data.get("name") or (p.path.rsplit("/", 1)[-1] or p.netloc)
        info = None
        if wid:
            try:
                lst = await ctx.tb.mylist(unscoped(key), int(wid), kind="w")
                info = lst[0] if lst else None
            except TorBoxError as exc:
                log.info("No se pudo leer el estado inicial del enlace web: %s", exc)
        if info and info.get("name"):
            name = info["name"]
        done = bool(info) and torrent_status(info) == "done"
        ref_id = int(wid) if wid else (-int(queued_id) if queued_id else None)
        if ref_id and isinstance(key, ScopedKey):
            guests.claim(ctx, uid, "w", ref_id, created=True)
            await guests.enforce_size(ctx, uid, key, "w", info)
        if ref_id and not done and prefs["notify"]:
            ctx.db.add_tracked(uid, ref_id, normalize_hash(data.get("hash")), "w")
        return Submitted(int(wid) if wid else None, name, normalize_hash(data.get("hash")), done, bool(queued_id and not wid), info, kind="w")
    finally:
        ctx.state.inflight.discard(guard)
