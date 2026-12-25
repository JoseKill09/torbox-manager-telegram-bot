"""Panel de administrador (solo OWNER_ID): estadísticas, buscadores, avisos y difusión."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from urllib.parse import urlparse

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command, CommandObject, Filter
from aiogram.types import CallbackQuery, Message

from .. import __version__, screens
from ..context import Ctx
from ..ui.blocks import Btn, Bullets, Footer, H, KV, P, Screen, Table, b, code, i
from ..search.providers import split_urls
from ..util import clip, human_eta, mask_key
from .common import toast, uid_of

log = logging.getLogger(__name__)


class OwnerOnly(Filter):
    async def __call__(self, event, ctx: Ctx) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and ctx.is_admin(user.id))


router = Router(name="admin")
router.message.filter(F.chat.type == "private", OwnerOnly())
router.callback_query.filter(F.message.chat.type == "private", OwnerOnly())

BACK = [Btn("⬅️ Admin", cb="x:home"), screens.HOME_BTN]


# ------------------------------------------------------------------- pantallas
def admin_home(ctx: Ctx) -> Screen:
    c = ctx.db.user_counts()
    rich = "no soportado (modo clásico)" if not ctx.render.rich_ok else ("activado" if ctx.render.rich_enabled() else "apagado")
    rows = [
        ("Usuarios", f"{c['total']} ({c['blocked']} bloquearon el bot)"),
        ("Con TorBox conectado", str(c["with_key"])),
        ("Mensajes sin responder", str(ctx.db.feedback_counts()["unanswered"])),
        ("Buscadores activos", ", ".join(ctx.engine.label(n) for n in ctx.engine.available()) or "ninguno"),
        ("Rich Messages", rich),
        ("Versión / en marcha", f"{__version__} · {human_eta(time.time() - ctx.started)}"),
    ]
    kb = [
        [Btn("📡 Buscadores", cb="x:prov", style="primary"), Btn("🩺 Probar todos", cb="x:diag")],
        [Btn("🧪 Modo prueba (invitados)", cb="x:g", style="primary")],
        [Btn(f"💬 Mensajes ({ctx.db.feedback_counts()['unanswered']})", cb="x:fb"), Btn("📢 Difundir", cb="x:postinfo")],
        [Btn(f"✨ Rich: {'ON' if ctx.render.rich_enabled() else 'OFF'}", cb="x:rich")],
        [screens.HOME_BTN],
    ]
    return Screen([H("🛠 Administración"), KV(rows)], kb)


KIND_NAME = {"builtin": "Integrado", "torznab": "Torznab / Jackett", "url": "URL genérica"}


def providers_screen(ctx: Ctx) -> Screen:
    kb, row = [], []
    for sp in ctx.engine.specs():
        on = ctx.engine.globally_enabled(sp.name)
        row.append(Btn(f"{'🟢' if on else '⚪'} {'🧩 ' if sp.custom else ''}{sp.label}", cb=f"x:pv:{sp.name}"))
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append([Btn("➕ Añadir buscador", cb="x:add", style="primary"), Btn("🩺 Probar todos", cb="x:diag")])
    gone = ctx.engine.removed_builtins()
    if gone:
        kb.append([Btn(f"♻️ Restaurar {len(gone)} de fábrica eliminados", cb="x:prest")])
    kb.append(BACK)
    return Screen(
        [
            H("📡 Buscadores"),
            P("🟢 activo · ⚪ apagado · 🧩 añadido por ti. Los usuarios solo pueden usar los que estén activos aquí. Toca uno para configurarlo."),
            Bullets(
                [
                    [b("Integrados: "), "vienen listos; puedes apagarlos o cambiar su URL (espejo) si su web está bloqueada."],
                    [b("Torznab / Jackett: "), "añade tu propio indexador con URL y API key."],
                    [b("URL genérica: "), "cualquier web que devuelva JSON, RSS o una página con enlaces magnet."],
                    [b("Eliminar: "), "entra en un buscador y pulsa 🗑 (los de fábrica se pueden restaurar)."],
                ]
            ),
            P(["Atajo: ", code("/addsource Nombre https://sitio.com/buscar?q={q}"), " lo añade y lo prueba al momento."]),
        ],
        kb,
    )


def provider_screen(ctx: Ctx, name: str, banner=None) -> Screen:
    sp = ctx.engine.spec(name)
    if sp is None:
        return providers_screen(ctx)
    cfg = ctx.engine.provider_config(name)
    on = ctx.engine.globally_enabled(name)
    h = ctx.engine.health(name)
    cls = sp.cls
    rows = [("Tipo", KIND_NAME[sp.kind]), ("Estado", "🟢 activo" if on else "⚪ apagado")]
    if sp.custom:
        rows.append(("URL", clip(cfg["url"], 80) or "—"))
        if sp.kind == "torznab" or "{key}" in cfg["url"]:
            rows.append(("API key", mask_key(cfg["key"]) if cfg["key"] else "—"))
    else:
        rows.append(("Web", cls.site or "—"))
        rows.append(("URL", (clip(cfg["url"], 80) + " (tuya, primero)") if cfg["url"] else f"{cls.default_url} (de fábrica)"))
        if cls.MIRRORS:
            rows.append(("Espejos de respaldo", f"{len(cls.MIRRORS)} (se prueban solos si la web principal falla)"))
        if cls.experimental:
            rows.append(("Nota", "experimental: es el buscador propio de TorBox. Si no conecta, tu red/DNS bloquea su dirección (revisa AdGuard); apágalo o elimínalo"))
    if h.last_ok or h.last_error:
        rows.append(("Última prueba", f"🟢 OK ({h.last_ms} ms)" if not h.last_error else f"🔴 {clip(h.last_error, 50)}"))
    blocks = [H(f"{'🧩' if sp.custom else '📡'} {sp.label}"), KV(rows)]
    if banner:
        blocks.append(P(banner))
    if sp.kind == "url":
        blocks.append(P(i("La URL debe contener {q} donde va el texto buscado (y {key} si necesita API key).")))
    kb = [
        [Btn(("⏻ Apagar" if on else "⏻ Activar"), cb=f"x:pt:{name}", style="danger" if on else "success"), Btn("🧪 Probar", cb=f"x:ptest:{name}", style="primary")],
        [Btn("🌐 Cambiar URL" if sp.custom else "🌐 Cambiar URL / espejo", cb=f"x:pu:{name}")],
    ]
    if sp.custom and (sp.kind == "torznab" or "{key}" in cfg["url"]):
        kb[-1].append(Btn("🔑 API key", cb=f"x:pk:{name}"))
    if not sp.custom and cfg["url"]:
        kb.append([Btn("↩️ Volver a la URL de fábrica", cb=f"x:pr:{name}")])
    kb.append([Btn("🗑 Eliminar", cb=f"x:pdel:{name}", style="danger")])
    kb.append([Btn("⬅️ Buscadores", cb="x:prov"), screens.HOME_BTN])
    return Screen(blocks, kb)


def diag_screen(statuses) -> Screen:
    rows = []
    for s in statuses:
        if s.ok:
            rows.append([s.label or s.name, "🟢 OK", str(s.count), f"{s.ms} ms"])
        else:
            rows.append([s.label or s.name, "🔴 Falla", "—", clip(s.error or "sin respuesta", 40)])
    blocks = [H("🩺 Estado de los buscadores"), Table(["Buscador", "Estado", "Resultados", "Detalle"], rows or [["—", "—", "—", "—"]], "Búsqueda de prueba: «ubuntu»")]
    if any(not s.ok for s in statuses):
        blocks.append(P(i("Un buscador que falla no afecta a los demás. Si falla siempre, puede que su web esté caída o bloqueada en tu red.")))
    return Screen(blocks, [[Btn("🔄 Repetir", cb="x:diag")], BACK])


# -------------------------------------------------------------------- comandos
@router.message(Command("admin"))
@router.message(Command("stats"))
async def cmd_admin(message: Message, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(message))
    await ctx.render.send(message.chat.id, admin_home(ctx))


@router.callback_query(F.data == "x:home")
async def cb_home(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(cb, admin_home(ctx))


@router.callback_query(F.data == "x:diag")
async def cb_diag(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb, "Probando…")
    await ctx.render.show(cb, Screen([H("🩺 Probando buscadores…"), P(i("Tarda unos segundos."))]))
    await ctx.render.show(cb, diag_screen(await ctx.engine.diagnose("ubuntu")))


@router.callback_query(F.data == "x:prov")
async def cb_prov(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(cb, providers_screen(ctx))


def _name(cb: CallbackQuery, ctx: Ctx):
    name = cb.data.split(":")[2]
    return name if ctx.engine.spec(name) else None


@router.callback_query(F.data.startswith("x:pv:"))
async def cb_prov_open(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    await toast(cb)
    ctx.state.clear(uid_of(cb))
    await ctx.render.show(cb, provider_screen(ctx, name) if name else providers_screen(ctx))


@router.callback_query(F.data.startswith("x:pt:"))
async def cb_prov_toggle(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    if not name:
        return await toast(cb)
    ctx.engine.set_enabled(name, not ctx.engine.globally_enabled(name))
    await toast(cb, "Guardado")
    await ctx.render.show(cb, provider_screen(ctx, name))


@router.callback_query(F.data.startswith("x:ptest:"))
async def cb_prov_test(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    if not name:
        return await toast(cb)
    await toast(cb, "Probando…")
    st = await ctx.engine.test(name)
    banner = f"🟢 Funciona: {st.count} resultados en {st.ms} ms" if st.ok else f"🔴 Falla: {st.error}"
    await ctx.render.show(cb, provider_screen(ctx, name, banner))


@router.callback_query(F.data.startswith("x:pu:") | F.data.startswith("x:pk:"))
async def cb_prov_input(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    if not name:
        return await toast(cb)
    sp = ctx.engine.spec(name)
    kind = "url" if cb.data.startswith("x:pu:") else "key"
    ctx.state.expect(uid_of(cb), f"admin:{kind}", name)
    await toast(cb)
    if kind == "url":
        hint = "Envía la nueva URL" + (" (con {q} donde va la búsqueda)." if sp.kind == "url" else ".")
        if not sp.custom:
            hint += " Puedes enviar varias separadas por espacio o salto de línea: se prueban en orden y, si todas fallan, se usan las de fábrica y sus espejos."
    else:
        hint = "Envía la API key (borraré tu mensaje)."
    await ctx.render.show(cb, Screen([H(f"⚙️ {sp.label}"), P(hint)], [[Btn("❌ Cancelar", cb=f"x:pv:{name}")]]))


@router.callback_query(F.data.startswith("x:pr:"))
async def cb_prov_reset(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    if name:
        ctx.engine.set_url(name, None)
    await toast(cb, "URL de fábrica")
    await ctx.render.show(cb, provider_screen(ctx, name) if name else providers_screen(ctx))


@router.callback_query(F.data.startswith("x:pdel:"))
async def cb_prov_del_ask(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    sp = ctx.engine.spec(name) if name else None
    await toast(cb)
    if not sp:
        return await ctx.render.show(cb, providers_screen(ctx))
    await ctx.render.show(
        cb,
        Screen(
            [H(f"🗑 ¿Eliminar «{sp.label}»?"), P("Se borra su configuración, incluida la API key." if sp.custom else "Dejará de aparecer y de usarse. Podrás restaurarlo desde la lista de buscadores.")],
            [[Btn("🗑 Sí, eliminar", cb=f"x:pdelok:{name}", style="danger"), Btn("Cancelar", cb=f"x:pv:{name}")]],
        ),
    )


@router.callback_query(F.data.startswith("x:pdelok:"))
async def cb_prov_del(cb: CallbackQuery, ctx: Ctx) -> None:
    name = _name(cb, ctx)
    sp = ctx.engine.spec(name) if name else None
    if sp and sp.custom:
        ctx.engine.remove_custom(name)
    elif sp:
        ctx.engine.remove_builtin(name)
    await toast(cb, "Eliminado")
    await ctx.render.show(cb, providers_screen(ctx))


@router.callback_query(F.data == "x:prest")
async def cb_prov_restore(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.engine.restore_builtins()
    await toast(cb, "Restaurados")
    await ctx.render.show(cb, providers_screen(ctx))


@router.message(Command("addsource"))
async def cmd_addsource(message: Message, command: CommandObject, ctx: Ctx) -> None:
    """/addsource Nombre https://sitio/buscar?q={q}   (añade una URL genérica y la prueba)"""
    parts = (command.args or "").rsplit(None, 1)
    if len(parts) != 2 or not _valid_url(parts[1], need_q=True) or len(parts[0].strip()) < 2:
        return await ctx.render.send(message.chat.id, screens.error("Uso: /addsource Nombre https://sitio.com/buscar?q={q}  (la URL debe llevar {q} donde va el texto)."))
    await _finish_add(ctx, message.chat.id, {"k": "url", "n": " ".join(parts[0].split())[:30], "u": parts[1]}, "")


