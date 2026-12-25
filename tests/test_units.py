import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import config, crypto
from app.db import Database
from app.search import models
from app.search.engine import apply_filters, merge
from app.search.models import Result, build_magnet, normalize_hash, parse_magnet
from app.search.providers import (
    GenericUrl, Knaben, Nyaa, ProviderError, TorBoxSearch, Torznab, Tpb, TorrentsCsv, Yts, parse_feed_generic, parse_json_generic, parse_size,
)
from app.torbox import torrent_status
from app.util import human_eta, human_size, progress_bar

class NewDatabaseTest(unittest.TestCase):
    def test_default_db_is_new_file_and_old_db_is_untouched(self):
        """Proyecto nuevo: usa torbox.db y no lee, migra ni toca un users.db antiguo de otro bot."""
        self.assertEqual(config.DB_PATH.name, "torbox.db")
        tmp = Path(tempfile.mkdtemp())
        old = tmp / "users.db"
        raw = sqlite3.connect(old)
        raw.execute("create table users (user_id integer primary key, api_token text)")
        raw.execute("insert into users values (1, 'token-antiguo')")
        raw.commit()
        raw.close()
        before = old.read_bytes()
        db = Database(tmp / "torbox.db").open()
        self.assertEqual(db.user_counts(), {"total": 0, "with_key": 0, "blocked": 0})
        db.close()
        self.assertEqual(old.read_bytes(), before)
        self.assertFalse((tmp / "users.db.pre-torbox.bak").exists())
        cols = {r[1] for r in sqlite3.connect(tmp / "torbox.db").execute("pragma table_info(users)")}
        self.assertEqual(cols, {"user_id", "tb_key", "prefs", "blocked"})

    def test_key_is_stored_encrypted(self):
        tmp = Path(tempfile.mkdtemp())
        db = Database(tmp / "t.db").open()
        db.set_key(7, "abcd-efgh-ijkl-mnop-1234")
        self.assertEqual(db.get_key(7), "abcd-efgh-ijkl-mnop-1234")
        db.close()
        blob = b"".join(p.read_bytes() for p in tmp.glob("t.db*"))
        self.assertNotIn(b"abcd-efgh-ijkl-mnop-1234", blob)

    def test_fresh_db_and_prefs(self):
        db = Database(Path(tempfile.mkdtemp()) / "n.db").open()
        self.assertTrue(db.ensure_user(5))
        self.assertFalse(db.ensure_user(5))
        p = db.get_prefs(5)
        self.assertEqual(p["sort"], "smart")
        p = db.update_prefs(5, min_seeds=5, bogus=1)
        self.assertEqual(db.get_prefs(5)["min_seeds"], 5)
        self.assertNotIn("bogus", p)
        self.assertFalse(hasattr(db, "add_search"))  # no se guarda historial de búsquedas
        self.assertIsNone(db._one("SELECT name FROM sqlite_master WHERE name='history'"))
        db.set_setting("x.key", "secreto", secret=True)
        self.assertEqual(db.get_setting("x.key", secret=True), "secreto")
        self.assertNotEqual(db.get_setting("x.key"), "secreto")

    def test_crypto_roundtrip(self):
        self.assertEqual(crypto.decrypt(crypto.encrypt("hola")), "hola")
        self.assertIsNone(crypto.decrypt("basura"))


