"""Inicio, ayuda y atajos de menú."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from ..services import account_info
from ..torbox import TorBoxError
from .common import Event, toast, uid_of, with_timeout

log = logging.getLogger(__name__)
router = Router(name="menu")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


async def show_home(ctx: Ctx, event: Event, *, new: bool = False) -> None:
    uid = uid_of(event)
    if ctx.is_guest(uid):
        from .. import guests

        return await ctx.render.show(event, screens.home(None, ctx.is_admin(uid), guest_left=guests.seconds_left(ctx, uid)), new=new)
    key = ctx.db.get_key(uid)
    info = None
    if key:
        try:
            info = await with_timeout(account_info(ctx, uid, key), 3.5, default=False)
        except TorBoxError as exc:
            if exc.is_auth:
                ctx.db.clear_key(uid)
            info = None
    await ctx.render.show(event, screens.home(info, ctx.is_admin(uid)), new=new)


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, ctx: Ctx, is_new_user: bool = False) -> None:
    uid = uid_of(message)
    ctx.state.clear(uid)
    if not ctx.has_access(uid):
        # Siempre dos mensajes: primero un aviso en texto simple (se ve en cualquier app) y luego la bienvenida Rich.
        await ctx.render.send_plain(message.chat.id, screens.RICH_NOTICE)
        await ctx.render.send(message.chat.id, screens.welcome_new())
        return
    await show_home(ctx, message)


@router.message(Command("simple"))
async def cmd_simple(message: Message, ctx: Ctx) -> None:
    ctx.db.update_prefs(uid_of(message), rich=False)
    await ctx.render.send(message.chat.id, screens.notice("📄 Modo simple activado", "Desactivé los Rich Messages para ti: verás los mensajes en formato clásico. Para volver al formato nuevo escribe /rich.", extra=[[screens.Btn("🏠 Abrir el menú", cb="m:home", style="primary")]], back=False))


@router.message(Command("rich"))
async def cmd_rich(message: Message, ctx: Ctx) -> None:
    ctx.db.update_prefs(uid_of(message), rich=True)
    await ctx.render.send(message.chat.id, screens.notice("✨ Rich Messages activados", "Ahora verás el formato nuevo. Si no se ve bien en tu app, escribe /simple.", extra=[[screens.Btn("🏠 Abrir el menú", cb="m:home", style="primary")]], back=False))


@router.callback_query(F.data == "m:home")
async def cb_home(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await show_home(ctx, cb)


@router.message(Command("ayuda"))
@router.message(Command("help"))
async def cmd_help(message: Message, ctx: Ctx) -> None:
    await ctx.render.send(message.chat.id, screens.help_screen())


@router.callback_query(F.data == "m:help")
async def cb_help(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, screens.help_screen())


@router.callback_query(F.data == "m:hosters")
async def cb_hosters(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    names = await ctx.tb.hosters(ctx.db.get_key(uid_of(cb)))
    await ctx.render.show(cb, screens.hosters_screen(names))


@router.message(Command("acerca"))
async def cmd_about(message: Message, ctx: Ctx) -> None:
    await ctx.render.send(message.chat.id, screens.about())


@router.callback_query(F.data == "m:about")
async def cb_about(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, screens.about())


@router.message(Command("cancelar"))
async def cmd_cancel(message: Message, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(message))
    await show_home(ctx, message)


@router.callback_query(F.data == "m:search")
async def cb_search_prompt(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.expect(uid_of(cb), "search")
    await toast(cb)
    await ctx.render.show(cb, screens.ask_search())


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery) -> None:
    await toast(cb)
