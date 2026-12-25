"""Configuración. Solo dos variables son necesarias en .env:

    TELEGRAM_BOT_TOKEN   token del bot (BotFather)
    OWNER_ID             tu ID de Telegram (administrador)

Todo lo demás es opcional y se gestiona desde el propio bot (/admin).
"""
from __future__ import annotations

import os
from pathlib import Path

try:  # python-dotenv es opcional en producción (docker-compose ya inyecta el .env)
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


TELEGRAM_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or ""
OWNER_ID: int = _int("OWNER_ID", 0)

DATA_DIR: Path = Path(os.getenv("DATA_DIR", "/app/data"))
DB_PATH: Path = DATA_DIR / "torbox.db"

TORBOX_API: str = os.getenv("TORBOX_API_BASE", "https://api.torbox.app/v1/api").rstrip("/")

# Los Rich Messages (Bot API 10.1+) vienen activados; el admin puede apagarlos desde /admin.
RICH_DEFAULT: bool = os.getenv("RICH_MESSAGES", "1") != "0"

# Ajustes internos (no hace falta tocarlos)
RESULTS_PER_PAGE: int = 8
DOWNLOADS_PER_PAGE: int = 6
SEARCH_TIMEOUT: int = _int("SEARCH_TIMEOUT", 10)
TRACK_INTERVAL: int = _int("TRACK_INTERVAL", 45)
HEARTBEAT_FILE: Path = DATA_DIR / ".heartbeat"
