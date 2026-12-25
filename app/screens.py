"""Todas las pantallas del bot como funciones puras (datos -> Screen). Sin red ni base de datos.

Convención de callback_data (máx. 64 bytes):
  m:home|search|dl|acc|set|help        menú principal
  s:go|pg|flt|rf|t:<sid>:...           resultados de búsqueda
  d:l|i|lk|f|fl|del|delok|ra|rs|u      descargas de TorBox
  a:key|rm|rmok                        cuenta / clave
  p:t|o|v|src                          ajustes (o = abrir desplegable, v = elegir valor)
  x:...                                panel de administrador
"""
from __future__ import annotations

import math
from typing import Optional

from . import config
from .prefs import PREF_MENU
from .search.engine import apply_filters
from .search.models import Result, has_spanish
from .state import SearchSession
from .torbox import PLAN_NAMES, torrent_status
from .ui.blocks import (
    Bullets,
    Btn,
    Details,
    Footer,
    H,
    KV,
    Table,
    P,
    Quote,
    Screen,
    b,
    code,
    i,
    link,
)
from .util import ago_iso, clip, days_left, human_eta, human_size, human_speed, mask_key, progress_bar

BOT_USERNAME = "este_bot"  # se rellena al arrancar con el @ real del bot
OFFICIAL_BOT = "@torboxapp_command_bot"
OFFICIAL_URL = "https://t.me/torboxapp_command_bot"
SUPPORT_URL = "https://support.torbox.app"
UNOFFICIAL_SHORT = ["⚠️ Bot no oficial: cubre lo que el oficial no tiene · oficial: ", link(OFFICIAL_BOT, OFFICIAL_URL)]
UNOFFICIAL_LONG = [
    b("Este bot NO es oficial. "),
    "Lo ha creado un usuario de TorBox para cubrir las funciones que el bot oficial (",
    link(OFFICIAL_BOT, OFFICIAL_URL),
    ") no tiene. No tiene ninguna relación con TorBox ni con su equipo.",
]
HOME_BTN = Btn("🏠 Menú", cb="m:home")
RICH_NOTICE = (
    "👋 <b>¡Hola!</b> Este bot usa mensajes enriquecidos (Rich Messages).\n\n"
    "👉 <b>Si el mensaje de abajo no se ve</b> (aparece vacío, roto o no llega) porque tu app de Telegram aún no los admite, "
    "pulsa /simple y los desactivaré para ti: verás todo en formato clásico.\n"
    "Podrás volver a activarlos cuando quieras con /rich."
)


# ------------------------------------------------------------------ genéricas
def notice(title: str, text, *, back: bool = True, extra: Optional[list] = None) -> Screen:
    kb = list(extra or [])
    if back:
        kb.append([HOME_BTN])
    return Screen([H(title), P(text)], kb)


def error(text) -> Screen:
    return notice("⚠️ Ups", text)


def searching(query: str) -> Screen:
    return Screen([H(["🔎 Buscando ", b(clip(query, 60)), "…"]), P(i("Consultando varios buscadores a la vez."))])


# ----------------------------------------------------------------------- inicio
def home(info: Optional[dict], is_admin: bool = False, guest_left: Optional[int] = None) -> Screen:
    if guest_left is not None:
        status = ["🧪 Modo prueba · te quedan ", b(_left(guest_left))]
    elif info:
        plan = PLAN_NAMES.get(int(info.get("plan") or 0), "—")
        left = days_left(info.get("premium_expires_at"))
        status = ["🟢 TorBox conectado · Plan ", b(plan)]
        if left is not None and int(info.get("plan") or 0) > 0:
            status += [f" · {left} días" if left >= 0 else " · caducado"]
    elif info is False:
        status = ["🟡 TorBox conectado, pero no pude consultar tu cuenta ahora mismo"]
    else:
        status = ["🔴 TorBox sin conectar. Pulsa ", b("Conectar TorBox"), " para empezar."]
    blocks = [
        H("🧲 TorBox Bot"),
        P(status),
        P(["Escribe lo que quieras buscar, pega un ", b("magnet"), ", un enlace o envíame un ", b(".torrent"), "."]),
        Footer(UNOFFICIAL_SHORT),
    ]
    kb: list = []
    if info is None and guest_left is None:
        kb.append([Btn("🔑 Conectar TorBox", cb="a:key", style="success")])
    kb.append([Btn("🔍 Buscar", cb="m:search", style="primary"), Btn("📥 Descargas", cb="m:dl")])
    kb.append([Btn("👤 Cuenta", cb="m:acc"), Btn("⚙️ Ajustes", cb="m:set")])
    kb.append([Btn("❓ Ayuda", cb="m:help"), Btn("💬 Contacto", cb="m:fb")])
    last = [Btn("ℹ️ Acerca de", cb="m:about")]
    if is_admin:
        last.append(Btn("🛠 Admin", cb="x:home"))
    kb.append(last)
    return Screen(blocks, kb)


def help_screen() -> Screen:
    return Screen(
        [
            H("❓ Cómo se usa"),
            Bullets(
                [
                    [b("Buscar: "), "escribe el nombre (por ejemplo ", code("ubuntu 24.04 desktop"), ") y toca el botón de un resultado para enviarlo a TorBox."],
                    [b("⚡ En caché: "), "si el archivo ya está en caché, se añade al instante a tu cuenta y puedes descargarlo ya, sin esperar."],
                    [b("Magnet o .torrent: "), "pégalo o envíalo y se añade solo."],
                    [b("Enlaces web: "), "pega un enlace (o usa ", code("/link url"), ") y TorBox lo descarga por ti."],
                    [b("Inline: "), "escribe ", code("@" + BOT_USERNAME + " nombre"), " en cualquier chat para sacar el enlace de un archivo tuyo."],
                    [b("Avisos: "), "te escribo cuando termine lo que enviaste."],
                    [b("Descargas: "), "mira el progreso, saca el enlace, pausa o borra."],
                ]
            ),
            Details(
                "Enlaces web compatibles",
                [
                    "Pega cualquier enlace de descarga (o usa /link url) y TorBox lo descarga por ti si el sitio es compatible.",
                    "Son sitios de alojamiento de archivos (hosters) y algunas webs de vídeo; TorBox va añadiendo más. Entre ellos: SwissTransfer, Send, Pillowcase, TurboBit, Bunkr y YouTube.",
                    "Pulsa «Ver lista completa» para consultar la lista actual en TorBox.",
                ],
            ),
            Details("Atajos", ["/buscar texto · /descargas · /link url · /cuenta · /ajustes · /contacto · /acerca · /ayuda · /simple (si no ves los mensajes) · /rich"]),
            Footer(["Este bot solo busca y envía a TorBox: no descarga nada en el servidor. ", *UNOFFICIAL_SHORT]),
        ],
        [[Btn("🔍 Buscar", cb="m:search", style="primary"), Btn("🌐 Ver lista completa", cb="m:hosters")], [Btn("💬 Contacto", cb="m:fb"), Btn("ℹ️ Acerca de", cb="m:about")], [HOME_BTN]],
    )


