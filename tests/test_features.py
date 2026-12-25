"""Funciones nuevas: aviso de bot no oficial, enlaces web (/link), cancelar en curso y búsqueda inline."""
import unittest

from tests.harness import GOOD_KEY, H_CACHED, buttons_of, flatten
from tests.test_flow import ADMIN, U, FlowBase

OFFICIAL = "@torboxapp_command_bot"


class Unofficial(FlowBase):
    async def test_warnings_everywhere(self):
        h = self.h
        await h.say(U, "/start")  # bienvenida
        self.assertIn("NO es oficial", h.last_text())
        self.assertIn(OFFICIAL, h.last_text())
        await h.press(U, "a:key")  # al pedir la clave
        self.assertIn("no oficial", h.last_text())
        self.assertIn(OFFICIAL, h.last_text())
        await self.connect()
        await h.say(U, "/start")  # inicio
        self.assertIn("Bot no oficial", h.last_text())
        self.assertIn(OFFICIAL, h.last_text())
        await h.say(U, "/ayuda")
        self.assertIn(OFFICIAL, h.last_text())
        await h.say(U, "/acerca")
        txt = h.last_text()
        self.assertIn("NO es oficial", txt)
        self.assertIn("Búsqueda inline", txt)
        urls = [b.get("url") for b in buttons_of(h.last())]
        self.assertIn("https://t.me/torboxapp_command_bot", urls)
        await h.press(U, "m:about")
        self.assertIn("NO es oficial", h.last_text())

    async def test_profile_description(self):
        import main

        h = self.h
        await main.setup_profile(h.bot)
        calls = dict((n, p) for n, p in h.tg.calls)
        self.assertIn(OFFICIAL, calls["setMyDescription"]["description"])
        self.assertIn("NO oficial", calls["setMyShortDescription"]["short_description"])
        self.assertIn("setMyCommands", calls)
        cmds = [c["command"] for c in calls["setMyCommands"]["commands"]]
        self.assertIn("link", cmds)
        self.assertIn("acerca", cmds)


class InlineHint(FlowBase):
    async def test_owner_is_told_when_inline_is_off(self):
        import main

        h = self.h
        await main.announce_start(h.ctx)
        self.assertIn("/setinline", h.last_text(ADMIN))  # el bot de pruebas no tiene inline activado


class WebLinks(FlowBase):
    async def test_link_command_and_flow(self):
        h = self.h
        await self.connect()
        await h.say(U, "/link https://hoster.test/files/video.bin")
        self.assertIn("Enviado a TorBox", h.last_text())
        creates = [r for r in h.backend.requests if r[1] == "createwebdownload"]
        self.assertEqual(creates[0][2]["link"], "https://hoster.test/files/video.bin")
        self.assertEqual([(r["kind"], r["tb_id"]) for r in h.db.tracked_for(U)], [("w", 1)])
        # al terminar avisa, con su enlace
        h.backend.webs[1].update(progress=1.0, download_state="cached", download_finished=True)
        from app import tracker

        await tracker.check_user(h.ctx, U)
        self.assertIn("Listo en TorBox", h.last_text(U))
        self.assertEqual(h.db.tracked_users(), [])
        # el propio aviso ya trae el enlace directo (sin pulsar nada más)
        self.assertEqual([b["url"] for b in buttons_of(h.last()) if b.get("url")], ["https://cdn.torbox.test/web/1"])
        # lista de enlaces web, detalle y borrado
        await h.press(U, "w:l:all:0")
        self.assertIn("Enlaces web", h.last_text())
        self.assertIn("video.bin", h.last_text())
        await h.press(U, "w:i:1")
        self.assertIn("Estado", h.last_text())
        await h.press(U, "w:del:1")
        await h.press(U, "w:delok:1")
        self.assertEqual(h.backend.webs, {})

    async def test_pasted_url_is_offered_as_web_download(self):
        h = self.h
        await self.connect()
        await h.say(U, "https://hoster.test/cached/file.zip")  # no es un .torrent
        self.assertIn("¿Enviar este enlace a TorBox?", h.last_text())
        self.assertEqual([r for r in h.backend.requests if r[1] == "createwebdownload"], [])
        await h.press(U, "w:go")
        self.assertIn("Enviado a TorBox", h.last_text())
        self.assertIn("Listo para descargar", h.last_text())  # "cached": ya estaba listo
        await h.press(U, "w:go")  # ya no está pendiente
        self.assertEqual(len([r for r in h.backend.requests if r[1] == "createwebdownload"]), 1)

    async def test_link_without_args_then_paste_and_errors(self):
        h = self.h
        await self.connect()
        await h.say(U, "/link")
        self.assertIn("Pega el enlace", h.last_text())
        await h.say(U, "no es un enlace")
        self.assertIn("no parece un enlace", h.last_text())
        await h.say(U, "/link")
        await h.say(U, "https://hoster.test/unsupported/x")
        self.assertIn("no admite", h.last_text())  # error de TorBox traducido
        self.assertEqual(h.errors, [])

    async def test_link_requires_key(self):
        h = self.h
        await h.say(U, "/link https://hoster.test/a")
        self.assertIn("Primero conecta TorBox", h.last_text())

    async def test_queue_when_active_limit(self):
        h = self.h
        await self.connect()
        h.backend.active_limit = True
        await h.say(U, "/link https://hoster.test/a")
        self.assertIn("En la cola", h.last_text())


