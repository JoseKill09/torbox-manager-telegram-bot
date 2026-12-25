"""Utilidades de formato (tamaños, barras, tiempos...)."""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone
from typing import Optional

_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"]


def human_size(n: Optional[float]) -> str:
    if not n or n < 0:
        return "—"
    n = float(n)
    for unit in _UNITS:
        if n < 1024 or unit == _UNITS[-1]:
            return f"{n:.0f} {unit}" if unit == "B" else (f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}")
        n /= 1024
    return "—"  # pragma: no cover


def human_speed(bps: Optional[float]) -> str:
    if not bps or bps <= 0:
        return "0 B/s"
    return human_size(bps) + "/s"


def human_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds <= 0 or seconds >= 8640000:
        return "—"
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m:02d} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h" if h else f"{d} d"


def progress_bar(fraction: float, width: int = 10) -> str:
    fraction = max(0.0, min(1.0, float(fraction or 0)))
    filled = int(round(fraction * width))
    return "▰" * filled + "▱" * (width - filled)


def clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def days_left(value: Optional[str]) -> Optional[int]:
    dt = parse_iso(value)
    if dt is None:
        return None
    return (dt - datetime.now(timezone.utc)).days


def ago(ts: Optional[float]) -> str:
    """'hace 3 días' a partir de un timestamp unix."""
    if not ts:
        return ""
    delta = max(0, int(time.time() - float(ts)))
    if delta < 90:
        return "ahora"
    if delta < 3600:
        return f"hace {delta // 60} min"
    if delta < 86400:
        return f"hace {delta // 3600} h"
    if delta < 86400 * 60:
        return f"hace {delta // 86400} d"
    if delta < 86400 * 365:
        months = delta // (86400 * 30)
        return f"hace {months} {'mes' if months == 1 else 'meses'}"
    years = delta // (86400 * 365)
    return f"hace {years} {'año' if years == 1 else 'años'}"


def ago_iso(value: Optional[str]) -> str:
    dt = parse_iso(value)
    return ago(dt.timestamp()) if dt else ""


_KEY_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def looks_like_api_key(text: str) -> bool:
    text = (text or "").strip()
    return bool(_KEY_RE.match(text)) or (20 <= len(text) <= 80 and re.fullmatch(r"[\w\-]+", text) is not None and " " not in text)


def mask_key(key: str) -> str:
    if not key:
        return "—"
    return key[:4] + "…" + key[-4:] if len(key) >= 10 else "••••"