def hosters_screen(names: Optional[list]) -> Screen:
    if not names:
        return Screen(
            [H("🌐 Enlaces web compatibles"), P(["No pude consultar la lista ahora mismo. Inténtalo en unos minutos o míralo en ", link("torbox.app", "https://torbox.app"), "."])],
            [[Btn("🔄 Reintentar", cb="m:hosters")], [Btn("⬅️ Ayuda", cb="m:help"), HOME_BTN]],
        )
    shown, total = [], 0
    for n in names:
        if total + len(n) > 3000:
            break
        shown.append(n)
        total += len(n) + 3
    extra = len(names) - len(shown)
    lines = [" · ".join(shown) + (f" … y {extra} más" if extra > 0 else "")]
    return Screen(
        [H("🌐 Enlaces web compatibles"), P(f"TorBox admite ahora mismo {len(names)} sitios para descargar enlaces web."), Details("Ver la lista", lines), Footer("Pega el enlace en el chat (o usa /link) y lo envío a TorBox.")],
        [[Btn("⬅️ Ayuda", cb="m:help"), HOME_BTN]],
    )


def ask_search() -> Screen:
    return Screen([H("🔍 ¿Qué quieres buscar?"), P("Escribe el título (puedes añadir año, temporada o calidad).")], [[Btn("❌ Cancelar", cb="m:home")]])


# ------------------------------------------------------------------ clave API
def ask_key() -> Screen:
    return Screen(
        [
            H("🔑 Conectar TorBox"),
            Bullets(
                [
                    ["Abre ", link("torbox.app/settings", "https://torbox.app/settings"), " e inicia sesión."],
                    ["Copia tu ", b("API Key"), " (sección «API»)."],
                    ["Pégala aquí. La borro del chat y la guardo cifrada."],
                ]
            ),
            Quote(["Bot no oficial: tu clave se guarda cifrada en el servidor de quien aloja este bot. Si prefieres no compartirla, usa el oficial ", link(OFFICIAL_BOT, OFFICIAL_URL), "."]),
            Footer("Cada usuario usa su propia cuenta de TorBox."),
        ],
        [[Btn("🌐 Abrir TorBox", url="https://torbox.app/settings")], [Btn("ℹ️ Acerca de", cb="m:about"), Btn("❌ Cancelar", cb="m:home")]],
    )


def key_saved(info: dict) -> Screen:
    plan = PLAN_NAMES.get(int(info.get("plan") or 0), "—")
    return Screen(
        [H("✅ TorBox conectado"), P(["Cuenta con plan ", b(plan), ". Ya puedes buscar y enviar torrents."])],
        [[Btn("🔍 Buscar", cb="m:search", style="primary")], [HOME_BTN]],
    )


def key_invalid(text: str) -> Screen:
    return Screen([H("❌ No pude conectar"), P(text), P("Revisa que hayas copiado la clave completa y envíala de nuevo.")], [[Btn("🔑 Reintentar", cb="a:key")], [HOME_BTN]])


def need_key(trial: Optional[str] = None, expired: bool = False) -> Screen:
    """trial = texto de duración si el usuario puede activar una prueba gratuita (modo abierto)."""
    if expired:
        blocks = [H("⌛ Tu prueba ha terminado"), P("Para seguir usando el bot conecta tu propia API Key de TorBox: sin ella no puedo buscar ni enviar nada.")]
    else:
        blocks = [H("🔑 Primero conecta TorBox"), P("Este bot solo funciona con tu cuenta de TorBox: sin tu API Key no puedo buscar ni enviar nada."), P("Conectarla solo lleva un minuto.")]
    kb = [[Btn("🔑 Conectar TorBox", cb="a:key", style="success")]]
    if trial and not expired:
        blocks.append(Quote(["¿Quieres probarlo antes? Puedes usar el bot con la cuenta del administrador durante ", b(trial), "."]))
        kb.append([Btn(f"🧪 Probar {trial} gratis", cb="g:try", style="primary")])
    kb.append([HOME_BTN])
    return Screen(blocks, kb)


# --------------------------------------------------------------- modo prueba (invitados)
def _left(seconds: int) -> str:
    from .guests import dur_text

    if seconds < 60:
        return "menos de 1 min"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"
    return f"{seconds // 86400} d {seconds % 86400 // 3600} h" if seconds % 86400 >= 3600 else dur_text(seconds - seconds % 86400)


def guest_welcome(left_s: int, c: dict) -> Screen:
    gb = f"{c['max_gb']} GB por torrent" if c["max_gb"] else "sin límite de tamaño"
    return Screen(
        [
            H("🧪 Modo prueba activado"),
            P(["Puedes usar el bot con la cuenta de TorBox del administrador durante ", b(_left(left_s)), "."]),
            Bullets(
                [
                    [b("Privado: "), "solo tú ves lo que añadas; nadie más puede ver tus archivos."],
                    [b("Límites: "), f"{c['max_active']} descargas a la vez, {c['daily']} envíos al día, {gb}."],
                    [b("Al terminar: "), "lo que hayas descargado se borra de la cuenta. Guarda tus archivos antes."],
                    [b("Para siempre: "), "conecta tu propia API Key de TorBox cuando quieras."],
                ]
            ),
            Footer(UNOFFICIAL_SHORT),
        ],
        [[Btn("🔍 Buscar", cb="m:search", style="primary"), Btn("📥 Descargas", cb="m:dl")], [Btn("🔑 Usar mi propia cuenta", cb="a:key"), Btn("❓ Ayuda", cb="m:help")]],
    )


GUEST_DENIED = {
    "own_key": ("ℹ️ Ya tienes tu cuenta", "Ya has conectado tu propia API Key de TorBox, no necesitas el acceso de prueba."),
    "already": ("ℹ️ Ya tienes acceso", "Tu acceso de prueba sigue activo."),
    "used_before": ("⌛ Ya usaste tu prueba", "Cada persona puede usar el modo prueba una sola vez. Para seguir, conecta tu propia API Key de TorBox."),
    "bad": ("❌ Invitación no válida", "Ese enlace no existe. Pide uno nuevo al administrador."),
    "revoked": ("❌ Invitación cancelada", "El administrador ha cancelado ese enlace."),
    "expired_link": ("⌛ Invitación caducada", "Ese enlace ya no se puede usar. Pide uno nuevo al administrador."),
    "used_up": ("👥 Invitación agotada", "Ese enlace ya lo han usado todas las personas permitidas. Pide uno nuevo al administrador."),
    "paused": ("⏸ Modo prueba en pausa", "El administrador ha pausado los accesos de prueba por ahora."),
    "full": ("👥 Sin plazas", "Ahora mismo no quedan plazas de prueba. Inténtalo más tarde."),
    "no_owner_key": ("🛠 No disponible", "El modo prueba no está disponible en este momento."),
    "denied": ("❌ No disponible", "No puedes activar el modo prueba ahora mismo."),
}