class CancelActive(FlowBase):
    async def test_cancel_all_in_progress(self):
        h = self.h
        await self.connect()
        for hh in ("1" * 40, "2" * 40, H_CACHED):
            await h.say(U, f"magnet:?xt=urn:btih:{hh}")
        self.assertEqual(len(h.backend.torrents), 3)
        await h.press(U, "d:l:act:0")
        self.assertIn("Cancelar todo lo en curso (2)", flatten(h.last()))
        await h.press(U, "d:ca")
        self.assertIn("¿Cancelar 2 en curso?", h.last_text())
        await h.press(U, "d:caok")
        self.assertEqual([t["hash"] for t in h.backend.torrents.values()], [H_CACHED])  # solo queda lo ya terminado
        self.assertEqual(h.db.tracked_users(), [])
        # sin nada en curso no ofrece cancelar
        await h.press(U, "d:ca")
        self.assertNotIn("¿Cancelar", h.last_text())
        # enlaces web
        h.backend._web("https://hoster.test/a")
        await h.press(U, "w:l:act:0")
        self.assertIn("Cancelar todo lo en curso (1)", flatten(h.last()))
        await h.press(U, "w:ca")
        await h.press(U, "w:caok")
        self.assertEqual(h.backend.webs, {})


class InlineSearch(FlowBase):
    async def add_items(self):
        h = self.h
        await self.connect()
        await h.say(U, f"magnet:?xt=urn:btih:{H_CACHED}&dn=Ubuntu%202404")  # listo (en caché)
        await h.say(U, f"magnet:?xt=urn:btih:{'1' * 40}&dn=Debian%20bajando")  # descargando
        h.backend._web("https://hoster.test/cached/otro-archivo.mkv")

    def results(self):
        return self.h.inline_answers()[-1]["results"]

    async def test_lists_and_filters_without_sending_the_file(self):
        h = self.h
        await self.add_items()
        await h.inline(U, "")
        ans = h.inline_answers()[-1]
        names = [r["title"] for r in ans["results"]]
        self.assertEqual(len(names), 3)
        self.assertTrue(ans["is_personal"])
        self.assertEqual(ans["button"]["start_parameter"], "inline")
        # lo que ya está listo va primero
        self.assertIn("✅", ans["results"][0]["description"])
        await h.inline(U, "ubuntu")
        res = self.results()
        self.assertEqual([r["title"] for r in res], ["Ubuntu 2404"])
        content = res[0]["input_message_content"]
        self.assertIn("rich_message", content)  # Rich Message también en inline
        txt = flatten(content["rich_message"])
        self.assertIn("Ubuntu 2404", txt)
        self.assertIn("Tamaño", txt)
        self.assertNotIn("cdn.torbox.test", txt)  # aún no hay enlace: se crea al momento
        cbs = [b["callback_data"] for b in buttons_of(res[0])]
        self.assertEqual(cbs, ["i:m:100:d:1"])
        self.assertIn("no oficial", txt.lower())
        # varias palabras (todas deben estar) y sin resultados
        await h.inline(U, "debian bajando")
        self.assertEqual(len(self.results()), 1)
        await h.inline(U, "nada de esto")
        self.assertEqual(self.results()[0]["id"], "none")
        # no se envió ningún archivo ni mensaje al chat
        self.assertNotIn("sendDocument", h.names())

    async def test_button_creates_link_on_the_spot(self):
        h = self.h
        await self.add_items()
        n = len([r for r in h.backend.requests if r[1] == "requestdl"])
        await h.press_inline(U, "i:m:100:d:1")
        self.assertEqual(len([r for r in h.backend.requests if r[1] == "requestdl"]), n + 1)  # creado ahora
        edit = h.inline_edits()[-1]
        self.assertEqual(edit["inline_message_id"], "IM1")
        txt = flatten(edit["rich_message"])
        self.assertIn("Enlace de descarga", txt)
        self.assertIn("Ubuntu 2404", txt)
        urls = [b["url"] for b in buttons_of(edit) if b.get("url")]
        self.assertEqual(urls, ["https://cdn.torbox.test/dl/1?zip=false&file=0"])
        self.assertTrue(any("Copiar" in b["text"] for b in buttons_of(edit)))
        self.assertIn("Quien tenga este enlace", txt)
        # "crear otro enlace" genera uno nuevo
        await h.press_inline(U, "i:m:100:d:1")
        self.assertEqual(len([r for r in h.backend.requests if r[1] == "requestdl"]), n + 2)
        # enlace web
        wid = list(h.backend.webs)[0]
        await h.press_inline(U, f"i:m:100:w:{wid}")
        self.assertEqual([b["url"] for b in buttons_of(h.inline_edits()[-1]) if b.get("url")], [f"https://cdn.torbox.test/web/{wid}"])

    async def test_other_people_cannot_create_my_link(self):
        h = self.h
        await self.add_items()
        await self.connect(777)
        n = len(h.inline_edits())
        await h.press_inline(777, "i:m:100:d:1")  # lo pulsa otra persona del chat
        self.assertEqual(len(h.inline_edits()), n)
        self.assertEqual([r for r in h.backend.requests if r[1] == "requestdl"], [])

    async def test_multi_file_zip_and_main_file(self):
        h = self.h
        await self.add_items()
        h.backend.torrents[1]["files"] = [
            {"id": 0, "name": "a/x.nfo", "short_name": "x.nfo", "size": 10},
            {"id": 7, "name": "a/peli.mkv", "short_name": "peli.mkv", "size": 5 * 1024**3},
        ]
        await h.inline(U, "ubuntu")
        self.assertEqual([b["callback_data"] for b in buttons_of(self.results()[0])], ["i:z:100:d:1", "i:m:100:d:1"])
        await h.press_inline(U, "i:z:100:d:1")
        self.assertEqual([b["url"] for b in buttons_of(h.inline_edits()[-1]) if b.get("url")], ["https://cdn.torbox.test/dl/1?zip=true&file=-"])
        await h.press_inline(U, "i:m:100:d:1")
        self.assertIn("file=7", [b["url"] for b in buttons_of(h.inline_edits()[-1]) if b.get("url")][0])  # el archivo más grande
        self.assertIn("peli.mkv", flatten(h.inline_edits()[-1]["rich_message"]))

    async def test_chosen_inline_result_creates_link_automatically(self):
        h = self.h
        await self.add_items()
        await h.chosen(U, "d1", "IM9")
        edit = h.inline_edits()[-1]
        self.assertEqual(edit["inline_message_id"], "IM9")
        self.assertTrue([b["url"] for b in buttons_of(edit) if b.get("url")])
        # un resultado de aviso (sin archivo) o un id raro no hace nada
        n = len(h.inline_edits())
        await h.chosen(U, "none")
        await h.chosen(U, "dXYZ")
        self.assertEqual(len(h.inline_edits()), n)

    async def test_not_ready_item_refresh_and_deleted_item(self):
        h = self.h
        await self.add_items()
        await h.inline(U, "debian")
        res = self.results()[0]
        self.assertEqual([b["callback_data"] for b in buttons_of(res)], ["i:r:100:d:2"])
        self.assertIn("Todavía se está descargando", flatten(res["input_message_content"]["rich_message"]))
        await h.press_inline(U, "i:r:100:d:2")  # sigue sin estar listo: solo actualiza el estado
        self.assertEqual([r for r in h.backend.requests if r[1] == "requestdl"], [])
        h.backend.torrents[2].update(progress=1.0, download_state="cached", download_finished=True)
        await h.press_inline(U, "i:m:100:d:2")
        self.assertTrue([b["url"] for b in buttons_of(h.inline_edits()[-1]) if b.get("url")])
        h.backend.torrents.pop(2)
        await h.press_inline(U, "i:m:100:d:2")
        self.assertIn("Ya no está en TorBox", flatten(h.inline_edits()[-1]["rich_message"]))

    async def test_no_key_and_revoked_key(self):
        h = self.h
        await h.inline(U, "x")
        r = self.results()[0]
        self.assertEqual(r["id"], "nokey")
        self.assertIn("conecta", flatten(r["input_message_content"]).lower())
        await self.connect()
        h.backend.reject_key = True
        h.ctx.inline_cache.clear()
        await h.inline(U, "x")
        self.assertEqual(self.results()[0]["id"], "err")
        self.assertIsNone(h.db.get_key(U))  # clave revocada: se borra
        await h.press_inline(U, "i:m:100:d:1")  # sin clave: no rompe
        self.assertEqual(h.errors, [])

    async def test_fallbacks(self):
        h = self.h
        await self.add_items()
        # Telegram rechaza el contenido Rich -> se repite en HTML
        h.tg.fail_inline_rich = True
        await h.inline(U, "ubuntu")
        answers = h.inline_answers()
        content = answers[-1]["results"][0]["input_message_content"]
        self.assertIn("message_text", content)
        self.assertIn("Ubuntu 2404", content["message_text"])
        # Rich apagado por el admin -> HTML directo
        h.tg.fail_inline_rich = False
        await h.press(ADMIN, "x:rich")
        await h.inline(U, "ubuntu")
        self.assertIn("message_text", self.results()[0]["input_message_content"])
        await h.press_inline(U, "i:m:100:d:1")
        self.assertIn("text", h.inline_edits()[-1])
        self.assertIn("Enlace de descarga", h.inline_edits()[-1]["text"])
        # el mensaje ya no se puede editar -> no revienta
        h.tg.fail_inline_edit = True
        await h.press_inline(U, "i:m:100:d:1")
        self.assertEqual(h.errors, [])


