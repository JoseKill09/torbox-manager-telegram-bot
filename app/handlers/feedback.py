"""Contacto con el administrador: sugerencias, problemas y preguntas.

Usuario  -> /contacto (o el botón 💬) -> elige tipo -> escribe (texto, foto, archivo…)
Bot      -> manda al administrador una tarjeta con quién es y qué dice
Admin    -> RESPONDE (reply) a esa tarjeta y el bot entrega la respuesta al usuario.

La relación «mensaje del admin -> usuario» se guarda en la base de datos, así que se puede
contestar aunque el bot se haya reiniciado. Hay límite de mensajes por hora y el admin puede
bloquear a quien abuse.
"""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command, Filter
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji

from .. import screens
from ..context import Ctx
from ..ui.blocks import Screen
from .common import toast, uid_of

log = logging.getLogger(__name__)

MAX_PER_HOUR = 5

# --- lado del usuario ---------------------------------------------------------------------
router = Router(name="feedback")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

# --- lado del administrador (se registra el primero: sus respuestas no son «texto libre») ---
admin_router = Router(name="feedback-admin")
admin_router.message.filter(F.chat.type == "private")
admin_router.callback_query.filter(F.message.chat.type == "private")

ATTACHMENTS = {
    "photo": "foto",
    "document": "archivo",
    "video": "vídeo",
    "voice": "nota de voz",
    "audio": "audio",
    "animation": "GIF",
    "video_note": "vídeo redondo",
    "sticker": "sticker",
    "location": "ubicación",
    "contact": "contacto",
}


def gate(ctx: Ctx, uid: int) -> Optional[Screen]:
    """None si puede escribir; si no, la pantalla con el motivo."""
    if not ctx.owner_id:
        return screens.feedback_blocked("El contacto con el administrador no está disponible ahora mismo.")
    if ctx.is_admin(uid):
        return screens.feedback_blocked("Eres el administrador de este bot: no hace falta que te escribas a ti mismo 🙂")
    if ctx.db.feedback_banned(uid):
        return screens.feedback_blocked("El administrador ha desactivado el contacto para tu cuenta.")
    if ctx.db.feedback_sent_since(uid, 3600) >= MAX_PER_HOUR:
        return screens.feedback_blocked(f"Has enviado {MAX_PER_HOUR} mensajes en la última hora. Espera un rato antes de escribir otro.")
    return None


# ------------------------------------------------------------------------ usuario
@router.message(Command("contacto"))
@router.message(Command("feedback"))
async def cmd_feedback(message: Message, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(message))
    await ctx.render.send(message.chat.id, gate(ctx, uid_of(message)) or screens.feedback_menu())


