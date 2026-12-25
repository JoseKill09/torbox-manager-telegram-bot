"""Ajustes del usuario."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from .common import Event, toast, uid_of
from ..prefs import PREF_MENU
from .search import apply_choice, apply_toggle

router = Router(name="settings")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


def _labeled(ctx: Ctx) -> list[tuple[str, str]]:
    return [(n, ctx.engine.label(n)) for n in ctx.engine.available()]


async def show_settings(ctx: Ctx, event: Event, open_key=None) -> None:
    uid = uid_of(event)
    prefs = ctx.db.get_prefs(uid)
    available = ctx.engine.available()
    on = sum(1 for n in available if prefs["sources"].get(n, True))
    await ctx.render.show(event, screens.settings(prefs, on, len(available), open_key))


@router.message(Command("ajustes"))
async def cmd_settings(message: Message, ctx: Ctx) -> None:
    await show_settings(ctx, message)


@router.callback_query(F.data == "m:set")
async def cb_settings(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await show_settings(ctx, cb)


@router.callback_query(F.data.startswith("p:t:"))
async def cb_toggle(cb: CallbackQuery, ctx: Ctx) -> None:
    apply_toggle(ctx, uid_of(cb), cb.data.split(":")[2])
    await toast(cb)
    await show_settings(ctx, cb)


@router.callback_query(F.data.regexp(r"^p:o:[\w-]+$"))
async def cb_menu_open(cb: CallbackQuery, ctx: Ctx) -> None:
    key = cb.data.split(":")[2]
    await toast(cb)
    await show_settings(ctx, cb, key if key in PREF_MENU else None)


@router.callback_query(F.data.regexp(r"^p:v:\w+:\w+$"))
async def cb_menu_choose(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, key, val = cb.data.split(":")
    apply_choice(ctx, uid_of(cb), key, val)
    await toast(cb)
    await show_settings(ctx, cb)


@router.callback_query(F.data == "p:src")
async def cb_sources(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, screens.sources(ctx.db.get_prefs(uid_of(cb)), _labeled(ctx)))


@router.callback_query(F.data.startswith("p:src:"))
async def cb_source_toggle(cb: CallbackQuery, ctx: Ctx) -> None:
    uid, name = uid_of(cb), cb.data.split(":")[2]
    prefs = ctx.db.get_prefs(uid)
    available = ctx.engine.available()
    if name in available:
        src = dict(prefs["sources"])
        src[name] = not src.get(name, True)
        if not any(src.get(n, True) for n in available):  # al menos uno activo
            await toast(cb, "Deja al menos un buscador activo.", alert=True)
            return
        prefs = ctx.db.update_prefs(uid, sources=src)
    await toast(cb)
    await ctx.render.show(cb, screens.sources(prefs, _labeled(ctx)))
