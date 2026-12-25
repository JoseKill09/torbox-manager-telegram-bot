"""Búsqueda de torrents y envío a TorBox con un botón."""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from .. import screens
from ..context import Ctx
from ..prefs import CATEGORY_CYCLE, CODEC_CYCLE, MIN_SEEDS_CYCLE, PREF_MENU, QUALITY_CYCLE, SORT_CYCLE, cycle, menu_value
from ..services import Busy, NoSources, TooFast, run_search, submit_magnet
from ..torbox import TorBoxError
from ..ui.blocks import b
from ..ui.render import Ref
from ..util import clip
from .common import Event, require_key, tb_failure, toast, uid_of

log = logging.getLogger(__name__)
router = Router(name="search")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


async def start_search(ctx: Ctx, event: Event, query: str, *, force: bool = False, ref: Optional[Ref] = None) -> None:
    """Muestra 'Buscando…', ejecuta la búsqueda y deja los resultados en el mismo mensaje."""
    uid = uid_of(event)
    query = query.strip()
    if not query:
        await ctx.render.show(event, screens.ask_search())
        return
    if ref is None:
        ref = await ctx.render.show(event, screens.searching(query))
    else:
        ref = await ctx.render.update(ref, screens.searching(query))
    try:
        sess = await run_search(ctx, uid, query, force=force)
    except TooFast:
        await ctx.render.update(ref, screens.notice("⏳ Un momento", "Espera un segundo entre búsquedas."))
        return
    except NoSources:
        await ctx.render.update(ref, screens.notice("📡 Sin buscadores", "No tienes ningún buscador activo. Actívalos en Ajustes → Buscadores."))
        return
    except Exception:
        log.exception("Error en la búsqueda")
        await ctx.render.update(ref, screens.error("La búsqueda falló. Inténtalo de nuevo en unos segundos."))
        return
    prefs = ctx.db.get_prefs(uid)
    from ..search.engine import apply_filters

    if not apply_filters(sess.raw, prefs):
        await ctx.render.update(ref, screens.no_results(sess, prefs))
    else:
        await ctx.render.update(ref, screens.results(sess, prefs, 0))


@router.message(Command("buscar"))
@router.message(Command("search"))
async def cmd_search(message: Message, command: CommandObject, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(message))
    if command.args:
        await start_search(ctx, message, command.args)
    else:
        ctx.state.expect(uid_of(message), "search")
        await ctx.render.send(message.chat.id, screens.ask_search(), panel=True)


def _sess(ctx: Ctx, cb: CallbackQuery, sid: str):
    return ctx.state.session(sid, uid_of(cb))


async def _expired(ctx: Ctx, cb: CallbackQuery) -> None:
    await toast(cb)
    await ctx.render.show(cb, screens.notice("⌛ Búsqueda caducada", "Esa búsqueda ya no está en memoria. Haz una nueva.", extra=[[screens.Btn("🔍 Buscar", cb="m:search", style="primary")]]))


