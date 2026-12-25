"""Cuenta de TorBox y clave API."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from ..services import account_info
from ..torbox import TorBoxError, torrent_status
from .common import Event, tb_failure, toast, uid_of

log = logging.getLogger(__name__)
router = Router(name="account")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


async def show_account(ctx: Ctx, event: Event) -> None:
    uid = uid_of(event)
    if ctx.is_guest(uid):
        from .. import guests

        return await ctx.render.show(event, screens.guest_account(guests.seconds_left(ctx, uid), len(ctx.db.guest_claims(uid)), guests.cfg(ctx)))
    key = ctx.db.get_key(uid)
    if not key:
        return await ctx.render.show(event, screens.account_none())
    try:
        info = await account_info(ctx, uid, key, force=True)
        items = await ctx.tb.mylist(key)
    except TorBoxError as exc:
        return await tb_failure(ctx, event, exc)
    if info is False:
        return await ctx.render.show(event, screens.error("No pude consultar TorBox ahora mismo. Inténtalo de nuevo en unos segundos."))
    active = sum(torrent_status(t) in ("active", "queued", "stalled", "paused") for t in items)
    await ctx.render.show(event, screens.account(info, key, active, len(items)))


@router.message(Command("cuenta"))
async def cmd_account(message: Message, ctx: Ctx) -> None:
    await show_account(ctx, message)


@router.callback_query(F.data == "m:acc")
async def cb_account(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await show_account(ctx, cb)


@router.callback_query(F.data == "a:key")
async def cb_key(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.expect(uid_of(cb), "key")
    await toast(cb)
    await ctx.render.show(cb, screens.ask_key())


@router.callback_query(F.data == "a:rm")
async def cb_remove(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, screens.confirm_disconnect())


@router.callback_query(F.data == "a:rmok")
async def cb_remove_ok(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = uid_of(cb)
    ctx.db.clear_key(uid)
    ctx.account_cache.pop(uid, None)
    await toast(cb, "TorBox desconectado")
    await ctx.render.show(cb, screens.notice("🚪 Desconectado", "He borrado tu API Key. Puedes volver a conectar cuando quieras.", extra=[[screens.Btn("🔑 Conectar TorBox", cb="a:key", style="success")]]))
