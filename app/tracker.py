"""Seguimiento en segundo plano: avisa al usuario cuando TorBox termina (o falla) lo que envió."""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram.exceptions import TelegramForbiddenError

from . import config, guests, screens
from .context import Ctx
from .search.models import normalize_hash
from .torbox import ScopedKey, TorBoxError, torrent_status, unscoped

log = logging.getLogger(__name__)
STALL_WARN_AFTER = 3 * 3600


async def _done_screen(ctx: Ctx, key: str, t: dict, kind: str):
    """Al terminar: un solo archivo -> su enlace directo; varios -> el menú de archivos (cada uno o el ZIP).
    Si TorBox no da el enlace en ese momento, se avisa con el botón de siempre."""
    files = t.get("files") or []
    if len(files) > 1:
        return screens.ready_files(t, kind)
    try:
        url = await ctx.tb.request_link(key, int(t["id"]), file_id=(files[0].get("id") if files else 0), kind=kind)
    except Exception as exc:  # TorBoxError, límite de invitado, red…
        log.info("No se pudo adjuntar el enlace al aviso (%s)", type(exc).__name__)
        return screens.done_notice(t, kind)
    return screens.link_screen(t.get("name") or "", url, False, kind, title="✅ Listo en TorBox · tu enlace")


async def check_user(ctx: Ctx, uid: int) -> None:
    key = ctx.key_of(uid)
    rows = ctx.db.tracked_for(uid)
    if not key or not ctx.db.get_prefs(uid)["notify"]:
        for r in rows:
            ctx.db.remove_tracked(uid, r["tb_id"], r["kind"])
        return
    for kind in sorted({r["kind"] for r in rows}):
        if not await _check_kind(ctx, uid, key, kind, [r for r in rows if r["kind"] == kind]):
            return


async def _check_kind(ctx: Ctx, uid: int, key: str, kind: str, rows: list) -> bool:
    """Devuelve False si hay que dejar de revisar a este usuario (clave revocada o bot bloqueado)."""
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        if exc.is_auth:  # clave revocada: dejo de seguir
            ctx.db.clear_key(uid)
            return False
        return True
    by_id = {int(t["id"]): t for t in items if t.get("id") is not None}
    by_hash = {normalize_hash(t.get("hash")): t for t in items}
    if isinstance(key, ScopedKey):
        await guests.enforce_all_sizes(ctx, uid, key, kind, items)
        if any(int(r["tb_id"]) < 0 for r in rows):  # en cola: lo busco en la cuenta completa y lo reclamo
            try:
                full = await ctx.tb.mylist(unscoped(key), kind=kind)
            except TorBoxError:
                full = []
            for t in full:
                h = normalize_hash(t.get("hash"))
                for r in rows:
                    if int(r["tb_id"]) < 0 and r["hash"] and h == r["hash"] and t.get("id") is not None:
                        ctx.db.guest_move_claim(uid, kind, int(r["tb_id"]), int(t["id"]))
                        by_hash[h] = t

    for r in rows:
        tb_id = int(r["tb_id"])
        t = by_id.get(tb_id)
        if tb_id < 0:  # estaba en cola: lo identifico por su hash cuando TorBox lo active
            t = by_hash.get(r["hash"])
            if t:
                ctx.db.remove_tracked(uid, tb_id, kind)
                ctx.db.add_tracked(uid, int(t["id"]), None, kind)
                tb_id = int(t["id"])
        if t is None:
            if tb_id > 0:  # lo borró el usuario desde la web de TorBox
                ctx.db.remove_tracked(uid, tb_id, kind)
            continue
        status = torrent_status(t)
        try:
            if status == "done":
                ctx.db.remove_tracked(uid, tb_id, kind)
                await ctx.render.send(uid, await _done_screen(ctx, key, t, kind))
            elif status == "error":
                ctx.db.remove_tracked(uid, tb_id, kind)
                await ctx.render.send(uid, screens.failed_notice(t, kind))
            elif status == "stalled" and kind == "d" and not r["warned"] and time.time() - r["added_ts"] > STALL_WARN_AFTER:
                ctx.db.set_warned(uid, tb_id, kind)
                await ctx.render.send(uid, screens.stalled_notice(t, kind))
        except TelegramForbiddenError:
            ctx.db.mark_blocked(uid)
            for rr in ctx.db.tracked_for(uid):
                ctx.db.remove_tracked(uid, rr["tb_id"], rr["kind"])
            return False
        except Exception:
            log.exception("No se pudo enviar un aviso")
    return True


async def run(ctx: Ctx) -> None:
    log.info("Seguimiento de descargas iniciado (cada %s s)", config.TRACK_INTERVAL)
    last_prune = 0.0
    while True:
        try:
            for uid in ctx.db.tracked_users():
                await check_user(ctx, uid)
                await asyncio.sleep(0.2)
            await guests.maintain(ctx)
            if time.time() - last_prune > 6 * 3600:
                ctx.db.prune()
                last_prune = time.time()
            try:
                config.HEARTBEAT_FILE.write_text(str(int(time.time())))
            except OSError:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Fallo en el ciclo de seguimiento")
        await asyncio.sleep(config.TRACK_INTERVAL)
