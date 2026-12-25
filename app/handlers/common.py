"""Ayudas comunes de los handlers."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional, Union

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from ..torbox import TorBoxError

log = logging.getLogger(__name__)
Event = Union[Message, CallbackQuery]


def uid_of(event: Event) -> int:
    return event.from_user.id


async def toast(cb: CallbackQuery, text: str = "", alert: bool = False) -> None:
    try:
        await cb.answer(text[:190] if text else None, show_alert=alert)
    except TelegramAPIError:
        pass


async def require_key(ctx: Ctx, event: Event) -> Optional[str]:
    key = ctx.key_of(uid_of(event))
    if key:
        return key
    if isinstance(event, CallbackQuery):
        await toast(event)
    await ctx.render.show(event, screens.need_key())
    return None


async def tb_failure(ctx: Ctx, event: Event, exc: TorBoxError) -> None:
    """Muestra el error de TorBox; si la clave ya no sirve, la borra y pide una nueva."""
    uid = uid_of(event)
    log.info("TorBox error (%s)", exc.code)
    if exc.is_auth and ctx.is_guest(uid):
        # la clave que falla es la del dueño: no se toca nada del invitado y se avisa al dueño
        text = screens.error("El modo prueba no está disponible ahora mismo. Inténtalo más tarde.")
        await (toast(event, "El modo prueba no está disponible ahora mismo.", alert=True) if isinstance(event, CallbackQuery) else ctx.render.show(event, text))
        if ctx.owner_id and not ctx.state.owner_warned():
            try:
                await ctx.render.send(ctx.owner_id, screens.error("Tu API Key de TorBox ya no es válida: el modo prueba está parado. Vuelve a conectarla con /start → Conectar TorBox."))
            except Exception:
                pass
        return
    if exc.is_auth:
        ctx.db.clear_key(uid)
        ctx.account_cache.pop(uid, None)
        await ctx.render.show(event, screens.key_invalid(exc.user_message))
        return
    if isinstance(event, CallbackQuery):
        await toast(event, exc.user_message, alert=True)
    else:
        await ctx.render.show(event, screens.error(exc.user_message))


async def with_timeout(coro, seconds: float, default=None):
    try:
        return await asyncio.wait_for(coro, seconds)
    except (asyncio.TimeoutError, Exception):
        return default