class ModelsTest(unittest.TestCase):
    H = "c12fe1c06bba254a9dc9f519b335aa7c1367a88a"

    def test_hash_and_magnet(self):
        self.assertEqual(normalize_hash(self.H.upper()), self.H)
        import base64
        b32 = base64.b32encode(bytes.fromhex(self.H)).decode()
        self.assertEqual(normalize_hash(b32), self.H)
        self.assertIsNone(normalize_hash("zz"))
        m = build_magnet(self.H, "Ubuntu 24.04 [x265]")
        h, dn = parse_magnet(m)
        self.assertEqual((h, dn), (self.H, "Ubuntu 24.04 [x265]"))
        self.assertIn("tr=", m)

    def test_quality_tags(self):
        self.assertEqual(models.detect_quality("Movie.2021.2160p.UHD.BluRay.x265"), "2160")
        self.assertEqual(models.detect_quality("Movie 1080p WEB-DL"), "1080")
        self.assertIsNone(models.detect_quality("Ubuntu ISO"))
        self.assertIn("x265", models.detect_tags("a.x265.HDR"))
        self.assertTrue(models.has_spanish("Pelicula [Castellano]"))

    def test_sizes(self):
        self.assertEqual(parse_size("1.5 GiB"), int(1.5 * 1024**3))
        self.assertEqual(parse_size("700 MiB"), 700 * 1024**2)
        self.assertEqual(parse_size("basura"), 0)
        self.assertEqual(human_size(1536 * 1024**2), "1.5 GB")
        self.assertEqual(human_eta(3700), "1 h 01 min")
        self.assertEqual(progress_bar(0.5, 10), "▰▰▰▰▰▱▱▱▱▱")