if __name__ == "__main__":
    unittest.main()


class DownloadsUI(FlowBase):
    def _multi(self, h, n=14, done=True):
        files = [{"id": i, "name": f"Show.S01/Show.S01E{i + 1:02d}.mkv", "short_name": f"Show.S01E{i + 1:02d}.mkv", "size": 700 * 1024**2} for i in range(n)]
        h.backend.torrents[900] = {
            "id": 900, "hash": "d" * 40, "name": "Show.S01.1080p", "size": n * 700 * 1024**2, "progress": 1.0 if done else 0.4,
            "download_state": "cached" if done else "downloading", "download_finished": done, "download_speed": 0, "eta": 0,
            "created_at": "2026-10-01T00:00:00Z", "expires_at": "2030-01-01T00:00:00Z", "files": files,
        }

    async def test_list_items_are_tappable_buttons(self):
        h = self.h
        await self.connect()
        self._multi(h)
        await h.say(U, "/descargas")
        btns = [b for b in buttons_of(h.last()) if b.get("callback_data", "").startswith("d:i:")]
        self.assertEqual(len(btns), 1)
        self.assertIn("Show.S01.1080p", h.last_text())  # la tabla muestra el nombre completo; el botón lleva el número
        self.assertNotIn("Show.S01.1080p", btns[0]["text"])
        await h.press(U, btns[0]["callback_data"])
        self.assertIn("Toca el número del archivo", h.last_text())

    async def test_multifile_detail_shows_files_and_one_tap_link(self):
        h = self.h
        await self.connect()
        self._multi(h)
        await h.press(U, "d:i:900")
        fl = [b for b in buttons_of(h.last()) if b.get("callback_data", "").startswith("d:fl:900:")]
        self.assertEqual(len(fl), 6)  # primera página, directamente en el detalle
        self.assertIn("🎬", fl[0]["text"])
        self.assertIn("Show.S01E01.mkv", h.last_text())  # la tabla de archivos lleva el nombre completo
        self.assertEqual(fl[0]["text"], "🎬 1")
        self.assertIn("1/3", h.last_text() + " ".join(b["text"] for b in buttons_of(h.last())))
        # página siguiente
        await h.press(U, "d:i:900:1")
        fl2 = [b for b in buttons_of(h.last()) if b.get("callback_data", "").startswith("d:fl:900:")]
        self.assertIn("Show.S01E07.mkv", h.last_text())
        self.assertEqual(fl2[0]["text"], "🎬 7")
        # un toque en el archivo -> enlace de ese archivo, y «volver» regresa a la misma página
        await h.press(U, fl2[0]["callback_data"])
        self.assertIn("Enlace listo", h.last_text())
        req = [r for r in h.backend.requests if r[1] == "requestdl"][-1][2]
        self.assertEqual(req.get("file_id"), "6")
        back = next(b for b in buttons_of(h.last()) if "archivos" in b.get("text", ""))
        self.assertEqual(back["callback_data"], "d:i:900:1")
        # ZIP completo
        await h.press(U, "d:i:900")
        await h.press(U, "d:lk:900")
        self.assertEqual([r for r in h.backend.requests if r[1] == "requestdl"][-1][2].get("zip_link"), "true")

    async def test_unfinished_multifile_has_no_file_buttons(self):
        h = self.h
        await self.connect()
        self._multi(h, done=False)
        await h.press(U, "d:i:900")
        self.assertEqual([b for b in buttons_of(h.last()) if ":fl:" in b.get("callback_data", "")], [])
        self.assertIn("Cuando termine", h.last_text())

    async def test_old_files_callback_still_works(self):
        h = self.h
        await self.connect()
        self._multi(h)
        await h.press(U, "d:f:900:0")
        self.assertIn("Toca el número del archivo", h.last_text())


