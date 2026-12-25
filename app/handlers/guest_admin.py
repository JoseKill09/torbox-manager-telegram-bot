"""Modo prueba, lado del administrador: invitaciones, invitados, límites y modo abierto (/admin → 🧪 Modo prueba)."""
from __future__ import annotations

import logging
import time

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from .. import guests, screens
from ..context import Ctx
from ..ui.blocks import Btn, Bullets, Details, H, KV, P, Screen, b, code, i
from ..util import clip
from .admin import OwnerOnly
from .common import toast, uid_of

log = logging.getLogger(__name__)
router = Router(name="guest_admin")
router.message.filter(F.chat.type == "private", OwnerOnly())
router.callback_query.filter(F.message.chat.type == "private", OwnerOnly())

BACK_G = [Btn("⬅️ Modo prueba", cb="x:g"), Btn("🛠 Admin", cb="x:home")]
PEOPLE = [1, 3, 5, 10, 25]
DURATIONS = [3600, 6 * 3600, 86400, 3 * 86400, 7 * 86400, 30 * 86400]
VALID = [86400, 7 * 86400, 30 * 86400, 0]


def _yn(v) -> str:
    return "sí" if v else "no"


def _when(ts: int) -> str:
    left = int(ts - time.time())
    return "caducado" if left <= 0 else f"en {screens._left(left)}"


# --------------------------------------------------------------- pantallas
def main_screen(ctx: Ctx) -> Screen:
    c = guests.cfg(ctx)
    act = ctx.db.guests(True)
    inv = [r for r in ctx.db.invites() if not r["revoked"] and r["uses"] < r["max_uses"] and (not r["redeem_until"] or r["redeem_until"] > time.time())]
    owner_ok = bool(ctx.db.get_key(ctx.owner_id))
    rows = [
        ("Estado", "⏸ en pausa (nadie puede usar la prueba)" if c["paused"] else "🟢 activo"),
        ("Tu API Key", "✅ conectada" if owner_ok else "❌ falta: conéctala en el bot (los invitados usan TU cuenta)"),
        ("Modo abierto", f"🔓 ON · {guests.dur_text(c['open_s'])} por persona" if c["open"] else "🔒 OFF (solo con invitación)"),
        ("Invitados activos", f"{len(act)} de {c['max_guests']}"),
        ("Invitaciones vigentes", str(len(inv))),
        ("Límites", f"{c['max_active']} a la vez · {c['daily']}/día · {str(c['max_gb']) + ' GB' if c['max_gb'] else 'sin tope de tamaño'} · web {_yn(c['web'])} · inline {_yn(c['inline'])}"),
    ]
    kb = [
        [Btn("➕ Crear invitación", cb="x:gi", style="primary"), Btn("🎟 Invitaciones", cb="x:gI")],
        [Btn(f"👥 Invitados ({len(act)})", cb="x:gg"), Btn("⚙️ Límites", cb="x:gl")],
        [Btn(f"{'🔓' if c['open'] else '🔒'} Modo abierto: {'ON' if c['open'] else 'OFF'}", cb="x:go"), Btn(f"⏱ {guests.dur_text(c['open_s'])}", cb="x:gk:open_s")],
        [Btn("▶️ Reanudar todo" if c["paused"] else "⏸ Pausar todo", cb="x:gt:paused", style="success" if c["paused"] else "danger")],
        [Btn("🛠 Admin", cb="x:home")],
    ]
    return Screen(
        [
            H("🧪 Modo prueba"),
            P("Da acceso temporal a tu cuenta de TorBox a otras personas. Cada invitado solo ve lo que añade él mismo, con límites que tú eliges."),
            KV(rows),
            Details(
                "Cómo funciona",
                [
                    "Invitación: creas un enlace con nº de personas y duración (cuenta desde que cada persona lo activa).",
                    "Modo abierto: cualquiera que entre al bot sin API Key puede probarlo una vez, durante el tiempo que elijas.",
                    "Al terminar el acceso, lo que descargó el invitado se borra de tu cuenta (se puede desactivar en Límites).",
                    "Nadie ve los archivos de los demás ni tu cuenta, plan o clave.",
                ],
            ),
        ],
        kb,
    )