# --- añadir un buscador propio ------------------------------------------------
@router.callback_query(F.data == "x:add")
async def cb_add(cb: CallbackQuery, ctx: Ctx) -> None:
    ctx.state.clear(uid_of(cb))
    await toast(cb)
    await ctx.render.show(
        cb,
        Screen(
            [
                H("➕ Añadir buscador"),
                P("¿Qué tipo de buscador quieres añadir?"),
                Bullets(
                    [
                        [b("Torznab / Jackett: "), "tu propio indexador. Necesitas la URL Torznab y su API key."],
                        [b("URL genérica: "), "una web con API, RSS o magnets en HTML, por ejemplo ", code("https://sitio.com/api?q={q}"), "."],
                    ]
                ),
            ],
            [[Btn("🧩 Torznab / Jackett", cb="x:addt:torznab", style="primary"), Btn("🔗 URL genérica", cb="x:addt:url")], [Btn("⬅️ Buscadores", cb="x:prov")]],
        ),
    )


@router.callback_query(F.data.startswith("x:addt:"))
async def cb_add_kind(cb: CallbackQuery, ctx: Ctx) -> None:
    kind = cb.data.split(":")[2]
    if kind not in ("torznab", "url"):
        return await toast(cb)
    ctx.state.expect(uid_of(cb), "admin:addname", kind)
    await toast(cb)
    await ctx.render.show(cb, Screen([H(f"➕ {KIND_NAME[kind]}"), P("Escribe un nombre corto para este buscador (por ejemplo «Mi Jackett»).")], [[Btn("❌ Cancelar", cb="x:prov")]]))