@router.callback_query(F.data.startswith("s:pg:"))
async def cb_page(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, sid, page = cb.data.split(":")
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    prefs = ctx.db.get_prefs(uid_of(cb))
    await ctx.render.show(cb, screens.results(sess, prefs, int(page)))


@router.callback_query(F.data.startswith("s:rf:"))
async def cb_refresh(cb: CallbackQuery, ctx: Ctx) -> None:
    sess = _sess(ctx, cb, cb.data.split(":")[2])
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    await start_search(ctx, cb, sess.query, force=True)


@router.callback_query(F.data.startswith("s:flt:"))
async def cb_filters(cb: CallbackQuery, ctx: Ctx) -> None:
    sess = _sess(ctx, cb, cb.data.split(":")[2])
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    await ctx.render.show(cb, screens.filters(sess, ctx.db.get_prefs(uid_of(cb))))


def apply_choice(ctx: Ctx, uid: int, key: str, raw: str) -> dict:
    """Fija el valor elegido en un desplegable (compartido por Ajustes y Filtros)."""
    if key in PREF_MENU:
        val = menu_value(key, raw)
        if val is not None:
            return ctx.db.update_prefs(uid, **{PREF_MENU[key][0]: val})
    return ctx.db.get_prefs(uid)


def apply_toggle(ctx: Ctx, uid: int, key: str) -> dict:
    """Cambia una preferencia (compartido por Ajustes y Filtros)."""
    p = ctx.db.get_prefs(uid)
    if key == "sort":
        return ctx.db.update_prefs(uid, sort=cycle(SORT_CYCLE, p["sort"]))
    if key == "minseeds":
        return ctx.db.update_prefs(uid, min_seeds=cycle(MIN_SEEDS_CYCLE, p["min_seeds"]))
    if key == "quality":
        return ctx.db.update_prefs(uid, quality=cycle(QUALITY_CYCLE, p["quality"]))
    if key == "codec":
        return ctx.db.update_prefs(uid, codec=cycle(CODEC_CYCLE, p.get("codec", "any")))
    if key == "category":
        return ctx.db.update_prefs(uid, category=cycle(CATEGORY_CYCLE, p["category"]))
    if key == "cached":
        return ctx.db.update_prefs(uid, only_cached=not p["only_cached"])
    if key == "adult":
        return ctx.db.update_prefs(uid, adult=not p["adult"])
    if key == "notify":
        return ctx.db.update_prefs(uid, notify=not p["notify"])
    if key == "rich":
        return ctx.db.update_prefs(uid, rich=not p.get("rich", True))
    return p


@router.callback_query(F.data.startswith("s:qo:"))
async def cb_quality_menu(cb: CallbackQuery, ctx: Ctx) -> None:
    """Abre/cierra el desplegable «Filtros de calidad»."""
    sess = _sess(ctx, cb, cb.data.split(":")[2])
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    sess.qopen = not sess.qopen
    await ctx.render.show(cb, screens.results(sess, ctx.db.get_prefs(uid_of(cb)), sess.page))


@router.callback_query(F.data.regexp(r"^s:(q|c):\w+:\w+$"))
async def cb_quick_filter(cb: CallbackQuery, ctx: Ctx) -> None:
    """Chips de calidad / códec de la pantalla de resultados: tocar el activo lo quita."""
    _, kind, sid, val = cb.data.split(":")
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    uid = uid_of(cb)
    p = ctx.db.get_prefs(uid)
    field = "quality" if kind == "q" else "codec"
    if val not in (QUALITY_CYCLE if kind == "q" else CODEC_CYCLE):
        return
    prefs = ctx.db.update_prefs(uid, **{field: "any" if p.get(field) == val else val})
    from ..search.engine import apply_filters

    if apply_filters(sess.raw, prefs):
        await ctx.render.show(cb, screens.results(sess, prefs, 0))
    else:
        await ctx.render.show(cb, screens.no_results(sess, prefs))


@router.callback_query(F.data.regexp(r"^s:o:\w+:[\w-]+$"))
async def cb_filter_menu(cb: CallbackQuery, ctx: Ctx) -> None:
    """Abre (o cierra con «-») el desplegable de una opción de la pantalla de filtros."""
    _, _, sid, key = cb.data.split(":")
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    await ctx.render.show(cb, screens.filters(sess, ctx.db.get_prefs(uid_of(cb)), key if key in PREF_MENU else None))


@router.callback_query(F.data.regexp(r"^s:v:\w+:\w+:\w+$"))
async def cb_filter_choose(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, sid, key, val = cb.data.split(":")
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    prefs = apply_choice(ctx, uid_of(cb), key, val)
    await ctx.render.show(cb, screens.filters(sess, prefs))


@router.callback_query(F.data.startswith("s:t:"))
async def cb_filter_toggle(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, sid, key = cb.data.split(":")
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    await toast(cb)
    prefs = apply_toggle(ctx, uid_of(cb), key)
    await ctx.render.show(cb, screens.filters(sess, prefs))


@router.callback_query(F.data.startswith("s:go:"))
async def cb_send(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, sid, idx_s = cb.data.split(":")
    uid = uid_of(cb)
    sess = _sess(ctx, cb, sid)
    if not sess:
        return await _expired(ctx, cb)
    idx = int(idx_s)
    if idx >= len(sess.raw):
        return await toast(cb, "Ese resultado ya no existe.", alert=True)
    if idx in sess.sent:
        return await toast(cb, "Ya lo enviaste a TorBox.")
    key = await require_key(ctx, cb)
    if not key:
        return
    r = sess.raw[idx]
    try:
        sub = await submit_magnet(ctx, uid, key, r.get_magnet(), name=r.title, source="búsqueda")
    except Busy:
        return await toast(cb, "Ya se está enviando…")
    except TorBoxError as exc:
        return await tb_failure(ctx, cb, exc)
    except Exception:
        log.exception("Error enviando a TorBox")
        return await toast(cb, "No se pudo enviar. Inténtalo de nuevo.", alert=True)

    sess.sent[idx] = sub.tb_id or 0
    sess.banner_tb_id = sub.tb_id
    if sub.duplicate:
        sess.banner = [b("Ya lo tenías en TorBox"), f" · {clip(sub.name, 70)}"]
        await toast(cb, "Ya estaba en tu cuenta de TorBox")
    elif sub.queued:
        sess.banner = [b("🕒 En cola de TorBox"), f" · {clip(sub.name, 70)}"]
        await toast(cb, "En cola de TorBox")
    elif sub.done:
        sess.banner = [b("⚡ Listo para descargar"), f" · {clip(sub.name, 70)}"]
        await toast(cb, "⚡ Listo en TorBox")
    else:
        sess.banner = [b("✅ Enviado a TorBox"), f" · {clip(sub.name, 70)} · te aviso al terminar"]
        await toast(cb, "✅ Enviado a TorBox")
    await ctx.render.show(cb, screens.results(sess, ctx.db.get_prefs(uid), sess.page))


@router.callback_query(F.data.startswith("s:un:"))
async def cb_undo(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = uid_of(cb)
    sess = _sess(ctx, cb, cb.data.split(":")[2])
    if not sess:
        return await _expired(ctx, cb)
    key = await require_key(ctx, cb)
    if not key or not sess.banner_tb_id:
        return
    tb_id = sess.banner_tb_id
    try:
        await ctx.tb.control(key, tb_id, "delete")
    except TorBoxError as exc:
        if exc.code != "ITEM_NOT_FOUND":
            return await tb_failure(ctx, cb, exc)
    ctx.db.remove_tracked(uid, tb_id)
    for k in [k for k, v in sess.sent.items() if v == tb_id]:
        sess.sent.pop(k, None)
    sess.banner, sess.banner_tb_id = ["↩️ Eliminado de TorBox"], None
    await toast(cb, "↩️ Eliminado de TorBox")
    await ctx.render.show(cb, screens.results(sess, ctx.db.get_prefs(uid), sess.page))