def guest_denied(status: str) -> Screen:
    title, text = GUEST_DENIED.get(status, GUEST_DENIED["denied"])
    return Screen([H(title), P(text)], [[Btn("🔑 Conectar mi TorBox", cb="a:key", style="success")], [HOME_BTN]])


def guest_account(left_s: int, n_items: int, c: dict) -> Screen:
    rows = [("Modo", "🧪 Prueba (cuenta del administrador)"), ("Te queda", _left(left_s)), ("Tus elementos", f"{n_items} de {c['max_items']}"), ("Límite diario", f"{c['daily']} envíos")]
    return Screen([H("👤 Tu acceso de prueba"), KV(rows), P("Solo tú ves lo que añades. Al terminar el tiempo se borra de la cuenta.")], [[Btn("🔑 Conectar mi propia cuenta", cb="a:key", style="success")], [Btn("⚙️ Ajustes", cb="m:set"), HOME_BTN]])


def guest_ended(revoked: bool) -> Screen:
    return Screen(
        [H("⌛ Tu acceso de prueba ha terminado"), P("El administrador ha cancelado tu acceso." if revoked else "Se ha acabado el tiempo de prueba."), P("Lo que descargaste se ha quitado de la cuenta. Para seguir usando el bot conecta tu propia API Key de TorBox.")],
        [[Btn("🔑 Conectar TorBox", cb="a:key", style="success")], [Btn("💬 Contacto", cb="m:fb")]],
    )


def guest_ending_soon(left_s: int) -> Screen:
    return Screen([H("⏳ Tu prueba termina pronto"), P(["Te queda ", b(_left(left_s)), ". Descarga ya lo que quieras conservar: al terminar se borra de la cuenta."])], [[Btn("📥 Mis descargas", cb="m:dl", style="primary")]])


def guest_joined(name: str, uid: int, code: Optional[str], expires_s: int) -> Screen:
    return Screen([H("🧪 Nuevo invitado"), KV([("Usuario", name or str(uid)), ("ID", str(uid)), ("Vía", f"invitación {code}" if code else "modo abierto"), ("Dura", _left(expires_s))])], [[Btn("👥 Invitados", cb="x:gg", style="primary")]])


# ------------------------------------------------------------------- resultados
_Q_TXT = {"2160": "4K", "1080": "1080p", "720": "720p", "480": "480p"}


def _row(n: int, r: Result, sent: bool) -> list:
    mark = "✅" if sent else ("⚡" if r.cached else "")
    name = r.title + (" 🇪🇸" if has_spanish(r.title) else "")
    qual = " ".join(x for x in (_Q_TXT.get(r.quality or "", ""), {"h265": "H.265", "h264": "H.264"}.get(r.codec or "", "")) if x) or "—"
    return [f"{mark}{n}", name, qual, human_size(r.size), str(r.seeds), clip((r.sources or [r.source])[0], 12)]


def _chips(prefs: dict, sid: str) -> list:
    """Filtros rápidos de calidad y códec (el activo lleva ✔; tocarlo de nuevo lo quita)."""
    def chip(kind: str, val: str, label: str, cur: str) -> Btn:
        on = cur == val
        return Btn(("✔ " if on else "") + label, cb=f"s:{kind}:{sid}:{val}", style="primary" if on else None)

    q, c = prefs.get("quality", "any"), prefs.get("codec", "any")
    return [
        [chip("q", "720", "720p", q), chip("q", "1080", "1080p", q), chip("q", "2160", "4K", q)],
        [chip("c", "h264", "H.264", c), chip("c", "h265", "H.265", c)],
    ]


def _quality_menu(sess: SearchSession, prefs: dict) -> list:
    """Desplegable «Filtros de calidad»: cerrado por defecto; al abrirlo muestra resolución y códec."""
    active = [x for x in (_Q_TXT.get(prefs.get("quality", "any"), ""), {"h265": "H.265", "h264": "H.264"}.get(prefs.get("codec", "any"), "")) if x]
    label = "🎚 Filtros de calidad" + (f" · {' '.join(active)}" if active else "") + (" ▴" if sess.qopen else " ▾")
    rows = [[Btn(label, cb=f"s:qo:{sess.sid}", style="primary" if active else None)]]
    if sess.qopen:
        rows = rows[:1] + _chips(prefs, sess.sid)
    return rows


def results(sess: SearchSession, prefs: dict, page: int) -> Screen:
    pp = config.RESULTS_PER_PAGE
    view = apply_filters(sess.raw, prefs)
    total = len(view)
    pages = max(1, math.ceil(total / pp))
    page = max(0, min(page, pages - 1))
    sess.page = page
    chunk = view[page * pp : (page + 1) * pp]
    index = {id(r): n for n, r in enumerate(sess.raw)}
    cached_n = sum(1 for r in view if r.cached)
    ok = sum(1 for s_ in sess.statuses if s_.ok)
    hidden = len(sess.raw) - total

    summary = [f"{total} resultados"]
    if cached_n:
        summary.append(f" · ⚡ {cached_n} en caché")
    summary.append(f" · {ok}/{len(sess.statuses)} buscadores")
    if hidden > 0:
        summary.append(f" · {hidden} {'oculto' if hidden == 1 else 'ocultos'} por filtros")
    blocks = [H(["🔍 ", b(clip(sess.query, 60))]), P(summary)]
    if sess.banner:
        blocks.append(Quote(sess.banner))
    if chunk:
        rows = [_row(page * pp + k + 1, r, index[id(r)] in sess.sent) for k, r in enumerate(chunk)]
        blocks.append(Table(["#", "Nombre", "Calidad", "Tamaño", "🌱", "Fuente"], rows))
        blocks.append(Footer("⚡ en caché (descarga al instante) · toca el número para enviarlo a TorBox"))
    if not sess.has_key:
        blocks.append(P(i("⚠️ Conecta tu TorBox para ver qué está en caché y poder enviar.")))

    kb: list = []
    row = []
    for k, r in enumerate(chunk):
        idx = index[id(r)]
        n = page * pp + k + 1
        if idx in sess.sent:
            row.append(Btn(f"✅ {n}", disabled=True))
        else:
            row.append(Btn(f"{'⚡' if r.cached else '📤'} {n}", cb=f"s:go:{sess.sid}:{idx}", style="success" if r.cached else "primary"))
        if len(row) == 4:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(Btn("◀️", cb=f"s:pg:{sess.sid}:{page - 1}"))
        nav.append(Btn(f"{page + 1}/{pages}", disabled=True))
        if page < pages - 1:
            nav.append(Btn("▶️", cb=f"s:pg:{sess.sid}:{page + 1}"))
        kb.append(nav)
    kb += _quality_menu(sess, prefs)
    kb.append([Btn("🎛 Filtros", cb=f"s:flt:{sess.sid}"), Btn("🔄 Actualizar", cb=f"s:rf:{sess.sid}")])
    if sess.banner_tb_id:
        kb.append([Btn("↩️ Deshacer", cb=f"s:un:{sess.sid}", style="danger"), Btn("📥 Mis descargas", cb="m:dl")])
    if not sess.has_key:
        kb.append([Btn("🔑 Conectar TorBox", cb="a:key", style="success")])
    kb.append([HOME_BTN])
    return Screen(blocks, kb)


