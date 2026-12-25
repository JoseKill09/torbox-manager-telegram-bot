"""Modo prueba, lado del invitado: canjear una invitación (/start g_código) o activar la prueba abierta."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from .. import guests, screens
from ..context import Ctx
from .common import toast, uid_of

log = logging.getLogger(__name__)
router = Router(name="guest")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


def _display(user) -> str:
    return (f"@{user.username}" if user.username else user.full_name or str(user.id))[:60]


async def _welcome(ctx: Ctx, chat_id: int, uid: int, user, code) -> None:
    left = guests.seconds_left(ctx, uid)
    await ctx.render.send(chat_id, screens.guest_welcome(left, guests.cfg(ctx)))
    if ctx.owner_id:
        try:
            await ctx.render.send(ctx.owner_id, screens.guest_joined(_display(user), uid, code, left))
        except Exception:
            log.info("No pude avisar al dueño del nuevo invitado")


@router.message(CommandStart(), F.text.regexp(r"^/start(@\w+)?\s+g_[\w-]+"))
async def cmd_redeem(message: Message, ctx: Ctx) -> None:
    uid = uid_of(message)
    ctx.state.clear(uid)
    code = message.text.split("g_", 1)[1].strip()
    status = guests.redeem(ctx, uid, _display(message.from_user), code)
    if status == "ok":
        await _welcome(ctx, message.chat.id, uid, message.from_user, code)
    elif status == "already":
        await ctx.render.send(message.chat.id, screens.guest_welcome(guests.seconds_left(ctx, uid), guests.cfg(ctx)))
    else:
        await ctx.render.send(message.chat.id, screens.guest_denied(status))


@router.callback_query(F.data == "g:try")
async def cb_try(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = uid_of(cb)
    status = guests.open_trial(ctx, uid, _display(cb.from_user))
    await toast(cb)
    if status == "ok":
        await _welcome(ctx, cb.message.chat.id, uid, cb.from_user, None)
    else:
        await ctx.render.show(cb, screens.guest_denied("denied"))
