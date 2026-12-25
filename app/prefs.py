"""Preferencias por usuario y sus opciones (todo se cambia desde ⚙️ Ajustes)."""
from __future__ import annotations

DEFAULT_PREFS: dict = {
    "sort": "smart",  # smart (⚡ primero y luego semillas) | seeds | size | date
    "min_seeds": 0,
    "quality": "any",  # any | 720 | 1080 | 2160
    "codec": "any",  # any | h264 | h265
    "only_cached": False,
    "adult": False,
    "category": "all",
    "notify": True,
    "rich": True,  # False = este usuario ve el formato clásico (/simple)
    "sources": {},  # nombre del buscador -> True/False (los que no aparecen están activos)
}

SORT_CYCLE = ["smart", "seeds", "size", "date"]
SORT_LABEL = {"smart": "⚡ Caché y semillas", "seeds": "🌱 Semillas", "size": "💾 Tamaño", "date": "📅 Más recientes"}
MIN_SEEDS_CYCLE = [0, 1, 5, 20]
MIN_SEEDS_LABEL = {0: "sin mínimo", 1: "1 o más", 5: "5 o más", 20: "20 o más"}
QUALITY_CYCLE = ["any", "720", "1080", "2160"]
QUALITY_LABEL = {"any": "Cualquiera", "720": "720p", "1080": "1080p", "2160": "4K"}
CODEC_CYCLE = ["any", "h264", "h265"]
CODEC_LABEL = {"any": "Cualquier códec", "h264": "H.264", "h265": "H.265"}
CATEGORY_CYCLE = ["all", "movies", "tv", "anime", "music", "games", "software", "books"]
CATEGORY_LABEL = {
    "all": "Todo",
    "movies": "🎬 Películas",
    "tv": "📺 Series",
    "anime": "🎌 Anime",
    "music": "🎵 Música",
    "games": "🎮 Juegos",
    "software": "💿 Programas",
    "books": "📚 Libros",
    "adult": "🔞 Adultos",
    "other": "📦 Otros",
}


def cycle(options: list, current):
    try:
        return options[(options.index(current) + 1) % len(options)]
    except ValueError:
        return options[0]


# Opciones con menú desplegable: clave del botón -> (preferencia, valores, etiquetas, icono)
PREF_MENU = {
    "sort": ("sort", SORT_CYCLE, SORT_LABEL, "↕️"),
    "minseeds": ("min_seeds", MIN_SEEDS_CYCLE, MIN_SEEDS_LABEL, "🌱 Mín. semillas:"),
    "quality": ("quality", QUALITY_CYCLE, QUALITY_LABEL, "🎞"),
    "codec": ("codec", CODEC_CYCLE, CODEC_LABEL, "🧬"),
    "category": ("category", CATEGORY_CYCLE, CATEGORY_LABEL, "🗂"),
}


def menu_value(key: str, raw: str):
    """Convierte el valor recibido en un callback al valor real de la preferencia (None si no es válido)."""
    field, options, _labels, _icon = PREF_MENU[key]
    for opt in options:
        if str(opt) == str(raw):
            return opt
    return None