def no_results(sess: SearchSession, prefs: dict) -> Screen:
    failed = [s.label or s.name for s in sess.statuses if not s.ok]
    hidden = len(sess.raw)
    blocks = [H(["🔍 ", b(clip(sess.query, 60))])]
    if hidden:
        blocks.append(P(f"Encontré {hidden} resultados, pero tus filtros los ocultan todos."))
        kb = _chips(prefs, sess.sid) + [[Btn("🎛 Cambiar filtros", cb=f"s:flt:{sess.sid}", style="primary")]]
    else:
        blocks.append(P("No encontré nada. Prueba con menos palabras, sin año o con el título original."))
        kb = [[Btn("🔄 Reintentar", cb=f"s:rf:{sess.sid}")]]
    if failed:
        blocks.append(P(i(f"No respondieron: {', '.join(failed)}.")))
    kb.append([Btn("🔍 Nueva búsqueda", cb="m:search"), HOME_BTN])
    return Screen(blocks, kb)


def _on(v: bool) -> str:
    return "Sí" if v else "No"


def _menu_btn(prefs: dict, key: str, opened: bool, o_prefix: str) -> Btn:
    field, options, labels, icon = PREF_MENU[key]
    cur = prefs.get(field, options[0])
    text = f"{icon} {labels.get(cur, cur)} {'▴' if opened else '▾'}"
    return Btn(text, cb=f"{o_prefix}{'-' if opened else key}", style="primary" if opened else None)


def _menu_options(prefs: dict, key: str, v_prefix: str) -> list:
    """Opciones del desplegable: el valor actual lleva ✔."""
    field, options, labels, _icon = PREF_MENU[key]
    cur = prefs.get(field, options[0])
    per_row = 2 if len(options) > 4 or key in ("sort", "category") else 4
    rows, row = [], []
    for opt in options:
        on = opt == cur
        label = str(labels.get(opt, opt))
        row.append(Btn(("✔ " if on else "") + label, cb=f"{v_prefix}{key}:{opt}", style="success" if on else None))
        if len(row) == per_row:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def pref_rows(prefs: dict, prefix: str, with_notify: bool = True, quality: bool = True, open_key: Optional[str] = None) -> list:
    """Botones de preferencias (comparten texto entre Ajustes y Filtros). prefix = «p:t:» o «s:t:<sid>:».

    Las opciones con varios valores se abren como desplegable (el mensaje se actualiza con las opciones
    debajo); las de sí/no cambian al tocarlas."""
    o_prefix = prefix.replace(":t:", ":o:", 1)
    v_prefix = prefix.replace(":t:", ":v:", 1)
    layout = [["sort"], ["minseeds"]] + ([["quality", "codec"]] if quality else []) + [["cached", "category"], ["adult"]]
    kb: list = []
    for keys in layout:
        row = []
        for k in keys:
            if k in PREF_MENU:
                row.append(_menu_btn(prefs, k, open_key == k, o_prefix))
            elif k == "cached":
                row.append(Btn(f"⚡ Solo caché: {_on(prefs['only_cached'])}", cb=f"{prefix}cached"))
            elif k == "adult":
                row.append(Btn(f"🔞 Adultos: {'visibles' if prefs['adult'] else 'ocultos'}", cb=f"{prefix}adult"))
        kb.append(row)
        for k in keys:
            if k == open_key and k in PREF_MENU:
                kb += _menu_options(prefs, k, v_prefix)
    return kb


def filters(sess: SearchSession, prefs: dict, open_key: Optional[str] = None) -> Screen:
    kb = pref_rows(prefs, f"s:t:{sess.sid}:", quality=False, open_key=open_key)  # calidad/códec viven solo en el desplegable de resultados
    kb.append([Btn("✅ Ver resultados", cb=f"s:pg:{sess.sid}:0", style="primary")])
    return Screen(
        [H("🎛 Filtros"), P("Se aplican a esta y a las próximas búsquedas. Toca una opción con ▾ para elegir. La resolución y el códec están en «🎚 Filtros de calidad», en los resultados.")],
        kb,
    )


# ----------------------------------------------------------------- añadir / ok
def added(name: str, t: Optional[dict], detail: str = "", queued: bool = False, tb_id: Optional[int] = None, kind: str = "d") -> Screen:
    status = torrent_status(t) if t else "active"
    what = "torrent" if kind == "d" else "enlace"
    if queued:
        line = "🕒 En la cola de TorBox: empezará cuando se libere una descarga activa."
    elif status == "done":
        line = "⚡ Ya estaba en caché: está listo para descargar." if kind == "d" else "⚡ Listo para descargar."
    else:
        line = "⏳ TorBox lo está descargando. Te aviso cuando termine."
    blocks = [H("✅ Enviado a TorBox"), P(b(clip(name, 140))), P(line)]
    kb: list = []
    row = []
    if status == "done" and tb_id and tb_id > 0:
        row.append(Btn("🔗 Obtener enlace", cb=f"{kind}:lk:{tb_id}", style="success"))
    row.append(Btn("📥 Mis descargas" if kind == "d" else "🌐 Enlaces web", cb="m:dl" if kind == "d" else "w:l:all:0", style=None if row else "primary"))
    kb.append(row)
    if tb_id and tb_id > 0:
        kb.append([Btn(f"↩️ Deshacer ({what})", cb=f"{kind}:u:{tb_id}", style="danger")])
    kb.append([Btn("🔍 Buscar más", cb="m:search"), HOME_BTN])
    return Screen(blocks, kb)


# --------------------------------------------------------------------- descargas
STATUS_LABEL = {
    "done": "✅ Listo",
    "active": "⬇️ Descargando",
    "queued": "🕒 En cola",
    "stalled": "⚠️ Sin semillas",
    "paused": "⏸ Pausado",
    "error": "❌ Error",
}


def state_text(t: dict) -> str:
    state = str(t.get("download_state") or "").lower()
    st = torrent_status(t)
    if state == "metadl":
        return "🧲 Obteniendo metadatos"
    if state == "checkingresumedata":
        return "🔎 Comprobando"
    return STATUS_LABEL[st]


def _dl_meta(t: dict) -> list:
    st = torrent_status(t)
    size = human_size(t.get("size"))
    if st == "done":
        return [f"✅ Listo · 💾 {size} · {ago_iso(t.get('created_at'))}".rstrip(" ·")]
    pct = float(t.get("progress") or 0)
    parts = [f"{state_text(t)} · {progress_bar(pct)} {pct * 100:.0f}%", f" · 💾 {size}"]
    if st == "active":
        parts.append(f" · {human_speed(t.get('download_speed'))}")
        eta = human_eta(t.get("eta"))
        if eta != "—":
            parts.append(f" · ETA {eta}")
    return ["".join(parts)]


KIND_TITLE = {"d": "📥 Mis descargas", "w": "🌐 Enlaces web"}
ST_ICON = {"done": "✅", "active": "⬇️", "queued": "🕒", "stalled": "⚠️", "paused": "⏸", "error": "❌"}


