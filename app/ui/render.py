"""Envío y edición de pantallas con cascada de seguridad.

  1) Rich Message con botones incrustados
  2) Rich Message + teclado inline clásico
  3) Mensaje HTML clásico + teclado inline

Si el servidor responde que sendRichMessage no existe, se desactiva Rich en este proceso y el
bot sigue funcionando en modo clásico sin errores para el usuario.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional, Union

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
)
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message

from .. import config
from .blocks import Screen, to_html_message, to_markup, to_rich

log = logging.getLogger(__name__)
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


@dataclass(frozen=True)
class Ref:
    chat_id: int
    message_id: int


class EditFailed(Exception):
    pass


def _unsupported(exc: Exception) -> bool:
    if isinstance(exc, TelegramNotFound):
        return True
    text = str(exc).lower()
    return "method" in text and ("not found" in text or "unknown" in text or "not supported" in text)


def _gone(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(
        s in text
        for s in (
            "message to edit not found",
            "message can't be edited",
            "there is no text in the message",
            "message is not editable",
            "message_id_invalid",
            "can't be edited",
        )
    )


class Renderer:
    def __init__(self, bot: Bot, db):
        self.bot = bot
        self.db = db
        self.rich_ok = True
        self._panel: dict[int, int] = {}  # chat -> último mensaje con el que el usuario ha interactuado (botones)
        self._reuse: dict[int, int] = {}  # chat -> mensaje que debe editarse en el próximo envío (un solo uso)

    def reuse_panel(self, chat_id: int) -> None:
        """El siguiente `send` a este chat edita el último panel en vez de crear otro mensaje (si hay uno)."""
        mid = self._panel.get(chat_id)
        if mid:
            self._reuse[chat_id] = mid

    def release_panel(self, chat_id: int) -> None:
        self._reuse.pop(chat_id, None)

    def rich_enabled(self) -> bool:
        return self.rich_ok and self.db.get_setting("rich", "1" if config.RICH_DEFAULT else "0") == "1"

    def user_rich(self, chat_id: Optional[int]) -> bool:
        """¿Este usuario quiere Rich Messages? (se desactiva con /simple)"""
        if chat_id is None or chat_id < 0:
            return True
        try:
            return bool(self.db.get_prefs(chat_id).get("rich", True))
        except Exception:
            return True

    def _modes(self, chat_id: Optional[int] = None) -> list[str]:
        return (["embed", "markup"] if self.rich_enabled() and self.user_rich(chat_id) else []) + ["html"]

    async def send_plain(self, chat_id: int, text: str) -> None:
        """Texto clásico (sin Rich): se ve en cualquier app."""
        try:
            await self.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", link_preview_options=_NO_PREVIEW)
        except TelegramForbiddenError:
            raise
        except TelegramAPIError as exc:
            log.warning("No se pudo enviar el texto clásico: %s", exc)

    # ---------------------------------------------------------------- envío
    async def _send_mode(self, mode: str, chat_id: int, screen: Screen, kw: dict) -> Message:
        if mode == "embed":
            return await self.bot.send_rich_message(chat_id=chat_id, rich_message=to_rich(screen, True), **kw)
        if mode == "markup":
            return await self.bot.send_rich_message(chat_id=chat_id, rich_message=to_rich(screen, False), reply_markup=to_markup(screen), **kw)
        return await self.bot.send_message(
            chat_id=chat_id, text=to_html_message(screen), reply_markup=to_markup(screen), parse_mode="HTML", link_preview_options=_NO_PREVIEW, **kw
        )

    async def send(self, chat_id: int, screen: Screen, panel: bool = False, **kw) -> Ref:
        """panel=True marca este mensaje como el «panel» del chat: el que se reutiliza cuando el usuario responde."""
        mid = self._reuse.pop(chat_id, None)
        if mid:
            try:
                ref = await self.edit(chat_id, mid, screen)
                if panel:
                    self._panel[chat_id] = mid
                return ref
            except EditFailed:
                pass  # el panel ya no se puede editar: envío uno nuevo
        last: Optional[Exception] = None
        for mode in self._modes(chat_id):
            try:
                try:
                    msg = await self._send_mode(mode, chat_id, screen, kw)
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 0.5)
                    msg = await self._send_mode(mode, chat_id, screen, kw)
                if panel and screen.keyboard:
                    self._panel[chat_id] = msg.message_id
                return Ref(chat_id, msg.message_id)
            except (TelegramForbiddenError, TelegramNetworkError):
                raise
            except TelegramAPIError as exc:
                last = exc
                if mode != "html" and _unsupported(exc):
                    self.rich_ok = False
                    log.warning("Rich Messages no disponibles en este servidor; modo clásico activado (%s)", exc)
                else:
                    log.warning("Envío en modo %s falló: %s", mode, exc)
        raise last or RuntimeError("no se pudo enviar el mensaje")

    # -------------------------------------------------------------- edición
    async def _edit_mode(self, mode: str, chat_id: int, message_id: int, screen: Screen) -> None:
        if mode == "embed":
            await self.bot.edit_message_text(chat_id=chat_id, message_id=message_id, rich_message=to_rich(screen, True))
        elif mode == "markup":
            await self.bot.edit_message_text(chat_id=chat_id, message_id=message_id, rich_message=to_rich(screen, False), reply_markup=to_markup(screen))
        else:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=to_html_message(screen),
                reply_markup=to_markup(screen),
                parse_mode="HTML",
                link_preview_options=_NO_PREVIEW,
            )

    async def edit(self, chat_id: int, message_id: int, screen: Screen) -> Ref:
        last: Optional[Exception] = None
        for mode in self._modes(chat_id):
            try:
                try:
                    await self._edit_mode(mode, chat_id, message_id, screen)
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 0.5)
                    await self._edit_mode(mode, chat_id, message_id, screen)
                return Ref(chat_id, message_id)
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return Ref(chat_id, message_id)
                last = exc
                if _gone(exc):
                    break
                if mode != "html" and _unsupported(exc):
                    self.rich_ok = False
                log.warning("Edición en modo %s falló: %s", mode, exc)
            except (TelegramForbiddenError, TelegramNetworkError):
                raise
            except TelegramAPIError as exc:
                last = exc
                if mode != "html" and _unsupported(exc):
                    self.rich_ok = False
                log.warning("Edición en modo %s falló: %s", mode, exc)
        raise EditFailed(str(last))

    # ------------------------------------------- mensajes enviados por inline
    async def edit_inline(self, inline_message_id: str, screen: Screen) -> bool:
        """Edita un mensaje enviado en modo inline (Rich con teclado clásico, o HTML)."""
        modes = (["markup"] if self.rich_enabled() else []) + ["html"]
        for mode in modes:
            try:
                if mode == "markup":
                    await self.bot.edit_message_text(inline_message_id=inline_message_id, rich_message=to_rich(screen, False), reply_markup=to_markup(screen))
                else:
                    await self.bot.edit_message_text(
                        inline_message_id=inline_message_id,
                        text=to_html_message(screen),
                        reply_markup=to_markup(screen),
                        parse_mode="HTML",
                        link_preview_options=_NO_PREVIEW,
                    )
                return True
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return True
                log.warning("Edición inline en modo %s falló: %s", mode, exc)
            except TelegramAPIError as exc:
                log.warning("Edición inline en modo %s falló: %s", mode, exc)
        return False

    # ------------------------------------------------------------- atajos
    async def show(self, event: Union[Message, CallbackQuery], screen: Screen, *, new: bool = False) -> Ref:
        """Edita el mensaje del botón pulsado; si no se puede, envía uno nuevo."""
        if isinstance(event, CallbackQuery):
            msg = event.message
            if msg is not None and not new:
                try:
                    ref = await self.edit(msg.chat.id, msg.message_id, screen)
                    self._panel[msg.chat.id] = msg.message_id
                    return ref
                except EditFailed:
                    try:
                        await self.bot.delete_message(msg.chat.id, msg.message_id)
                    except TelegramAPIError:
                        pass
            chat_id = msg.chat.id if msg is not None else event.from_user.id
            return await self.send(chat_id, screen, panel=True)
        return await self.send(event.chat.id, screen, panel=True)

    async def update(self, ref: Ref, screen: Screen) -> Ref:
        """Edita un mensaje conocido (p. ej. el 'Buscando…'); si falla, envía uno nuevo."""
        try:
            return await self.edit(ref.chat_id, ref.message_id, screen)
        except EditFailed:
            return await self.send(ref.chat_id, screen)

    async def delete(self, ref: Ref) -> None:
        try:
            await self.bot.delete_message(ref.chat_id, ref.message_id)
        except TelegramAPIError:
            pass
