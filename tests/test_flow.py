import asyncio
import unittest

from tests.harness import (
    GOOD_KEY, H_CACHED, H_FRESH, H_NYAA, H_YTS, Harness, buttons_of, flatten,
)

U = 100  # usuario normal
ADMIN = 1  # OWNER_ID


class FlowBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h = Harness()
        await self.h.start()

    async def asyncTearDown(self):
        await self.h.stop()
        self.assertEqual(self.h.errors, [], "hubo errores no controlados")

    async def connect(self, uid=U):
        await self.h.say(uid, "/start")
        await self.h.press(uid, "a:key")
        await self.h.say(uid, GOOD_KEY)
        self.assertEqual(self.h.db.get_key(uid), GOOD_KEY)

    def cb_of(self, label_part: str, payload=None):
        p = payload or self.h.last()
        for b in buttons_of(p):
            if label_part in b["text"] and b.get("callback_data"):
                return b["callback_data"]
        self.fail(f"no hay botón con {label_part!r}: {[b['text'] for b in buttons_of(p)]}")


class OnboardingAndSearch(FlowBase):
    async def test_full_journey(self):
        h = self.h
        await h.say(U, "/start")
        self.assertEqual(h.names()[-1], "sendRichMessage")
        self.assertIn("Bienvenido", h.last_text())
        self.assertIn("a:key", [b.get("callback_data") for b in buttons_of(h.last())])

        await h.press(U, "a:key")
        self.assertIn("API Key", h.last_text())
        n_before = len(h.tg.calls)
        await h.say(U, "esto no es una clave")
        self.assertIn("formato", h.last_text())
        self.assertIn("deleteMessage", [n for n, _ in h.tg.calls[n_before:]])
        await h.say(U, "clave-incorrecta-123456")
        self.assertIn("no es válida", h.last_text())
        self.assertIsNone(h.db.get_key(U))
        await h.press(U, "a:key")
        await h.say(U, GOOD_KEY)
        self.assertIn("TorBox conectado", h.last_text())
        self.assertEqual(h.db.get_key(U), GOOD_KEY)

        # búsqueda: sin comando, escribiendo directamente
        await h.say(U, "ubuntu 24.04")
        txt = h.last_text()
        self.assertEqual(h.names()[-1], "editMessageText")  # 'Buscando…' se convierte en resultados
        self.assertIn("ubuntu 24.04 fresh", txt)
        self.assertIn("2 en caché", txt)
        self.assertNotIn("adult", txt)  # filtro de adultos
        # fusión: TPB + YTS + Nyaa + Knaben + Torrents-CSV (el de TorBox viene apagado) y el cacheado va primero
        self.assertIn("11/11 buscadores", txt)
        self.assertIn("csv 720p", txt)
        tbl = next(b_ for b_ in h.last()["rich_message"]["blocks"] if b_.get("cells"))
        self.assertEqual(len(tbl["cells"][0]), 6)  # tabla: #, nombre, calidad, tamaño, semillas, fuente
        self.assertEqual(len(tbl["cells"]), 1 + 6)
        # botones de envío: ⚡ para los cacheados
        labels = [b["text"] for b in buttons_of(h.last()) if b.get("callback_data", "").startswith("s:go:")]
        self.assertTrue(labels[0].startswith("⚡"), labels)

        # enviar uno cacheado -> listo al instante
        go_cached = self.cb_of("⚡ 1")
        await h.press(U, go_cached)
        creates = [r for r in h.backend.requests if r[1] == "createtorrent"]
        self.assertEqual(len(creates), 1)
        self.assertIn("magnet:?xt=urn:btih:", creates[0][2]["magnet"])
        self.assertEqual(creates[0][2]["seed"], "3")  # el bot nunca siembra
        self.assertIn("Listo para descargar", h.last_text())
        self.assertEqual(h.db.tracked_users(), [])  # ya está listo: no hace falta seguirlo

        # enviar uno NO cacheado -> en seguimiento
        go_fresh = next(b["callback_data"] for b in buttons_of(h.last()) if b["text"].startswith("📤"))
        await h.press(U, go_fresh)
        self.assertIn("Enviado a TorBox", h.last_text())
        self.assertEqual(h.db.tracked_users(), [U])
        # marcado como enviado (botón desactivado) y botón deshacer
        self.assertTrue(any(b["text"].startswith("✅") and "disabled" in b for b in buttons_of(h.last())))
        self.assertTrue(any("Deshacer" in b["text"] for b in buttons_of(h.last())))

        # pulsar otra vez el mismo ya enviado no duplica
        await h.press(U, go_fresh)
        self.assertEqual(len([r for r in h.backend.requests if r[1] == "createtorrent"]), 2)

        # descargas
        await h.press(U, "m:dl")
        self.assertIn("Mis descargas", h.last_text())
        self.assertIn("2 en total", h.last_text())
        detail_cb = self.cb_of("1")
        await h.press(U, f"d:i:{list(h.backend.torrents)[0]}")
        self.assertIn("Estado", h.last_text())
        await h.press(U, f"d:lk:{list(h.backend.torrents)[0]}")
        links = [b["url"] for b in buttons_of(h.last()) if b.get("url")]
        self.assertEqual(links, ["https://cdn.torbox.test/dl/1?zip=false&file=0"])

        # aviso al terminar: el servidor marca el segundo como completado
        tid = list(h.backend.torrents)[1]
        h.backend.torrents[tid].update(progress=1.0, download_state="uploading", download_finished=True)
        from app import tracker

        n = len(h.screens(U))
        await tracker.check_user(h.ctx, U)
        self.assertEqual(len(h.screens(U)), n + 1)
        self.assertIn("Listo en TorBox", h.last_text())
        self.assertEqual(h.db.tracked_users(), [])
        await tracker.check_user(h.ctx, U)  # idempotente: no repite el aviso
        self.assertEqual(len(h.screens(U)), n + 1)

        # eliminar
        await h.press(U, f"d:del:{tid}")
        self.assertIn("Eliminar", h.last_text())
        await h.press(U, f"d:delok:{tid}")
        self.assertNotIn(tid, h.backend.torrents)

    async def test_undo_from_results(self):
        h = self.h
        await self.connect()
        await h.say(U, "ubuntu")
        await h.press(U, next(b["callback_data"] for b in buttons_of(h.last()) if b["text"].startswith("📤")))
        self.assertEqual(len(h.backend.torrents), 1)
        await h.press(U, self.cb_of("Deshacer"))
        self.assertEqual(len(h.backend.torrents), 0)
        self.assertEqual(h.db.tracked_users(), [])
        self.assertIn("Eliminado de TorBox", h.last_text())

    async def test_paging_filters_and_refresh(self):
        h = self.h
        await self.connect()
        await h.say(U, "serie")
        sid = self.cb_of("🎛").split(":")[2]
        await h.press(U, f"s:flt:{sid}")
        self.assertIn("Filtros", h.last_text())
        await h.press(U, f"s:t:{sid}:cached")  # solo caché
        self.assertIn("Solo caché: Sí", flatten(h.last()["rich_message"]))
        await h.press(U, f"s:pg:{sid}:0")
        txt = h.last_text()
        self.assertIn("cached 720p", txt)
        self.assertNotIn("fresh 1080p", txt)
        self.assertIn("ocultos por filtros", txt)
        await h.press(U, f"s:t:{sid}:cached")
        await h.press(U, f"s:t:{sid}:adult")  # adultos visibles
        await h.press(U, f"s:pg:{sid}:0")
        self.assertIn("xxx adult", h.last_text())
        n = len(h.backend.requests)
        await h.press(U, f"s:rf:{sid}")  # actualizar = nueva búsqueda sin caché
        self.assertIn("serie", h.last_text())
        # sesión caducada
        await h.press(U, "s:pg:zzzzzz:0")
        self.assertIn("caducada", h.last_text())

    async def test_bot_is_locked_without_key(self):
        h = self.h
        await h.say(U, "/start")
        before = len(h.backend.site_calls)
        for text in ("/buscar debian", "debian", "/descargas", "/link https://hoster.test/a", "magnet:?xt=urn:btih:" + "a" * 40, "/ajustes"):
            await h.say(U, text)
            self.assertIn("Primero conecta TorBox", h.last_text(), text)
        await h.press(U, "s:go:xx:0")
        self.assertIn("Primero conecta TorBox", h.last_text())
        await h.press(U, "m:dl")
        self.assertIn("Primero conecta TorBox", h.last_text())
        self.assertEqual(len(h.backend.site_calls), before)  # no se buscó nada
        self.assertEqual([r for r in h.backend.requests if r[1] in ("createtorrent", "checkcached")], [])
        # lo que sí deja: ayuda, acerca, contacto y conectar la clave
        await h.say(U, "/ayuda")
        self.assertNotIn("Primero conecta", h.last_text())
        await h.say(U, "/acerca")
        self.assertIn("no es oficial", h.last_text().lower())
        await h.say(U, "/contacto")
        self.assertIn("Contactar", h.last_text())
        await h.press(U, "a:key")
        await h.say(U, GOOD_KEY)
        self.assertIn("TorBox conectado", h.last_text())
        await h.say(U, "/buscar debian")
        self.assertIn("debian", h.last_text())

    async def test_throttle(self):
        h = self.h
        await self.connect()
        h.ctx.state.last_search[U] = __import__("time").time()
        from app.services import TooFast, run_search

        with self.assertRaises(TooFast):
            await run_search(h.ctx, U, "otra")