def _dl_row(n: int, t: dict) -> list:
    st = torrent_status(t)
    if st == "done":
        estado = "✅ Listo"
    else:
        pct = float(t.get("progress") or 0) * 100
        estado = f"{ST_ICON.get(st, '•')} {pct:.0f}%"
        if st == "active":
            estado += f" · {human_speed(t.get('download_speed'))}"
            eta = human_eta(t.get("eta"))
            if eta != "—":
                estado += f" · {eta}"
        elif st != "queued":
            estado = f"{STATUS_LABEL[st]} {pct:.0f}%"
        else:
            estado = f"🕒 En cola {pct:.0f}%"
    return [str(n), str(t.get("name") or "Sin nombre"), estado, human_size(t.get("size")), ago_iso(t.get("created_at")) or "—"]


def downloads(items: list, flt: str, page: int, totals: dict, kind: str = "d") -> Screen:
    pp = config.DOWNLOADS_PER_PAGE
    if flt == "act":
        view = [t for t in items if torrent_status(t) in ("active", "queued", "stalled", "paused")]
    elif flt == "done":
        view = [t for t in items if torrent_status(t) == "done"]
    else:
        view = list(items)
    view.sort(key=lambda t: str(t.get("created_at") or ""), reverse=True)
    pages = max(1, math.ceil(len(view) / pp))
    page = max(0, min(page, pages - 1))
    chunk = view[page * pp : (page + 1) * pp]

    title = {"all": "Todas", "act": "En curso", "done": "Listas"}[flt]
    blocks = [H(f"{KIND_TITLE[kind]} · {title}"), P(f"{totals['all']} en total · ⏳ {totals['act']} en curso · ✅ {totals['done']} listas")]
    if not chunk:
        blocks.append(P(i("No hay nada aquí todavía. Escribe algo para buscar o pega un magnet." if kind == "d" else "No hay nada aquí todavía. Envía un enlace con /link o pegándolo en el chat.")))
    else:
        rows = [_dl_row(page * pp + k + 1, t) for k, t in enumerate(chunk)]
        blocks.append(Table(["#", "Nombre", "Estado", "Tamaño", "Añadido"], rows))
        blocks.append(Footer("Toca el número para abrirlo · 🔄 actualiza el progreso."))

    kb: list = []
    row = []
    for k, t in enumerate(chunk):
        st_ = torrent_status(t)
        row.append(Btn(f"{ST_ICON.get(st_, '•')} {page * pp + k + 1}", cb=f"{kind}:i:{t['id']}", style="success" if st_ == "done" else None))
        if len(row) == 4:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(Btn("◀️", cb=f"{kind}:l:{flt}:{page - 1}"))
        nav.append(Btn(f"{page + 1}/{pages}", disabled=True))
        if page < pages - 1:
            nav.append(Btn("▶️", cb=f"{kind}:l:{flt}:{page + 1}"))
        kb.append(nav)
    kb.append(
        [
            Btn(("• " if flt == "all" else "") + "Todas", cb=f"{kind}:l:all:0"),
            Btn(("• " if flt == "act" else "") + "⏳ En curso", cb=f"{kind}:l:act:0"),
            Btn(("• " if flt == "done" else "") + "✅ Listas", cb=f"{kind}:l:done:0"),
        ]
    )
    if flt == "act" and totals["act"]:
        kb.append([Btn(f"🛑 Cancelar todo lo en curso ({totals['act']})", cb=f"{kind}:ca", style="danger")])
    if totals["all"]:
        kb.append([Btn(f"🗑 Eliminar todo ({totals['all']})", cb=f"{kind}:da", style="danger")])
    kb.append([Btn(("• " if kind == "d" else "") + "📥 Torrents", cb="d:l:all:0"), Btn(("• " if kind == "w" else "") + "🌐 Enlaces web", cb="w:l:all:0")])
    kb.append([Btn("🔄 Actualizar", cb=f"{kind}:l:{flt}:{page}"), Btn("🔍 Buscar", cb="m:search"), HOME_BTN])
    return Screen(blocks, kb)


def confirm_cancel_all(n: int, kind: str = "d") -> Screen:
    return Screen(
        [H(f"🛑 ¿Cancelar {n} en curso?"), P("Se borran de TorBox todas las descargas que aún no han terminado. Lo ya terminado no se toca.")],
        [[Btn(f"🛑 Sí, cancelar {n}", cb=f"{kind}:caok", style="danger"), Btn("Volver", cb=f"{kind}:l:act:0")]],
    )


def confirm_delete_all(n: int, kind: str = "d") -> Screen:
    what = "descargas" if kind == "d" else "enlaces web"
    return Screen(
        [H(f"🗑 ¿Eliminar {n} {what}?"), P(f"Se borran de TorBox todas tus {what}: las listas y las que están en curso. Esta acción no se puede deshacer.")],
        [[Btn(f"🗑 Sí, eliminar {n}", cb=f"{kind}:daok", style="danger"), Btn("Cancelar", cb=f"{kind}:l:all:0")]],
    )


FILES_PER_PAGE = 6
_EXT_ICON = (
    (("mkv", "mp4", "avi", "mov", "wmv", "webm", "m4v", "ts", "mpg", "mpeg"), "🎬"),
    (("mp3", "flac", "wav", "aac", "ogg", "m4a", "opus"), "🎵"),
    (("srt", "ass", "ssa", "sub", "vtt", "idx"), "💬"),
    (("jpg", "jpeg", "png", "gif", "webp", "bmp"), "🖼"),
    (("zip", "rar", "7z", "tar", "gz", "iso"), "📦"),
    (("pdf", "epub", "mobi", "cbz", "cbr", "txt", "nfo"), "📖"),
)


def file_icon(name: str) -> str:
    ext = str(name).rsplit(".", 1)[-1].lower() if "." in str(name) else ""
    for exts, icon in _EXT_ICON:
        if ext in exts:
            return icon
    return "📄"


def sorted_files(t: dict) -> list:
    return sorted(t.get("files") or [], key=lambda f: str(f.get("name") or f.get("short_name") or "").lower())


