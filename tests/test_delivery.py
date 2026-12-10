"""Offline flow test for link delivery (stdlib only; telegram / motor / aiohttp are stubs, Mongo is in-memory).

Run:  python3 tests/test_delivery.py
Checks: a valid link delivers its files at once (no gate, no limit, no cooldown), links carry "chan", old posts get "chan"
at start-up, the post screen is read-only, an empty link is "unavailable".
Also hosts the stubs and fake Mongo that the other offline tests reuse (the part before the results list).
"""
import asyncio
import copy
import importlib
import importlib.abc
import importlib.machinery
import os
import sys
from unittest.mock import AsyncMock, MagicMock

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

from handlers import admin, autoposter, start  # noqa: E402,F401

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


UID, CID = 777, -100500
delivered = []


async def fake_forward(bot, chat_id, link, channel):
    delivered.append(link["_id"])
    return 1
start.deliver_forward = fake_forward

screens = []


async def fake_show(update, text, markup=None, **kw):
    screens.append((text, markup))
autoposter.show = fake_show


def btns(markup):
    return [b for r in markup.inline_keyboard for b in r]


def bot():
    b = MagicMock()
    b.username = "bot"
    b.send_message = AsyncMock(return_value=MagicMock(message_id=5))
    b.delete_message = AsyncMock()
    return b


async def open_link(b, token, uid=UID):
    link = await db.get_link(token)
    await start.deliver(b, uid, link)


async def main():
    await db.ap_add_channel(CID, "My Channel")

    print("1) links carry the channel")
    await db.create_link([11], 1, "classic", token="CLS", chan=CID)
    await db.create_link([12], 1, "preview", token="PRV", chan=CID)
    await db.create_link([13], 1, "plain admin upload", token="PLN")
    check((await db.get_link("CLS")).get("chan") == CID, "classic/video link has chan")
    check((await db.get_link("PRV")).get("chan") == CID, "preview link carries the chan (its bot opens it)")
    check("chan" not in await db.get_link("PLN"), "normal admin link has no chan")

    print("2) old posts get chan at start-up")
    await db.create_link([14], 1, "old classic", token="OLD")
    await db.ap_add_post(CID, "OLD", None, 1, "old", "", "photo", 1, 1)
    await db.create_link([15], 1, "old pair video", token="OLDV")
    await db.ap_add_post(CID, "OLDP", None, 2, "old pair", "", "photo", 2, 1, ptype="pair", vtoken="OLDV")
    await db._tag_post_links()
    check((await db.get_link("OLD")).get("chan") == CID, "old classic link tagged")
    check((await db.get_link("OLDV")).get("chan") == CID, "old pair/batch video link tagged")

    print("3) post screen is read-only")
    await db.ap_add_post(CID, "CLS", None, 3, "classic", "", "photo", 1, 1)
    await autoposter.show_post(MagicMock(), bot(), "CLS")
    text, mk = screens[-1]
    check(not any("➖" in b.text or "➕" in b.text for b in btns(mk)), "post has no edit buttons")

    print("4) a valid link delivers straight away")
    for tok in ("CLS", "OLD", "PLN", "PRV"):
        delivered.clear()
        b = bot()
        for _ in range(3):                                      # opened again and again: no limit, no cooldown
            await open_link(b, tok)
        check(delivered == [tok] * 3, f"{tok}: files delivered every time")
    b = bot()
    delivered.clear()
    await open_link(b, "CLS")
    check(delivered == ["CLS"] and not b.send_message.called, "files only, no screen before or after")

    print("5) admin gets files only")
    b = bot()
    await open_link(b, "CLS", uid=42)
    check(not b.send_message.called, "admin: files only, no extra message")

    print("6) empty link = unavailable, nothing delivered")
    await db.create_link([None], 1, "empty", token="EMP")
    delivered.clear()
    b = bot()
    await open_link(b, "EMP")
    check(delivered == [] and b.send_message.called, "empty link: unavailable message, no files")

asyncio.run(main())
print("\nFAILED:" if fails else "\nALL OK")
for f in fails:
    print(" -", f)
sys.exit(1 if fails else 0)