def limits_screen(ctx: Ctx) -> Screen:
    c = guests.cfg(ctx)
    kb = [
        [Btn(f"⬇️ A la vez: {c['max_active']}", cb="x:gk:max_active"), Btn(f"📅 Por día: {c['daily']}", cb="x:gk:daily")],
        [Btn(f"🗂 Total por persona: {c['max_items']}", cb="x:gk:max_items"), Btn(f"💾 Máx.: {str(c['max_gb']) + ' GB' if c['max_gb'] else '∞'}", cb="x:gk:max_gb")],
        [Btn(f"👥 Invitados a la vez: {c['max_guests']}", cb="x:gk:max_guests")],
        [Btn(f"🌐 Enlaces web: {_yn(c['web'])}", cb="x:gt:web"), Btn(f"🔎 Inline: {_yn(c['inline'])}", cb="x:gt:inline")],
        [Btn(f"🧹 Borrar al terminar: {_yn(c['purge'])}", cb="x:gt:purge")],
        BACK_G,
    ]
    return Screen(
        [
            H("⚙️ Límites del modo prueba"),
            P("Se aplican a cada invitado. Toca un botón para cambiar el valor."),
            Bullets(
                [
                    [b("A la vez: "), "descargas en curso simultáneas."],
                    [b("Por día: "), "envíos a TorBox cada 24 h."],
                    [b("Total por persona: "), "elementos que puede tener a la vez en la cuenta."],
                    [b("Máx.: "), "tamaño máximo por torrent (si pesa más, se quita solo)."],
                    [b("Enlaces web: "), "descargas de hosters; apagado por defecto porque consumen tu cuenta."],
                    [b("Borrar al terminar: "), "quita de tu cuenta lo que descargó el invitado."],
                ]
            ),
        ],
        kb,
    )


def people_screen() -> Screen:
    return Screen(
        [H("➕ Nueva invitación · 1/3"), P("¿Cuántas personas podrán usar este enlace?")],
        [[Btn(str(n), cb=f"x:gp:{n}") for n in PEOPLE], [Btn("✏️ Otro número", cb="x:gic")], BACK_G],
    )


def duration_screen(n: int) -> Screen:
    kb, row = [], []
    for s in DURATIONS:
        row.append(Btn(guests.dur_text(s), cb=f"x:gd:{n}:{s}"))
        if len(row) == 3:
            kb.append(row)
            row = []
    kb += [row, [Btn("✏️ Otra duración", cb=f"x:gdc:{n}")], BACK_G]
    return Screen([H("➕ Nueva invitación · 2/3"), P([b(f"{n} persona{'s' if n != 1 else ''}"), ". ¿Cuánto tiempo de acceso tendrá cada una ", b("desde que active el enlace"), "?"])], kb)


def valid_screen(n: int, s: int) -> Screen:
    kb = [[Btn(guests.dur_text(v) if v else "Sin caducidad", cb=f"x:gv:{n}:{s}:{v}") for v in VALID[:2]], [Btn(guests.dur_text(v) if v else "Sin caducidad", cb=f"x:gv:{n}:{s}:{v}") for v in VALID[2:]], BACK_G]
    return Screen([H("➕ Nueva invitación · 3/3"), P([b(f"{n} persona{'s' if n != 1 else ''}"), " · ", b(guests.dur_text(s)), " de acceso. ¿Hasta cuándo se puede activar el enlace?"])], kb)


def invite_card(code_: str, row, banner=None) -> Screen:
    url = guests.link_for(screens.BOT_USERNAME, code_)
    rows = [
        ("Personas", f"{row['uses']} de {row['max_uses']} han entrado"),
        ("Acceso por persona", guests.dur_text(row["duration_s"])),
        ("Enlace válido", "sin caducidad" if not row["redeem_until"] else _when(row["redeem_until"])),
        ("Estado", "❌ cancelada" if row["revoked"] else ("👥 agotada" if row["uses"] >= row["max_uses"] else "🟢 vigente")),
    ]
    blocks = [H("🎟 Invitación")]
    if banner:
        blocks.append(P(banner))
    blocks += [KV(rows), P("Envía este enlace a quien quieras (cada persona entra con su Telegram):"), P(code(url))]
    kb = [[Btn("📋 Copiar enlace", copy=url)] if len(url) <= 256 else [], [Btn("🚫 Cancelar invitación", cb=f"x:gir:{code_}", style="danger")] if not row["revoked"] else [], [Btn("🎟 Invitaciones", cb="x:gI")], BACK_G]
    return Screen(blocks, [r for r in kb if r])


def invites_screen(ctx: Ctx) -> Screen:
    rows = ctx.db.invites()
    kb = []
    for r in rows[:12]:
        state = "❌" if r["revoked"] else ("👥" if r["uses"] >= r["max_uses"] else "🟢")
        kb.append([Btn(f"{state} {r['uses']}/{r['max_uses']} · {guests.dur_text(r['duration_s'])} · {r['code'][:6]}", cb=f"x:gIv:{r['code']}")])
    kb.append([Btn("➕ Crear invitación", cb="x:gi", style="primary")])
    kb.append(BACK_G)
    return Screen([H("🎟 Invitaciones"), P("🟢 vigente · 👥 agotada · ❌ cancelada. Toca una para ver su enlace." if rows else i("Todavía no has creado ninguna."))], kb)