def _valid_url(text: str, need_q: bool) -> bool:
    p = urlparse(text)
    if p.scheme not in ("http", "https") or not p.netloc or " " in text:
        return False
    return "{q}" in text if need_q else True


async def _finish_add(ctx: Ctx, chat_id: int, data: dict, key: str) -> None:
    pid = ctx.engine.add_custom(data["k"], data["n"], data["u"], key)
    st = await ctx.engine.test(pid)
    banner = f"🟢 Añadido y funciona: {st.count} resultados en {st.ms} ms." if st.ok else f"🟡 Añadido, pero la prueba falló: {st.error}. Revisa la URL o la API key."
    await ctx.render.send(chat_id, provider_screen(ctx, pid, banner))


@router.callback_query(F.data == "x:addnokey")
async def cb_add_nokey(cb: CallbackQuery, ctx: Ctx) -> None:
    pending = ctx.state.pending(uid_of(cb))
    if not pending or pending[0] != "admin:addkey":
        return await toast(cb, "Ya no hay nada pendiente.", alert=True)
    ctx.state.clear(uid_of(cb))
    await toast(cb, "Probando…")
    await _finish_add(ctx, cb.message.chat.id, json.loads(pending[1]), "")


async def handle_input(ctx: Ctx, message: Message, kind: str, payload: str, text: str) -> None:
    uid = uid_of(message)
    chat = message.chat.id
    cancel = [[Btn("❌ Cancelar", cb="x:prov")]]
    if kind == "admin:addname":
        name = " ".join(text.split())[:30]
        if len(name) < 2:
            return await ctx.render.send(chat, screens.error("Escribe un nombre de al menos 2 letras."))
        ctx.state.expect(uid, "admin:addurl", json.dumps({"k": payload, "n": name}))
        if payload == "torznab":
            msg = ["Envía la URL Torznab. Ejemplo de Jackett (todos los indexadores):", ]
            ex = "http://192.168.1.50:9117/api/v2.0/indexers/all/results/torznab/"
        else:
            msg = ["Envía la URL de búsqueda con ", code("{q}"), " donde va el texto. Si necesita clave, usa ", code("{key}"), ". Ejemplo:"]
            ex = "https://sitio.com/api/search?q={q}"
        return await ctx.render.send(chat, Screen([H(f"➕ {name}"), P(msg), Table(["Ejemplo"], [[ex]])], cancel))
    if kind == "admin:addurl":
        data = json.loads(payload)
        if not _valid_url(text, need_q=data["k"] == "url"):
            hint = "La URL debe empezar por http:// o https://" + (" y contener {q}." if data["k"] == "url" else ".")
            return await ctx.render.send(chat, screens.error(hint))
        data["u"] = text.strip()
        if data["k"] == "torznab" or "{key}" in text:
            ctx.state.expect(uid, "admin:addkey", json.dumps(data))
            kb = [[Btn("Sin API key", cb="x:addnokey")]] + cancel if data["k"] == "url" else cancel
            return await ctx.render.send(chat, Screen([H(f"➕ {data['n']}"), P("Envía la API key (borraré tu mensaje).")], kb))
        ctx.state.clear(uid)
        return await _finish_add(ctx, chat, data, "")
    if kind == "admin:addkey":
        try:
            await message.delete()
        except Exception:
            pass
        ctx.state.clear(uid)
        return await _finish_add(ctx, chat, json.loads(payload), text.strip())

    name = payload
    sp = ctx.engine.spec(name)
    if sp is None:
        ctx.state.clear(uid)
        return
    if kind == "admin:url":
        urls = [text.strip()] if sp.custom else split_urls(text)
        if not urls or not all(_valid_url(u, need_q=sp.kind == "url") for u in urls):
            return await ctx.render.send(chat, screens.error("URL no válida. Debe empezar por http:// o https://" + (" y contener {q}." if sp.kind == "url" else ".")))
        ctx.engine.set_url(name, " ".join(urls))
    elif kind == "admin:key":
        try:
            await message.delete()
        except Exception:
            pass
        ctx.engine.update_custom(name, key=text.strip())
    ctx.state.clear(uid)
    await ctx.render.send(chat, provider_screen(ctx, name))


