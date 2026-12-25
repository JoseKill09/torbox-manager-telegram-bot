"""Búsqueda inline: escribe @bot en cualquier chat y elige un archivo de TorBox.

El bot NO envía el archivo: envía un mensaje con la información y un enlace de descarga que TorBox crea
al momento (los enlaces de TorBox no son fijos). Dos caminos, para que funcione siempre:

  · si el bot tiene activado el "feedback" de inline (BotFather → /setinlinefeedback), el enlace se
    crea y se pone en el mensaje en cuanto lo eliges;
  · si no, el mensaje lleva un botón «Crear enlace de descarga» que hace lo mismo al pulsarlo.
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    ChosenInlineResult,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultsButton,
    LinkPreviewOptions,
    InputRichMessageContent,
    InputTextMessageContent,
)

from .. import guests, screens
from ..context import Ctx
from ..torbox import TorBoxError, torrent_status
from ..ui.blocks import Screen, to_html_message, to_markup, to_rich
from ..util import clip, human_size
from .common import toast

log = logging.getLogger(__name__)
router = Router(name="inline")

CACHE_TTL = 12
MAX_RESULTS = 40
_GLYPH = {"done": "✅", "active": "⬇️", "queued": "🕒", "stalled": "⚠️", "paused": "⏸", "error": "❌"}


async def _items(ctx: Ctx, uid: int, key: str) -> list[tuple[str, dict]]:
    """Torrents y enlaces web del usuario (con una caché corta: Telegram lanza una consulta por cada tecla)."""
    hit = ctx.inline_cache.get(uid)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    tor, web = await asyncio.gather(ctx.tb.mylist(key), ctx.tb.mylist(key, kind="w"), return_exceptions=True)
    if isinstance(tor, TorBoxError) and tor.is_auth:
        raise tor
    items: list[tuple[str, dict]] = []
    for kind, res in (("d", tor), ("w", web)):
        if isinstance(res, list):
            items += [(kind, t) for t in res if t.get("id") is not None]
    items.sort(key=lambda kt: str(kt[1].get("created_at") or ""), reverse=True)
    if len(ctx.inline_cache) > 500:
        ctx.inline_cache.clear()
    ctx.inline_cache[uid] = (time.time(), items)
    return items


def _content(ctx: Ctx, screen: Screen):
    if ctx.render.rich_enabled():
        return InputRichMessageContent(rich_message=to_rich(screen, False))
    return _html_content(screen)


def _html_content(screen: Screen):
    return InputTextMessageContent(message_text=to_html_message(screen), parse_mode="HTML", link_preview_options=LinkPreviewOptions(is_disabled=True))


def _article(ctx: Ctx, rid: str, title: str, desc: str, screen: Screen, html: bool = False) -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=rid,
        title=title[:100],
        description=desc[:200],
        input_message_content=_html_content(screen) if html else _content(ctx, screen),
        reply_markup=to_markup(screen),
    )


def _desc(t: dict, kind: str) -> str:
    st = torrent_status(t)
    files = t.get("files") or []
    parts = [_GLYPH.get(st, "•") + " " + screens.state_text(t).split(" ", 1)[-1], f"💾 {human_size(t.get('size'))}"]
    if st != "done":
        parts[0] += f" {float(t.get('progress') or 0) * 100:.0f}%"
    if len(files) > 1:
        parts.append(f"📄 {len(files)} archivos")
    parts.append("🌐 web" if kind == "w" else "🧲 torrent")
    return " · ".join(parts)


def _notice_card(title: str, text: str) -> Screen:
    return Screen([screens.H(title), screens.P(text)], [])


@router.inline_query()
async def on_inline(q: InlineQuery, ctx: Ctx) -> None:
    uid = q.from_user.id
    button = InlineQueryResultsButton(text="Abrir el bot", start_parameter="inline")
    key = ctx.key_of(uid)
    kw = dict(is_personal=True, button=button)
    if key is not None and ctx.is_guest(uid) and not guests.cfg(ctx)["inline"]:
        card = _notice_card("🧪 Modo prueba", "La búsqueda inline no está disponible en el modo prueba. Usa el bot directamente.")
        await q.answer([_article(ctx, "noinline", "🧪 No disponible en el modo prueba", "Abre el bot para ver tus descargas", card)], cache_time=1, **kw)
        return
    if not key:
        card = _notice_card("🔑 Conecta TorBox", f"Para buscar en tus archivos, abre @{screens.BOT_USERNAME} y conecta tu API Key de TorBox.")
        await q.answer([_article(ctx, "nokey", "🔑 Conecta TorBox primero", "Toca «Abrir el bot» para empezar", card)], cache_time=1, **kw)
        return
    try:
        items = await _items(ctx, uid, key)
    except TorBoxError as exc:
        if exc.is_auth:
            ctx.db.clear_key(uid)
        card = _notice_card("⚠️ No pude consultar TorBox", exc.user_message)
        await q.answer([_article(ctx, "err", "⚠️ No pude consultar TorBox", exc.user_message, card)], cache_time=1, **kw)
        return
    words = (q.query or "").lower().split()
    found = [(k, t) for k, t in items if all(w in str(t.get("name") or "").lower() for w in words)]
    # primero lo que ya está listo
    found.sort(key=lambda kt: torrent_status(kt[1]) != "done")
    found = found[:MAX_RESULTS]
    if not found:
        text = f"No encontré nada con «{clip(q.query, 40)}» en tus archivos." if words else "Todavía no tienes archivos en TorBox."
        card = _notice_card("🤷 Sin resultados", text)
        await q.answer([_article(ctx, "none", "🤷 Sin resultados", text, card)], cache_time=1, **kw)
        return
    results = [
        _article(ctx, f"{k}{t['id']}", t.get("name") or "Sin nombre", _desc(t, k), screens.inline_card(t, k, uid))
        for k, t in found
    ]
    try:
        await q.answer(results, cache_time=3, **kw)
    except TelegramAPIError as exc:
        # Si Telegram rechaza el contenido Rich, repito con HTML clásico.
        log.warning("Respuesta inline Rich rechazada (%s); reintento en HTML", exc)
        results = [
            _article(ctx, f"{k}{t['id']}", t.get("name") or "Sin nombre", _desc(t, k), screens.inline_card(t, k, uid), html=True)
            for k, t in found
        ]
        await q.answer(results, cache_time=3, **kw)


async def _make_link(ctx: Ctx, uid: int, kind: str, tid: int, mode: str):
    """Crea el enlace al momento. Devuelve (Screen, aviso) — aviso es un texto si no se pudo."""
    key = ctx.key_of(uid)
    if not key:
        return None, "Conecta tu TorBox en el bot para poder crear enlaces."
    try:
        lst = await ctx.tb.mylist(key, tid, kind=kind)
        if not lst:
            return screens.inline_gone(), None
        t = lst[0]
        if mode == "r" or torrent_status(t) != "done":
            ctx.inline_cache.pop(uid, None)
            return screens.inline_card(t, kind, uid), None
        files = t.get("files") or []
        if mode == "z" and len(files) > 1:
            url = await ctx.tb.request_link(key, tid, zip_link=True, kind=kind)
        elif len(files) > 1:
            main = max(files, key=lambda f: f.get("size") or 0)
            url = await ctx.tb.request_link(key, tid, file_id=main.get("id", 0), kind=kind)
        else:
            url = await ctx.tb.request_link(key, tid, file_id=(files[0].get("id") if files else 0), kind=kind)
            mode = "m"
        return screens.inline_link(t, kind, uid, url, mode), None
    except TorBoxError as exc:
        if exc.is_auth:
            ctx.db.clear_key(uid)
        return None, exc.user_message


@router.callback_query(F.data.regexp(r"^i:[mzr]:\d+:[dw]:\d+$"))
async def cb_inline(cb: CallbackQuery, ctx: Ctx) -> None:
    _, mode, owner, kind, tid = cb.data.split(":")
    if cb.from_user.id != int(owner):
        return await toast(cb, "Este enlace es de otra persona. Búscalo tú con @" + screens.BOT_USERNAME, alert=True)
    screen, warn = await _make_link(ctx, int(owner), kind, int(tid), mode)
    if screen is None:
        return await toast(cb, warn or "No pude crear el enlace.", alert=True)
    await toast(cb, "🔗 Enlace creado" if mode != "r" else "🔄 Actualizado")
    if cb.inline_message_id:
        await ctx.render.edit_inline(cb.inline_message_id, screen)
    else:
        await ctx.render.show(cb, screen)


@router.chosen_inline_result()
async def on_chosen(res: ChosenInlineResult, ctx: Ctx) -> None:
    """Si el bot tiene activado el feedback de inline, el enlace se crea nada más elegir el resultado."""
    rid = res.result_id
    if not res.inline_message_id or len(rid) < 2 or rid[0] not in "dw" or not rid[1:].isdigit():
        return
    screen, warn = await _make_link(ctx, res.from_user.id, rid[0], int(rid[1:]), "m")
    if screen is not None:
        await ctx.render.edit_inline(res.inline_message_id, screen)
