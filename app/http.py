"""Cliente HTTP compartido (una sola sesión aiohttp para todo el bot)."""
from __future__ import annotations

import json
from typing import Any, Optional

import aiohttp

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) TorBoxBot/2.0"


class Http:
    def __init__(self) -> None:
        self._session: Optional[aiohttp.ClientSession] = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=60, ttl_dns_cache=300),
                headers={"User-Agent": USER_AGENT},
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def get_text(self, url: str, headers: Optional[dict] = None, timeout: float = 9) -> str:
        async with self.session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            if r.status >= 400:
                raise aiohttp.ClientResponseError(r.request_info, r.history, status=r.status, message=f"HTTP {r.status}")
            return await r.text()

    async def get_json(self, url: str, headers: Optional[dict] = None, timeout: float = 9) -> Any:
        return json.loads(await self.get_text(url, headers=headers, timeout=timeout))

    async def post_json(self, url: str, body: Any, headers: Optional[dict] = None, timeout: float = 9) -> Any:
        async with self.session.post(url, json=body, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            if r.status >= 400:
                raise aiohttp.ClientResponseError(r.request_info, r.history, status=r.status, message=f"HTTP {r.status}")
            return json.loads(await r.text())
