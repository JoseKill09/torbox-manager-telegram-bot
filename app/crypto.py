"""Cifrado de claves de API en la base de datos (Fernet).

La clave de cifrado se toma de ENCRYPTION_KEY si existe; si no, se genera una vez y se
guarda en data/.secret_key (dentro del volumen, así sobrevive a reinicios y actualizaciones).
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from . import config

log = logging.getLogger(__name__)
_cipher: Optional[Fernet] = None


def _load_key() -> bytes:
    env = os.getenv("ENCRYPTION_KEY")
    if env:
        return env.strip().encode()
    path = config.DATA_DIR / ".secret_key"
    if path.exists():
        return path.read_bytes().strip()
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover
        pass
    log.info("Clave de cifrado nueva creada en %s", path)
    return key


def cipher() -> Fernet:
    global _cipher
    if _cipher is None:
        _cipher = Fernet(_load_key())
    return _cipher


def reset() -> None:
    """Solo para tests."""
    global _cipher
    _cipher = None


def encrypt(value: str) -> str:
    return cipher().encrypt(value.encode()).decode()


def decrypt(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    try:
        return cipher().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None
