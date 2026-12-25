"""v1.3: desplegables, borrar todo, menos mensajes nuevos, sin historial."""
from tests.harness import GOOD_KEY, buttons_of  # importar primero: configura las URLs falsas
from tests.test_flow import U, FlowBase


def cbs(payload):
    return [b.get("callback_data", "") for b in buttons_of(payload)]


class Dropdowns(FlowBase):
    async def test_filters_dropdown_opens_below_and_closes_on_choice(self):
        h = self.h
        await self.connect()
        await h.say(U, "ubuntu 24.04")
        await h.press(U, next(c for c in cbs(h.last()) if c.startswith("s:flt:")))
        sid = next(c for c in cbs(h.last()) if c.startswith("s:o:") and c.endswith(":sort")).split(":")[2]
        # calidad y códec no se repiten aquí: viven en el desplegable de los resultados
        self.assertFalse([c for c in cbs(h.last()) if "quality" in c or "codec" in c])
        self.assertFalse([c for c in cbs(h.last()) if c.startswith("s:v:")])
        await h.press(U, f"s:o:{sid}:category")
        opts = [c for c in cbs(h.last()) if c.startswith(f"s:v:{sid}:category:")]
        self.assertEqual(len(opts), 8)  # Todo, Películas, Series, Anime, Música, Juegos, Programas, Libros
        await h.press(U, f"s:v:{sid}:category:games")
        self.assertEqual(h.db.get_prefs(U)["category"], "games")
        self.assertFalse([c for c in cbs(h.last()) if c.startswith("s:v:")])
        # abrir y cerrar sin elegir
        await h.press(U, f"s:o:{sid}:sort")
        self.assertTrue([c for c in cbs(h.last()) if c.startswith("s:v:")])
        await h.press(U, f"s:o:{sid}:-")
        self.assertFalse([c for c in cbs(h.last()) if c.startswith("s:v:")])

    async def test_invalid_values_are_ignored(self):
        h = self.h
        await self.connect()
        await h.press(U, "p:v:sort:nope")
        await h.press(U, "p:v:bogus:1")
        self.assertEqual(h.db.get_prefs(U)["sort"], "smart")


class DeleteAllAndPanel(FlowBase):
    async def test_delete_all_asks_for_confirmation(self):
        h = self.h
        await self.connect()
        for hh in ("a" * 40, "b" * 40, "c" * 40):
            h.backend._new(hh, f"Peli {hh[:1]}")
        await h.press(U, "m:dl")
        self.assertIn("d:da", cbs(h.last()))
        await h.press(U, "d:da")
        self.assertIn("3", h.last_text())
        self.assertEqual(len(h.backend.torrents), 3)  # todavía no se ha borrado nada
        await h.press(U, "d:daok")
        self.assertEqual(len(h.backend.torrents), 0)
        self.assertNotIn("d:da", cbs(h.last()))  # con la lista vacía ya no hay botón

    async def test_cancel_keeps_everything(self):
        h = self.h
        await self.connect()
        h.backend._new("a" * 40, "Peli")
        await h.press(U, "d:da")
        self.assertIn("d:l:all:0", cbs(h.last()))
        self.assertEqual(len(h.backend.torrents), 1)

    async def test_search_reply_edits_the_menu_message(self):
        h = self.h
        await self.connect()
        await h.press(U, "m:search")
        sends = len([n for n, _ in h.tg.calls if n in ("sendRichMessage", "sendMessage")])
        await h.say(U, "ubuntu 24.04")
        sends_after = len([n for n, _ in h.tg.calls if n in ("sendRichMessage", "sendMessage")])
        self.assertEqual(sends_after, sends)  # los resultados salen en el mismo mensaje
        self.assertIn("deleteMessage", h.names())  # y el texto escrito se quita del chat
        self.assertIn("ubuntu", h.last_text())
        # sin una espera pendiente, un texto suelto sí envía un mensaje nuevo
        await h.say(U, "otra cosa")
        self.assertGreater(len([n for n, _ in h.tg.calls if n in ("sendRichMessage", "sendMessage")]), sends_after)


class HelpAndHosters(FlowBase):
    async def test_help_text_and_hosters_list(self):
        h = self.h
        await self.connect()
        await h.press(U, "m:help")
        txt = h.last_text()
        self.assertIn("se añade al instante a tu cuenta", txt)
        self.assertIn("Enlaces web compatibles", txt)
        await h.press(U, "m:hosters")
        self.assertIn("Mediafire", h.last_text())
        self.assertIn("SwissTransfer", h.last_text())


class NoSeedNoHistory(FlowBase):
    async def test_no_seed_option_and_no_history(self):
        h = self.h
        await self.connect()
        await h.press(U, "m:set")
        self.assertNotIn("p:t:seed", cbs(h.last()))
        self.assertNotIn("p:hist", cbs(h.last()))
        self.assertNotIn("seed_mode", h.db.get_prefs(U))
        await h.say(U, "ubuntu 24.04")
        await h.say(U, "/start")
        self.assertFalse([c for c in cbs(h.last()) if c.startswith("h:")])