def download_detail(t: dict, kind: str = "d", page: int = 0) -> Screen:
    st = torrent_status(t)
    pct = float(t.get("progress") or 0)
    files = sorted_files(t)
    multi = len(files) > 1
    rows = [("Estado", state_text(t)), ("Progreso", f"{progress_bar(pct)} {pct * 100:.0f}%"), ("Tamaño", human_size(t.get("size")))]
    if st == "active":
        rows.append(("Velocidad", f"⬇ {human_speed(t.get('download_speed'))}"))
        eta = human_eta(t.get("eta"))
        if eta != "—":
            rows.append(("Tiempo restante", eta))
    if kind == "d" and t.get("seeds") is not None:
        rows.append(("Semillas / pares", f"{int(t.get('seeds') or 0)} / {int(t.get('peers') or 0)}"))
    when = ago_iso(t.get("created_at"))
    if when:
        rows.append(("Añadido", when))
    left = days_left(t.get("expires_at"))
    if left is not None and left >= 0:
        rows.append(("Caduca en", f"{left} días"))
    if multi:
        rows.append(("Archivos", str(len(files))))
    blocks = [H(clip(t.get("name") or "Sin nombre", 120), 3), KV(rows)]
    tid = t["id"]
    kb: list = []
    pages = 1
    if st == "done":
        if multi:
            pages = max(1, math.ceil(len(files) / FILES_PER_PAGE))
            page = max(0, min(page, pages - 1))
            chunk = files[page * FILES_PER_PAGE : (page + 1) * FILES_PER_PAGE]
            first = page * FILES_PER_PAGE
            frows = []
            for k, f in enumerate(chunk):
                nm = f.get("short_name") or f.get("name") or "archivo"
                frows.append([str(first + k + 1), f"{file_icon(nm)} {nm}", human_size(f.get("size"))])
            blocks.append(Table(["#", "Archivo", "Tamaño"], frows, f"Página {page + 1} de {pages}" if pages > 1 else None))
            blocks.append(Footer("Toca el número del archivo para obtener su enlace de descarga."))
            kb.append([Btn("📦 Descargar todo (ZIP)", cb=f"{kind}:lk:{tid}", style="success")])
            row = []
            for k, f in enumerate(chunk):
                nm = f.get("short_name") or f.get("name") or "archivo"
                row.append(Btn(f"{file_icon(nm)} {first + k + 1}", cb=f"{kind}:fl:{tid}:{f.get('id', 0)}:{page}"))
                if len(row) == 3:
                    kb.append(row)
                    row = []
            if row:
                kb.append(row)
            if pages > 1:
                nav = []
                if page > 0:
                    nav.append(Btn("◀️", cb=f"{kind}:i:{tid}:{page - 1}"))
                nav.append(Btn(f"{page + 1}/{pages}", disabled=True))
                if page < pages - 1:
                    nav.append(Btn("▶️", cb=f"{kind}:i:{tid}:{page + 1}"))
                kb.append(nav)
        else:
            kb.append([Btn("⬇️ Obtener enlace de descarga", cb=f"{kind}:lk:{tid}", style="success")])
    else:
        if multi:
            blocks.append(Details(f"Archivos ({len(files)})", [f"{clip(f.get('short_name') or f.get('name') or '', 70)} — {human_size(f.get('size'))}" for f in files[:8]]))
            blocks.append(Footer("Cuando termine podrás tocar cada archivo para obtener su enlace."))
        if kind == "d" and st in ("stalled", "active", "queued"):
            kb.append([Btn("🔁 Reanunciar", cb=f"d:ra:{tid}")])
        elif kind == "d" and st == "paused":
            kb.append([Btn("▶️ Reanudar", cb=f"d:rs:{tid}")])
    kb.append([Btn("🔄 Actualizar", cb=f"{kind}:i:{tid}:{page}"), Btn("🗑 Eliminar", cb=f"{kind}:del:{tid}", style="danger")])
    kb.append([Btn("⬅️ Lista", cb=f"{kind}:l:all:0"), HOME_BTN])
    return Screen(blocks, kb)


def ready_files(t: dict, kind: str = "d") -> Screen:
    """Aviso de «terminado» para un elemento con varios archivos: directamente el menú para descargar cada uno o el ZIP."""
    scr = download_detail(t, kind)
    scr.blocks.insert(0, H("✅ Listo en TorBox"))
    return scr


def confirm_delete(t: dict, kind: str = "d") -> Screen:
    return Screen(
        [H("🗑 ¿Eliminar de TorBox?"), P(b(clip(t.get("name") or "", 120))), P("Se borra de tu cuenta de TorBox. Esta acción no se puede deshacer.")],
        [[Btn("🗑 Sí, eliminar", cb=f"{kind}:delok:{t['id']}", style="danger"), Btn("Cancelar", cb=f"{kind}:i:{t['id']}")]],
    )


def link_screen(name: str, url: str, zipped: bool, kind: str = "d", back: Optional[str] = None, title: str = "🔗 Enlace listo") -> Screen:
    blocks = [
        H(title),
        P(b(clip(name, 120))),
        P(["Es un enlace directo", " (ZIP con todos los archivos)" if zipped else "", ". Pulsa el botón para abrirlo en tu navegador, o cópialo para usarlo en VLC o en tu gestor de descargas."]),
        Footer("El enlace lo ha creado TorBox ahora mismo y caduca pasado un tiempo: si deja de funcionar, genera otro."),
    ]
    row = [Btn("⬇️ Abrir enlace", url=url, style="success")]
    if len(url) <= 256:
        row.append(Btn("📋 Copiar", copy=url))
    return Screen(blocks, [row, [Btn("⬅️ Volver" if not back else "⬅️ Volver a los archivos", cb=back or f"{kind}:l:all:0"), HOME_BTN]])


# ---------------------------------------------------------------- cuenta / ajustes
def account(info: dict, key: str, active: int, total: int) -> Screen:
    plan_n = int(info.get("plan") or 0)
    left = days_left(info.get("premium_expires_at"))
    rows = [("Plan", PLAN_NAMES.get(plan_n, str(plan_n)))]
    if plan_n > 0 and left is not None:
        rows.append(("Caduca", f"en {left} días" if left >= 0 else "caducado"))
    rows += [
        ("Descargado en total", human_size(info.get("total_downloaded"))),
        ("Torrents", f"{total} ({active} en curso)"),
        ("API Key", mask_key(key)),
    ]
    return Screen(
        [H("👤 Tu cuenta de TorBox"), KV(rows)],
        [[Btn("🔑 Cambiar clave", cb="a:key"), Btn("🚪 Desconectar", cb="a:rm", style="danger")], [Btn("⚙️ Ajustes", cb="m:set"), HOME_BTN]],
    )


def account_none() -> Screen:
    return Screen([H("👤 Tu cuenta"), P("Todavía no has conectado TorBox.")], [[Btn("🔑 Conectar TorBox", cb="a:key", style="success")], [HOME_BTN]])


def confirm_disconnect() -> Screen:
    return Screen(
        [H("🚪 ¿Desconectar TorBox?"), P("Borro tu API Key de este bot. Tus torrents siguen en TorBox. Dejaré de avisarte de lo que esté en curso.")],
        [[Btn("Sí, desconectar", cb="a:rmok", style="danger"), Btn("Cancelar", cb="m:acc")]],
    )


def settings(prefs: dict, n_sources_on: int, n_sources: int, open_key: Optional[str] = None) -> Screen:
    kb = [[Btn(f"🔔 Avisos: {_on(prefs['notify'])}", cb="p:t:notify"), Btn(f"✨ Rich Messages: {_on(prefs.get('rich', True))}", cb="p:t:rich")]]
    kb += pref_rows(prefs, "p:t:", open_key=open_key)
    kb.append([Btn(f"📡 Buscadores ({n_sources_on}/{n_sources})", cb="p:src")])
    kb.append([Btn("👤 Cuenta", cb="m:acc"), HOME_BTN])
    return Screen(
        [
            H("⚙️ Ajustes"),
            Bullets(
                [
                    [b("Avisos: "), "te escribo cuando termine un envío."],
                    [b("Filtros: "), "ordenan y limpian los resultados. Toca una opción con ▾ para elegir."],
                ]
            ),
        ],
        kb,
    )