class AddFlows(FlowBase):
    async def test_magnet_hash_and_file(self):
        h = self.h
        await self.connect()
        await h.say(U, f"magnet:?xt=urn:btih:{H_FRESH}&dn=Mi%20Peli")
        self.assertIn("Enviado a TorBox", h.last_text())
        self.assertIn("Mi Peli", h.last_text())
        await h.say(U, H_NYAA)  # solo el infohash
        self.assertEqual(len(h.backend.torrents), 2)
        await h.say(U, "dos magnets: magnet:?xt=urn:btih:" + "1" * 40 + " y magnet:?xt=urn:btih:" + "2" * 40)
        self.assertIn("2 enviados", h.last_text())
        self.assertEqual(len(h.backend.torrents), 4)
        # .torrent válido / inválido
        from tests.harness import Document  # noqa
        from app.handlers import text as T

        class M:  # mensaje mínimo
            from_user = type("U", (), {"id": U})()
            chat = type("C", (), {"id": U})()

        await T.add_file_bytes(h.ctx, M(), "x.torrent", b"d4:infod4:name1:aee")
        self.assertIn("desde-archivo", h.last_text())
        await T.add_file_bytes(h.ctx, M(), "x.torrent", b"<html>no</html>")
        self.assertIn("no parece un .torrent", h.last_text())
        await h.send_doc(U, "foto.jpg")
        self.assertIn("Solo acepto archivos .torrent", h.last_text())

    async def test_active_limit_goes_to_queue_and_duplicates(self):
        h = self.h
        await self.connect()
        h.backend.active_limit = True
        await h.say(U, f"magnet:?xt=urn:btih:{H_FRESH}")
        self.assertIn("cola", h.last_text())
        self.assertEqual(h.db.tracked_users(), [U])  # seguido por hash (id negativo)
        h.backend.active_limit = False
        h.backend.duplicate = True
        await h.say(U, f"magnet:?xt=urn:btih:{H_NYAA}")
        await h.say(U, f"magnet:?xt=urn:btih:{H_NYAA}")
        self.assertIn("Ya lo tenías", h.last_text())

    async def test_ssrf_blocked(self):
        from app.handlers.text import _is_public_host

        self.assertFalse(_is_public_host("127.0.0.1"))
        self.assertFalse(_is_public_host("192.168.1.1"))
        self.assertFalse(_is_public_host("10.0.0.5"))
        self.assertFalse(_is_public_host("localhost"))
        await self.connect()
        await self.h.say(U, "http://127.0.0.1:1/x.torrent")
        self.assertIn("No es un .torrent", self.h.last_text())

    async def test_key_revoked_midway(self):
        h = self.h
        await self.connect()
        h.backend.reject_key = True
        await h.press(U, "m:dl")
        self.assertIn("No pude conectar", h.last_text())
        self.assertIsNone(h.db.get_key(U))


