"""Modo prueba: el dueño da acceso temporal a su cuenta de TorBox a otras personas.

· Cada invitado solo ve y gestiona lo que él mismo ha añadido (`ScopedKey` filtra por ids; ver torbox.py).
· Acceso por enlace de invitación (nº de personas + duración desde que se activa) o por «modo abierto».
· Límites: envíos por día, descargas activas, nº total, tamaño máximo, enlaces web, inline.
· Al terminar el acceso, lo que descargó el invitado se borra de la cuenta del dueño (opcional).
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Optional

from .torbox import ScopedKey, TorBoxError, torrent_status

log = logging.getLogger(__name__)

GB = 1024**3
DEFAULTS: dict[str, int] = {
    "open": 0,  # modo abierto: cualquiera puede probar una vez
    "open_s": 86400,  # duración del modo abierto (segundos)
    "paused": 0,  # interruptor general: pausa todos los accesos de prueba
    "max_active": 2,  # descargas en curso a la vez por invitado
    "max_items": 10,  # elementos totales por invitado
    "max_gb": 20,  # tamaño máximo por torrent (0 = sin límite)
    "daily": 10,  # envíos por día y por invitado
    "web": 0,  # permitir enlaces web
    "inline": 1,  # permitir búsqueda inline
    "purge": 1,  # borrar lo del invitado de la cuenta al terminar
    "max_guests": 20,  # invitados activos a la vez
}
# opciones que recorren los botones de «Límites»
CHOICES: dict[str, list[int]] = {
    "max_active": [1, 2, 3, 5, 10],
    "max_items": [3, 5, 10, 20, 50],
    "max_gb": [2, 5, 10, 20, 50, 100, 0],
    "daily": [3, 5, 10, 20, 50],
    "max_guests": [3, 5, 10, 20, 50, 100],
    "open_s": [3600, 3 * 3600, 6 * 3600, 12 * 3600, 86400, 3 * 86400, 7 * 86400],
}


class GuestLimit(TorBoxError):
    """Se llegó a un límite del modo prueba (se enseña tal cual al invitado)."""

    def __init__(self, text: str):
        super().__init__("GUEST_LIMIT", text)
        self.text = text

    @property
    def user_message(self) -> str:
        return self.text


# ------------------------------------------------------------------ ajustes
def cfg(ctx) -> dict[str, int]:
    out = {}
    for k, d in DEFAULTS.items():
        raw = ctx.db.get_setting(f"guest.{k}", None)
        try:
            out[k] = int(raw) if raw is not None else d
        except ValueError:
            out[k] = d
    return out


def set_cfg(ctx, key: str, value: int) -> None:
    ctx.db.set_setting(f"guest.{key}", str(int(value)))


def cycle_cfg(ctx, key: str) -> int:
    opts = CHOICES[key]
    cur = cfg(ctx)[key]
    nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
    set_cfg(ctx, key, nxt)
    return nxt


def dur_text(seconds: int) -> str:
    seconds = int(seconds)
    if seconds >= 86400 and seconds % 86400 == 0:
        n = seconds // 86400
        return f"{n} día{'s' if n != 1 else ''}"
    if seconds >= 3600 and seconds % 3600 == 0:
        n = seconds // 3600
        return f"{n} h"
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} h"
    return f"{max(1, seconds // 60)} min"


def parse_duration(text: str) -> Optional[int]:
    """«30m», «2h», «3d», «1.5h» -> segundos (entre 5 min y 90 días)."""
    import re

    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([mhd]?)\s*", (text or "").lower().replace("días", "d").replace("dias", "d").replace("min", "m"))
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    secs = int(n * {"m": 60, "h": 3600, "d": 86400, "": 3600}[m.group(2)])
    return secs if 300 <= secs <= 90 * 86400 else None


# ------------------------------------------------------------------- estado
def active(ctx, uid: int):
    row = ctx.db.guest_get(uid)
    if row and not row["revoked"] and row["expires_ts"] > time.time():
        return row
    return None


def previous(ctx, uid: int):
    return ctx.db.guest_get(uid)


def is_active(ctx, uid: int) -> bool:
    return active(ctx, uid) is not None and not cfg(ctx)["paused"]


def key_for(ctx, uid: int) -> Optional[ScopedKey]:
    if not ctx.owner_id or not is_active(ctx, uid):
        return None
    owner_key = ctx.db.get_key(ctx.owner_id)
    if not owner_key:
        return None
    return ScopedKey(owner_key, uid, ctx.db)


def seconds_left(ctx, uid: int) -> int:
    row = active(ctx, uid)
    return max(0, int(row["expires_ts"] - time.time())) if row else 0


def trial_available(ctx, uid: int) -> bool:
    """¿Puede este usuario activar él mismo una prueba (modo abierto)?"""
    c = cfg(ctx)
    return bool(c["open"] and not c["paused"] and not ctx.db.get_key(uid) and previous(ctx, uid) is None and ctx.db.get_key(ctx.owner_id) and len(ctx.db.guests(True)) < c["max_guests"])


# --------------------------------------------------------------- invitaciones
def new_code() -> str:
    return secrets.token_urlsafe(6)


def create_invite(ctx, max_uses: int, duration_s: int, valid_for_s: int, note: str = "") -> str:
    code = new_code()
    ctx.db.invite_create(code, max(1, max_uses), duration_s, int(time.time()) + valid_for_s if valid_for_s else 0, note)
    return code


def link_for(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start=g_{code}"


def redeem(ctx, uid: int, name: str, code: str) -> str:
    """Canjea una invitación. Devuelve: ok | own_key | already | used_before | bad | revoked | expired_link | used_up | paused | full | no_owner_key"""
    c = cfg(ctx)
    if ctx.db.get_key(uid):
        return "own_key"
    if c["paused"]:
        return "paused"
    if active(ctx, uid):
        return "already"
    if previous(ctx, uid) is not None:
        return "used_before"
    inv = ctx.db.invite_get(code)
    if inv is None:
        return "bad"
    if inv["revoked"]:
        return "revoked"
    if inv["redeem_until"] and inv["redeem_until"] <= time.time():
        return "expired_link"
    if inv["uses"] >= inv["max_uses"]:
        return "used_up"
    if not ctx.db.get_key(ctx.owner_id):
        return "no_owner_key"
    if len(ctx.db.guests(True)) >= c["max_guests"]:
        return "full"
    if not ctx.db.invite_use(code):
        return "used_up"
    ctx.db.guest_add(uid, code, int(time.time()) + int(inv["duration_s"]), name)
    return "ok"


def open_trial(ctx, uid: int, name: str) -> str:
    if not trial_available(ctx, uid):
        return "denied"
    ctx.db.guest_add(uid, None, int(time.time()) + cfg(ctx)["open_s"], name)
    return "ok"


def extend(ctx, uid: int, seconds: int) -> None:
    row = ctx.db.guest_get(uid)
    if not row:
        return
    base = max(int(row["expires_ts"]), int(time.time()))
    ctx.db.guest_set(uid, expires_ts=base + seconds, revoked=0, notified=0, ended=0)


# ------------------------------------------------------------------- límites
async def check_quota(ctx, uid: int, key, kind: str) -> None:
    if not isinstance(key, ScopedKey):
        return
    c = cfg(ctx)
    if kind == "w" and not c["web"]:
        raise GuestLimit("En el modo prueba no se pueden enviar enlaces web. Puedes enviar torrents o magnets.")
    sent_today = ctx.db.guest_sent_today(uid)
    if sent_today >= c["daily"]:
        raise GuestLimit(f"Has llegado al límite del modo prueba: {c['daily']} envíos al día. Vuelve mañana.")
    if len(ctx.db.guest_claims(uid)) >= c["max_items"]:
        raise GuestLimit(f"Has llegado al máximo de {c['max_items']} elementos del modo prueba. Borra alguno desde 📥 Mis descargas.")
    try:
        mine = await ctx.tb.mylist(key)
    except TorBoxError:
        return
    running = sum(torrent_status(t) in ("active", "queued", "stalled", "paused") for t in mine)
    if running >= c["max_active"]:
        raise GuestLimit(f"Ya tienes {running} descargas en curso (máximo {c['max_active']} a la vez en el modo prueba). Espera a que termine alguna.")


async def enforce_size(ctx, uid: int, key, kind: str, item: Optional[dict]) -> None:
    """Si el elemento pesa más que el límite, se borra y se avisa."""
    if not isinstance(key, ScopedKey) or not item:
        return
    limit = cfg(ctx)["max_gb"]
    size = int(item.get("size") or 0)
    if limit and size > limit * GB:
        try:
            await ctx.tb.control(key, int(item["id"]), "delete", kind=kind)
        except TorBoxError:
            pass
        raise GuestLimit(f"Es demasiado grande para el modo prueba ({size / GB:.1f} GB; máximo {limit} GB). Lo he quitado.")


def claim(ctx, uid: int, kind: str, tb_id: int, created: bool) -> None:
    ctx.db.guest_claim(uid, kind, tb_id, created)
    if created:
        ctx.db.guest_count_send(uid)  # solo un contador para el cupo diario


# ------------------------------------------------------------- fin del acceso
async def purge_items(ctx, uid: int) -> int:
    """Quita todo lo del invitado; lo que creó él (y nadie más reclama) se borra de la cuenta del dueño."""
    owner_key = ctx.db.get_key(ctx.owner_id)
    n = 0
    for row in ctx.db.guest_claims(uid):
        kind, tb_id = row["kind"], int(row["tb_id"])
        ctx.db.guest_unclaim(uid, kind, tb_id)
        if ctx.db.guest_holders(kind, tb_id) == 0 and ctx.db.guest_was_created(kind, tb_id):
            ctx.db.guest_forget_created(kind, tb_id)
            if owner_key and tb_id > 0:
                try:
                    await ctx.tb.control(owner_key, tb_id, "delete", kind=kind)
                    n += 1
                except TorBoxError as exc:
                    if exc.code != "ITEM_NOT_FOUND":
                        log.warning("No pude borrar un elemento del invitado: %s", exc)
    for r in ctx.db.tracked_for(uid):
        ctx.db.remove_tracked(uid, r["tb_id"], r["kind"])
    return n


async def end_guest(ctx, uid: int, *, revoked: bool, notify: bool = True) -> int:
    from . import screens

    purged = 0
    if cfg(ctx)["purge"]:
        purged = await purge_items(ctx, uid)
    else:
        for row in ctx.db.guest_claims(uid):
            ctx.db.guest_unclaim(uid, row["kind"], int(row["tb_id"]))
    ctx.db.guest_set(uid, ended=1, **({"revoked": 1} if revoked else {}))
    if notify:
        try:
            await ctx.render.send(uid, screens.guest_ended(revoked))
        except Exception:
            pass
    return purged


async def maintain(ctx) -> None:
    """Se llama en cada ciclo del seguimiento: caduca accesos y avisa antes de que terminen."""
    from . import screens

    now = int(time.time())
    for g in ctx.db.guests():
        uid = int(g["user_id"])
        if g["ended"]:
            continue
        if g["revoked"] or g["expires_ts"] <= now:
            await end_guest(ctx, uid, revoked=bool(g["revoked"]))
            continue
        left = g["expires_ts"] - now
        if left <= 3600 and not g["notified"] and (g["expires_ts"] - g["start_ts"]) > 2 * 3600:
            ctx.db.guest_set(uid, notified=1)
            try:
                await ctx.render.send(uid, screens.guest_ending_soon(left))
            except Exception:
                pass


async def enforce_all_sizes(ctx, uid: int, key, kind: str, items: list[dict]) -> None:
    """Revisión periódica (tracker): borra lo que, ya con metadatos, supere el tamaño máximo."""
    from . import screens

    if not isinstance(key, ScopedKey):
        return
    for t in items:
        try:
            await enforce_size(ctx, uid, key, kind, t)
        except GuestLimit as exc:
            try:
                await ctx.render.send(uid, screens.error(f"«{(t.get('name') or '')[:60]}»: {exc.text}"))
            except Exception:
                pass



