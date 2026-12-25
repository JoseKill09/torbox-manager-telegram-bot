"""Estado en memoria: sesiones de búsqueda y esperas de texto (clave, búsqueda, ajustes de admin)."""
from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional

from .search.models import Result

AWAIT_TTL = 600
SESSION_TTL = 3600
MAX_SESSIONS = 300


@dataclass
class SearchSession:
    sid: str
    user_id: int
    query: str
    raw: list[Result]
    statuses: list = field(default_factory=list)
    page: int = 0
    banner: Optional[object] = None  # texto inline mostrado arriba (último envío)
    banner_tb_id: Optional[int] = None
    sent: dict[int, int] = field(default_factory=dict)  # índice -> tb_id
    created: float = field(default_factory=time.time)
    has_key: bool = False
    qopen: bool = False  # desplegable «Filtros de calidad» abierto


class State:
    def __init__(self) -> None:
        self._await: dict[int, tuple[str, str, float]] = {}
        self._sessions: "OrderedDict[str, SearchSession]" = OrderedDict()
        self.inflight: set[tuple[int, str]] = set()
        self.last_search: dict[int, float] = {}
        self._links: dict[int, tuple[str, float]] = {}  # enlace web pendiente de confirmar
        self._owner_warn = 0.0

    def owner_warned(self) -> bool:
        """True si ya se avisó al dueño hace menos de 1 h (para no repetir el aviso de clave inválida)."""
        now = time.time()
        if now - self._owner_warn < 3600:
            return True
        self._owner_warn = now
        return False

    # ------------------------------------------------------------- esperas
    def expect(self, user_id: int, kind: str, payload: str = "") -> None:
        self._await[user_id] = (kind, payload, time.time())

    def pending(self, user_id: int) -> Optional[tuple[str, str]]:
        item = self._await.get(user_id)
        if not item:
            return None
        if time.time() - item[2] > AWAIT_TTL:
            self._await.pop(user_id, None)
            return None
        return item[0], item[1]

    def clear(self, user_id: int) -> None:
        self._await.pop(user_id, None)

    # ----------------------------------------------------- enlace web pendiente
    def hold_link(self, user_id: int, url: str) -> None:
        self._links[user_id] = (url, time.time())

    def pop_link(self, user_id: int) -> Optional[str]:
        item = self._links.pop(user_id, None)
        if not item or time.time() - item[1] > AWAIT_TTL:
            return None
        return item[0]

    # ------------------------------------------------------------ sesiones
    def new_session(self, user_id: int, query: str, raw: list[Result], statuses: list, has_key: bool) -> SearchSession:
        self._gc()
        sid = secrets.token_hex(3)
        sess = SearchSession(sid, user_id, query, raw, statuses, has_key=has_key)
        self._sessions[sid] = sess
        return sess

    def session(self, sid: str, user_id: int) -> Optional[SearchSession]:
        sess = self._sessions.get(sid)
        if not sess or sess.user_id != user_id or time.time() - sess.created > SESSION_TTL:
            return None
        self._sessions.move_to_end(sid)
        return sess

    def _gc(self) -> None:
        now = time.time()
        for sid in [s for s, v in self._sessions.items() if now - v.created > SESSION_TTL]:
            self._sessions.pop(sid, None)
        while len(self._sessions) >= MAX_SESSIONS:
            self._sessions.popitem(last=False)