class ProviderParsersTest(unittest.TestCase):
    def test_tpb(self):
        data = [
            {"id": "1", "name": "Ubuntu 24.04 desktop", "info_hash": "C12FE1C06BBA254A9DC9F519B335AA7C1367A88A", "leechers": "3", "seeders": "152", "num_files": "1", "size": "6144000000", "added": "1700000000", "category": "300"},
            {"id": "0", "name": "No results returned", "info_hash": "0" * 40, "seeders": "0", "leechers": "0", "size": "0", "added": "0", "category": "0"},
            {"id": "2", "name": "Movie 1080p", "info_hash": "a" * 40, "seeders": "10", "leechers": "1", "size": "100", "added": "1700000001", "category": "207"},
        ]
        r = Tpb(None).parse(data)
        self.assertEqual(len(r), 2)
        self.assertEqual((r[0].seeds, r[0].category, r[0].size), (152, "software", 6144000000))
        self.assertEqual(r[1].category, "movies")
        self.assertEqual(Tpb(None).parse({"error": 1}), [])

    def test_yts(self):
        data = {"status": "ok", "data": {"movie_count": 1, "movies": [{"title": "Ubuntu", "title_long": "Ubuntu (2024)", "torrents": [
            {"hash": "A" * 40, "quality": "1080p", "type": "web", "seeds": 80, "peers": 5, "size_bytes": 2000000000, "date_uploaded_unix": 1700000000},
            {"hash": "B" * 40, "quality": "2160p", "type": "bluray", "seeds": 30, "peers": 2, "size_bytes": 9000000000}]}]}}
        r = Yts(None).parse(data)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[0].quality, "1080")
        self.assertEqual(r[1].category, "movies")
        self.assertEqual(Yts(None).parse({"status": "ok", "data": {"movie_count": 0}}), [])

    def test_nyaa(self):
        xml = """<?xml version="1.0"?><rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0"><channel>
        <item><title>[Group] Anime - 01 [1080p]</title><pubDate>Sat, 04 Nov 2023 10:00:00 -0000</pubDate>
        <nyaa:seeders>45</nyaa:seeders><nyaa:leechers>2</nyaa:leechers><nyaa:infoHash>cccccccccccccccccccccccccccccccccccccccc</nyaa:infoHash>
        <nyaa:categoryId>1_2</nyaa:categoryId><nyaa:size>1.4 GiB</nyaa:size></item>
        <item><title>sin hash</title></item></channel></rss>"""
        r = Nyaa(None).parse(xml)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0].seeds, r[0].category, r[0].quality), (45, "anime", "1080"))
        self.assertEqual(r[0].size, int(1.4 * 1024**3))
        self.assertTrue(r[0].date)

    def test_knaben_and_torbox_search(self):
        k = Knaben(None).parse({"hits": [{"title": "X 720p", "hash": "d" * 40, "seeders": 7, "peers": 1, "bytes": 123, "date": "2024-01-02T03:04:05+00:00", "category": "Movies"}, {"title": "no hash"}]})
        self.assertEqual((len(k), k[0].category, k[0].quality), (1, "movies", "720"))
        t = TorBoxSearch(None).parse({"data": {"torrents": [{"raw_title": "Y", "hash": "e" * 40, "last_known_seeders": 9, "size": 5, "magnet": "magnet:?xt=urn:btih:" + "e" * 40}]}})
        self.assertEqual((len(t), t[0].seeds), (1, 9))
        t2 = TorBoxSearch(None).parse({"data": [{"name": "Z", "hash": "f" * 40, "seeders": 2}]})
        self.assertEqual(len(t2), 1)

    def test_torrents_csv(self):
        data = {"torrents": [{"rowid": 1, "infohash": "A" * 40, "name": "Ubuntu 24.04 1080p", "size_bytes": 5000, "created_unix": 1700000000, "seeders": 12, "leechers": 3}, {"name": "sin hash"}], "next": 2}
        r = TorrentsCsv(None).parse(data)
        self.assertEqual((len(r), r[0].seeds, r[0].peers, r[0].hash), (1, 12, 3, "a" * 40))
        self.assertEqual(len(TorrentsCsv(None).parse([{"infohash": "b" * 40, "name": "x"}])), 1)  # versión antigua: lista

    def test_generic_json_variants(self):
        a = parse_json_generic({"results": [{"title": "A", "hash": "1" * 40, "seeds": "5", "leeches": "1", "size": "1.5 GB"}]}, "Gen")
        self.assertEqual((a[0].seeds, a[0].peers, a[0].size), (5, 1, int(1.5 * 1024**3)))
        b = parse_json_generic([{"Name": "B", "MagnetLink": "magnet:?xt=urn:btih:" + "2" * 40, "Seeders": 3}], "Gen")
        self.assertEqual((b[0].hash, b[0].magnet.startswith("magnet:")), ("2" * 40, True))
        c = parse_json_generic({"data": {"torrents": [{"name": "C", "info_hash": "3" * 40}]}}, "Gen")
        self.assertEqual(len(c), 1)
        d = parse_json_generic({"items": [{"title": "D", "link": "https://x.test/torrent/" + "4" * 40 + ".torrent"}]}, "Gen")
        self.assertEqual(d[0].hash, "4" * 40)  # hash sacado de la URL del .torrent
        self.assertEqual(parse_json_generic({"error": "x"}, "Gen"), [])
        self.assertEqual(parse_json_generic("texto", "Gen"), [])
        self.assertEqual(parse_json_generic([{"title": "sin hash"}], "Gen"), [])

    def test_torznab_and_feeds(self):
        xml = """<?xml version="1.0"?><rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>
        <item><title>Peli 1080p</title><pubDate>Wed, 01 May 2024 00:00:00 +0000</pubDate><link>magnet:?xt=urn:btih:%s&amp;dn=x</link>
        <size>1000</size><torznab:attr name="seeders" value="12"/><torznab:attr name="peers" value="15"/><torznab:attr name="category" value="2040"/></item>
        <item><title>Con attr</title><enclosure url="http://t/x.torrent" length="2048"/><torznab:attr name="infohash" value="%s"/><torznab:attr name="seeders" value="1"/><torznab:attr name="leechers" value="9"/></item>
        <item><title>Sin hash</title><link>http://x/y</link></item></channel></rss>""" % ("a" * 40, "b" * 40)
        r = Torznab(None, {"url": "x"}).parse(xml)
        self.assertEqual(len(r), 2)
        self.assertEqual((r[0].seeds, r[0].peers, r[0].category, r[0].size), (12, 3, "movies", 1000))  # peers de Torznab = total
        self.assertEqual((r[1].peers, r[1].size, r[1].hash), (9, 2048, "b" * 40))
        with self.assertRaises(ProviderError):
            parse_feed_generic('<error code="100" description="Incorrect user credentials"/>', "T")
        with self.assertRaises(ProviderError):
            parse_feed_generic("esto no es xml", "T")
        # URL genérica: detecta JSON o RSS solo
        self.assertEqual(len(GenericUrl(None, {"url": "x"}).parse(xml)), 2)
        self.assertEqual(len(GenericUrl(None, {"url": "x"}).parse('{"torrents":[{"name":"J","infohash":"%s"}]}' % ("c" * 40))), 1)
        with self.assertRaises(ProviderError):
            GenericUrl(None, {"url": "x"}).parse("esto no es json ni xml")
        # página HTML con magnets (filas con tamaño y semillas)
        page = '<html><table><tr><td><a href="magnet:?xt=urn:btih:%s&amp;dn=Cosa+1080p">x</a></td><td>1.5 GB</td><td>42</td><td>3</td></tr></table></html>' % ("d" * 40)
        r = GenericUrl(None, {"url": "x"}).parse(page)
        self.assertEqual((r[0].hash, r[0].title, r[0].seeds, r[0].peers), ("d" * 40, "Cosa 1080p", 42, 3))
        self.assertEqual(GenericUrl(None, {"url": "x"}).parse("<html>sin nada</html>"), [])


