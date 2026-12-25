"""Cliente de la API de TorBox (https://api.torbox.app/v1/api).

Todas las llamadas llevan la API key del propio usuario (cada usuario usa su cuenta).
Referencia: respuesta estándar {"success": bool, "error": code|null, "detail": str, "data": ...}.
Límites: 300 peticiones/min por clave; 60/hora para añadir torrents que no están en caché.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Iterable, Optional

import aiohttp

from . import config
from .search.models import normalize_hash

log = logging.getLogger(__name__)

AUTH_ERRORS = {"NO_AUTH", "BAD_TOKEN", "AUTH_ERROR", "OAUTH_VERIFICATION_ERROR"}

_MESSAGES = {
    "NO_AUTH": "Tu API key no es válida o ha caducado.",
    "BAD_TOKEN": "Tu API key no es válida o ha caducado.",
    "AUTH_ERROR": "Tu API key no es válida o ha caducado.",
    "OAUTH_VERIFICATION_ERROR": "Tu API key no es válida o ha caducado.",
    "PLAN_RESTRICTED_FEATURE": "Tu plan de TorBox no incluye esta función.",
    "MONTHLY_LIMIT": "Has alcanzado el límite mensual de tu plan de TorBox.",
    "COOLDOWN_LIMIT": "TorBox te pide esperar un poco antes de añadir más torrents.",
    "ACTIVE_LIMIT": "Ya tienes el máximo de descargas activas en TorBox.",
    "DOWNLOAD_TOO_LARGE": "Es demasiado grande para tu plan de TorBox.",
    "BOZO_TORRENT": "El torrent o el magnet no es válido.",
    "BOZO_FILE": "El archivo .torrent no es válido.",
    "DUPLICATE_ITEM": "Ya lo tienes en TorBox.",
    "ITEM_NOT_FOUND": "Ya no existe en TorBox.",
    "LINK_OFFLINE": "El enlace no está disponible ahora mismo.",
    "UNSUPPORTED_SITE": "TorBox no admite descargas desde esa web.",
    "INVALID_URL": "Ese enlace no es válido.",
    "NETWORK": "No se pudo conectar con TorBox. Inténtalo de nuevo en unos segundos.",
    "TIMEOUT": "TorBox tardó demasiado en responder.",
    "RATE_LIMIT": "Demasiadas peticiones a TorBox. Espera un momento.",
}


class ScopedKey(str):
    """La API key del dueño cuando la usa un invitado: se comporta como un `str` normal, pero el cliente solo
    deja ver y gestionar lo que ese invitado ha añadido (así nadie ve los archivos de los demás)."""

    def __new__(cls, raw: str, uid: int, db) -> "ScopedKey":
        obj = super().__new__(cls, raw)
        obj.uid, obj.db = uid, db
        return obj

    def allowed(self, kind: str) -> set[int]:
        return self.db.guest_ids(self.uid, kind)

    def raw(self) -> str:
        return "".join(list(self))  # str normal, sin el alcance


def unscoped(key: str) -> str:
    return key.raw() if isinstance(key, ScopedKey) else key


class TorBoxError(Exception):
    def __init__(self, code: str, detail: str = "", status: int = 0):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail, self.status = code, detail, status

    @property
    def is_auth(self) -> bool:
        return self.code in AUTH_ERRORS

    @property
    def user_message(self) -> str:
        if self.code in _MESSAGES:
            return _MESSAGES[self.code]
        return f"TorBox respondió con un error ({self.code}). {self.detail}".strip()[:300]


_BASE = {"d": "/torrents", "w": "/webdl"}
# Sembrado (seed) en TorBox: 1 = automático, 2 = sembrar, 3 = no sembrar. Sembrar solo sirve para devolver
# tráfico al enjambre (útil en trackers privados) y ocupa una descarga activa de tu plan mientras dura,
# así que el bot envía siempre «no sembrar».
SEED_OFF = 3


def _b(value: bool) -> str:
    return "true" if value else "false"


class TorBoxClient:
    def __init__(self, http, base: Optional[str] = None):
        self.http = http
        self.base = (base or config.TORBOX_API).rstrip("/")
        self._sem = asyncio.Semaphore(10)
        self._hosters: Optional[tuple[float, list[str]]] = None

    async def _request(
        self,
        key: str,
        method: str,
        path: str,
        *,
        params: Optional[dict] = None,
        json: Any = None,
        form: Optional[aiohttp.FormData] = None,
        timeout: float = 25,
        retries: int = 2,
        auth_header: bool = True,
    ) -> dict:
        url = f"{self.base}{path}"
        headers = {"Authorization": f"Bearer {key}"} if auth_header else {}
        last: Optional[TorBoxError] = None
        for attempt in range(retries + 1):
            try:
                async with self._sem:
                    kwargs: dict[str, Any] = dict(headers=headers, params=params, timeout=aiohttp.ClientTimeout(total=timeout))
                    if json is not None:
                        kwargs["json"] = json
                    if form is not None:
                        kwargs["data"] = form
                    async with self.http.session.request(method, url, **kwargs) as resp:
                        status = resp.status
                        text = await resp.text()
                try:
                    import json as _json

                    body = _json.loads(text) if text else {}
                except ValueError:
                    body = {}
                if not isinstance(body, dict):
                    body = {"data": body}
                code = body.get("error")
                detail = str(body.get("detail") or "")
                if status in (401, 403) and not code:
                    code = "BAD_TOKEN"
                if status == 429:
                    raise TorBoxError("RATE_LIMIT", detail, status)
                if status >= 500 and attempt < retries:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                if status >= 400 or body.get("success") is False or (code and body.get("success") is not True):
                    raise TorBoxError(str(code or f"HTTP_{status}"), detail, status)
                return body
            except TorBoxError as exc:
                if exc.code == "RATE_LIMIT" and attempt < retries:
                    await asyncio.sleep(2 * (attempt + 1))
                    last = exc
                    continue
                raise
            except asyncio.TimeoutError:
                last = TorBoxError("TIMEOUT")
            except aiohttp.ClientError as exc:
                last = TorBoxError("NETWORK", str(exc))
            if attempt < retries:
                await asyncio.sleep(1 + attempt)
        raise last or TorBoxError("NETWORK")

    # ------------------------------------------------------------------ cuenta
    async def me(self, key: str) -> dict:
        if isinstance(key, ScopedKey):
            raise TorBoxError("GUEST", "Los invitados no pueden consultar la cuenta")
        body = await self._request(key, "GET", "/user/me", params={"settings": "false"}, retries=1)
        return body.get("data") or {}

    # ----------------------------------------------------------------- torrents
    async def mylist(self, key: str, item_id: Optional[int] = None, limit: int = 200, kind: str = "d") -> list[dict]:
        """Lista de torrents (kind='d') o de enlaces web (kind='w'). Con item_id devuelve solo ese."""
        allowed = key.allowed(kind) if isinstance(key, ScopedKey) else None
        if allowed is not None and item_id is not None and int(item_id) not in allowed:
            return []  # un invitado solo ve lo suyo
        params: dict[str, Any] = {"bypass_cache": "true"}
        if item_id is not None:
            params["id"] = item_id
        else:
            params["limit"] = 1000
        body = await self._request(key, "GET", f"{_BASE[kind]}/mylist", params=params)
        data = body.get("data")
        if data is None or data is False:
            return []
        out = [data] if isinstance(data, dict) else [d for d in data if isinstance(d, dict)]
        if allowed is not None:
            out = [d for d in out if d.get("id") is not None and int(d["id"]) in allowed]
        return out

    @staticmethod
    def _guard(key: str, kind: str, item_id: int) -> None:
        if isinstance(key, ScopedKey) and int(item_id) not in key.allowed(kind):
            raise TorBoxError("ITEM_NOT_FOUND", "no es tuyo")

    async def check_cached(self, key: str, hashes: Iterable[str]) -> set[str]:
        """Devuelve el conjunto de infohashes que ya están en la caché de TorBox."""
        wanted = [h for h in dict.fromkeys(normalize_hash(h) for h in hashes) if h]
        cached: set[str] = set()
        for i in range(0, len(wanted), 60):
            chunk = wanted[i : i + 60]
            body = await self._request(
                key, "POST", "/torrents/checkcached", params={"format": "list", "list_files": "false"}, json={"hashes": chunk}, timeout=20, retries=1
            )
            data = body.get("data")
            if isinstance(data, dict):
                cached |= {normalize_hash(h) or h.lower() for h in data.keys()}
            elif isinstance(data, list):
                for item in data:
                    h = normalize_hash(item.get("hash") if isinstance(item, dict) else item)
                    if h:
                        cached.add(h)
        return cached

    async def create_magnet(self, key: str, magnet: str, *, seed: int = SEED_OFF, name: Optional[str] = None, as_queued: bool = False) -> dict:
        form = aiohttp.FormData()
        form.add_field("magnet", magnet)
        form.add_field("seed", str(seed))
        form.add_field("allow_zip", "true")
        if as_queued:
            form.add_field("as_queued", "true")
        if name:
            form.add_field("name", name[:200])
        body = await self._request(key, "POST", "/torrents/createtorrent", form=form, timeout=40, retries=1)
        return {**(body.get("data") or {}), "_detail": body.get("detail") or ""}

    async def create_file(self, key: str, filename: str, content: bytes, *, seed: int = SEED_OFF, as_queued: bool = False) -> dict:
        form = aiohttp.FormData()
        form.add_field("file", content, filename=filename or "file.torrent", content_type="application/x-bittorrent")
        form.add_field("seed", str(seed))
        form.add_field("allow_zip", "true")
        if as_queued:
            form.add_field("as_queued", "true")
        body = await self._request(key, "POST", "/torrents/createtorrent", form=form, timeout=60, retries=1)
        return {**(body.get("data") or {}), "_detail": body.get("detail") or ""}

    async def control(self, key: str, item_id: int, operation: str, kind: str = "d") -> None:
        """operation: delete | reannounce | resume (los dos últimos solo en torrents)"""
        self._guard(key, kind, item_id)
        if isinstance(key, ScopedKey) and operation == "delete":
            # un invitado «borra» = suelta lo suyo; solo se borra de TorBox si lo creó un invitado y ya nadie más lo tiene
            key.db.guest_unclaim(key.uid, kind, item_id)
            if key.db.guest_holders(kind, item_id) > 0 or not key.db.guest_was_created(kind, item_id):
                return
            key.db.guest_forget_created(kind, item_id)
        if kind == "w":
            await self._request(key, "POST", "/webdl/controlwebdownload", json={"webdl_id": int(item_id), "operation": operation}, retries=1)
        else:
            await self._request(key, "POST", "/torrents/controltorrent", json={"torrent_id": int(item_id), "operation": operation}, retries=1)

    async def request_link(self, key: str, item_id: int, file_id: Optional[int] = None, zip_link: bool = False, kind: str = "d") -> str:
        """Crea al momento un enlace de descarga directa (no es un enlace fijo: TorBox lo genera cada vez)."""
        self._guard(key, kind, item_id)
        params: dict[str, Any] = {"token": key, ("web_id" if kind == "w" else "torrent_id"): item_id, "redirect": "false"}
        if zip_link:
            params["zip_link"] = _b(True)
        else:
            params["file_id"] = 0 if file_id is None else file_id
        body = await self._request(key, "GET", f"{_BASE[kind]}/requestdl", params=params, auth_header=False, retries=1)
        link = body.get("data")
        if not isinstance(link, str) or not re.match(r"^https?://", link):
            raise TorBoxError("LINK_OFFLINE", "TorBox no devolvió un enlace")
        return link

    # ---------------------------------------------------------------- enlaces web
    async def hosters(self, key: Optional[str] = None) -> list[str]:
        """Nombres de los sitios compatibles con las descargas web (caché de 6 h). [] si no se pudo consultar."""
        now = time.time()
        if self._hosters and now - self._hosters[0] < 6 * 3600:
            return self._hosters[1]
        try:
            body = await self._request(str(key or ""), "GET", "/webdl/hosters", retries=1, auth_header=bool(key))
        except TorBoxError:
            return self._hosters[1] if self._hosters else []
        data = body.get("data")
        names: list[str] = []
        for item in data if isinstance(data, list) else []:
            n = item.get("name") if isinstance(item, dict) else item
            if isinstance(n, str) and n.strip() and n.strip() not in names:
                names.append(n.strip())
        names.sort(key=str.lower)
        if names:
            self._hosters = (now, names)
        return names

    async def create_webdl(self, key: str, link: str, *, as_queued: bool = False) -> dict:
        form = aiohttp.FormData()
        form.add_field("link", link)
        if as_queued:
            form.add_field("as_queued", "true")
        body = await self._request(key, "POST", "/webdl/createwebdownload", form=form, timeout=40, retries=1)
        return {**(body.get("data") or {}), "_detail": body.get("detail") or ""}


# ------------------------------------------------------------------- helpers
PLAN_NAMES = {0: "Free", 1: "Essential", 2: "Pro", 3: "Standard"}


def torrent_status(t: dict) -> str:
    """Clasifica un torrent de TorBox: done | active | queued | stalled | paused | error."""
    state = str(t.get("download_state") or "").lower()
    progress = float(t.get("progress") or 0)
    if "error" in state or "missingfiles" in state or "failed" in state:
        return "error"
    if t.get("download_finished") or progress >= 0.999 or state in {"cached", "completed", "uploading", "seeding", "stalledup", "forcedup", "queuedup"}:
        return "done"
    if "paused" in state:
        return "paused"
    if "stalled" in state:
        return "stalled"
    if "queued" in state or state in {"allocating"}:
        return "queued"
    return "active"