class SettingsAndAccount(FlowBase):
    async def test_settings_account(self):
        h = self.h
        await self.connect()
        await h.press(U, "m:acc")
        self.assertIn("Pro", h.last_text())
        self.assertNotIn(GOOD_KEY, h.last_text())  # la clave se muestra enmascarada
        await h.press(U, "m:set")
        for key, field, after in [("notify", "notify", False), ("cached", "only_cached", True), ("adult", "adult", True)]:
            await h.press(U, f"p:t:{key}")
            self.assertEqual(h.db.get_prefs(U)[field], after, key)
        for key, field, val, after in [("sort", "sort", "seeds", "seeds"), ("minseeds", "min_seeds", "1", 1), ("quality", "quality", "720", "720"), ("category", "category", "movies", "movies")]:
            await h.press(U, f"p:o:{key}")  # el desplegable se abre con las opciones debajo
            self.assertIn(f"p:v:{key}:{val}", str(h.last()))
            await h.press(U, f"p:v:{key}:{val}")
            self.assertEqual(h.db.get_prefs(U)[field], after, key)
            self.assertNotIn(f"p:v:{key}:{val}", str(h.last()))  # y se cierra al elegir
        await h.press(U, "p:src")
        await h.press(U, "p:src:tpb")
        self.assertFalse(h.db.get_prefs(U)["sources"]["tpb"])
        for n in ("yts", "nyaa", "knaben", "torbox"):
            await h.press(U, f"p:src:{n}")
        self.assertTrue(any(h.db.get_prefs(U)["sources"].get(n, True) for n in ("yts", "nyaa", "knaben", "torbox")))  # nunca se apagan todos
        await h.press(U, "p:t:cached")  # volver a desactivar solo-caché
        await h.press(U, "p:v:category:all")
        await h.say(U, f"magnet:?xt=urn:btih:{H_FRESH}")
        creates = [r for r in h.backend.requests if r[1] == "createtorrent"]
        self.assertEqual(creates[-1][2]["seed"], "3")
        self.assertEqual(h.db.tracked_users(), [])  # avisos desactivados
        # desconectar
        await h.press(U, "a:rm")
        await h.press(U, "a:rmok")
        self.assertIsNone(h.db.get_key(U))


