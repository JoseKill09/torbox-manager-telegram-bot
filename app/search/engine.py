"""Motor de búsqueda: lanza los buscadores en paralelo, fusiona, filtra y ordena."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .. import config
from .models import Result, looks_adult
from .providers import BUILTIN_CLASSES, CUSTOM_KINDS, Provider

log = logging.getLogger(__name__)

CACHE_TTL = 600
BREAKER_FAILS = 3
BREAKER_PAUSE = 120


@dataclass
class Spec:
    name: str
    label: str
    kind: str  # builtin | torznab | url
    cls: type

    @property
    def custom(self) -> bool:
        return self.kind != "builtin"


@dataclass
class ProviderStatus:
    name: str
    label: str = ""
    ok: bool = True
    count: int = 0
    ms: int = 0
    error: str = ""
    skipped: bool = False


@dataclass
class Health:
    fails: int = 0
    last_fail: float = 0.0
    last_ok: float = 0.0
    last_ms: int = 0
    last_error: str = ""


@dataclass
class Outcome:
    results: list[Result] = field(default_factory=list)
    statuses: list[ProviderStatus] = field(default_factory=list)
    from_cache: bool = False


def _short_error(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, asyncio.TimeoutError):
        return "tiempo agotado"
    from .providers import friendly_error

    return friendly_error(exc)[:90] or text[:80]


class SearchEngine:
    def __init__(self, http, db):
        self.http = http
        self.db = db
        self._health: dict[str, Health] = {}
        self._cache: dict[tuple, tuple[float, Outcome]] = {}

    # ------------------------------------------------------------ registro
    def _customs(self) -> list[dict]:
        try:
            data = json.loads(self.db.get_setting("custom.list", "[]") or "[]")
        except ValueError:
            return []
        return [d for d in data if isinstance(d, dict) and d.get("id") and d.get("kind") in CUSTOM_KINDS]

    def specs(self) -> list[Spec]:
        removed = self.removed_builtins()
        out = [Spec(n, c.label, "builtin", c) for n, c in BUILTIN_CLASSES.items() if n not in removed]
        out += [Spec(d["id"], str(d.get("name") or d["id"])[:30], d["kind"], CUSTOM_KINDS[d["kind"]]) for d in self._customs()]
        return out

    def removed_builtins(self) -> list[str]:
        return [n for n in BUILTIN_CLASSES if self.db.get_setting(f"removed.{n}", "") == "1"]

    def remove_builtin(self, name: str) -> None:
        if name in BUILTIN_CLASSES:
            self.invalidate()
            self.db.set_setting(f"removed.{name}", "1")
            self._health.pop(name, None)

    def restore_builtins(self) -> None:
        self.invalidate()
        for n in BUILTIN_CLASSES:
            self.db.set_setting(f"removed.{n}", None)

    def spec(self, name: str) -> Optional[Spec]:
        return next((s for s in self.specs() if s.name == name), None)

    def label(self, name: str) -> str:
        sp = self.spec(name)
        return sp.label if sp else name

    def labels(self) -> dict[str, str]:
        return {s.name: s.label for s in self.specs()}

    def invalidate(self) -> None:
        """Olvida los resultados guardados (se llama cuando el admin cambia algún buscador)."""
        self._cache.clear()

    def health(self, name: str) -> Health:
        return self._health.setdefault(name, Health())

    def reset_health(self, name: Optional[str] = None) -> None:
        for n in [name] if name else list(self._health):
            self.health(n).fails = 0

    # --- buscadores personalizados (los añade el admin)
    def add_custom(self, kind: str, name: str, url: str, key: str = "") -> str:
        if kind not in CUSTOM_KINDS:
            raise ValueError("tipo desconocido")
        self.invalidate()
        seq = int(self.db.get_setting("custom.seq", "0") or 0) + 1
        self.db.set_setting("custom.seq", str(seq))
        pid = f"x{seq}"
        items = self._customs() + [{"id": pid, "kind": kind, "name": name.strip()[:30], "url": url.strip()}]
        self.db.set_setting("custom.list", json.dumps(items))
        if key:
            self.db.set_setting(f"custom.{pid}.key", key.strip(), secret=True)
        self.db.set_setting(f"prov.{pid}", "1")
        return pid

    def update_custom(self, pid: str, **fields) -> None:
        self.invalidate()
        items = self._customs()
        for d in items:
            if d["id"] == pid:
                for k in ("name", "url"):
                    if k in fields:
                        d[k] = str(fields[k]).strip()[: 30 if k == "name" else 500]
        self.db.set_setting("custom.list", json.dumps(items))
        if "key" in fields:
            self.db.set_setting(f"custom.{pid}.key", (fields["key"] or "").strip() or None, secret=True)

    def remove_custom(self, pid: str) -> None:
        self.invalidate()
        self.db.set_setting("custom.list", json.dumps([d for d in self._customs() if d["id"] != pid]))
        self.db.set_setting(f"custom.{pid}.key", None)
        self.db.set_setting(f"prov.{pid}", None)
        self._health.pop(pid, None)

    # ------------------------------------------------------------ ajustes
    def provider_config(self, name: str) -> dict:
        sp = self.spec(name)
        if sp is None:
            return {}
        if sp.custom:
            d = next((x for x in self._customs() if x["id"] == name), {})
            return {"url": d.get("url", ""), "key": self.db.get_setting(f"custom.{name}.key", "", secret=True) or ""}
        return {"url": self.db.get_setting(f"url.{name}", "") or ""}

    def set_url(self, name: str, url: Optional[str]) -> None:
        self.invalidate()
        sp = self.spec(name)
        if sp is None:
            return
        if sp.custom:
            self.update_custom(name, url=url or "")
        else:
            self.db.set_setting(f"url.{name}", url or None)

    def default_enabled(self, spec: Spec) -> bool:
        return bool(getattr(spec.cls, "default_on", True))

    def globally_enabled(self, name: str) -> bool:
        sp = self.spec(name)
        if sp is None:
            return False
        if self.db.get_setting(f"prov.{name}", "1" if self.default_enabled(sp) else "0") != "1":
            return False
        return bool(self.provider_config(name).get("url")) if sp.custom else True

    def set_enabled(self, name: str, on: bool) -> None:
        self.invalidate()
        self.db.set_setting(f"prov.{name}", "1" if on else "0")

    def available(self) -> list[str]:
        return [s.name for s in self.specs() if self.globally_enabled(s.name)]

    def enabled_for(self, prefs: dict) -> list[str]:
        user = prefs.get("sources") or {}
        return [n for n in self.available() if user.get(n, True)]

    def _make(self, name: str) -> Provider:
        sp = self.spec(name)
        if sp is None:
            raise KeyError(name)
        inst = sp.cls(self.http, self.provider_config(name))
        inst.name, inst.label = sp.name, sp.label
        return inst

    # --------------------------------------------------------------- search
    async def test(self, name: str, query: str = "ubuntu") -> ProviderStatus:
        """Prueba un buscador concreto (ignora el cortacircuitos)."""
        self.reset_health(name)
        return (await self._run_one(name, query))[0]

    async def _run_one(self, name: str, query: str) -> tuple[ProviderStatus, list[Result]]:
        h = self.health(name)
        label = self.label(name)
        if h.fails >= BREAKER_FAILS and time.time() - h.last_fail < BREAKER_PAUSE:
            return ProviderStatus(name, label, ok=False, skipped=True, error="en pausa tras varios fallos"), []
        started = time.perf_counter()
        try:
            results = await asyncio.wait_for(self._make(name).search(query), timeout=config.SEARCH_TIMEOUT + 2)
            ms = int((time.perf_counter() - started) * 1000)
            h.fails, h.last_ok, h.last_ms, h.last_error = 0, time.time(), ms, ""
            return ProviderStatus(name, label, True, len(results), ms), results
        except Exception as exc:  # cada buscador falla de forma aislada
            ms = int((time.perf_counter() - started) * 1000)
            h.fails += 1
            h.last_fail, h.last_ms, h.last_error = time.time(), ms, _short_error(exc)
            log.warning("Buscador %s falló: %s", name, h.last_error)
            return ProviderStatus(name, label, False, 0, ms, h.last_error), []

    async def search(self, query: str, enabled: Iterable[str], use_cache: bool = True) -> Outcome:
        names = sorted(set(enabled) & set(self.available()))
        key = (query.strip().lower(), tuple(names))
        now = time.time()
        if use_cache and key in self._cache and now - self._cache[key][0] < CACHE_TTL:
            cached = self._cache[key][1]
            return Outcome(list(cached.results), list(cached.statuses), True)

        pairs = await asyncio.gather(*(self._run_one(n, query) for n in names))
        outcome = Outcome(statuses=[p[0] for p in pairs], results=merge([r for p in pairs for r in p[1]]))
        if any(s.ok and not s.skipped for s in outcome.statuses):
            if len(self._cache) > 150:
                self._cache.pop(min(self._cache, key=lambda k: self._cache[k][0]))
            self._cache[key] = (now, outcome)
        return outcome

    async def diagnose(self, query: str = "ubuntu") -> list[ProviderStatus]:
        """Prueba cada buscador activo (ignora el cortacircuitos)."""
        self.reset_health()
        pairs = await asyncio.gather(*(self._run_one(n, query) for n in self.available()))
        return [p[0] for p in pairs]


# --------------------------------------------------------------------- merge
def merge(results: Iterable[Result]) -> list[Result]:
    """Une duplicados por infohash: conserva el mejor título y suma semillas máximas."""
    by_hash: dict[str, Result] = {}
    for r in results:
        if not r.hash or not r.title:
            continue
        cur = by_hash.get(r.hash)
        if cur is None:
            by_hash[r.hash] = r
            continue
        for s in r.sources:
            if s not in cur.sources:
                cur.sources.append(s)
        if r.seeds > cur.seeds:
            cur.seeds, cur.peers = r.seeds, r.peers
        if not cur.size and r.size:
            cur.size = r.size
        if not cur.magnet and r.magnet:
            cur.magnet = r.magnet
        if not cur.date and r.date:
            cur.date = r.date
        if cur.category == "other" and r.category != "other":
            cur.category = r.category
        if len(r.title) > len(cur.title) and r.seeds >= cur.seeds:
            cur.title = r.title
    return list(by_hash.values())


# ------------------------------------------------------------ filter & sort
def apply_filters(results: list[Result], prefs: dict) -> list[Result]:
    out = []
    for r in results:
        adult = r.category == "adult" or looks_adult(r.title)
        if adult and not prefs.get("adult"):
            continue
        if r.seeds < int(prefs.get("min_seeds", 0)):
            continue
        q = prefs.get("quality", "any")
        if q != "any" and r.quality != q:
            continue
        c = prefs.get("codec", "any")
        if c != "any" and r.codec != c:
            continue
        cat = prefs.get("category", "all")
        if cat != "all" and r.category != cat:
            continue
        if prefs.get("only_cached") and r.cached is not True:
            continue
        out.append(r)
    sort = prefs.get("sort", "smart")
    if sort == "seeds":
        out.sort(key=lambda r: (-r.seeds, -r.peers))
    elif sort == "size":
        out.sort(key=lambda r: -r.size)
    elif sort == "date":
        out.sort(key=lambda r: -(r.date or 0))
    else:
        out.sort(key=lambda r: (r.cached is not True, -r.seeds, -r.peers))
    return out
