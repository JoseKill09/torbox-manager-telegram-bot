"""Contenedor de dependencias compartido por todos los handlers."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from aiogram import Bot

from .db import Database
from .http import Http
from .search.engine import SearchEngine
from .state import State
from .torbox import TorBoxClient
from .ui.render import Renderer


@dataclass
class Ctx:
    bot: Bot
    db: Database
    http: Http
    tb: TorBoxClient
    engine: SearchEngine
    render: Renderer
    state: State
    owner_id: int
    started: float = field(default_factory=time.time)
    account_cache: dict = field(default_factory=dict)  # user_id -> (ts, info)
    admin_pending: dict = field(default_factory=dict)  # texto de difusión pendiente de confirmar
    inline_cache: dict = field(default_factory=dict)  # user_id -> (ts, [(kind, item)]) para la búsqueda inline

    def key_of(self, user_id: int):
        """API key con la que actúa este usuario: la suya o, si es invitado, la del dueño (con alcance limitado)."""
        from . import guests

        return self.db.get_key(user_id) or guests.key_for(self, user_id)

    def is_guest(self, user_id: int) -> bool:
        from . import guests

        return not self.db.get_key(user_id) and guests.is_active(self, user_id) and self.key_of(user_id) is not None

    def has_access(self, user_id: int) -> bool:
        return self.key_of(user_id) is not None

    def is_admin(self, user_id: int) -> bool:
        return bool(self.owner_id) and user_id == self.owner_id