def guests_screen(ctx: Ctx) -> Screen:
    rows = ctx.db.guests()
    kb = []
    for g in rows[:12]:
        live = not g["revoked"] and g["expires_ts"] > time.time() and not g["ended"]
        kb.append([Btn(f"{'🟢' if live else '⚪'} {clip(g['name'] or g['user_id'], 22)} · {_when(g['expires_ts']) if live else 'terminó'}", cb=f"x:ggv:{g['user_id']}")])
    kb.append(BACK_G)
    return Screen([H("👥 Invitados"), P("🟢 con acceso · ⚪ terminado. Toca uno para gestionarlo." if rows else i("Aún no ha entrado nadie."))], kb)


def guest_screen(ctx: Ctx, uid: int, banner=None) -> Screen:
    g = ctx.db.guest_get(uid)
    if not g:
        return guests_screen(ctx)
    live = not g["revoked"] and g["expires_ts"] > time.time() and not g["ended"]
    claims = ctx.db.guest_claims(uid)
    rows = [
        ("Usuario", g["name"] or str(uid)),
        ("ID", str(uid)),
        ("Vía", f"invitación {g['invite_code']}" if g["invite_code"] else "modo abierto"),
        ("Estado", f"🟢 acceso {_when(g['expires_ts'])}" if live else ("🚫 revocado" if g["revoked"] else "⚪ terminado")),
        ("Envíos 24 h", str(ctx.db.guest_sent_today(uid))),
        ("Elementos", str(len(claims))),
    ]
    blocks = [H("👤 Invitado")]
    if banner:
        blocks.append(P(banner))
    blocks.append(KV(rows))
    kb = [
        [Btn("+1 h", cb=f"x:gge:{uid}:3600"), Btn("+1 día", cb=f"x:gge:{uid}:86400"), Btn("+7 días", cb=f"x:gge:{uid}:604800")],
        [Btn("🧹 Borrar sus archivos", cb=f"x:ggp:{uid}")],
    ]
    if live:
        kb.append([Btn("🚫 Revocar acceso", cb=f"x:ggr:{uid}", style="danger")])
    kb += [[Btn("👥 Invitados", cb="x:gg")], BACK_G]
    return Screen(blocks, kb)


