"""Offline test of the NetXStream Player mini app API (stdlib only - telegram / motor / aiohttp are stubs).

Run:  python3 tests/test_miniapp.py
Checks: initData signature / age / tampering, secret header, link info, "send all files" for every outcome
(sent, busy, banned, invalid, auth, start_required, join_required) and that force-sub is skipped for admins.
"""
import asyncio
import copy
import hashlib
import hmac
import json
import time
import importlib
import importlib.abc
import importlib.machinery
import os
import sys
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlencode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for k, v in dict(BOT_TOKEN="1:x", API_ID="1", API_HASH="x", MONGO_URI="mongodb://x", OWNER_ID="1", BASE_URL="https://x.y").items():
    os.environ.setdefault(k, v)


class Btn:
    def __init__(self, text, callback_data=None, url=None, web_app=None, **kw):
        self.text, self.callback_data, self.url, self.web_app = text, callback_data, url, web_app


class Markup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = [list(r) for r in inline_keyboard]


class _Filter:
    class MessageFilter:
        pass


class _Err(Exception):
    pass


class DupKey(Exception):
    pass


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    ROOTS = ("telegram", "motor", "pymongo", "aiohttp", "pyrogram", "uvloop", "dns", "bson")

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in self.ROOTS:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        m = MagicMock(name=spec.name)
        m.__path__, m.__name__, m.__spec__ = [], spec.name, spec
        if spec.name == "telegram":
            m.InlineKeyboardButton, m.InlineKeyboardMarkup = Btn, Markup
        if spec.name == "telegram.error":
            for n in ("BadRequest", "Forbidden", "RetryAfter", "TelegramError", "Conflict", "NetworkError"):
                setattr(m, n, type(n, (_Err,), {}))
        if spec.name == "pymongo.errors":
            m.DuplicateKeyError = DupKey
        if spec.name == "telegram.ext":
            m.filters = _Filter
            m.ExtBot = type("ExtBot", (), {})
        return m

    def exec_module(self, module):
        pass


sys.meta_path.insert(0, _Finder())


# ------------------------------------------------------------------ tiny in-memory Mongo
def _match(doc, flt):
    for k, cond in flt.items():
        v = doc.get(k)
        if isinstance(cond, dict):
            for op, x in cond.items():
                if op == "$lte" and not (v is not None and v <= x): return False
                if op == "$gte" and not (v is not None and v >= x): return False
                if op == "$ne" and v == x: return False
                if op == "$in" and v not in x: return False
                if op == "$exists" and (k in doc) != x: return False
        elif v != cond:
            return False
    return True


def _apply(doc, upd):
    for k, v in upd.get("$set", {}).items():
        doc[k] = v
    for k, v in upd.get("$inc", {}).items():
        doc[k] = doc.get(k, 0) + v
    for k, v in upd.get("$push", {}).items():
        doc.setdefault(k, []).extend(v["$each"] if isinstance(v, dict) else [v])


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def __aiter__(self):
        async def gen():
            for d in self.docs:
                yield d
        return gen()

    def sort(self, *a, **k): return self
    def limit(self, *a, **k): return self
    def skip(self, *a, **k): return self
    async def to_list(self, *a, **k): return self.docs


class Col:
    def __init__(self):
        self.d = {}

    async def insert_one(self, doc):
        if doc["_id"] in self.d:
            raise DupKey()
        self.d[doc["_id"]] = copy.deepcopy(doc)

    async def find_one(self, flt=None, proj=None, **kw):
        flt = flt or {}
        for doc in self.d.values():
            if _match(doc, flt):
                return copy.deepcopy(doc)

    def find(self, flt=None, proj=None, **kw):
        return _Cursor([copy.deepcopy(x) for x in self.d.values() if _match(x, flt or {})])

    async def update_one(self, flt, upd, upsert=False):
        for doc in self.d.values():
            if _match(doc, flt):
                _apply(doc, upd)
                return MagicMock(modified_count=1)
        if upsert and "_id" in flt:
            doc = {"_id": flt["_id"]}
            _apply(doc, upd)
            self.d[doc["_id"]] = doc
        return MagicMock(modified_count=0)

    async def update_many(self, flt, upd):
        for doc in list(self.d.values()):
            if _match(doc, flt):
                _apply(doc, upd)

    async def find_one_and_update(self, flt, upd, **kw):
        for doc in self.d.values():
            if _match(doc, flt):
                _apply(doc, upd)
                return copy.deepcopy(doc)


import config  # noqa: E402
from database import db  # noqa: E402
from database.db import settings as S  # noqa: E402

for name in ("links_col", "ap_channels_col", "ap_posts_col", "users_col", "stats_col", "settings_col"):
    setattr(db, name, Col())
S._data = copy.deepcopy(db.DEFAULTS)
S._data.update(admins=[42], db_channel={"id": -100, "title": "Store"})
S.set = AsyncMock()

from handlers import start  # noqa: E402
from utils import miniapp, web as W  # noqa: E402
from utils.miniapp_auth import validate_init_data  # noqa: E402

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


TOKEN = config.BOT_TOKEN


def make_init(user_id=777, token=TOKEN, age=0, user=None, tamper=False):
    user = user if user is not None else {"id": user_id, "first_name": "Ravi", "username": "ravi"}
    fields = {"auth_date": str(int(time.time()) - age), "query_id": "AAH", "user": json.dumps(user, separators=(",", ":"))}
    check_str = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_str.encode(), hashlib.sha256).hexdigest()
    if tamper:
        fields["user"] = json.dumps({"id": 1, "first_name": "Evil"}, separators=(",", ":"))
    return urlencode(fields)