class EngineLogicTest(unittest.TestCase):
    def R(self, **kw):
        base = dict(title="T", hash="a" * 40, seeds=1, size=1, source="A")
        base.update(kw)
        return Result(**base)

    def test_merge_dedupes_by_hash(self):
        a = self.R(seeds=5, source="TPB")
        b = self.R(seeds=50, source="YTS", title="T largo mejor", magnet="magnet:?xt=urn:btih:" + "a" * 40, category="movies")
        c = self.R(hash="b" * 40, title="Otro")
        out = merge([a, b, c])
        self.assertEqual(len(out), 2)
        m = next(r for r in out if r.hash == "a" * 40)
        self.assertEqual((m.seeds, sorted(m.sources), m.category, m.title), (50, ["TPB", "YTS"], "movies", "T largo mejor"))

    def test_filters_and_sort(self):
        rs = [
            self.R(hash="1" * 40, title="Peli 1080p", seeds=10, quality="1080", category="movies", cached=False),
            self.R(hash="2" * 40, title="Peli 720p", seeds=500, quality="720", category="movies"),
            self.R(hash="3" * 40, title="Peli 1080p cache", seeds=2, quality="1080", category="movies", cached=True),
            self.R(hash="4" * 40, title="Algo xxx", seeds=900, category="other"),
        ]
        base = {"sort": "smart", "min_seeds": 0, "quality": "any", "only_cached": False, "adult": False, "category": "all"}
        out = apply_filters(rs, base)
        self.assertEqual([r.hash[0] for r in out], ["3", "2", "1"])  # caché primero, adultos fuera
        self.assertEqual(len(apply_filters(rs, {**base, "adult": True})), 4)
        self.assertEqual([r.hash[0] for r in apply_filters(rs, {**base, "quality": "1080", "sort": "seeds"})], ["1", "3"])
        self.assertEqual([r.hash[0] for r in apply_filters(rs, {**base, "only_cached": True})], ["3"])
        self.assertEqual([r.hash[0] for r in apply_filters(rs, {**base, "min_seeds": 100})], ["2"])


class StatusTest(unittest.TestCase):
    def test_torrent_status(self):
        self.assertEqual(torrent_status({"download_state": "downloading", "progress": 0.3}), "active")
        self.assertEqual(torrent_status({"download_state": "cached", "progress": 1, "download_finished": True}), "done")
        self.assertEqual(torrent_status({"download_state": "uploading", "progress": 1}), "done")
        self.assertEqual(torrent_status({"download_state": "stalled (no seeds)", "progress": 0.1}), "stalled")
        self.assertEqual(torrent_status({"download_state": "pausedDL", "progress": 0.1}), "paused")
        self.assertEqual(torrent_status({"download_state": "error", "progress": 0}), "error")
        self.assertEqual(torrent_status({"download_state": "metaDL", "progress": 0}), "active")


if __name__ == "__main__":
    unittest.main()