def sources(prefs: dict, available: list[tuple[str, str]]) -> Screen:
    kb = []
    row = []
    for name, label in available:
        on = prefs["sources"].get(name, True)
        row.append(Btn(f"{'🟢' if on else '⚪'} {label}", cb=f"p:src:{name}"))
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append([Btn("⬅️ Ajustes", cb="m:set"), HOME_BTN])
    return Screen([H("📡 Buscadores"), P("Elige en cuáles buscar. Más buscadores = más resultados, pero algo más lento.")], kb)


# ------------------------------------------------------------------ notificaciones
def done_notice(t: dict, kind: str = "d") -> Screen:
    files = t.get("files") or []
    return Screen(
        [H("✅ Listo en TorBox"), P(b(clip(t.get("name") or "", 140))), P(f"💾 {human_size(t.get('size'))} · {max(len(files), 1)} archivo(s)")],
        [[Btn("🔗 Obtener enlace" if len(files) <= 1 else "📦 Enlace ZIP", cb=f"{kind}:lk:{t['id']}", style="success")], [Btn(KIND_TITLE[kind], cb="m:dl" if kind == "d" else "w:l:all:0"), HOME_BTN]],
    )


def failed_notice(t: dict, kind: str = "d") -> Screen:
    return Screen(
        [H("❌ Falló en TorBox"), P(b(clip(t.get("name") or "", 140))), P("TorBox no pudo completarlo. Prueba con otro resultado." if kind == "d" else "TorBox no pudo descargar ese enlace.")],
        [[Btn("🗑 Quitarlo", cb=f"{kind}:delok:{t['id']}", style="danger"), Btn(KIND_TITLE[kind], cb="m:dl" if kind == "d" else "w:l:all:0")]],
    )


def stalled_notice(t: dict, kind: str = "d") -> Screen:
    return Screen(
        [H("⚠️ Sin semillas"), P(b(clip(t.get("name") or "", 140))), P("Lleva horas sin avanzar porque no hay semillas. Puedes esperar, reanunciar o elegir otro resultado.")],
        [[Btn("🔁 Reanunciar", cb=f"d:ra:{t['id']}"), Btn("🗑 Quitarlo", cb=f"d:delok:{t['id']}", style="danger")], [Btn("📥 Mis descargas", cb="m:dl")]],
    )


def link_offer(url: str) -> Screen:
    return Screen(
        [H("🌐 ¿Enviar este enlace a TorBox?"), P(clip(url, 200)), P("No es un .torrent ni un magnet. Puedo pedirle a TorBox que lo descargue como enlace web (hosters compatibles) y te aviso cuando esté listo.")],
        [[Btn("🌐 Enviar a TorBox", cb="w:go", style="success"), Btn("Cancelar", cb="m:home")]],
    )


def welcome_new() -> Screen:
    return Screen(
        [
            H("🧲 Bienvenido"),
            P("Busca torrents y envíalos a tu cuenta de TorBox con un toque. Recibirás un aviso cuando estén listos."),
            Bullets([["Escribe el nombre de lo que buscas"], ["Toca ", b("📤"), " en el resultado (⚡ = ya en caché)"], ["Descarga desde TorBox cuando te avise"]]),
            Quote(UNOFFICIAL_LONG),
            P("Primero, conecta tu cuenta."),
        ],
        [[Btn("🔑 Conectar TorBox", cb="a:key", style="success")], [Btn("🔍 Probar la búsqueda", cb="m:search")], [Btn("ℹ️ Acerca de", cb="m:about"), Btn("❓ Ayuda", cb="m:help")]],
    )


def about() -> Screen:
    return Screen(
        [
            H("ℹ️ Acerca de este bot"),
            P(UNOFFICIAL_LONG),
            H("Qué cubre que el bot oficial no tiene", 3),
            Bullets(
                [
                    [b("Buscador de torrents "), "en varias fuentes a la vez, con marca ⚡ de lo que ya está en caché."],
                    [b("Búsqueda inline: "), "escribe ", code("@" + BOT_USERNAME), " en cualquier chat para sacar el enlace de tus archivos."],
                    [b("Avisos "), "cuando un envío termina, falla o se atasca."],
                    [b("Enlaces web "), "(/link) y gestión de tus descargas con botones."],
                ]
            ),
            H("Privacidad", 3),
            P("El bot guarda solo lo imprescindible: tu ID de Telegram, tu API Key (cifrada) y tus ajustes. No guarda tus búsquedas, ni historial, ni los archivos de tu cuenta, ni lo que escribes. Los resultados de una búsqueda viven unos minutos en memoria y desaparecen."),
            H("Tu API Key", 3),
            P("Se guarda cifrada en el servidor de quien aloja este bot. Puedes desconectarla cuando quieras desde 👤 Cuenta y regenerarla en torbox.app/settings. Si prefieres no compartirla con un bot de terceros, usa el oficial."),
            Footer("Este bot no descarga nada en el servidor: solo busca y envía a TorBox."),
        ],
        [[Btn("🤖 Bot oficial de TorBox", url=OFFICIAL_URL)], [Btn("💬 Contacto", cb="m:fb"), Btn("❓ Ayuda", cb="m:help")], [HOME_BTN]],
    )


# ------------------------------------------------------------- búsqueda inline
INLINE_PRIVACY = "Quien tenga este enlace puede descargar el archivo. Lo ha creado TorBox ahora mismo y caduca pasado un tiempo."


def _inline_kv(t: dict, kind: str) -> list:
    files = t.get("files") or []
    rows = [("Tipo", "Torrent" if kind == "d" else "Enlace web"), ("Estado", state_text(t)), ("Tamaño", human_size(t.get("size")))]
    pct = float(t.get("progress") or 0)
    if torrent_status(t) != "done":
        rows.append(("Progreso", f"{progress_bar(pct)} {pct * 100:.0f}%"))
    if len(files) > 1:
        rows.append(("Archivos", str(len(files))))
    when = ago_iso(t.get("created_at"))
    if when:
        rows.append(("Añadido", when))
    left = days_left(t.get("expires_at"))
    if left is not None and left >= 0:
        rows.append(("Caduca en", f"{left} días"))
    return rows