class AdminTests(FlowBase):
    async def test_admin_panel_and_default_providers(self):
        h = self.h
        await h.say(U, "/admin")
        self.assertIn("No conozco ese comando", h.last_text(U))  # no revela el panel
        await h.say(ADMIN, "/admin")
        self.assertIn("Administración", h.last_text(ADMIN))
        self.assertNotIn("debrid", h.last_text(ADMIN))
        # de fábrica: 5 buscadores activos y el de TorBox (experimental) apagado
        self.assertEqual(h.ctx.engine.available(), ["tpb", "yts", "nyaa", "knaben", "torrentscsv", "limetorrents", "eztv", "1337x", "torlock", "magnetdl", "torrentdownloads"])
        await h.press(ADMIN, "x:prov")
        txt = h.last_text(ADMIN)
        for name in ("TPB", "YTS", "Nyaa", "Knaben", "Torrents-CSV", "TorBox"):
            self.assertIn(name, txt)
        self.assertNotIn("Prowlarr", txt)
        self.assertNotIn("Jackett ⚙", txt)
        # diagnóstico: los activos funcionan
        await h.press(ADMIN, "x:diag")
        self.assertIn("🟢 OK", h.last_text(ADMIN))
        # el de TorBox, activado a mano, falla de forma aislada
        await h.press(ADMIN, "x:pt:torbox")
        self.assertIn("torbox", h.ctx.engine.available())
        await h.press(ADMIN, "x:ptest:torbox")
        self.assertIn("🔴 Falla", h.last_text(ADMIN))
        # apagar uno lo quita para todos
        await h.press(ADMIN, "x:pt:tpb")
        self.assertNotIn("tpb", h.ctx.engine.available())
        await self.connect(U)
        await h.say(U, "ubuntu")
        self.assertNotIn("fresh 1080p", h.last_text(U))  # TPB apagado
        self.assertIn("csv 720p", h.last_text(U))
        # rich on/off
        await h.press(ADMIN, "x:rich")
        self.assertFalse(h.ctx.render.rich_enabled())
        await h.say(U, "/start")
        self.assertEqual(h.names()[-1], "sendMessage")
        await h.press(ADMIN, "x:rich")
        self.assertTrue(h.ctx.render.rich_enabled())

    async def test_mirror_url_of_builtin(self):
        h = self.h
        from tests.harness import BASE

        await h.press(ADMIN, "x:pv:nyaa")
        self.assertIn("de fábrica", h.last_text(ADMIN))
        await h.press(ADMIN, "x:pu:nyaa")
        await h.say(ADMIN, "esto no es una url")
        self.assertIn("URL no válida", h.last_text(ADMIN))
        await h.say(ADMIN, BASE + "/nyaa")
        self.assertIn("tuya", h.last_text(ADMIN))
        self.assertEqual(h.ctx.engine.provider_config("nyaa")["url"], BASE + "/nyaa")
        await h.press(ADMIN, "x:ptest:nyaa")
        self.assertIn("🟢 Funciona", h.last_text(ADMIN))
        await h.press(ADMIN, "x:pr:nyaa")
        self.assertEqual(h.ctx.engine.provider_config("nyaa")["url"], "")

    async def test_add_torznab_and_generic_providers(self):
        h = self.h
        from tests.harness import BASE

        # --- Torznab / Jackett con API key
        await h.press(ADMIN, "x:add")
        await h.press(ADMIN, "x:addt:torznab")
        await h.say(ADMIN, "Mi Jackett")
        await h.say(ADMIN, "ftp://nada")
        self.assertIn("http://", h.last_text(ADMIN))
        await h.say(ADMIN, BASE + "/torznab/api")
        self.assertIn("API key", h.last_text(ADMIN))
        n_before = len(h.tg.calls)
        await h.say(ADMIN, "tz-secret")
        self.assertIn("deleteMessage", [n for n, _ in h.tg.calls[n_before:]])  # la clave se borra del chat
        txt = h.last_text(ADMIN)
        self.assertIn("Añadido y funciona", txt)
        self.assertNotIn("tz-secret", txt)
        pid = next(sp.name for sp in h.ctx.engine.specs() if sp.label == "Mi Jackett")
        self.assertEqual(h.ctx.engine.provider_config(pid)["key"], "tz-secret")
        self.assertIn(pid, h.ctx.engine.available())
        # la clave no queda en claro en la base de datos
        self.assertNotIn(b"tz-secret", (h.tmp / "torbox.db").read_bytes() + (h.tmp / "torbox.db-wal").read_bytes() if (h.tmp / "torbox.db-wal").exists() else (h.tmp / "torbox.db").read_bytes())

        # --- URL genérica (JSON) sin clave
        await h.press(ADMIN, "x:add")
        await h.press(ADMIN, "x:addt:url")
        await h.say(ADMIN, "Mi API")
        await h.say(ADMIN, BASE + "/custom/search")  # sin {q}
        self.assertIn("{q}", h.last_text(ADMIN))
        await h.say(ADMIN, BASE + "/custom/search?q={q}")
        self.assertIn("Añadido y funciona", h.last_text(ADMIN))
        pid2 = next(sp.name for sp in h.ctx.engine.specs() if sp.label == "Mi API")

        # los usuarios ya buscan en ellos
        await self.connect(U)
        await h.say(U, "ubuntu")
        txt = h.last_text(U)
        self.assertIn("13/13 buscadores", txt)
        titles = " | ".join(r.title for r in list(h.ctx.state._sessions.values())[-1].raw)
        self.assertIn("torznab 1080p", titles)
        self.assertIn("custom 2160p", titles)
        # y pueden apagarlos desde sus ajustes
        await h.press(U, "p:src")
        self.assertIn("Mi Jackett", h.last_text(U))
        await h.press(U, f"p:src:{pid}")
        await h.say(U, "ubuntu otra")
        self.assertNotIn("torznab 1080p", " | ".join(r.title for r in list(h.ctx.state._sessions.values())[-1].raw))

        # clave incorrecta -> añadido pero la prueba falla, sin romper nada
        await h.press(ADMIN, f"x:pk:{pid}")
        await h.say(ADMIN, "otra-clave")
        await h.press(ADMIN, f"x:ptest:{pid}")
        self.assertIn("🔴 Falla", h.last_text(ADMIN))
        # eliminar
        await h.press(ADMIN, f"x:pdel:{pid}")
        await h.press(ADMIN, f"x:pdelok:{pid}")
        self.assertNotIn(pid, [sp.name for sp in h.ctx.engine.specs()])
        self.assertIsNone(h.db.get_setting(f"custom.{pid}.key", secret=True))

    async def test_add_generic_with_key_placeholder(self):
        h = self.h
        from tests.harness import BASE

        await h.press(ADMIN, "x:add")
        await h.press(ADMIN, "x:addt:url")
        await h.say(ADMIN, "Con clave")
        await h.say(ADMIN, BASE + "/custom/search?q={q}&key={key}")
        self.assertIn("API key", h.last_text(ADMIN))
        await h.press(ADMIN, "x:addnokey")
        self.assertIn("Añadido y funciona", h.last_text(ADMIN))

    async def test_broadcast(self):
        h = self.h
        for uid in (201, 202, 203):
            h.db.ensure_user(uid)
        h.tg.blocked.add(202)
        await h.say(ADMIN, "/post Hola a todos <b>")
        self.assertIn("Vista previa", h.last_text(ADMIN))
        await h.press(ADMIN, "x:postok")
        self.assertIn("Hola a todos", h.last_text(203))
        self.assertIn("Difusión terminada", h.last_text(ADMIN))
        self.assertEqual(h.db.user_counts()["blocked"], 1)  # 202 había bloqueado el bot


