"""Texto libre y archivos: búsqueda, magnets, .torrent y la clave de TorBox."""
from __future__ import annotations

import io
import ipaddress
import logging
import re
import time
import socket
from typing import Optional
from urllib.parse import urljoin, urlparse

import aiohttp
from aiogram import F, Router
from aiogram.types import Message

from .. import screens
from ..context import Ctx
from ..search.models import build_magnet, normalize_hash
from ..services import Busy, Submitted, submit_file, submit_magnet
from ..torbox import TorBoxError
from ..ui.blocks import Screen, b
from ..util import clip
from .common import tb_failure, uid_of
from .downloads import _clean_url as clean_url, send_link
from .search import start_search

log = logging.getLogger(__name__)
router = Router(name="text")
router.message.filter(F.chat.type == "private")

MAGNET_RX = re.compile(r"magnet:\?[^\s]+", re.I)
URL_RX = re.compile(r"^https?://\S+$", re.I)
MAX_TORRENT_BYTES = 5 * 1024 * 1024


# --------------------------------------------------------------- clave de TorBox
async def handle_key(ctx: Ctx, message: Message, text: str) -> None:
    uid = uid_of(message)
    key = text.strip().strip("`'\"<>")
    try:  # la clave es secreta: la quito del chat enseguida
        await message.delete()
    except Exception:
        pass
    if " " in key or not (10 <= len(key) <= 100):
        await ctx.render.send(message.chat.id, screens.key_invalid("Esa clave no tiene el formato de una API Key de TorBox."))
        return
    try:
        info = await ctx.tb.me(key)
    except TorBoxError as exc:
        if exc.is_auth:
            await ctx.render.send(message.chat.id, screens.key_invalid(exc.user_message))
        else:
            await ctx.render.send(message.chat.id, screens.key_invalid(f"No pude verificarla ahora mismo. {exc.user_message}"))
        return
    ctx.db.set_key(uid, key)
    ctx.account_cache[uid] = (time.time(), info)
    ctx.state.clear(uid)
    await ctx.render.send(message.chat.id, screens.key_saved(info))


# ------------------------------------------------------------------- añadir
def _added_or_error(sub: Submitted) -> Screen:
    if sub.duplicate:
        return screens.notice("ℹ️ Ya lo tenías", [b(clip(sub.name, 120)), " ya está en tu cuenta de TorBox."], extra=[[screens.Btn("📥 Mis descargas", cb="m:dl", style="primary")]])
    return screens.added(sub.name, sub.info, queued=sub.queued, tb_id=sub.tb_id)


async def _need_key(ctx: Ctx, message: Message) -> Optional[str]:
    key = ctx.key_of(uid_of(message))
    if not key:
        await ctx.render.send(message.chat.id, screens.need_key())
    return key


async def add_magnets(ctx: Ctx, message: Message, magnets: list[str]) -> None:
    uid = uid_of(message)
    key = await _need_key(ctx, message)
    if not key:
        return
    subs: list[Submitted] = []
    for mg in magnets[:5]:
        try:
            subs.append(await submit_magnet(ctx, uid, key, mg, source="magnet"))
        except Busy:
            continue
        except TorBoxError as exc:
            await tb_failure(ctx, message, exc)
            if exc.is_auth:
                return
        except Exception:
            log.exception("Error añadiendo magnet")
            await ctx.render.send(message.chat.id, screens.error("No pude añadir ese magnet."))
    if len(subs) == 1:
        await ctx.render.send(message.chat.id, _added_or_error(subs[0]))
    elif subs:
        from ..ui.blocks import Bullets

        await ctx.render.send(
            message.chat.id,
            Screen(
                [screens.H(f"✅ {len(subs)} enviados a TorBox"), Bullets([clip(s.name, 90) for s in subs])],
                [[screens.Btn("📥 Mis descargas", cb="m:dl", style="primary")], [screens.HOME_BTN]],
            ),
        )


async def add_file_bytes(ctx: Ctx, message: Message, filename: str, content: bytes) -> None:
    uid = uid_of(message)
    key = await _need_key(ctx, message)
    if not key:
        return
    if not (content.startswith(b"d") and b"info" in content[:4096]):
        await ctx.render.send(message.chat.id, screens.error("Ese archivo no parece un .torrent válido."))
        return
    try:
        sub = await submit_file(ctx, uid, key, filename, content)
    except TorBoxError as exc:
        return await tb_failure(ctx, message, exc)
    except Exception:
        log.exception("Error añadiendo .torrent")
        return await ctx.render.send(message.chat.id, screens.error("No pude añadir ese archivo."))
    await ctx.render.send(message.chat.id, _added_or_error(sub))