def inline_card(t: dict, kind: str, owner: int) -> Screen:
    """Mensaje que se envía al elegir un resultado inline: información + botón para crear el enlace."""
    files = t.get("files") or []
    tid = t["id"]
    blocks = [H(clip(t.get("name") or "Sin nombre", 120), 3), KV(_inline_kv(t, kind))]
    kb: list = []
    if torrent_status(t) == "done":
        blocks.append(P(i("Pulsa el botón para crear tu enlace de descarga.")))
        if len(files) > 1:
            kb.append([Btn("📦 Enlace ZIP", cb=f"i:z:{owner}:{kind}:{tid}", style="success"), Btn("🎬 Archivo principal", cb=f"i:m:{owner}:{kind}:{tid}")])
        else:
            kb.append([Btn("🔗 Crear enlace de descarga", cb=f"i:m:{owner}:{kind}:{tid}", style="success")])
    else:
        blocks.append(P(i("Todavía se está descargando en TorBox.")))
        kb.append([Btn("🔄 Actualizar estado", cb=f"i:r:{owner}:{kind}:{tid}")])
    blocks.append(Footer(["Bot no oficial de TorBox · ", link(OFFICIAL_BOT, OFFICIAL_URL)]))
    return Screen(blocks, kb)


def inline_link(t: dict, kind: str, owner: int, url: str, mode: str) -> Screen:
    files = t.get("files") or []
    tid = t["id"]
    what = "ZIP con todos los archivos" if mode == "z" else (clip(max(files, key=lambda f: f.get("size") or 0).get("short_name") or "", 80) if len(files) > 1 else "")
    blocks = [H("🔗 Enlace de descarga", 3), P(b(clip(t.get("name") or "", 120)))]
    rows = [("Tamaño", human_size(t.get("size")))]
    if what:
        rows.append(("Contenido", what))
    blocks.append(KV(rows))
    blocks.append(P([link("⬇️ Descargar ahora", url)]))
    blocks.append(Footer(INLINE_PRIVACY))
    row = [Btn("⬇️ Abrir enlace", url=url, style="success")]
    if len(url) <= 256:
        row.append(Btn("📋 Copiar", copy=url))
    return Screen(blocks, [row, [Btn("🔁 Crear otro enlace", cb=f"i:{mode}:{owner}:{kind}:{tid}")]])


def inline_gone() -> Screen:
    return Screen([H("🗑 Ya no está en TorBox"), P("Ese archivo se ha borrado o ha caducado.")])


# ---------------------------------------------------------------------- feedback
FB_CATEGORIES = {
    "s": ("💡", "Sugerencia"),
    "b": ("🐞", "Problema"),
    "q": ("❓", "Pregunta"),
    "o": ("💬", "Otro"),
    "r": ("↩️", "Respuesta"),
}
FB_MAX_CHARS = 3000


def fb_label(cat: str) -> str:
    icon, name = FB_CATEGORIES.get(cat, ("💬", "Mensaje"))
    return f"{icon} {name}"


def feedback_menu() -> Screen:
    return Screen(
        [
            H("💬 Contactar con el administrador"),
            P("¿Quieres sugerir algo, avisar de un fallo o hacer una pregunta? Escríbeme y el administrador te responderá aquí mismo, en este chat."),
            Bullets(
                [
                    [b("Sugerencia: "), "ideas para mejorar el bot."],
                    [b("Problema: "), "algo no funciona (cuéntame qué hacías y qué pasó; puedes adjuntar una captura)."],
                    [b("Pregunta: "), "dudas sobre cómo usarlo."],
                ]
            ),
            Footer(["Para problemas con tu cuenta, pagos o plan de TorBox, contacta con el soporte de TorBox desde su web: ", link("support.torbox.app", SUPPORT_URL), ". Yo no tengo acceso a tu cuenta."]),
        ],
        [
            [Btn("💡 Sugerencia", cb="f:c:s", style="primary"), Btn("🐞 Problema", cb="f:c:b", style="primary")],
            [Btn("❓ Pregunta", cb="f:c:q"), Btn("💬 Otro", cb="f:c:o")],
            [HOME_BTN],
        ],
    )


def feedback_ask(cat: str) -> Screen:
    return Screen(
        [
            H(f"{fb_label(cat)} · escribe tu mensaje"),
            P(f"Envíame el texto en un solo mensaje (máx. {FB_MAX_CHARS} caracteres). También puedes mandar una foto, captura o archivo con su descripción."),
        ],
        [[Btn("❌ Cancelar", cb="m:fb")]],
    )


def feedback_sent() -> Screen:
    return Screen(
        [H("✅ Mensaje enviado"), P("Se lo he hecho llegar al administrador. Si te responde, lo verás aquí mismo.")],
        [[Btn("💬 Enviar otro", cb="m:fb"), HOME_BTN]],
    )


def feedback_blocked(reason: str) -> Screen:
    return Screen([H("⏳ No puedo enviarlo ahora"), P(reason)], [[HOME_BTN]])


def feedback_card(cat: str, fid: int, user: dict, text: str, attachment: str = "") -> Screen:
    """Mensaje que recibe el administrador."""
    who = user.get("name") or "Usuario"
    rows = [("De", who)]
    if user.get("username"):
        rows.append(("Usuario", "@" + user["username"]))
    rows += [("ID", str(user["id"])), ("Tipo", fb_label(cat))]
    shown = text if text else "(sin texto)"
    blocks = [H(f"📨 Nuevo mensaje #{fid}", 3), KV(rows), Quote(clip(shown, FB_MAX_CHARS))]
    if attachment:
        blocks.append(P(i(f"📎 Adjunto: {attachment} (va justo debajo)")))
    blocks.append(Footer("Responde a este mensaje (usa «Responder» en Telegram) y le llegará directamente a esta persona."))
    return Screen(blocks, [[Btn("🚫 Bloquear usuario", cb=f"f:ban:{user['id']}", style="danger")]])


def feedback_reply(original: str, reply: str) -> Screen:
    """Respuesta del administrador, tal y como la ve el usuario."""
    blocks = [H("💬 Respuesta del administrador", 3)]
    if original:
        blocks.append(Quote(["Tu mensaje: ", i(clip(original, 200))]))
    if reply:
        blocks.append(P(reply))
    blocks.append(Footer(["Bot no oficial · ", link(OFFICIAL_BOT, OFFICIAL_URL)]))
    return Screen(blocks, [[Btn("✍️ Responder", cb="f:re", style="primary"), HOME_BTN]])


def feedback_admin_panel(counts: dict, recent: list, banned: list) -> Screen:
    rows = [("Sin responder", str(counts["unanswered"])), ("Últimos 7 días", str(counts["week"])), ("Total", str(counts["total"]))]
    blocks = [H("💬 Mensajes de usuarios"), KV(rows)]
    if recent:
        items = []
        for r in recent:
            mark = "✅" if r["answered"] else "🆕"
            items.append(f"{mark} #{r['id']} · {fb_label(r['category'])} · {r['user_id']}")
        blocks.append(Bullets(items))
    else:
        blocks.append(P(i("Todavía no ha escrito nadie.")))
    blocks.append(Footer("El bot no guarda el texto de los mensajes: léelos y contesta (reply) en el propio mensaje del bot con la tarjeta del usuario."))
    kb = [[Btn(f"✅ Desbloquear {uid}", cb=f"f:unban:{uid}")] for uid in banned[:8]]
    return Screen(blocks, kb + [[Btn("⬅️ Admin", cb="x:home"), HOME_BTN]])