class PrivacyTest(FlowBase):
    """El bot solo guarda lo imprescindible: nada de búsquedas, nombres de archivos, historial ni actividad."""

    SECRET_WORDS = ("ubuntu", "Peli", "Archivo privado", "magnet", "otra cosa", "Idea secreta")

    def _dump(self, h) -> str:
        import sqlite3

        h.db.close() if False else None
        con = sqlite3.connect(h.db.path)
        out = []
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            for row in con.execute(f"SELECT * FROM {name}"):
                out.append(f"{name}:{row}")
        return "\n".join(out)

    async def test_nothing_about_activity_is_stored(self):
        h = self.h
        await self.connect()
        await h.say(U, "ubuntu 24.04")  # búsqueda
        await h.say(U, f"magnet:?xt=urn:btih:{'a' * 40}&dn=Peli")  # envío a TorBox (en curso: se sigue)
        await h.press(U, "m:dl")
        await h.say(U, "/contacto")
        await h.press(U, "f:c:s")
        await h.say(U, "Idea secreta")
        dump = self._dump(h)
        for word in self.SECRET_WORDS:
            self.assertNotIn(word.lower(), dump.lower(), word)
        import sqlite3

        con = sqlite3.connect(h.db.path)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse(tables & {"history", "sent", "events"})
        cols = {t: {r[1] for r in con.execute(f"pragma table_info({t})")} for t in ("users", "tracked", "feedback", "guest_items")}
        self.assertFalse(cols["users"] & {"created_at", "last_seen"})
        self.assertNotIn("name", cols["tracked"])
        self.assertNotIn("text", cols["feedback"])
        self.assertFalse(cols["guest_items"] & {"hash", "name"})
        # lo único que hay del usuario: su ID, su clave cifrada y sus ajustes
        row = con.execute("SELECT user_id, tb_key, prefs FROM users WHERE user_id=?", (U,)).fetchone()
        self.assertEqual(row[0], U)
        self.assertNotIn(GOOD_KEY, row[1])

    async def test_old_database_is_cleaned_on_start(self):
        import sqlite3
        import tempfile
        from pathlib import Path

        from app.db import Database

        path = Path(tempfile.mkdtemp()) / "old.db"
        con = sqlite3.connect(path)
        con.executescript(
            """
            CREATE TABLE users (user_id INTEGER PRIMARY KEY, tb_key TEXT, created_at INTEGER, last_seen INTEGER, prefs TEXT DEFAULT '{}', blocked INTEGER DEFAULT 0);
            INSERT INTO users (user_id, created_at, last_seen) VALUES (1, 111, 222);
            CREATE TABLE history (id INTEGER PRIMARY KEY, user_id INTEGER, query TEXT, ts INTEGER);
            INSERT INTO history (user_id, query, ts) VALUES (1, 'busqueda vieja', 1);
            CREATE TABLE sent (id INTEGER PRIMARY KEY, user_id INTEGER, hash TEXT, name TEXT, tb_id INTEGER, source TEXT, ts INTEGER);
            INSERT INTO sent (user_id, name, ts) VALUES (1, 'Peli vieja', 1);
            CREATE TABLE events (ts INTEGER, kind TEXT, user_id INTEGER);
            INSERT INTO events VALUES (1, 'search', 1);
            CREATE TABLE feedback (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, category TEXT, text TEXT, ts INTEGER NOT NULL, answered INTEGER DEFAULT 0);
            INSERT INTO feedback (user_id, category, text, ts) VALUES (1, 's', 'texto viejo', 1);
            """
        )
        con.commit()
        con.close()
        db = Database(path).open()
        db.close()
        raw = b"".join(p.read_bytes() for p in path.parent.glob("old.db*"))
        for word in (b"busqueda vieja", b"Peli vieja", b"texto viejo"):
            self.assertNotIn(word, raw)  # ni siquiera quedan restos en el archivo
        con = sqlite3.connect(path)
        self.assertEqual(con.execute("SELECT user_id FROM users").fetchone()[0], 1)
        self.assertFalse({r[1] for r in con.execute("pragma table_info(users)")} & {"created_at", "last_seen"})


class DoneDelivery(FlowBase):
    """Al terminar una descarga el aviso trae el enlace (1 archivo) o el menú de archivos (varios)."""

    async def _finish(self, h, tid, files=None):
        t = h.backend.torrents[tid]
        t.update(progress=1.0, download_state="uploading", download_finished=True)
        if files:
            t["files"] = files
        from app import tracker

        await tracker.check_user(h.ctx, U)

    async def _send_one(self, h):
        await self.connect()
        await h.say(U, "ubuntu 24.04")
        await h.press(U, self.cb_of("📤"))
        return list(h.backend.torrents)[-1]

    async def test_single_file_gets_link(self):
        h = self.h
        tid = await self._send_one(h)
        await self._finish(h, tid)
        self.assertIn("Listo en TorBox", h.last_text(U))
        self.assertTrue([b for b in buttons_of(h.last()) if b.get("url")])

    async def test_multi_file_gets_menu(self):
        h = self.h
        tid = await self._send_one(h)
        files = [{"id": i, "name": f"x/e{i}.mkv", "short_name": f"e{i}.mkv", "size": 10**9} for i in range(3)]
        await self._finish(h, tid, files)
        txt = h.last_text(U)
        self.assertIn("Listo en TorBox", txt)
        self.assertIn("e1.mkv", txt)
        cbs_ = cbs(h.last())
        self.assertIn(f"d:lk:{tid}", cbs_)
        self.assertIn(f"d:fl:{tid}:2:0", cbs_)

    async def test_link_failure_falls_back(self):
        h = self.h
        tid = await self._send_one(h)

        async def boom(*a, **k):
            from app.torbox import TorBoxError

            raise TorBoxError("LINK_OFFLINE", "x")

        h.ctx.tb.request_link = boom
        await self._finish(h, tid)
        self.assertIn(f"d:lk:{tid}", cbs(h.last()))