@router.callback_query(F.data == "m:fb")
async def cb_menu(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(cb, gate(ctx, uid_of(cb)) or screens.feedback_menu())


@router.callback_query(F.data.regexp(r"^f:c:[sbqo]$") | (F.data == "f:re"))
async def cb_choose(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = uid_of(cb)
    blocked = gate(ctx, uid)
    await toast(cb)
    if blocked:
        return await ctx.render.show(cb, blocked)
    cat = "r" if cb.data == "f:re" else cb.data.split(":")[2]
    ctx.state.expect(uid, "feedback", cat)
    await ctx.render.show(cb, screens.feedback_ask(cat))


class AwaitingFeedback(Filter):
    async def __call__(self, message: Message, ctx: Ctx):
        p = ctx.state.pending(message.from_user.id)
        if not p or p[0] != "feedback" or (message.text or "").startswith("/"):
            return False
        return {"fb_cat": p[1]}


def _attachment(message: Message) -> str:
    for attr, name in ATTACHMENTS.items():
        if getattr(message, attr, None):
            return name
    return "" if message.text else "mensaje"


@router.message(AwaitingFeedback())
async def on_feedback(message: Message, ctx: Ctx, fb_cat: str) -> None:
    uid = uid_of(message)
    ctx.state.clear(uid)
    blocked = gate(ctx, uid)
    if blocked:
        return await ctx.render.send(message.chat.id, blocked)
    text = (message.text or message.caption or "").strip()
    attachment = _attachment(message)
    if not text and not attachment:
        return await ctx.render.send(message.chat.id, screens.feedback_blocked("No he entendido ese mensaje. Escríbelo en texto o adjunta una foto o un archivo."))
    if len(text) > screens.FB_MAX_CHARS:
        text = text[: screens.FB_MAX_CHARS - 1] + "…"
    u = message.from_user
    user = {"id": uid, "name": u.full_name, "username": u.username}
    fid = ctx.db.add_feedback(uid, fb_cat)
    try:
        ref = await ctx.render.send(ctx.owner_id, screens.feedback_card(fb_cat, fid, user, text, attachment))
        ctx.db.map_feedback_msg(ref.message_id, fid, uid)
        if attachment:
            copied = await ctx.bot.copy_message(chat_id=ctx.owner_id, from_chat_id=message.chat.id, message_id=message.message_id)
            ctx.db.map_feedback_msg(copied.message_id, fid, uid)
    except Exception:
        log.exception("No se pudo entregar un mensaje al administrador")
        ctx.db.delete_feedback(fid)
        return await ctx.render.send(message.chat.id, screens.error("No he podido entregar tu mensaje ahora mismo. Inténtalo de nuevo más tarde."))
    await ctx.render.send(message.chat.id, screens.feedback_sent())


# ------------------------------------------------------------------ administrador
class ReplyToFeedback(Filter):
    """Mensaje del administrador que responde (reply) a una tarjeta o adjunto de feedback."""

    async def __call__(self, message: Message, ctx: Ctx):
        r = message.reply_to_message
        if not r or not message.from_user or not ctx.is_admin(message.from_user.id) or (message.text or "").startswith("/"):
            return False
        row = ctx.db.feedback_for_msg(r.message_id)
        return {"fb": row} if row else False


async def _ack(ctx: Ctx, message: Message, ok: bool, detail: str = "") -> None:
    if ok:
        try:
            await message.react([ReactionTypeEmoji(emoji="👍")])
            return
        except Exception:
            pass
    await ctx.render.send(message.chat.id, screens.notice("✅ Respuesta enviada" if ok else "⚠️ No se entregó", detail or ("Ya la tiene." if ok else "Inténtalo de nuevo.")))


@admin_router.message(ReplyToFeedback())
async def on_admin_reply(message: Message, ctx: Ctx, fb) -> None:
    uid = int(fb["user_id"])
    reply = (message.text or message.caption or "").strip()
    has_media = not message.text
    try:
        await ctx.render.send(uid, screens.feedback_reply("", reply))
        if has_media:
            await ctx.bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
    except TelegramForbiddenError:
        ctx.db.mark_blocked(uid)
        return await _ack(ctx, message, False, f"El usuario {uid} ha bloqueado el bot.")
    except Exception:
        log.exception("No se pudo entregar una respuesta")
        return await _ack(ctx, message, False, "Telegram no la entregó. Inténtalo de nuevo.")
    ctx.db.mark_feedback_answered(int(fb["feedback_id"]))
    await _ack(ctx, message, True)


def _panel(ctx: Ctx) -> Screen:
    return screens.feedback_admin_panel(ctx.db.feedback_counts(), ctx.db.recent_feedback(8), ctx.db.feedback_banned_list())


@admin_router.callback_query(F.data == "x:fb")
async def cb_panel(cb: CallbackQuery, ctx: Ctx) -> None:
    if not ctx.is_admin(uid_of(cb)):
        return await toast(cb)
    await toast(cb)
    await ctx.render.show(cb, _panel(ctx))


@admin_router.callback_query(F.data.regexp(r"^f:(ban|unban):\d+$"))
async def cb_ban(cb: CallbackQuery, ctx: Ctx) -> None:
    if not ctx.is_admin(uid_of(cb)):
        return await toast(cb)
    _, action, target = cb.data.split(":")
    ctx.db.feedback_ban(int(target), action == "ban")
    await toast(cb, f"🚫 Usuario {target} bloqueado para escribir" if action == "ban" else f"✅ Usuario {target} desbloqueado", alert=True)
    if action == "unban":
        await ctx.render.show(cb, _panel(ctx))
