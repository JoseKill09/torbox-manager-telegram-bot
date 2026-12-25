"""Base de datos SQLite propia del bot (data/torbox.db). Proyecto nuevo: no lee ni migra bases de datos antiguas."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

from . import config, crypto
from .prefs import DEFAULT_PREFS

log = logging.getLogger(__name__)


class Database:
    def __init__(self, path=None):
        self.path = str(path or config.DB_PATH)
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None

    # ------------------------------------------------------------------ setup
    def open(self) -> "Database":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA secure_delete=ON")  # lo que se borra se sobrescribe, no queda en el archivo
        self._create_tables()
        return self

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _x(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(args))  # type: ignore[union-attr]

    def _one(self, sql: str, args: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        return self._x(sql, args).fetchone()

    def _all(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self._x(sql, args).fetchall()

    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self._all(f"PRAGMA table_info({table})")}

    def _create_tables(self) -> None:
        self._x(
            """CREATE TABLE IF NOT EXISTS users (
                user_id    INTEGER PRIMARY KEY,
                tb_key     TEXT,
                prefs      TEXT DEFAULT '{}',
                blocked    INTEGER DEFAULT 0
            )"""
        )
        self._x(
            """CREATE TABLE IF NOT EXISTS tracked (
                user_id INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'd', tb_id INTEGER NOT NULL, hash TEXT,
                added_ts INTEGER NOT NULL, warned INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, kind, tb_id))"""
        )
        self._x("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
        self._x(
            """CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, category TEXT,
                ts INTEGER NOT NULL, answered INTEGER DEFAULT 0)"""
        )
        self._x("CREATE INDEX IF NOT EXISTS ix_feedback_user ON feedback(user_id, ts)")
        # mensajes que el bot envió al admin -> a qué feedback/usuario pertenecen (sobrevive a reinicios)
        self._x("CREATE TABLE IF NOT EXISTS feedback_msgs (admin_msg_id INTEGER PRIMARY KEY, feedback_id INTEGER NOT NULL, user_id INTEGER NOT NULL)")
        self._x("CREATE TABLE IF NOT EXISTS feedback_ban (user_id INTEGER PRIMARY KEY, ts INTEGER NOT NULL)")
        # --- modo prueba: invitados que usan la cuenta del dueño
        self._x(
            """CREATE TABLE IF NOT EXISTS guest_invites (
                code TEXT PRIMARY KEY, created_ts INTEGER NOT NULL, max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0,
                duration_s INTEGER NOT NULL, redeem_until INTEGER NOT NULL DEFAULT 0, revoked INTEGER NOT NULL DEFAULT 0, note TEXT DEFAULT ''
            )"""
        )
        self._x(
            """CREATE TABLE IF NOT EXISTS guests (
                user_id INTEGER PRIMARY KEY, invite_code TEXT, start_ts INTEGER NOT NULL, expires_ts INTEGER NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0, ended INTEGER NOT NULL DEFAULT 0, name TEXT DEFAULT '',
                day_ts INTEGER NOT NULL DEFAULT 0, day_n INTEGER NOT NULL DEFAULT 0
            )"""
        )
        # lo que cada invitado ha añadido (o reclamado) en la cuenta del dueño: es lo único que puede ver
        self._x(
            """CREATE TABLE IF NOT EXISTS guest_items (
                user_id INTEGER NOT NULL, kind TEXT NOT NULL, tb_id INTEGER NOT NULL, added_ts INTEGER NOT NULL,
                PRIMARY KEY (user_id, kind, tb_id)
            )"""
        )
        # elementos creados por un invitado (solo esos se borran de TorBox cuando nadie los reclama)
        self._x("CREATE TABLE IF NOT EXISTS guest_created (kind TEXT NOT NULL, tb_id INTEGER NOT NULL, PRIMARY KEY (kind, tb_id))")
        self._migrate_privacy()

    def _migrate_privacy(self) -> None:
        """Bases de datos de versiones anteriores: elimina todo lo que ya no se guarda y compacta el archivo."""
        changed = False
        for table in ("history", "sent", "events"):
            if self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)):
                self._x(f"DROP TABLE {table}")
                changed = True
        for table, col in (("users", "created_at"), ("users", "last_seen"), ("tracked", "name"), ("guest_items", "hash"), ("guest_items", "name"), ("feedback", "text")):
            if col in self._columns(table):
                try:
                    self._x(f"ALTER TABLE {table} DROP COLUMN {col}")
                except sqlite3.OperationalError:  # SQLite antiguo: al menos vacía el contenido
                    self._x(f"UPDATE {table} SET {col}=NULL")
                changed = True
        for col in ("day_ts", "day_n"):
            if col not in self._columns("guests"):
                self._x(f"ALTER TABLE guests ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        if changed:
            self._x("VACUUM")
            self._x("PRAGMA wal_checkpoint(TRUNCATE)")

    # ------------------------------------------------------------------ users
    def ensure_user(self, user_id: int) -> bool:
        """Registra el ID del usuario si no existe (solo el ID). Devuelve True si es nuevo."""
        cur = self._x("INSERT OR IGNORE INTO users (user_id, prefs) VALUES (?, '{}')", (user_id,))
        if cur.rowcount:
            return True
        self._x("UPDATE users SET blocked=0 WHERE user_id=? AND blocked=1", (user_id,))
        return False

    def get_key(self, user_id: int) -> Optional[str]:
        row = self._one("SELECT tb_key FROM users WHERE user_id=?", (user_id,))
        if not row or not row["tb_key"]:
            return None
        key = crypto.decrypt(row["tb_key"])
        if key is None:  # clave de cifrado distinta: la clave guardada no sirve
            self._x("UPDATE users SET tb_key=NULL WHERE user_id=?", (user_id,))
        return key

    def set_key(self, user_id: int, key: str) -> None:
        self.ensure_user(user_id)
        self._x("UPDATE users SET tb_key=? WHERE user_id=?", (crypto.encrypt(key), user_id))

    def clear_key(self, user_id: int) -> None:
        self._x("UPDATE users SET tb_key=NULL WHERE user_id=?", (user_id,))
        self._x("DELETE FROM tracked WHERE user_id=?", (user_id,))

    def get_prefs(self, user_id: int) -> dict:
        row = self._one("SELECT prefs FROM users WHERE user_id=?", (user_id,))
        data: dict = {}
        if row and row["prefs"]:
            try:
                data = json.loads(row["prefs"])
            except ValueError:
                data = {}
        merged = {**DEFAULT_PREFS, **{k: v for k, v in data.items() if k in DEFAULT_PREFS}}
        merged["sources"] = {**DEFAULT_PREFS["sources"], **(data.get("sources") or {})}
        return merged

    def update_prefs(self, user_id: int, **changes: Any) -> dict:
        prefs = self.get_prefs(user_id)
        for k, v in changes.items():
            if k in DEFAULT_PREFS:
                prefs[k] = v
        self._x("UPDATE users SET prefs=? WHERE user_id=?", (json.dumps(prefs), user_id))
        return prefs

    def mark_blocked(self, user_id: int) -> None:
        self._x("UPDATE users SET blocked=1 WHERE user_id=?", (user_id,))

    def all_user_ids(self, only_active: bool = True) -> list[int]:
        sql = "SELECT user_id FROM users" + (" WHERE COALESCE(blocked,0)=0" if only_active else "")
        return [r[0] for r in self._all(sql)]

    def user_counts(self) -> dict:
        total = self._one("SELECT COUNT(*) FROM users")[0]
        with_key = self._one("SELECT COUNT(*) FROM users WHERE tb_key IS NOT NULL")[0]
        blocked = self._one("SELECT COUNT(*) FROM users WHERE COALESCE(blocked,0)=1")[0]
        return {"total": total, "with_key": with_key, "blocked": blocked}

    # ---------------------------------------------------------------- tracked
    def add_tracked(self, user_id: int, tb_id: int, hash_: Optional[str] = None, kind: str = "d") -> None:
        """Descarga en curso de la que avisar. El hash solo se guarda si está en cola (tb_id < 0): hace falta para reconocerla."""
        self._x(
            "INSERT OR REPLACE INTO tracked (user_id, kind, tb_id, hash, added_ts, warned) VALUES (?,?,?,?,?,0)",
            (user_id, kind, tb_id, hash_ if tb_id < 0 else None, int(time.time())),
        )

    def remove_tracked(self, user_id: int, tb_id: int, kind: str = "d") -> None:
        self._x("DELETE FROM tracked WHERE user_id=? AND kind=? AND tb_id=?", (user_id, kind, tb_id))

    def tracked_users(self) -> list[int]:
        return [r[0] for r in self._all("SELECT DISTINCT user_id FROM tracked")]

    def tracked_for(self, user_id: int) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM tracked WHERE user_id=?", (user_id,))

    def set_warned(self, user_id: int, tb_id: int, kind: str = "d") -> None:
        self._x("UPDATE tracked SET warned=1 WHERE user_id=? AND kind=? AND tb_id=?", (user_id, kind, tb_id))

    # ------------------------------------------------------- cupo diario de invitados
    def guest_sent_today(self, user_id: int) -> int:
        row = self._one("SELECT day_ts, day_n FROM guests WHERE user_id=?", (user_id,))
        if not row or int(time.time()) - int(row["day_ts"]) >= 86400:
            return 0
        return int(row["day_n"])

    def guest_count_send(self, user_id: int) -> None:
        """Cuenta un envío en la ventana de 24 h del invitado (solo un contador, sin detalle)."""
        now = int(time.time())
        row = self._one("SELECT day_ts, day_n FROM guests WHERE user_id=?", (user_id,))
        if not row:
            return
        if now - int(row["day_ts"]) >= 86400:
            self._x("UPDATE guests SET day_ts=?, day_n=1 WHERE user_id=?", (now, user_id))
        else:
            self._x("UPDATE guests SET day_n=day_n+1 WHERE user_id=?", (user_id,))

    # ----------------------------------------------------------- modo prueba
    def invite_create(self, code: str, max_uses: int, duration_s: int, redeem_until: int, note: str = "") -> None:
        self._x(
            "INSERT INTO guest_invites (code, created_ts, max_uses, duration_s, redeem_until, note) VALUES (?,?,?,?,?,?)",
            (code, int(time.time()), max_uses, duration_s, redeem_until, note),
        )

    def invite_get(self, code: str) -> Optional[sqlite3.Row]:
        return self._one("SELECT * FROM guest_invites WHERE code=?", (code,))

    def invites(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM guest_invites ORDER BY created_ts DESC, rowid DESC LIMIT 30")

    def invite_revoke(self, code: str) -> None:
        self._x("UPDATE guest_invites SET revoked=1 WHERE code=?", (code,))

    def invite_use(self, code: str) -> bool:
        """Cuenta un uso de forma atómica (si quedan usos, no está revocada y no ha caducado el enlace)."""
        now = int(time.time())
        cur = self._x(
            "UPDATE guest_invites SET uses=uses+1 WHERE code=? AND revoked=0 AND uses<max_uses AND (redeem_until=0 OR redeem_until>?)",
            (code, now),
        )
        return cur.rowcount > 0

    def guest_get(self, user_id: int) -> Optional[sqlite3.Row]:
        return self._one("SELECT * FROM guests WHERE user_id=?", (user_id,))

    def guest_add(self, user_id: int, invite_code: Optional[str], expires_ts: int, name: str = "") -> None:
        now = int(time.time())
        self._x(
            "INSERT OR REPLACE INTO guests (user_id, invite_code, start_ts, expires_ts, revoked, notified, ended, name) VALUES (?,?,?,?,0,0,0,?)",
            (user_id, invite_code, now, expires_ts, name[:60]),
        )

    def guests(self, active_only: bool = False) -> list[sqlite3.Row]:
        if active_only:
            return self._all("SELECT * FROM guests WHERE revoked=0 AND expires_ts>? ORDER BY expires_ts", (int(time.time()),))
        return self._all("SELECT * FROM guests ORDER BY start_ts DESC LIMIT 40")

    def guest_set(self, user_id: int, **fields: Any) -> None:
        for k in fields:
            assert k in ("expires_ts", "revoked", "notified", "ended")
        if fields:
            self._x(f"UPDATE guests SET {', '.join(k + '=?' for k in fields)} WHERE user_id=?", (*fields.values(), user_id))

    def guest_claim(self, user_id: int, kind: str, tb_id: int, created: bool = False) -> None:
        self._x(
            "INSERT OR REPLACE INTO guest_items (user_id, kind, tb_id, added_ts) VALUES (?,?,?,?)",
            (user_id, kind, int(tb_id), int(time.time())),
        )
        if created:
            self._x("INSERT OR IGNORE INTO guest_created (kind, tb_id) VALUES (?,?)", (kind, int(tb_id)))

    def guest_unclaim(self, user_id: int, kind: str, tb_id: int) -> None:
        self._x("DELETE FROM guest_items WHERE user_id=? AND kind=? AND tb_id=?", (user_id, kind, int(tb_id)))

    def guest_ids(self, user_id: int, kind: str) -> set[int]:
        return {int(r[0]) for r in self._all("SELECT tb_id FROM guest_items WHERE user_id=? AND kind=?", (user_id, kind))}

    def guest_claims(self, user_id: int) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM guest_items WHERE user_id=? ORDER BY added_ts DESC", (user_id,))

    def guest_holders(self, kind: str, tb_id: int) -> int:
        return int(self._one("SELECT COUNT(*) FROM guest_items WHERE kind=? AND tb_id=?", (kind, int(tb_id)))[0])

    def guest_was_created(self, kind: str, tb_id: int) -> bool:
        return self._one("SELECT 1 FROM guest_created WHERE kind=? AND tb_id=?", (kind, int(tb_id))) is not None

    def guest_forget_created(self, kind: str, tb_id: int) -> None:
        self._x("DELETE FROM guest_created WHERE kind=? AND tb_id=?", (kind, int(tb_id)))

    def guest_move_claim(self, user_id: int, kind: str, old: int, new: int) -> None:
        self._x("UPDATE OR REPLACE guest_items SET tb_id=? WHERE user_id=? AND kind=? AND tb_id=?", (int(new), user_id, kind, int(old)))
        self._x("UPDATE OR IGNORE guest_created SET tb_id=? WHERE kind=? AND tb_id=?", (int(new), kind, int(old)))

    def prune(self) -> None:
        """Limpieza periódica: nada se conserva más de lo necesario."""
        now = int(time.time())
        self._x("DELETE FROM tracked WHERE added_ts<?", (now - 7 * 86400,))
        old = now - 60 * 86400
        self._x("DELETE FROM feedback_msgs WHERE feedback_id IN (SELECT id FROM feedback WHERE ts<?)", (old,))
        self._x("DELETE FROM feedback WHERE ts<?", (old,))
        # invitados cuyo acceso terminó hace más de 30 días: se olvidan por completo
        gone = now - 30 * 86400
        self._x("DELETE FROM guest_items WHERE user_id IN (SELECT user_id FROM guests WHERE ended=1 AND expires_ts<?)", (gone,))
        self._x("DELETE FROM guests WHERE ended=1 AND expires_ts<?", (gone,))

    # --------------------------------------------------------------- feedback
    def add_feedback(self, user_id: int, category: str) -> int:
        """Solo se guarda que hubo un mensaje (para limitar el ritmo y poder responder); el texto NO se guarda."""
        cur = self._x("INSERT INTO feedback (user_id, category, ts) VALUES (?,?,?)", (user_id, category, int(time.time())))
        return int(cur.lastrowid)

    def delete_feedback(self, feedback_id: int) -> None:
        self._x("DELETE FROM feedback_msgs WHERE feedback_id=?", (feedback_id,))
        self._x("DELETE FROM feedback WHERE id=?", (feedback_id,))

    def map_feedback_msg(self, admin_msg_id: int, feedback_id: int, user_id: int) -> None:
        self._x("INSERT OR REPLACE INTO feedback_msgs (admin_msg_id, feedback_id, user_id) VALUES (?,?,?)", (admin_msg_id, feedback_id, user_id))

    def feedback_for_msg(self, admin_msg_id: int) -> Optional[sqlite3.Row]:
        return self._one(
            "SELECT m.feedback_id, m.user_id, f.category FROM feedback_msgs m JOIN feedback f ON f.id=m.feedback_id WHERE m.admin_msg_id=?",
            (admin_msg_id,),
        )

    def mark_feedback_answered(self, feedback_id: int) -> None:
        self._x("UPDATE feedback SET answered=1 WHERE id=?", (feedback_id,))

    def feedback_sent_since(self, user_id: int, seconds: int) -> int:
        return self._one("SELECT COUNT(*) FROM feedback WHERE user_id=? AND ts>=?", (user_id, int(time.time()) - seconds))[0]

    def feedback_counts(self) -> dict:
        week = int(time.time()) - 7 * 86400
        return {
            "unanswered": self._one("SELECT COUNT(*) FROM feedback WHERE answered=0 AND category!='r'")[0],
            "week": self._one("SELECT COUNT(*) FROM feedback WHERE ts>=?", (week,))[0],
            "total": self._one("SELECT COUNT(*) FROM feedback")[0],
        }

    def recent_feedback(self, limit: int = 8) -> list[sqlite3.Row]:
        return self._all("SELECT id, user_id, category, ts, answered FROM feedback ORDER BY id DESC LIMIT ?", (limit,))

    def feedback_ban(self, user_id: int, banned: bool) -> None:
        if banned:
            self._x("INSERT OR REPLACE INTO feedback_ban (user_id, ts) VALUES (?,?)", (user_id, int(time.time())))
        else:
            self._x("DELETE FROM feedback_ban WHERE user_id=?", (user_id,))

    def feedback_banned(self, user_id: int) -> bool:
        return self._one("SELECT 1 FROM feedback_ban WHERE user_id=?", (user_id,)) is not None

    def feedback_banned_list(self) -> list[int]:
        return [r[0] for r in self._all("SELECT user_id FROM feedback_ban ORDER BY ts DESC")]

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Optional[str] = None, secret: bool = False) -> Optional[str]:
        row = self._one("SELECT value FROM app_settings WHERE key=?", (key,))
        if not row or row["value"] is None:
            return default
        if secret:
            return crypto.decrypt(row["value"]) or default
        return row["value"]

    def set_setting(self, key: str, value: Optional[str], secret: bool = False) -> None:
        if value is None:
            self._x("DELETE FROM app_settings WHERE key=?", (key,))
            return
        stored = crypto.encrypt(value) if secret else value
        self._x("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?,?)", (key, stored))