class QuickFilters(FlowBase):
    async def test_chips_filter_quality_and_codec_and_home_has_no_history(self):
        h = self.h
        await self.connect()
        await h.say(U, "ubuntu 24.04")
        txt = h.last_text()
        self.assertIn("Calidad", txt)  # cabecera de la tabla
        qcb = lambda: {b["text"]: b["callback_data"] for b in buttons_of(h.last()) if b.get("callback_data", "").startswith(("s:q:", "s:c:"))}
        self.assertEqual(qcb(), {})  # ocultos por defecto
        menu = next(b["callback_data"] for b in buttons_of(h.last()) if b["text"].startswith("🎚 Filtros de calidad"))
        await h.press(U, menu)
        chips = qcb()
        self.assertEqual(sorted(chips), sorted(["720p", "1080p", "4K", "H.264", "H.265"]))
        await h.press(U, chips["720p"])
        self.assertNotIn("1080p x265", h.last_text())
        self.assertIn("720p", h.last_text())
        self.assertEqual(h.db.get_prefs(U)["quality"], "720")
        # tocar de nuevo lo quita; el códec filtra por H.265
        again = next(b["callback_data"] for b in buttons_of(h.last()) if b["text"].endswith("720p"))
        await h.press(U, again)
        self.assertEqual(h.db.get_prefs(U)["quality"], "any")
        await h.press(U, chips["H.265"])
        self.assertEqual(h.db.get_prefs(U)["codec"], "h265")
        self.assertIn("H.265", h.last_text())
        self.assertNotIn("Anime 01", h.last_text())
        # inicio sin historial de búsquedas
        await h.say(U, "/start")
        self.assertEqual([b for b in buttons_of(h.last()) if b.get("callback_data", "").startswith("h:")], [])

    async def test_codec_detection(self):
        from app.search.models import detect_codec

        self.assertEqual(detect_codec("Movie 2020 1080p BluRay x265 10bit"), "h265")
        self.assertEqual(detect_codec("Movie HEVC"), "h265")
        self.assertEqual(detect_codec("Movie H.264 AAC"), "h264")
        self.assertEqual(detect_codec("Movie x264-GRP"), "h264")
        self.assertIsNone(detect_codec("Movie 1080p"))