@router.callback_query(F.data == "x:rich")
async def cb_rich(cb: CallbackQuery, ctx: Ctx) -> None:
    now_on = ctx.render.rich_enabled()
    ctx.db.set_setting("rich", "0" if now_on else "1")
    if not now_on:
        ctx.render.rich_ok = True  # volver a intentarlo
    await toast(cb, "Rich Messages " + ("apagados" if now_on else "activados"))
    await ctx.render.show(cb, admin_home(ctx))


# ------------------------------------------------------------------ difusiones
async def broadcast(ctx: Ctx, user_ids: list[int], screen: Screen) -> tuple[int, int]:
    sent = failed = 0
    for uid in user_ids:
        try:
            await ctx.render.send(uid, screen)
            sent += 1
        except TelegramForbiddenError:
            ctx.db.mark_blocked(uid)
            failed += 1
        except Exception as exc:
            log.warning("Un mensaje de la difusión no se pudo entregar: %s", exc)
            failed += 1
        await asyncio.sleep(0.06)  # ~16 mensajes/s, por debajo del límite de Telegram
    return sent, failed


@router.callback_query(F.data == "x:postinfo")
async def cb_post_info(cb: CallbackQuery, ctx: Ctx) -> None:
    await toast(cb)
    await ctx.render.show(cb, Screen([H("📢 Difundir un mensaje"), P("Escribe /post seguido del texto. Te enseñaré una vista previa antes de enviarlo a todos.")], [BACK]))