def _is_public_host(host: str) -> bool:
    """Evita que el bot haga peticiones a la red local del servidor (SSRF)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


async def fetch_torrent(ctx: Ctx, url: str) -> Optional[bytes]:
    """Descarga un .torrent pequeño (metadatos, máx. 5 MB) siguiendo hasta 3 redirecciones públicas."""
    for _ in range(4):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or not _is_public_host(parsed.hostname):
            return None
        async with ctx.http.session.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                url = urljoin(url, resp.headers["Location"])
                continue
            if resp.status != 200:
                return None
            ctype = resp.headers.get("Content-Type", "").lower()
            if "html" in ctype or (resp.content_length or 0) > MAX_TORRENT_BYTES:
                return None  # una página web o un archivo grande: no es un .torrent
            data = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                data += chunk
                if len(data) > MAX_TORRENT_BYTES:
                    return None
            return bytes(data)
    return None


async def add_url(ctx: Ctx, message: Message, url: str) -> None:
    try:
        content = await fetch_torrent(ctx, url)
    except Exception:
        content = None
    if not content or not content.startswith(b"d"):
        # No es un .torrent: lo ofrezco como enlace web (descarga directa desde un hoster, vía TorBox)
        ctx.state.hold_link(uid_of(message), url)
        await ctx.render.send(message.chat.id, screens.link_offer(url))
        return
    name = urlparse(url).path.rsplit("/", 1)[-1] or "archivo.torrent"
    await add_file_bytes(ctx, message, name, content)


# ------------------------------------------------------------------ handlers
@router.message(F.document)
async def on_document(message: Message, ctx: Ctx) -> None:
    doc = message.document
    name = doc.file_name or "archivo.torrent"
    if not name.lower().endswith(".torrent"):
        await ctx.render.send(message.chat.id, screens.notice("📎 Archivo no válido", "Solo acepto archivos .torrent. También puedes pegar un magnet o escribir lo que buscas."))
        return
    if (doc.file_size or 0) > MAX_TORRENT_BYTES:
        await ctx.render.send(message.chat.id, screens.error("Ese .torrent es demasiado grande (máx. 5 MB)."))
        return
    buf = io.BytesIO()
    await ctx.bot.download(doc, destination=buf)
    await add_file_bytes(ctx, message, name, buf.getvalue())


async def _pending_input(ctx: Ctx, message: Message, uid: int, kind: str, payload: str, text: str) -> None:
    if kind == "search":
        ctx.state.clear(uid)
        return await start_search(ctx, message, text)
    if kind == "link":
        ctx.state.clear(uid)
        url = clean_url(text)
        if not url:
            return await ctx.render.send(message.chat.id, screens.error("Eso no parece un enlace http(s). Pega la dirección completa."))
        return await send_link(ctx, message, url)
    if kind.startswith("admin:g") and ctx.is_admin(uid):
        from .guest_admin import handle_input as handle_guest_input

        return await handle_guest_input(ctx, message, kind, payload, text)
    if kind.startswith("admin:") and ctx.is_admin(uid):
        from .admin import handle_input

        return await handle_input(ctx, message, kind, payload, text)
    ctx.state.clear(uid)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message, ctx: Ctx) -> None:
    uid = uid_of(message)
    text = (message.text or "").strip()
    pending = ctx.state.pending(uid)
    if pending:
        kind, payload = pending
        if kind == "key":
            return await handle_key(ctx, message, text)
        if kind in ("search", "link") or kind.startswith("admin:"):
            # La respuesta del usuario actualiza el mensaje del menú (no crea otro) y su texto se quita del chat.
            ctx.render.reuse_panel(message.chat.id)
            try:
                await message.delete()
            except Exception:
                pass
            try:
                return await _pending_input(ctx, message, uid, kind, payload, text)
            finally:
                ctx.render.release_panel(message.chat.id)
        ctx.state.clear(uid)

    magnets = MAGNET_RX.findall(text)
    if magnets:
        return await add_magnets(ctx, message, magnets)
    h = normalize_hash(text)
    if h:
        return await add_magnets(ctx, message, [build_magnet(h)])
    if URL_RX.match(text):
        return await add_url(ctx, message, text)
    await start_search(ctx, message, text)


@router.message(~F.text & ~F.document)
async def on_other_content(message: Message, ctx: Ctx) -> None:
    await ctx.render.send(message.chat.id, screens.notice("🤷 Eso no lo entiendo", "Escribe lo que quieres buscar, pega un magnet o envíame un archivo .torrent."))


@router.message(F.text.startswith("/"))
async def on_unknown_command(message: Message, ctx: Ctx) -> None:
    await ctx.render.send(message.chat.id, screens.notice("🤔 No conozco ese comando", "Usa el menú o escribe directamente lo que quieres buscar."))