class SimpleModeAndProviders(FlowBase):
    async def test_welcome_sends_notice_then_rich_and_simple_switches_user_to_classic(self):
        h = self.h
        await h.say(U, "/start")
        sent = [(n, p) for n, p in h.tg.calls if n in ("sendMessage", "sendRichMessage") and p.get("chat_id") == U]
        self.assertEqual([n for n, _ in sent][:2], ["sendMessage", "sendRichMessage"])  # aviso simple y luego la bienvenida Rich
        self.assertIn("/simple", sent[0][1]["text"])
        await h.say(U, "/simple")
        self.assertFalse(h.db.get_prefs(U)["rich"])
        n_rich = len([1 for n, _ in h.tg.calls if n == "sendRichMessage"])
        await h.say(U, "/ayuda")
        self.assertEqual(len([1 for n, _ in h.tg.calls if n == "sendRichMessage"]), n_rich)  # ya no usa Rich con él
        self.assertEqual(h.tg.calls[-1][0], "sendMessage")
        # otro usuario sigue con Rich
        await h.say(U + 1, "/ayuda")
        self.assertEqual(h.tg.calls[-1][0], "sendRichMessage")
        await h.say(U, "/rich")
        await h.say(U, "/ayuda")
        self.assertEqual(h.tg.calls[-1][0], "sendRichMessage")

    async def test_admin_can_remove_and_restore_builtin_and_addsource(self):
        h = self.h
        await h.press(ADMIN, "x:pdel:nyaa")
        self.assertIn("Eliminar", h.last_text(ADMIN))
        await h.press(ADMIN, "x:pdelok:nyaa")
        self.assertNotIn("nyaa", h.ctx.engine.available())
        self.assertIsNone(h.ctx.engine.spec("nyaa"))
        self.assertTrue(any("Restaurar" in b["text"] for b in buttons_of(h.last(ADMIN))))
        await h.press(ADMIN, "x:prest")
        self.assertIn("nyaa", h.ctx.engine.available())
        from tests.harness import BASE

        await h.say(ADMIN, "/addsource Mi web " + BASE + "/custom/search?q={q}")
        self.assertIn("Añadido y funciona", h.last_text(ADMIN))
        await h.say(ADMIN, "/addsource mal")
        self.assertIn("Uso:", h.last_text(ADMIN))