class RichFallback(FlowBase):
    async def test_method_missing_falls_back_to_html(self):
        h = self.h
        h.tg.fail_rich_not_found = True
        await h.say(U, "/start")
        self.assertEqual(h.names()[-1], "sendMessage")
        self.assertFalse(h.ctx.render.rich_ok)
        self.assertIn("Bienvenido", h.last(U)["text"])
        self.assertIn("reply_markup", h.last(U))
        await self.connect()
        await h.say(U, "ubuntu")
        self.assertIn("ubuntu", h.last(U)["text"])
        self.assertEqual(h.names()[-1], "editMessageText")

    async def test_embedded_buttons_fall_back_to_markup(self):
        h = self.h
        h.tg.fail_embedded_buttons = True
        await h.say(U, "/start")
        p = h.last(U)
        self.assertIn("rich_message", p)  # sigue siendo Rich…
        self.assertTrue(p["reply_markup"]["inline_keyboard"])  # …con teclado clásico
        self.assertTrue(h.ctx.render.rich_ok)


class Lifecycle(FlowBase):
    async def test_announce_and_heartbeat(self):
        import asyncio as aio
        import main
        from app import config, tracker

        h = self.h
        await main.announce_start(h.ctx)
        self.assertIn("Bot iniciado", h.last_text(ADMIN))
        self.assertNotIn("debrid", h.last_text(ADMIN))
        config.TRACK_INTERVAL = 0.05
        if config.HEARTBEAT_FILE.exists():
            config.HEARTBEAT_FILE.unlink()
        task = aio.create_task(tracker.run(h.ctx))
        await aio.sleep(0.3)
        task.cancel()
        await aio.gather(task, return_exceptions=True)
        self.assertTrue(config.HEARTBEAT_FILE.exists())

    async def test_other_content_hint(self):
        from tests.harness import Chat, Message, Update
        from datetime import datetime

        h = self.h
        await self.connect()
        h.update_id += 1
        msg = Message(message_id=9, date=datetime.now(), chat=Chat(id=U, type="private"), from_user=h._user(U), sticker=None, photo=None, voice=None, location={"latitude": 1.0, "longitude": 2.0})
        await h.dp.feed_update(h.bot, Update(update_id=h.update_id, message=msg))
        self.assertIn("no lo entiendo", h.last_text(U))

    async def test_groups_are_ignored(self):
        from tests.harness import Chat, Message, Update
        from datetime import datetime

        h = self.h
        n = len(h.tg.calls)
        h.update_id += 1
        msg = Message(message_id=9, date=datetime.now(), chat=Chat(id=-500, type="supergroup"), from_user=h._user(U), text="/start")
        await h.dp.feed_update(h.bot, Update(update_id=h.update_id, message=msg))
        self.assertEqual(len(h.tg.calls), n)