# ----------------------------------------------------------------- callbacks
@router.callback_query(F.data == "x:g")
async def cb_main(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(cb, main_screen(ctx))


@router.callback_query(F.data == "x:go")
async def cb_open(cb: CallbackQuery, ctx: Ctx) -> None:
    now = guests.cfg(ctx)["open"]
    guests.set_cfg(ctx, "open", 0 if now else 1)
    await toast(cb, "Modo abierto " + ("apagado" if now else "activado"))
    await ctx.render.show(cb, main_screen(ctx))


@router.callback_query(F.data.regexp(r"^x:gk:\w+$"))
async def cb_cycle(cb: CallbackQuery, ctx: Ctx) -> None:
    key = cb.data.split(":")[2]
    if key not in guests.CHOICES:
        return await toast(cb)
    guests.cycle_cfg(ctx, key)
    await toast(cb)
    await ctx.render.show(cb, main_screen(ctx) if key == "open_s" else limits_screen(ctx))


@router.callback_query(F.data.regexp(r"^x:gt:\w+$"))
async def cb_toggle(cb: CallbackQuery, ctx: Ctx) -> None:
    key = cb.data.split(":")[2]
    if key not in ("web", "inline", "purge", "paused"):
        return await toast(cb)
    guests.set_cfg(ctx, key, 0 if guests.cfg(ctx)[key] else 1)
    await toast(cb)
    await ctx.render.show(cb, main_screen(ctx) if key == "paused" else limits_screen(ctx))


@router.callback_query(F.data == "x:gl")
async def cb_limits(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, limits_screen(ctx))


# --- asistente de invitación
@router.callback_query(F.data == "x:gi")
async def cb_new(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(cb, people_screen())


@router.callback_query(F.data == "x:gic")
async def cb_people_custom(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.expect(uid_of(cb), "admin:gpeople")
    await toast(cb)
    await ctx.render.show(cb, Screen([H("➕ Nueva invitación"), P("Escribe cuántas personas podrán usar el enlace (1 a 500).")], [[Btn("❌ Cancelar", cb="x:g")]]))


@router.callback_query(F.data.regexp(r"^x:gp:\d+$"))
async def cb_people(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, duration_screen(int(cb.data.split(":")[2])))


@router.callback_query(F.data.regexp(r"^x:gdc:\d+$"))
async def cb_dur_custom(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.expect(uid_of(cb), "admin:gdur", cb.data.split(":")[2])
    await toast(cb)
    await ctx.render.show(cb, Screen([H("➕ Nueva invitación"), P(["Escribe la duración del acceso, por ejemplo ", code("45m"), ", ", code("12h"), " o ", code("3d"), " (de 5 min a 90 días)."])], [[Btn("❌ Cancelar", cb="x:g")]]))


@router.callback_query(F.data.regexp(r"^x:gd:\d+:\d+$"))
async def cb_dur(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, n, s = cb.data.split(":")
    await toast(cb)
    await ctx.render.show(cb, valid_screen(int(n), int(s)))


@router.callback_query(F.data.regexp(r"^x:gv:\d+:\d+:\d+$"))
async def cb_create(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, n, s, v = cb.data.split(":")
    code_ = guests.create_invite(ctx, int(n), int(s), int(v))
    await toast(cb, "Invitación creada")
    await ctx.render.show(cb, invite_card(code_, ctx.db.invite_get(code_), "✅ Creada."))


@router.callback_query(F.data == "x:gI")
async def cb_invites(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, invites_screen(ctx))


@router.callback_query(F.data.regexp(r"^x:gIv:[\w-]+$"))
async def cb_invite(cb: CallbackQuery, ctx: Ctx) -> None:
    code_ = cb.data.split(":")[2]
    row = ctx.db.invite_get(code_)
    await toast(cb)
    await ctx.render.show(cb, invite_card(code_, row) if row else invites_screen(ctx))


@router.callback_query(F.data.regexp(r"^x:gir:[\w-]+$"))
async def cb_invite_revoke(cb: CallbackQuery, ctx: Ctx) -> None:
    code_ = cb.data.split(":")[2]
    ctx.db.invite_revoke(code_)
    await toast(cb, "Invitación cancelada")
    row = ctx.db.invite_get(code_)
    await ctx.render.show(cb, invite_card(code_, row) if row else invites_screen(ctx))


# --- invitados
@router.callback_query(F.data == "x:gg")
async def cb_guests(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, guests_screen(ctx))


@router.callback_query(F.data.regexp(r"^x:ggv:\d+$"))
async def cb_guest(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, guest_screen(ctx, int(cb.data.split(":")[2])))


@router.callback_query(F.data.regexp(r"^x:gge:\d+:\d+$"))
async def cb_extend(cb: CallbackQuery, ctx: Ctx) -> None:
    _, _, uid, secs = cb.data.split(":")
    guests.extend(ctx, int(uid), int(secs))
    await toast(cb, "Ampliado")
    await ctx.render.show(cb, guest_screen(ctx, int(uid), "⏱ Tiempo ampliado."))


@router.callback_query(F.data.regexp(r"^x:ggr:\d+$"))
async def cb_revoke(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = int(cb.data.split(":")[2])
    await toast(cb, "Revocando…")
    n = await guests.end_guest(ctx, uid, revoked=True)
    await ctx.render.show(cb, guest_screen(ctx, uid, f"🚫 Acceso revocado. Archivos borrados de tu cuenta: {n}."))


@router.callback_query(F.data.regexp(r"^x:ggp:\d+$"))
async def cb_purge(cb: CallbackQuery, ctx: Ctx) -> None:
    uid = int(cb.data.split(":")[2])
    await toast(cb, "Borrando…")
    n = await guests.purge_items(ctx, uid)
    await ctx.render.show(cb, guest_screen(ctx, uid, f"🧹 Borrados de tu cuenta: {n}."))


# --------------------------------------------------------------- texto libre
async def handle_input(ctx: Ctx, message: Message, kind: str, payload: str, text: str) -> None:
    uid = uid_of(message)
    chat = message.chat.id
    if kind == "admin:gpeople":
        if not text.strip().isdigit() or not 1 <= int(text) <= 500:
            return await ctx.render.send(chat, screens.error("Escribe un número entre 1 y 500."))
        ctx.state.clear(uid)
        return await ctx.render.send(chat, duration_screen(int(text)))
    if kind == "admin:gdur":
        secs = guests.parse_duration(text)
        if not secs:
            return await ctx.render.send(chat, screens.error("No entendí la duración. Ejemplos: 45m, 12h, 3d (de 5 min a 90 días)."))
        ctx.state.clear(uid)
        return await ctx.render.send(chat, valid_screen(int(payload), secs))
    ctx.state.clear(uid)