def bot():
    b = MagicMock()
    b.username = "filebot"
    b.send_chat_action = AsyncMock()
    b.send_message = AsyncMock(return_value=MagicMock(message_id=5))
    return b


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def main():
    print("1) initData validation")
    check(validate_init_data(make_init(), TOKEN)["id"] == 777, "genuine initData accepted")
    check(validate_init_data(make_init(tamper=True), TOKEN) is None, "tampered user rejected")
    check(validate_init_data(make_init(), "2:other-token") is None, "other bot token rejected")
    check(validate_init_data(make_init(age=3 * 24 * 3600), TOKEN) is None, "older than 24h rejected")
    check(validate_init_data(make_init(user={"id": 5, "is_bot": True}), TOKEN) is None, "bot account rejected")
    check(validate_init_data("", TOKEN) is None and validate_init_data("garbage", TOKEN) is None, "empty / garbage rejected")
    check(validate_init_data(make_init().replace("hash=", "hash=0"), TOKEN) is None, "wrong hash rejected")

    print("2) secret header")
    config.MINIAPP_SECRET = ""
    check(not W._from_player(MagicMock(headers={"X-Secret": ""})), "no secret configured -> API off")
    config.MINIAPP_SECRET = "s3cret"
    check(W._from_player(MagicMock(headers={"X-Secret": "s3cret"})), "right secret accepted")
    check(not W._from_player(MagicMock(headers={"X-Secret": "nope"})), "wrong secret refused")
    check(not W._from_player(MagicMock(headers={})), "missing secret refused")

    print("3) link info")
    await db.create_link([11, 12, None, 13], 1, "Movie Pack", token="PACK01")
    await db.create_link([None], 1, "empty", token="EMPTY1")
    config.MINIAPP_SHORTNAME = "files"
    info = await miniapp.link_info(bot(), "PACK01")
    check(info["ok"] and info["count"] == 3 and info["label"] == "Movie Pack", "count skips unrestored slots, label shown")
    check(info["open_url"] == "https://t.me/filebot/files?startapp=PACK01", "open_url points at the mini app")
    check(info["start_url"] == "https://t.me/filebot?start=PACK01", "start_url is the classic deep link")
    check(not (await miniapp.link_info(bot(), "NOPE99"))["ok"], "unknown link -> not ok")
    check(not (await miniapp.link_info(bot(), "EMPTY1"))["ok"], "empty link -> not ok")

    print("4) send all files")
    delivered, gates = [], []

    async def fake_deliver(b, chat_id, link):
        delivered.append((chat_id, link["_id"]))

    async def fake_gate(ctx, user, chat_id, token, missing, cid=None):
        gates.append((chat_id, token, [c["title"] for c in missing]))

    start.deliver, start.send_gate = fake_deliver, fake_gate
    db.touch_user = AsyncMock(return_value=False)
    miniapp.get_missing = AsyncMock(return_value=[])
    S._data["admins"] = [42]

    r = await miniapp.send_files(bot(), "PACK01", make_init(tamper=True))
    check(r == {"status": "auth"}, "bad signature -> auth")
    r = await miniapp.send_files(bot(), "NOPE99", make_init())
    check(r == {"status": "invalid"}, "unknown token -> invalid")

    r = await miniapp.send_files(bot(), "PACK01", make_init())
    await settle()
    check(r == {"status": "sent"} and delivered == [(777, "PACK01")], "genuine user gets the files of the link")
    check(not miniapp._busy, "busy flag cleared after delivery")

    delivered.clear()
    gate = asyncio.Event()

    async def slow_deliver(b, chat_id, link):
        await gate.wait()
        delivered.append((chat_id, link["_id"]))
    start.deliver = slow_deliver
    r1 = await miniapp.send_files(bot(), "PACK01", make_init())
    r2 = await miniapp.send_files(bot(), "PACK01", make_init())
    check(r1["status"] == "sent" and r2["status"] == "busy", "double tap while sending -> busy, not sent twice")
    gate.set()
    await settle()
    check(delivered == [(777, "PACK01")], "files sent exactly once")
    start.deliver = fake_deliver

    db.touch_user = AsyncMock(return_value=True)
    r = await miniapp.send_files(bot(), "PACK01", make_init())
    check(r == {"status": "banned"}, "banned user -> banned")
    r = await miniapp.send_files(bot(), "PACK01", make_init(user_id=42))
    await settle()
    check(r == {"status": "sent"}, "banned flag does not block an admin")
    db.touch_user = AsyncMock(return_value=False)

    b = bot()
    b.send_chat_action = AsyncMock(side_effect=sys.modules["telegram.error"].Forbidden("bot can't initiate conversation"))
    delivered.clear()
    r = await miniapp.send_files(b, "PACK01", make_init())
    check(r == {"status": "start_required"} and not delivered, "user never started the bot -> start_required, nothing sent")

    miniapp.get_missing = AsyncMock(return_value=[{"title": "Our Channel", "link": "x"}])
    delivered.clear()
    r = await miniapp.send_files(bot(), "PACK01", make_init())
    await settle()
    check(r["status"] == "join_required" and r["channels"] == ["Our Channel"], "not joined -> join_required")
    check(gates == [(777, "PACK01", ["Our Channel"])] and not delivered, "join screen sent to the chat, no files yet")

    delivered.clear()
    r = await miniapp.send_files(bot(), "PACK01", make_init(user_id=42))
    await settle()
    check(r == {"status": "sent"} and delivered == [(42, "PACK01")], "admin skips force-sub")


asyncio.run(main())
print()
if fails:
    print(f"{len(fails)} FAILED:", *fails, sep="\n  - ")
    sys.exit(1)
print("ALL OK")
