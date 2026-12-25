import unittest

from app.search import providers as P
from tests import fixtures_sites as fx
from tests.harness import Harness


class SiteParsers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h = Harness()
        await self.h.start()
        self.http = self.h.http

    async def asyncTearDown(self):
        await self.h.stop()

    def test_lime(self):
        r = P.LimeTorrents(None).parse(fx.LIME_RSS)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0].hash, r[0].seeds, r[0].peers), (fx.HL, 120, 7))
        self.assertGreater(r[0].size, 5 * 1024**3)

    def test_eztv(self):
        r = P.Eztv(None).parse(fx.EZTV_HTML)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0].hash, r[0].seeds, r[0].category), (fx.HE, 345, "tv"))
        self.assertEqual(r[0].title, "Show S01E01 1080p WEB H264")
        self.assertGreater(r[0].size, 1024**3)

    def test_magnetdl(self):
        r = P.MagnetDL(None).parse(fx.MAGNETDL_HTML)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0].hash, r[0].seeds, r[0].peers, r[0].title), (fx.HM, 88, 9, "Big Movie 2023 1080p"))

    def test_1337x_list(self):
        e = P.X1337(None).parse(fx.X1337_LIST)
        self.assertEqual([x["title"] for x in e], ["Big Movie 2023 1080p", "Other Movie"])
        self.assertEqual((e[0]["seeds"], e[0]["peers"], e[0]["url"]), (500, 12, "/torrent/111/big-movie-2023-1080p/"))
        self.assertGreater(e[0]["size"], 3 * 1024**3)

    def test_torlock_list(self):
        e = P.Torlock(None).parse(fx.TORLOCK_LIST)
        self.assertEqual(len(e), 1)
        self.assertEqual((e[0]["title"], e[0]["seeds"], e[0]["peers"]), ("Big Show S01 720p", 64, 3))

    def test_cloudflare_guard(self):
        with self.assertRaises(P.ProviderError):
            P._guard_html(fx.CLOUDFLARE, "X")

    async def test_end_to_end_against_fake_sites(self):
        for cls, h in ((P.LimeTorrents, fx.HL), (P.Eztv, fx.HE), (P.MagnetDL, fx.HM), (P.X1337, fx.HX), (P.Torlock, fx.HT), (P.TorrentDownloads, fx.HD)):
            res = await cls(self.http).search("fixture")
            self.assertIn(h, [r.hash for r in res], cls.__name__)
            self.assertEqual(await cls(self.http).search("nada"), [], cls.__name__)

    async def test_mirror_failover_and_memory(self):
        from tests.harness import BASE

        P._GOOD.clear()
        dead = "http://127.0.0.1:1"
        # el admin pone un espejo muerto primero y uno bueno después: debe acabar usando el bueno
        n = P.Nyaa(self.http, {"url": f"{dead}\n{BASE}/nyaa"})
        res = await n.search("x")
        self.assertTrue(res)
        self.assertEqual(n.used_base, BASE + "/nyaa")
        self.assertEqual(P._GOOD["nyaa"], BASE + "/nyaa")
        # ahora recuerda el que funcionó aunque el admin ponga el muerto delante del de fábrica
        self.assertEqual(P.Nyaa(self.http, {"url": dead}).ordered_bases()[:2], [dead, BASE + "/nyaa"])
        # si lo del admin está caído, cae a la URL de fábrica/entorno
        self.assertTrue(await P.Nyaa(self.http, {"url": dead}).search("x"))
        # todos caídos -> error claro, no cuelgue
        P._GOOD.clear()
        bad = P.Nyaa(self.http, {"url": f"{dead} http://127.0.0.1:2"})
        bad.MIRRORS = []
        import os
        old = os.environ.pop("PROVIDER_NYAA_URL")
        try:
            bad.default_url = "http://127.0.0.1:3"
            with self.assertRaises(P.ProviderError) as cm:
                await bad.search("x")
            self.assertIn("espejos", str(cm.exception))
        finally:
            os.environ["PROVIDER_NYAA_URL"] = old
            P._GOOD.clear()

    async def test_invalid_page_triggers_failover(self):
        from tests.harness import BASE

        P._GOOD.clear()
        # la primera URL responde 200 pero con una página que no es RSS (dominio aparcado): debe probar la siguiente
        lime = P.LimeTorrents(self.http, {"url": f"{BASE}/site/eztv {BASE}/site/limetorrents"})
        res = await lime.search("fixture")
        self.assertTrue(res)
        self.assertTrue(lime.used_base.endswith("/site/limetorrents"))
        P._GOOD.clear()

    async def test_every_builtin_has_backup_mirrors(self):
        for name, cls in P.BUILTIN_CLASSES.items():
            if name == "torbox":
                continue
            self.assertGreaterEqual(len(cls.MIRRORS), 2, name)

    async def test_detail_failure_is_isolated(self):
        class Boom(P.X1337):
            async def fill_hashes(self, entries, base):
                return await super().fill_hashes([{**e, "url": "/site/1337x/error"} for e in entries], base)

        res = await Boom(self.http).search("fixture")
        self.assertIsInstance(res, list)


if __name__ == "__main__":
    unittest.main()
