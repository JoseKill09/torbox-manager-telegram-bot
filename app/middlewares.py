"""Registro de usuarios y gestión de errores globales."""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import TelegramObject

log = logging.getLogger(__name__)


class UserMiddleware(BaseMiddleware):
    """Registra solo el ID del usuario la primera vez que escribe (sin fechas de actividad)."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx

    async def __call__(self, handler: Callable[[TelegramObject, dict], Awaitable[Any]], event: TelegramObject, data: dict) -> Any:
        user = getattr(event, "from_user", None)
        if user is not None and not user.is_bot:
            try:
                data["is_new_user"] = self.ctx.db.ensure_user(user.id)
            except Exception:
                log.exception("No se pudo registrar al usuario")
        return await handler(event, data)


# Sin API Key de TorBox el bot solo deja: conectar la clave, ayuda, «Acerca de», contacto y (al dueño) /admin.
_FREE_COMMANDS = {"start", "menu", "simple", "rich", "ayuda", "help", "acerca", "contacto", "feedback", "cancelar", "cuenta", "admin", "stats", "post", "addsource"}
_FREE_CB_EXACT = {"m:home", "m:help", "m:about", "m:fb", "m:acc", "m:hosters", "noop"}
_FREE_CB_PREFIX = ("a:", "f:", "x:", "g:")
_FREE_PENDING = ("key", "feedback")


class KeyGate(BaseMiddleware):
    """Evita que el bot se use solo como buscador de torrents: sin API Key de TorBox no hace nada más."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx

    def _allowed_message(self, msg) -> bool:
        uid = msg.from_user.id
        text = (msg.text or msg.caption or "").strip()
        if text.startswith("/"):
            cmd = text[1:].split(None, 1)[0].split("@", 1)[0].lower()
            if cmd in _FREE_COMMANDS:
                return True
        pending = self.ctx.state.pending(uid)
        if pending and (pending[0] in _FREE_PENDING or (pending[0].startswith("admin:") and self.ctx.is_admin(uid))):
            return True
        # el dueño puede responder a las tarjetas de contacto sin tener clave
        return bool(self.ctx.is_admin(uid) and msg.reply_to_message is not None)

    def _allowed_callback(self, cb) -> bool:
        data = cb.data or ""
        if data in _FREE_CB_EXACT or data.startswith(_FREE_CB_PREFIX):
            return not data.startswith("x:") or self.ctx.is_admin(cb.from_user.id)
        return False

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None or user.is_bot or self.ctx.has_access(user.id):
            return await handler(event, data)
        is_cb = hasattr(event, "data")
        if getattr(event, "chat", None) is not None and event.chat.type != "private":
            return await handler(event, data)
        if is_cb and getattr(event, "message", None) is not None and event.message.chat.type != "private":
            return await handler(event, data)
        if (self._allowed_callback(event) if is_cb else self._allowed_message(event)):
            return await handler(event, data)
        from . import guests, screens
        from .handlers.common import toast

        if is_cb:
            await toast(event)
        prev = self.ctx.db.guest_get(user.id)
        if guests.active(self.ctx, user.id):  # tiene prueba pero no se puede usar ahora
            why = "paused" if guests.cfg(self.ctx)["paused"] else "no_owner_key"
            await self.ctx.render.show(event, screens.guest_denied(why))
            return None
        trial = guests.dur_text(guests.cfg(self.ctx)["open_s"]) if guests.trial_available(self.ctx, user.id) else None
        await self.ctx.render.show(event, screens.need_key(trial=trial, expired=bool(prev and not trial)))
        return None


async def on_error(event, ctx) -> bool:
    """Manejador global: usuario que bloqueó al bot, o error inesperado con mensaje amable."""
    exc = event.exception
    update = event.update
    user = None
    if update.message and update.message.from_user:
        user = update.message.from_user
    elif update.callback_query:
        user = update.callback_query.from_user

    if isinstance(exc, TelegramForbiddenError):
        if user:
            ctx.db.mark_blocked(user.id)
        return True

    log.exception("Error no controlado", exc_info=exc)
    try:
        if update.callback_query:
            await update.callback_query.answer("Algo salió mal. Inténtalo de nuevo.", show_alert=True)
        elif update.message:
            from . import screens

            await ctx.render.send(update.message.chat.id, screens.error("Algo salió mal. Inténtalo de nuevo en unos segundos."))
    except Exception:
        pass
    return True