@router.message(Command("post"))
async def cmd_post(message: Message, command: CommandObject, ctx: Ctx) -> None:
    text = (command.args or "").strip()
    if not text:
        return await ctx.render.send(message.chat.id, screens.error("Uso: /post <mensaje>"))
    ctx.admin_pending[uid_of(message)] = text[:3500]
    n = len(ctx.db.all_user_ids())
    await ctx.render.send(
        message.chat.id,
        Screen(
            [H("📢 Vista previa"), P(text[:3500]), Footer(f"Se enviará a {n} usuarios.")],
            [[Btn(f"✅ Enviar a {n}", cb="x:postok", style="success"), Btn("Cancelar", cb="x:home")]],
        ),
    )


@router.callback_query(F.data == "x:postok")
async def cb_post_send(cb: CallbackQuery, ctx: Ctx) -> None:
    text = ctx.admin_pending.pop(uid_of(cb), None)
    if not text:
        return await toast(cb, "No hay ningún mensaje pendiente.", alert=True)
    await toast(cb, "Enviando…")
    sent, failed = await broadcast(ctx, ctx.db.all_user_ids(), Screen([P(text)], [[screens.HOME_BTN]]))
    await ctx.render.show(cb, Screen([H("📢 Difusión terminada"), KV([("Enviados", str(sent)), ("Fallidos", str(failed))])], [BACK]))
