"""Descargas en TorBox (torrents «d» y enlaces web «w»): lista, detalle, enlaces y gestión."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional
from urllib.parse import urlparse

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from ..services import Busy, submit_link
from ..torbox import TorBoxError, torrent_status
from .common import Event, require_key, tb_failure, toast, uid_of

log = logging.getLogger(__name__)
router = Router(name="downloads")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

ACTIVE = ("active", "queued", "stalled", "paused")


def _kind(cb: CallbackQuery) -> str:
    return "w" if cb.data.startswith("w:") else "d"


async def show_list(ctx: Ctx, event: Event, flt: str = "all", page: int = 0, kind: str = "d") -> None:
    key = await require_key(ctx, event)
    if not key:
        return
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, event, exc)
    sts = [torrent_status(t) for t in items]
    totals = {"all": len(items), "act": sum(s in ACTIVE for s in sts), "done": sum(s == "done" for s in sts)}
    await ctx.render.show(event, screens.downloads(items, flt, page, totals, kind))


async def _one(ctx: Ctx, cb: CallbackQuery, key: str, tid: int, kind: str):
    try:
        lst = await ctx.tb.mylist(key, tid, kind=kind)
    except TorBoxError as exc:
        await tb_failure(ctx, cb, exc)
        return None
    if not lst:
        await toast(cb, "Ya no existe en TorBox.", alert=True)
        await show_list(ctx, cb, kind=kind)
        return None
    return lst[0]


@router.message(Command("descargas"))
async def cmd_downloads(message: Message, ctx: Ctx) -> None:
    await show_list(ctx, message)


@router.callback_query(F.data == "m:dl")
async def cb_dl(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await show_list(ctx, cb)


@router.callback_query(F.data.regexp(r"^[dw]:l:(all|act|done):\d+$"))
async def cb_list(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, flt, page = cb.data.split(":")
    await toast(cb)
    await show_list(ctx, cb, flt, int(page), _kind(cb))


@router.callback_query(F.data.regexp(r"^[dw]:(i|f):\d+(:\d+)?$"))
async def cb_detail(cb: CallbackQuery, ctx: Ctx) -> None:
    """Abrir una descarga. Si tiene varios archivos, ahí mismo salen tocables (con paginación)."""
    key = await require_key(ctx, cb)
    if not key:
        return
    await toast(cb)
    kind = _kind(cb)
    parts = cb.data.split(":")
    t = await _one(ctx, cb, key, int(parts[2]), kind)
    if t:
        await ctx.render.show(cb, screens.download_detail(t, kind, int(parts[3]) if len(parts) > 3 else 0))


@router.callback_query(F.data.regexp(r"^[dw]:lk:\d+$"))
async def cb_link(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind, tid = _kind(cb), int(cb.data.split(":")[2])
    t = await _one(ctx, cb, key, tid, kind)
    if not t:
        return
    files = t.get("files") or []
    zipped = len(files) > 1
    try:
        url = await ctx.tb.request_link(key, tid, file_id=(files[0].get("id") if files else 0), zip_link=zipped, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    await toast(cb)
    await ctx.render.show(cb, screens.link_screen(t.get("name") or "", url, zipped, kind, back=f"{kind}:i:{tid}" if len(files) > 1 else None))


@router.callback_query(F.data.regexp(r"^[dw]:fl:\d+:\d+(:\d+)?$"))
async def cb_file_link(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    parts = cb.data.split(":")
    tid, fid = parts[2], parts[3]
    page = int(parts[4]) if len(parts) > 4 else 0
    kind = _kind(cb)
    t = await _one(ctx, cb, key, int(tid), kind)
    if not t:
        return
    f = next((x for x in t.get("files") or [] if str(x.get("id")) == fid), None)
    try:
        url = await ctx.tb.request_link(key, int(tid), file_id=int(fid), kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    await toast(cb)
    await ctx.render.show(cb, screens.link_screen((f or {}).get("short_name") or (f or {}).get("name") or t.get("name") or "", url, False, kind, back=f"{kind}:i:{tid}:{page}"))


@router.callback_query(F.data.regexp(r"^[dw]:del:\d+$"))
async def cb_delete_ask(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    await toast(cb)
    kind = _kind(cb)
    t = await _one(ctx, cb, key, int(cb.data.split(":")[2]), kind)
    if t:
        await ctx.render.show(cb, screens.confirm_delete(t, kind))


async def _delete(ctx: Ctx, cb: CallbackQuery, key: str, kind: str, tid: int) -> bool:
    try:
        await ctx.tb.control(key, tid, "delete", kind=kind)
    except TorBoxError as exc:
        if exc.code != "ITEM_NOT_FOUND":
            await tb_failure(ctx, cb, exc)
            return False
    ctx.db.remove_tracked(uid_of(cb), tid, kind)
    return True


@router.callback_query(F.data.regexp(r"^[dw]:delok:\d+$"))
async def cb_delete(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind = _kind(cb)
    if await _delete(ctx, cb, key, kind, int(cb.data.split(":")[2])):
        await toast(cb, "🗑 Eliminado de TorBox")
        await show_list(ctx, cb, kind=kind)


@router.callback_query(F.data.regexp(r"^[dw]:u:\d+$"))
async def cb_undo(cb: CallbackQuery, ctx: Ctx) -> None:
    """Deshacer desde la pantalla 'Enviado a TorBox'."""
    key = await require_key(ctx, cb)
    if not key:
        return
    if await _delete(ctx, cb, key, _kind(cb), int(cb.data.split(":")[2])):
        await toast(cb, "↩️ Eliminado de TorBox")
        await ctx.render.show(cb, screens.notice("↩️ Eliminado", "Lo quité de TorBox.", extra=[[screens.Btn("🔍 Buscar", cb="m:search", style="primary")]]))


@router.callback_query(F.data.regexp(r"^d:(ra|rs):\d+$"))
async def cb_control(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    _, action, tid = cb.data.split(":")
    op = "reannounce" if action == "ra" else "resume"
    try:
        await ctx.tb.control(key, int(tid), op)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    await toast(cb, "🔁 Reanunciado" if op == "reannounce" else "▶️ Reanudado")
    t = await _one(ctx, cb, key, int(tid), "d")
    if t:
        await ctx.render.show(cb, screens.download_detail(t, "d"))


# ------------------------------------------------------- cancelar todo lo en curso
@router.callback_query(F.data.regexp(r"^[dw]:ca$"))
async def cb_cancel_all_ask(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind = _kind(cb)
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    n = sum(torrent_status(t) in ACTIVE for t in items)
    await toast(cb)
    if not n:
        return await show_list(ctx, cb, "act", 0, kind)
    await ctx.render.show(cb, screens.confirm_cancel_all(n, kind))


@router.callback_query(F.data.regexp(r"^[dw]:caok$"))
async def cb_cancel_all(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind, uid = _kind(cb), uid_of(cb)
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    todo = [int(t["id"]) for t in items if torrent_status(t) in ACTIVE]
    await toast(cb, "Cancelando…")
    done = failed = 0
    for i in range(0, len(todo), 4):
        res = await asyncio.gather(*(ctx.tb.control(key, tid, "delete", kind=kind) for tid in todo[i : i + 4]), return_exceptions=True)
        for tid, r in zip(todo[i : i + 4], res):
            if isinstance(r, TorBoxError) and r.is_auth:
                return await tb_failure(ctx, cb, r)
            if isinstance(r, Exception) and not (isinstance(r, TorBoxError) and r.code == "ITEM_NOT_FOUND"):
                failed += 1
            else:
                done += 1
                ctx.db.remove_tracked(uid, tid, kind)
    msg = f"🛑 Cancelados: {done}" + (f" · fallaron {failed}" if failed else "")
    await toast(cb, msg)
    await show_list(ctx, cb, "all", 0, kind)


# ------------------------------------------------------------- eliminar todo
@router.callback_query(F.data.regexp(r"^[dw]:da$"))
async def cb_delete_all_ask(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind = _kind(cb)
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    await toast(cb)
    if not items:
        return await show_list(ctx, cb, "all", 0, kind)
    await ctx.render.show(cb, screens.confirm_delete_all(len(items), kind))


@router.callback_query(F.data.regexp(r"^[dw]:daok$"))
async def cb_delete_all(cb: CallbackQuery, ctx: Ctx) -> None:
    key = await require_key(ctx, cb)
    if not key:
        return
    kind, uid = _kind(cb), uid_of(cb)
    try:
        items = await ctx.tb.mylist(key, kind=kind)
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    todo = [int(t["id"]) for t in items]
    await toast(cb, "Eliminando…")
    done = failed = 0
    for i in range(0, len(todo), 4):
        res = await asyncio.gather(*(ctx.tb.control(key, tid, "delete", kind=kind) for tid in todo[i : i + 4]), return_exceptions=True)
        for tid, r in zip(todo[i : i + 4], res):
            if isinstance(r, TorBoxError) and r.is_auth:
                return await tb_failure(ctx, cb, r)
            if isinstance(r, Exception) and not (isinstance(r, TorBoxError) and r.code == "ITEM_NOT_FOUND"):
                failed += 1
            else:
                done += 1
                ctx.db.remove_tracked(uid, tid, kind)
    await toast(cb, f"🗑 Eliminados: {done}" + (f" · fallaron {failed}" if failed else ""))
    await show_list(ctx, cb, "all", 0, kind)


# ------------------------------------------------------------------ enlaces web
def _clean_url(text: str) -> Optional[str]:
    text = (text or "").strip()
    p = urlparse(text)
    if p.scheme in ("http", "https") and p.netloc and " " not in text and not text.lower().startswith("magnet:"):
        return text
    return None


async def send_link(ctx: Ctx, event: Event, url: str) -> None:
    uid = uid_of(event)
    key = await require_key(ctx, event)
    if not key:
        return
    try:
        sub = await submit_link(ctx, uid, key, url)
    except Busy:
        return
    except TorBoxError as exc:
        return await tb_failure(ctx, event, exc)
    except Exception:
        log.exception("Error enviando un enlace web")
        return await ctx.render.show(event, screens.error("No pude enviar ese enlace a TorBox."))
    await ctx.render.show(event, screens.added(sub.name, sub.info, queued=sub.queued, tb_id=sub.tb_id, kind="w"))


@router.message(Command("link"))
async def cmd_link(message: Message, command: CommandObject, ctx: Ctx) -> None:
    url = _clean_url(command.args or "")
    if url:
        return await send_link(ctx, message, url)
    ctx.state.expect(uid_of(message), "link")
    await ctx.render.send(
        message.chat.id,
        screens.notice("🌐 Enlace web", "Pega el enlace que quieres que descargue TorBox (por ejemplo, de un hoster compatible).", extra=[[screens.Btn("❌ Cancelar", cb="m:home")]], back=False),
        panel=True,
    )


@router.callback_query(F.data == "w:go")
async def cb_link_go(cb: CallbackQuery, ctx: Ctx) -> None:
    url = ctx.state.pop_link(uid_of(cb))
    if not url:
        await toast(cb, "Ese enlace ya no está pendiente. Pégalo otra vez.", alert=True)
        return
    await toast(cb, "Enviando…")
    await send_link(ctx, cb, url)