class Crawler(FlowBase):
    """Pulsa TODOS los botones alcanzables: ninguno debe quedar sin manejador ni romper."""

    SKIP = {"d:delok", "w:delok", "d:caok", "w:caok", "x:pdelok", "x:postok", "a:rmok", "p:hist", "x:rich"}

    async def test_every_button_works(self):
        h = self.h
        await self.connect()
        await h.say(U, "ubuntu")
        await h.press(U, next(b["callback_data"] for b in buttons_of(h.last()) if b["text"].startswith("📤")))
        await h.say(ADMIN, "/admin")
        seen: set[str] = set()
        queue = ["m:home", "m:search", "m:dl", "m:acc", "m:set", "m:help", "p:src", "m:about", "x:home", "x:prov", "x:add", "x:pv:tpb", "x:pv:torbox", "w:l:all:0"]
        pressed = 0
        while queue and pressed < 200:
            data = queue.pop(0)
            if data in seen or any(data.startswith(s) for s in self.SKIP):
                continue
            seen.add(data)
            uid = ADMIN if data.startswith("x:") else U
            await h.press(uid, data)
            pressed += 1
            for b in buttons_of(h.last(uid)):
                cb = b.get("callback_data")
                if cb and cb not in seen and cb != "noop":
                    queue.append(cb)
            h.ctx.state.clear(uid)
        self.assertGreater(pressed, 40)
        self.assertEqual(h.errors, [])


if __name__ == "__main__":
    unittest.main()
