"""Entorno de pruebas: Telegram simulado + TorBox y buscadores simulados (servidor aiohttp local)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PORT = _free_port()
BASE = f"http://127.0.0.1:{PORT}"
os.environ["TORBOX_API_BASE"] = f"{BASE}/v1/api"
os.environ["PROVIDER_TPB_URL"] = f"{BASE}/tpb"
os.environ["PROVIDER_YTS_URL"] = f"{BASE}/yts"
os.environ["PROVIDER_NYAA_URL"] = f"{BASE}/nyaa"
os.environ["PROVIDER_KNABEN_URL"] = f"{BASE}/knaben/v1"
os.environ["PROVIDER_TORBOX_URL"] = f"{BASE}/tbsearch"
os.environ["PROVIDER_TORRENTSCSV_URL"] = f"{BASE}/tcsv"
for _n in ("LIMETORRENTS", "EZTV", "1337X", "TORLOCK", "MAGNETDL", "TORRENTDOWNLOADS"):
    os.environ[f"PROVIDER_{_n}_URL"] = f"{BASE}/site/{_n.lower()}"

from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.exceptions import TelegramBadRequest, TelegramNotFound  # noqa: E402
from aiogram.methods import TelegramMethod  # noqa: E402
from aiogram.types import CallbackQuery, Chat, Document, Message, MessageId, PhotoSize, Update, User  # noqa: E402

GOOD_KEY = "11111111-2222-3333-4444-555555555555"
H_CACHED = "c" * 40
H_FRESH = "f" * 40
H_YTS = "a" * 40
H_NYAA = "b" * 40


# ---------------------------------------------------------------- backend falso
class Backend:
    def __init__(self):
        self.torrents: dict[int, dict] = {}
        self.next_id = 1
        self.cached = {H_CACHED, H_YTS}
        self.requests: list[tuple[str, str, dict]] = []
        self.active_limit = False
        self.duplicate = False
        self.reject_key = False
        self.webs: dict[int, dict] = {}
        self.custom_calls = 0
        self.site_calls = []

    def auth_ok(self, request) -> bool:
        auth = request.headers.get("Authorization", "")
        return not self.reject_key and auth == f"Bearer {GOOD_KEY}"

    @staticmethod
    def bad(code="BAD_TOKEN", status=403):
        return web.json_response({"success": False, "error": code, "detail": "nope", "data": None}, status=status)

    def app(self) -> web.Application:
        app = web.Application()
        r = app.router
        r.add_get("/v1/api/user/me", self.me)
        r.add_post("/v1/api/torrents/checkcached", self.checkcached)
        r.add_post("/v1/api/torrents/createtorrent", self.create)
        r.add_get("/v1/api/torrents/mylist", self.mylist)
        r.add_post("/v1/api/torrents/controltorrent", self.control)
        r.add_get("/v1/api/torrents/requestdl", self.requestdl)
        r.add_get("/tpb/q.php", self.tpb)
        r.add_get("/yts/api/v2/list_movies.json", self.yts)
        r.add_get("/nyaa/", self.nyaa)
        r.add_post("/knaben/v1", self.knaben)
        r.add_get("/tbsearch/torrents/search/{q}", self.tbsearch)
        r.add_get("/tcsv/service/search", self.tcsv)
        r.add_get("/custom/search", self.custom_json)
        r.add_get("/site/{site}/{tail:.*}", self.site)
        r.add_get("/torznab/api", self.torznab)
        r.add_post("/v1/api/webdl/createwebdownload", self.web_create)
        r.add_get("/v1/api/webdl/mylist", self.web_mylist)
        r.add_post("/v1/api/webdl/controlwebdownload", self.web_control)
        r.add_get("/v1/api/webdl/requestdl", self.web_requestdl)
        r.add_get("/v1/api/webdl/hosters", self.hosters)
        return app

    # --- TorBox
    async def me(self, request):
        self.requests.append(("GET", "me", {}))
        if not self.auth_ok(request):
            return self.bad()
        return web.json_response({"success": True, "data": {"plan": 2, "premium_expires_at": "2030-01-01T00:00:00Z", "total_downloaded": 5 * 1024**3}})

    async def checkcached(self, request):
        if not self.auth_ok(request):
            return self.bad()
        body = await request.json()
        self.requests.append(("POST", "checkcached", body))
        return web.json_response({"success": True, "data": [{"hash": h, "name": "x", "size": 1} for h in body["hashes"] if h in self.cached]})

    def _new(self, h, name, queued=False):
        cached = h in self.cached
        tid = self.next_id
        self.next_id += 1
        t = {
            "id": tid, "hash": h, "name": name, "size": 3 * 1024**3,
            "progress": 1.0 if cached else 0.05,
            "download_state": "cached" if cached else "downloading",
            "download_finished": cached, "download_speed": 0 if cached else 5_000_000, "eta": 0 if cached else 600,
            "seeds": 12, "peers": 3, "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": "2030-01-01T00:00:00Z",
            "files": [{"id": 0, "name": f"{name}/a.mkv", "short_name": "a.mkv", "size": 3 * 1024**3}],
        }
        self.torrents[tid] = t
        return t

    async def create(self, request):
        if not self.auth_ok(request):
            return self.bad()
        form = await request.post()
        fields = {k: (v if isinstance(v, str) else f"<file {v.filename}>") for k, v in form.items()}
        self.requests.append(("POST", "createtorrent", fields))
        if self.active_limit and fields.get("as_queued") != "true":
            return self.bad("ACTIVE_LIMIT", 400)
        magnet = fields.get("magnet", "")
        if "file" in form:
            h, name = "e" * 40, "desde-archivo"
        else:
            m = re.search(r"btih:([0-9a-fA-F]{40})", magnet)
            if not m:
                return self.bad("BOZO_TORRENT", 400)
            h = m.group(1).lower()
            dn = re.search(r"dn=([^&]+)", magnet)
            name = dn.group(1).replace("%20", " ") if dn else h
        if self.duplicate and any(t["hash"] == h for t in self.torrents.values()):
            return self.bad("DUPLICATE_ITEM", 400)
        if fields.get("as_queued") == "true":
            qid = self.next_id
            self.next_id += 1
            return web.json_response({"success": True, "detail": "Queued", "data": {"queued_id": qid, "hash": h}})
        t = self._new(h, name)
        return web.json_response({"success": True, "detail": "Added", "data": {"torrent_id": t["id"], "name": name, "hash": h}})

    async def mylist(self, request):
        if not self.auth_ok(request):
            return self.bad()
        tid = request.query.get("id")
        self.requests.append(("GET", "mylist", dict(request.query)))
        if tid:
            t = self.torrents.get(int(tid))
            return web.json_response({"success": True, "data": t if t else None})
        return web.json_response({"success": True, "data": list(self.torrents.values())})

    async def control(self, request):
        if not self.auth_ok(request):
            return self.bad()
        body = await request.json()
        self.requests.append(("POST", "control", body))
        tid = int(body["torrent_id"])
        if tid not in self.torrents:
            return self.bad("ITEM_NOT_FOUND", 404)
        if body["operation"] == "delete":
            self.torrents.pop(tid)
        return web.json_response({"success": True, "data": True})

    async def requestdl(self, request):
        self.requests.append(("GET", "requestdl", dict(request.query)))
        if request.query.get("token") != GOOD_KEY:
            return self.bad()
        return web.json_response({"success": True, "data": f"https://cdn.torbox.test/dl/{request.query['torrent_id']}?zip={request.query.get('zip_link', 'false')}&file={request.query.get('file_id', '-')}"})

    async def hosters(self, request):
        self.requests.append(("GET", "hosters", dict(request.query)))
        return web.json_response({"success": True, "data": [{"name": "Mediafire", "status": True}, {"name": "1Fichier", "status": True}, {"name": "SwissTransfer"}]})

    # --- buscadores
    async def tpb(self, request):
        q = request.query.get("q", "")
        return web.json_response([
            {"id": "1", "name": f"{q} fresh 1080p x265", "info_hash": H_FRESH.upper(), "leechers": "2", "seeders": "300", "num_files": "1", "size": str(4 * 1024**3), "added": str(int(time.time()) - 86400 * 3), "category": "207"},
            {"id": "2", "name": f"{q} cached 720p", "info_hash": H_CACHED.upper(), "leechers": "2", "seeders": "10", "num_files": "1", "size": str(1 * 1024**3), "added": str(int(time.time()) - 86400 * 40), "category": "207"},
            {"id": "3", "name": f"{q} xxx adult", "info_hash": "9" * 40, "leechers": "2", "seeders": "999", "num_files": "1", "size": "100", "added": "1700000000", "category": "505"},
        ])

    async def yts(self, request):
        return web.json_response({"status": "ok", "data": {"movie_count": 1, "movies": [{"title": "Movie", "title_long": "Movie (2021)", "torrents": [
            {"hash": H_YTS.upper(), "quality": "1080p", "type": "web", "seeds": 80, "peers": 5, "size_bytes": 2 * 1024**3, "date_uploaded_unix": int(time.time()) - 86400}]}]}})

    async def nyaa(self, request):
        xml = f"""<?xml version="1.0"?><rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0"><channel>
        <item><title>[Grp] Anime 01 1080p</title><pubDate>Sat, 04 Nov 2023 10:00:00 -0000</pubDate><nyaa:seeders>45</nyaa:seeders><nyaa:leechers>2</nyaa:leechers>
        <nyaa:infoHash>{H_NYAA}</nyaa:infoHash><nyaa:categoryId>1_2</nyaa:categoryId><nyaa:size>1.4 GiB</nyaa:size></item></channel></rss>"""
        return web.Response(text=xml, content_type="application/xml")

    async def knaben(self, request):
        body = await request.json()
        return web.json_response({"hits": [{"title": f"{body['query']} knaben 1080p", "hash": "7" * 40, "seeders": 20, "peers": 1, "bytes": 5 * 1024**3, "date": "2024-01-02T03:04:05+00:00", "category": "Movies"}]})

    async def tbsearch(self, request):
        return web.Response(status=500, text="boom")  # este buscador "falla" a propósito

    async def tcsv(self, request):
        return web.json_response({"torrents": [{"rowid": 1, "infohash": "6" * 40, "name": f"{request.query['q']} csv 720p", "size_bytes": 700 * 1024**2, "created_unix": int(time.time()) - 5000, "seeders": 33, "leechers": 2, "completed": 9, "scraped_date": 1}]})

    async def site(self, request):
        """Sitios HTML/RSS: con la palabra «fixture» en la búsqueda devuelven páginas de ejemplo; si no, páginas vacías."""
        from tests import fixtures_sites as fx

        site, tail = request.match_info["site"], request.match_info["tail"]
        want = "fixture" in tail.lower() or "fixture" in request.query_string.lower()
        self.site_calls.append((site, tail))
        if site == "1337x" and tail.startswith("torrent/"):
            return web.Response(text=fx.X1337_DETAIL, content_type="text/html")
        if site == "torlock" and tail.startswith("torrent/"):
            return web.Response(text=fx.TORLOCK_DETAIL, content_type="text/html")
        pages = {
            "limetorrents": (fx.LIME_RSS, fx.EMPTY_RSS), "eztv": (fx.EZTV_HTML, fx.EMPTY_HTML), "magnetdl": (fx.MAGNETDL_HTML, fx.EMPTY_HTML),
            "1337x": (fx.X1337_LIST, fx.X1337_EMPTY), "torlock": (fx.TORLOCK_LIST, fx.EMPTY_HTML), "torrentdownloads": (fx.TD_RSS, fx.EMPTY_RSS),
        }
        full, empty = pages[site]
        return web.Response(text=full if want else empty, content_type="text/html")

    async def custom_json(self, request):
        self.custom_calls += 1
        if request.query.get("key") == "bad":
            return web.Response(status=401)
        return web.json_response({"status": "ok", "results": [{"name": f"{request.query['q']} custom 2160p", "infohash": "5" * 40, "seeders": 77, "leechers": 3, "size": 8 * 1024**3, "category": "Movies"}]})

    async def torznab(self, request):
        self.custom_calls += 1
        if request.query.get("apikey") != "tz-secret":
            return web.Response(status=401, text='<error code="100" description="bad key"/>', content_type="application/xml")
        xml = f"""<?xml version="1.0"?><rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>
        <item><title>{request.query['q']} torznab 1080p</title><pubDate>Wed, 01 May 2024 00:00:00 +0000</pubDate>
        <link>magnet:?xt=urn:btih:{'4' * 40}&amp;dn=x</link><size>1073741824</size>
        <torznab:attr name="seeders" value="12"/><torznab:attr name="peers" value="15"/><torznab:attr name="category" value="2040"/>
        <torznab:attr name="infohash" value="{'4' * 40}"/></item></channel></rss>"""
        return web.Response(text=xml, content_type="application/xml")

    # --- enlaces web de TorBox
    def _web(self, link, queued=False):
        wid = self.next_id
        self.next_id += 1
        done = "cached" in link
        w = {
            "id": wid, "hash": None, "name": link.rsplit("/", 1)[-1] or "web", "size": 500 * 1024**2,
            "progress": 1.0 if done else 0.3, "download_state": "cached" if done else "downloading", "download_finished": done,
            "download_speed": 0 if done else 2_000_000, "eta": 0 if done else 100,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "expires_at": "2030-01-01T00:00:00Z",
            "files": [{"id": 0, "name": "f.bin", "short_name": "f.bin", "size": 500 * 1024**2}],
        }
        self.webs[wid] = w
        return w

    async def web_create(self, request):
        if not self.auth_ok(request):
            return self.bad()
        form = await request.post()
        link = form.get("link", "")
        self.requests.append(("POST", "createwebdownload", dict(form)))
        if "unsupported" in link:
            return self.bad("UNSUPPORTED_SITE", 400)
        if self.active_limit and form.get("as_queued") != "true":
            return self.bad("ACTIVE_LIMIT", 400)
        if form.get("as_queued") == "true":
            qid = self.next_id
            self.next_id += 1
            return web.json_response({"success": True, "detail": "Queued", "data": {"queued_id": qid}})
        w = self._web(link)
        return web.json_response({"success": True, "detail": "Added", "data": {"webdownload_id": w["id"], "hash": "abc", "auth_id": "x"}})

    async def web_mylist(self, request):
        if not self.auth_ok(request):
            return self.bad()
        wid = request.query.get("id")
        if wid:
            return web.json_response({"success": True, "data": self.webs.get(int(wid))})
        return web.json_response({"success": True, "data": list(self.webs.values())})

    async def web_control(self, request):
        if not self.auth_ok(request):
            return self.bad()
        body = await request.json()
        self.requests.append(("POST", "webcontrol", body))
        wid = int(body["webdl_id"])
        if wid not in self.webs:
            return self.bad("ITEM_NOT_FOUND", 404)
        if body["operation"] == "delete":
            self.webs.pop(wid)
        return web.json_response({"success": True, "data": True})

    async def web_requestdl(self, request):
        self.requests.append(("GET", "webrequestdl", dict(request.query)))
        if request.query.get("token") != GOOD_KEY:
            return self.bad()
        return web.json_response({"success": True, "data": f"https://cdn.torbox.test/web/{request.query['web_id']}"})


# ---------------------------------------------------------------- Telegram falso
def _jsonable(x):
    """Como hace aiogram al enviar: descarta los valores `Default` (se resuelven con los del bot) y pasa a JSON."""
    from aiogram.client.default import Default

    def clean(v):
        if isinstance(v, dict):
            return {k: clean(i) for k, i in v.items() if not isinstance(i, Default) and i is not None}
        if isinstance(v, (list, tuple)):
            return [clean(i) for i in v]
        return v

    return json.loads(json.dumps(clean(x), default=str))



class FakeTG(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self.n = 1000
        self.fail_rich_not_found = False
        self.fail_embedded_buttons = False
        self.fail_inline_edit = False
        self.fail_inline_rich = False
        self.blocked: set[int] = set()
        self.sent_ids: list[tuple[int, int]] = []

    async def close(self):
        pass

    async def stream_content(self, *a, **k):  # pragma: no cover
        if False:
            yield b""

    async def make_request(self, bot, method: TelegramMethod, timeout=None):
        name = method.__api_method__
        payload = _jsonable(method.model_dump(exclude_none=True, warnings=False, exclude={"protect_content", "parse_mode", "link_preview_options", "disable_web_page_preview"}))
        # Telegram real: callback_data de 1 a 64 bytes
        for cb in re.findall(r'"callback_data": "([^"]*)"', json.dumps(payload, ensure_ascii=False)):
            assert 1 <= len(cb.encode()) <= 64, f"callback_data inválido: {cb!r}"
        self.calls.append((name, payload))
        if name in ("sendRichMessage", "sendMessage") and payload.get("chat_id") in self.blocked:
            from aiogram.exceptions import TelegramForbiddenError

            raise TelegramForbiddenError(method, "Forbidden: bot was blocked by the user")
        if name == "sendRichMessage" and self.fail_rich_not_found:
            raise TelegramNotFound(method, "Not Found: method not found")
        if name in ("sendRichMessage", "editMessageText") and self.fail_embedded_buttons and "rich_message" in payload:
            if any(b.get("type") == "buttons" for b in payload["rich_message"].get("blocks", [])):
                raise TelegramBadRequest(method, "Bad Request: unsupported block type buttons")
        if name == "editMessageText" and payload.get("inline_message_id") and self.fail_inline_edit:
            raise TelegramBadRequest(method, "Bad Request: MESSAGE_ID_INVALID")
        if name == "copyMessage":
            self.n += 1
            self.sent_ids.append((payload["chat_id"], self.n))
            return MessageId(message_id=self.n)
        if name in ("sendMessage", "sendRichMessage"):
            self.n += 1
            self.sent_ids.append((payload["chat_id"], self.n))
            return Message(message_id=self.n, date=datetime.now(), chat=Chat(id=payload["chat_id"], type="private"))
        if name == "answerInlineQuery" and self.fail_inline_rich and "rich_message" in json.dumps(payload):
            raise TelegramBadRequest(method, "Bad Request: unsupported input_message_content")
        if name == "getMe":
            return User(id=1, is_bot=True, first_name="TorBoxBot", username="torbox_test_bot")
        return True


def flatten(obj) -> str:
    """Todo el texto visible de un payload (rich_message o text)."""
    out: list[str] = []

    def walk(x):
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            for k, v in x.items():
                if k in ("type", "callback_data", "style", "align", "valign", "url") and isinstance(v, str):
                    continue
                walk(v)

    walk(obj)
    return " ".join(out)


def buttons_of(payload: dict) -> list[dict]:
    """Botones (embebidos en rich o en reply_markup)."""
    found: list[dict] = []
    rm = payload.get("rich_message")
    if rm:
        for blk in rm.get("blocks", []):
            if blk.get("type") == "buttons":
                found += blk["buttons"]
    for row in (payload.get("reply_markup") or {}).get("inline_keyboard", []):
        found += row
    return found


class Harness:
    def __init__(self):
        from app import config
        from app.context import Ctx
        from app.db import Database
        from app.http import Http
        from app.search.engine import SearchEngine
        from app.state import State
        from app.torbox import TorBoxClient
        from app.ui.render import Renderer

        self.tmp = Path(tempfile.mkdtemp(prefix="torbox-flow-"))
        self.backend = Backend()
        self.tg = FakeTG()
        self.bot = Bot(token="123:TEST", session=self.tg)
        self.db = Database(self.tmp / "torbox.db").open()
        self.http = Http()
        self.ctx = Ctx(bot=self.bot, db=self.db, http=self.http, tb=TorBoxClient(self.http), engine=SearchEngine(self.http, self.db), render=Renderer(self.bot, self.db), state=State(), owner_id=1)
        import main

        # los routers son módulos únicos: en tests hay que "soltarlos" del dispatcher anterior
        for r in (main.admin.router, main.guest_admin.router, main.guest.router, main.feedback.admin_router, main.feedback.router, main.inline.router, main.menu.router, main.search.router, main.downloads.router, main.account.router, main.settings.router, main.text.router):
            r._parent_router = None
        self.dp = main.build_dispatcher(self.ctx)
        self.runner = None
        self.errors: list[str] = []
        outer = self

        class Catch(logging.Handler):
            def emit(self, record):
                if record.levelno >= logging.ERROR:
                    outer.errors.append(f"{record.name}: {record.getMessage()} {record.exc_info[1] if record.exc_info else ''}")

        self._h = Catch()
        logging.getLogger().addHandler(self._h)
        self.update_id = 0
        self.msg_id = 5000
        self.ctx.state.last_search = {}

    async def start(self):
        self.runner = web.AppRunner(self.backend.app())
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", PORT).start()

    async def stop(self):
        logging.getLogger().removeHandler(self._h)
        await self.http.close()
        await self.runner.cleanup()
        self.db.close()

    # --- entrada
    def _user(self, uid):
        return User(id=uid, is_bot=False, first_name=f"U{uid}")

    async def say(self, uid: int, text: str, reply_to: int | None = None):
        self.update_id += 1
        self.msg_id += 1
        self.ctx.state.last_search.pop(uid, None)
        extra = {}
        if reply_to is not None:
            extra["reply_to_message"] = Message(message_id=reply_to, date=datetime.now(), chat=Chat(id=uid, type="private"))
        msg = Message(message_id=self.msg_id, date=datetime.now(), chat=Chat(id=uid, type="private"), from_user=self._user(uid), text=text, **extra)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=msg))

    async def send_photo(self, uid: int, caption: str = "", reply_to: int | None = None):
        self.update_id += 1
        self.msg_id += 1
        extra = {}
        if reply_to is not None:
            extra["reply_to_message"] = Message(message_id=reply_to, date=datetime.now(), chat=Chat(id=uid, type="private"))
        msg = Message(message_id=self.msg_id, date=datetime.now(), chat=Chat(id=uid, type="private"), from_user=self._user(uid),
                      photo=[PhotoSize(file_id="P", file_unique_id="PU", width=1, height=1)], caption=caption or None, **extra)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=msg))

    async def send_doc(self, uid: int, name: str, size: int = 100):
        self.update_id += 1
        self.msg_id += 1
        doc = Document(file_id="F", file_unique_id="U", file_name=name, file_size=size)
        msg = Message(message_id=self.msg_id, date=datetime.now(), chat=Chat(id=uid, type="private"), from_user=self._user(uid), document=doc)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=msg))

    async def press(self, uid: int, data: str):
        self.update_id += 1
        self.msg_id += 1
        self.ctx.state.last_search.pop(uid, None)
        origin = Message(message_id=self.msg_id, date=datetime.now(), chat=Chat(id=uid, type="private"))
        cb = CallbackQuery(id=str(self.update_id), from_user=self._user(uid), chat_instance="ci", message=origin, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, callback_query=cb))

    async def inline(self, uid: int, query: str):
        from aiogram.types import InlineQuery

        self.update_id += 1
        iq = InlineQuery(id=str(self.update_id), from_user=self._user(uid), query=query, offset="")
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, inline_query=iq))

    async def chosen(self, uid: int, result_id: str, inline_message_id: str = "IM1"):
        from aiogram.types import ChosenInlineResult

        self.update_id += 1
        ch = ChosenInlineResult(result_id=result_id, from_user=self._user(uid), query="", inline_message_id=inline_message_id)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, chosen_inline_result=ch))

    async def press_inline(self, uid: int, data: str, inline_message_id: str = "IM1"):
        self.update_id += 1
        cb = CallbackQuery(id=str(self.update_id), from_user=self._user(uid), chat_instance="ci", inline_message_id=inline_message_id, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, callback_query=cb))

    def inline_answers(self) -> list[dict]:
        return [p for n, p in self.tg.calls if n == "answerInlineQuery"]

    def inline_edits(self) -> list[dict]:
        return [p for n, p in self.tg.calls if n == "editMessageText" and p.get("inline_message_id")]

    # --- inspección
    def screens(self, uid: int | None = None) -> list[tuple[str, dict]]:
        out = []
        for name, p in self.tg.calls:
            if name in ("sendRichMessage", "sendMessage", "editMessageText") and (uid is None or p.get("chat_id") == uid):
                out.append((name, p))
        return out

    def last(self, uid: int | None = None) -> dict:
        return self.screens(uid)[-1][1]

    def last_sent_id(self, uid: int) -> int:
        """message_id del último mensaje que el bot envió a ese chat."""
        return [m for c, m in self.tg.sent_ids if c == uid][-1]

    def last_text(self, uid: int | None = None) -> str:
        p = self.last(uid)
        return flatten(p.get("rich_message")) if "rich_message" in p else flatten(p.get("text"))

    def names(self):
        return [n for n, _ in self.tg.calls]
