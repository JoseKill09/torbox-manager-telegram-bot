"""Modo prueba: invitaciones, aislamiento entre invitados, límites, caducidad y modo abierto."""
import time

from tests.harness import GOOD_KEY, buttons_of  # importar primero: configura las URLs falsas
from tests.test_flow import ADMIN, U, FlowBase
from app import guests  # noqa: E402

G1, G2, G3 = 201, 202, 203
HA, HB = "1" * 40, "2" * 40  # no están en la caché falsa
MAGNET = "magnet:?xt=urn:btih:%s&dn=Peli"


class GuestBase(FlowBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connect(ADMIN)  # el dueño conecta su clave: los invitados usan SU cuenta

    async def invite(self, people=2, secs=86400, valid=604800) -> str:
        h = self.h
        await h.press(ADMIN, "x:gi")
        await h.press(ADMIN, f"x:gp:{people}")
        await h.press(ADMIN, f"x:gd:{people}:{secs}")
        await h.press(ADMIN, f"x:gv:{people}:{secs}:{valid}")
        return h.db.invites()[0]["code"]

    async def join(self, uid, code):
        await self.h.say(uid, f"/start g_{code}")


class Invitations(GuestBase):
    async def test_wizard_link_and_redeem(self):
        h = self.h
        code = await self.invite(2, 3600)
        self.assertIn(f"start=g_{code}", h.last_text(ADMIN))
        await self.join(G1, code)
        self.assertIn("Modo prueba activado", h.last_text(G1))
        self.assertIn("Nuevo invitado", h.last_text(ADMIN))  # el dueño recibe un aviso
        row = h.db.guest_get(G1)
        self.assertAlmostEqual(row["expires_ts"] - row["start_ts"], 3600, delta=3)  # cuenta desde que se activa
        self.assertEqual(h.db.get_key(G1), None)  # nunca se le da la clave
        # el inicio y la cuenta del invitado no enseñan la clave del dueño
        await h.say(G1, "/start")
        self.assertIn("Modo prueba", h.last_text(G1))
        await h.say(G1, "/cuenta")
        self.assertNotIn(GOOD_KEY[:8], h.last_text(G1))
        self.assertNotIn("API Key", h.last_text(G1))

    async def test_people_limit_and_single_trial(self):
        h = self.h
        code = await self.invite(1)
        await self.join(G1, code)
        await self.join(G2, code)
        self.assertIn("agotada", h.last_text(G2))
        self.assertIsNone(h.db.guest_get(G2))
        await self.join(G1, code)  # el mismo usuario no cuenta otra vez
        self.assertEqual(h.db.invite_get(code)["uses"], 1)

    async def test_revoked_expired_and_bad_links(self):
        h = self.h
        code = await self.invite(5)
        await h.press(ADMIN, f"x:gir:{code}")
        await self.join(G1, code)
        self.assertIn("cancelada", h.last_text(G1))
        await self.join(G1, "noexiste")
        self.assertIn("no válida", h.last_text(G1))
        code2 = await self.invite(5, valid=86400)
        h.db._x("UPDATE guest_invites SET redeem_until=? WHERE code=?", (int(time.time()) - 5, code2))
        await self.join(G2, code2)
        self.assertIn("caducada", h.last_text(G2))

    async def test_custom_people_and_duration(self):
        h = self.h
        await h.press(ADMIN, "x:gi")
        await h.press(ADMIN, "x:gic")
        await h.say(ADMIN, "abc")
        self.assertIn("entre 1 y 500", h.last_text(ADMIN))
        await h.say(ADMIN, "7")
        await h.press(ADMIN, "x:gdc:7")
        await h.say(ADMIN, "xx")
        self.assertIn("No entendí", h.last_text(ADMIN))
        await h.say(ADMIN, "90m")
        await h.press(ADMIN, "x:gv:7:5400:0")
        inv = h.db.invites()[0]
        self.assertEqual((inv["max_uses"], inv["duration_s"], inv["redeem_until"]), (7, 5400, 0))

    def test_parse_duration(self):
        self.assertEqual(guests.parse_duration("45m"), 2700)
        self.assertEqual(guests.parse_duration("3d"), 3 * 86400)
        self.assertEqual(guests.parse_duration("1,5h"), 5400)
        self.assertIsNone(guests.parse_duration("1m"))
        self.assertIsNone(guests.parse_duration("x"))

    async def test_user_with_own_key_does_not_need_it(self):
        h = self.h
        code = await self.invite()
        await self.connect(U)
        await self.join(U, code)
        self.assertIn("Ya tienes tu cuenta", h.last_text(U))
        self.assertEqual(h.db.invite_get(code)["uses"], 0)


class Isolation(GuestBase):
    async def test_each_guest_only_sees_own_and_uses_owner_account(self):
        h = self.h
        code = await self.invite(3)
        for g in (G1, G2):
            await self.join(g, code)
        # el dueño ya tenía un torrent propio
        h.backend._new("9" * 40, "Archivo privado del dueño")
        await h.say(G1, MAGNET % HA)
        await h.say(G2, MAGNET % HB)
        created = [r for r in h.backend.requests if r[1] == "createtorrent"]
        self.assertEqual(len(created), 2)  # se crearon en la cuenta del dueño
        await h.say(G1, "/descargas")
        txt1 = h.last_text(G1)
        await h.say(G2, "/descargas")
        txt2 = h.last_text(G2)
        self.assertIn("Peli", txt1 + txt2)
        self.assertNotIn("dueño", txt1 + txt2)  # no ve lo del dueño
        ids1, ids2 = h.db.guest_ids(G1, "d"), h.db.guest_ids(G2, "d")
        self.assertEqual((len(ids1), len(ids2)), (1, 1))
        self.assertFalse(ids1 & ids2)
        # G1 no puede abrir, pedir enlace, ni borrar lo de G2
        other = next(iter(ids2))
        before = len([r for r in h.backend.requests if r[1] == "requestdl"])
        for cbdata in (f"d:i:{other}", f"d:lk:{other}", f"d:delok:{other}"):
            await h.press(G1, cbdata)
        self.assertEqual(len([r for r in h.backend.requests if r[1] == "requestdl"]), before)
        self.assertIn(other, h.backend.torrents)
        # ni el torrent del dueño
        owner_id = next(i for i, t in h.backend.torrents.items() if "dueño" in t["name"])
        await h.press(G1, f"d:delok:{owner_id}")
        self.assertIn(owner_id, h.backend.torrents)

    async def test_guest_delete_and_shared_duplicate(self):
        h = self.h
        h.backend.duplicate = True
        code = await self.invite(3)
        await self.join(G1, code)
        await self.join(G2, code)
        await h.say(G1, MAGNET % HA)
        tid = next(iter(h.db.guest_ids(G1, "d")))
        await h.say(G2, MAGNET % HA)  # mismo torrent: duplicado, lo comparten
        self.assertIn(tid, h.db.guest_ids(G2, "d"))
        await h.press(G1, f"d:delok:{tid}")
        self.assertIn(tid, h.backend.torrents)  # G2 todavía lo tiene: no se borra de TorBox
        self.assertNotIn(tid, h.db.guest_ids(G1, "d"))
        await h.press(G2, f"d:delok:{tid}")
        self.assertNotIn(tid, h.backend.torrents)  # ya nadie lo tiene y lo creó un invitado

    async def test_guest_cannot_delete_owners_duplicate(self):
        h = self.h
        h.backend.duplicate = True
        code = await self.invite()
        await self.join(G1, code)
        t = h.backend._new(HA, "Peli del dueño")
        await h.say(G1, MAGNET % HA)  # duplicado de lo del dueño
        self.assertIn(t["id"], h.db.guest_ids(G1, "d"))
        await h.press(G1, f"d:delok:{t['id']}")
        self.assertIn(t["id"], h.backend.torrents)  # solo «suelta» su acceso

    async def test_inline_lists_only_own_items(self):
        h = self.h
        code = await self.invite(2)
        await self.join(G1, code)
        await self.join(G2, code)
        h.backend._new("9" * 40, "Privado del dueño")
        await h.say(G1, MAGNET % HA)
        await h.inline(G2, "")
        titles = " ".join(str(r) for a in h.inline_answers() for r in a.get("results", []))
        self.assertNotIn("Privado", titles)
        self.assertNotIn("Peli", titles)
        await h.inline(G1, "")
        titles = " ".join(str(r) for r in h.inline_answers()[-1].get("results", []))
        self.assertIn("Peli", titles)


class Limits(GuestBase):
    async def test_daily_limit_web_and_total(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        guests.set_cfg(h.ctx, "daily", 3)
        guests.set_cfg(h.ctx, "max_active", 50)
        for k in range(3):
            await h.say(G1, MAGNET % (f"{k:040x}"))
        self.assertEqual(len(h.db.guest_claims(G1)), 3)
        await h.say(G1, MAGNET % ("f" * 40 if False else "e" * 40))
        self.assertIn("límite", h.last_text(G1))
        self.assertEqual(len(h.db.guest_claims(G1)), 3)
        # enlaces web desactivados por defecto
        await h.say(G1, "/link https://hoster.test/a")
        self.assertIn("enlaces web", h.last_text(G1))

    async def test_active_limit(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        await h.say(G1, MAGNET % HA)
        await h.say(G1, MAGNET % HB)
        await h.say(G1, MAGNET % ("c" * 40 if False else "d" * 40))
        self.assertIn("en curso", h.last_text(G1))  # máximo 2 a la vez por defecto

    async def test_size_limit_removes_it(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        guests.set_cfg(h.ctx, "max_gb", 2)  # el torrent falso pesa 3 GB
        await h.say(G1, MAGNET % HA)
        self.assertIn("demasiado grande", h.last_text(G1))
        self.assertEqual(h.backend.torrents, {})
        self.assertEqual(h.db.guest_claims(G1), [])

    async def test_web_links_when_allowed(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        guests.set_cfg(h.ctx, "web", 1)
        await h.say(G1, "/link https://hoster.test/a")
        await h.press(G1, "w:go")
        self.assertEqual(len(h.db.guest_ids(G1, "w")), 1)


class Lifecycle(GuestBase):
    async def test_expiry_purges_files_and_blocks(self):
        h = self.h
        code = await self.invite(1, 3600)
        await self.join(G1, code)
        await h.say(G1, MAGNET % HA)
        self.assertEqual(len(h.backend.torrents), 1)
        h.db.guest_set(G1, expires_ts=int(time.time()) - 1)
        await guests.maintain(h.ctx)
        self.assertEqual(h.backend.torrents, {})  # se borra de la cuenta del dueño
        self.assertIn("ha terminado", h.last_text(G1))
        await h.say(G1, "/buscar x")
        self.assertIn("prueba ha terminado", h.last_text(G1))
        await self.join(G1, code)  # no puede repetir
        self.assertEqual(h.db.invite_get(code)["uses"], 1)

    async def test_no_purge_keeps_files(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        guests.set_cfg(h.ctx, "purge", 0)
        await h.say(G1, MAGNET % HA)
        await guests.end_guest(h.ctx, G1, revoked=False)
        self.assertEqual(len(h.backend.torrents), 1)
        self.assertEqual(h.db.guest_claims(G1), [])

    async def test_warning_before_end(self):
        h = self.h
        code = await self.invite(1, 86400)
        await self.join(G1, code)
        h.db.guest_set(G1, expires_ts=int(time.time()) + 1800)
        h.db._x("UPDATE guests SET start_ts=? WHERE user_id=?", (int(time.time()) - 80000, G1))
        await guests.maintain(h.ctx)
        self.assertIn("termina pronto", h.last_text(G1))
        n = len(h.screens(G1))
        await guests.maintain(h.ctx)
        self.assertEqual(len(h.screens(G1)), n)  # solo avisa una vez

    async def test_admin_revoke_extend_and_screens(self):
        h = self.h
        code = await self.invite(1, 3600)
        await self.join(G1, code)
        await h.say(G1, MAGNET % HA)
        await h.press(ADMIN, "x:g")
        self.assertIn("Invitados activos", h.last_text(ADMIN))
        await h.press(ADMIN, "x:gg")
        await h.press(ADMIN, f"x:ggv:{G1}")
        self.assertIn("Elementos 1", h.last_text(ADMIN))
        await h.press(ADMIN, f"x:gge:{G1}:86400")
        self.assertGreater(h.db.guest_get(G1)["expires_ts"], time.time() + 80000)
        await h.press(ADMIN, f"x:ggr:{G1}")
        self.assertEqual(h.backend.torrents, {})
        self.assertIn("cancelado", h.last_text(G1))
        await h.say(G1, "ubuntu")
        self.assertIn("Conectar", h.last_text(G1))
        # el dueño puede reactivarlo
        await h.press(ADMIN, f"x:gge:{G1}:3600")
        await h.say(G1, "/start")
        self.assertIn("Modo prueba", h.last_text(G1))

    async def test_pause_and_owner_without_key(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        await h.press(ADMIN, "x:gt:paused")
        await h.say(G1, "ubuntu")
        self.assertIn("en pausa", h.last_text(G1))
        await self.join(G2, code)
        self.assertIn("pausa", h.last_text(G2))
        await h.press(ADMIN, "x:gt:paused")
        h.db.clear_key(ADMIN)  # sin clave del dueño no hay modo prueba
        await h.say(G1, "ubuntu")
        self.assertIn("No disponible", h.last_text(G1))

    async def test_guest_search_and_cached_marks_work(self):
        h = self.h
        code = await self.invite()
        await self.join(G1, code)
        await h.say(G1, "ubuntu 24.04")
        self.assertIn("resultados", h.last_text(G1))
        self.assertNotIn("Conecta tu TorBox", h.last_text(G1))


class OpenMode(GuestBase):
    async def test_open_mode_trial_once(self):
        h = self.h
        await h.say(G3, "ubuntu")
        self.assertNotIn("Probar", " ".join(b["text"] for b in buttons_of(h.last(G3))))  # apagado por defecto
        await h.press(ADMIN, "x:go")
        guests.set_cfg(h.ctx, "open_s", 7200)
        await h.say(G3, "ubuntu")
        btn = next(b for b in buttons_of(h.last(G3)) if "Probar" in b["text"])
        await h.press(G3, btn["callback_data"])
        self.assertIn("Modo prueba activado", h.last_text(G3))
        row = h.db.guest_get(G3)
        self.assertAlmostEqual(row["expires_ts"] - row["start_ts"], 7200, delta=3)
        await h.say(G3, "ubuntu 24.04")
        self.assertIn("resultados", h.last_text(G3))
        # una sola prueba por persona
        h.db.guest_set(G3, expires_ts=int(time.time()) - 1)
        await guests.maintain(h.ctx)
        await h.say(G3, "otra")
        self.assertNotIn("Probar", " ".join(b["text"] for b in buttons_of(h.last(G3))))
        await h.press(G3, "g:try")
        self.assertIn("No disponible", h.last_text(G3))

    async def test_max_guests(self):
        h = self.h
        await h.press(ADMIN, "x:go")
        guests.set_cfg(h.ctx, "max_guests", 1)
        await h.press(G1, "g:try")
        self.assertIn("Modo prueba activado", h.last_text(G1))
        await h.press(G2, "g:try")
        self.assertIn("No disponible", h.last_text(G2))
