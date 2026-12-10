"""Offline test of the NetXStream site button (chat Menu Button + /start inline button). stdlib only - telegram / motor are stubs.

Run:  python3 tests/test_sitebutton.py
Checks: menu button is set with the env url / text, feature off when the url is empty or not https, a failing Telegram call never
raises, /start welcome screen gets ONE web_app button (and only when asked for), file links / open_link logic are untouched.
"""
import asyncio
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
os.environ.pop("NETX_SITE_URL", None)
os.environ.pop("NETX_BUTTON_TEXT", None)


class Btn:
    def __init__(self, text, callback_data=None, url=None, web_app=None, **kw):
        self.text, self.callback_data, self.url, self.web_app = text, callback_data, url, web_app


class Markup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = [list(r) for r in inline_keyboard]


class WebAppInfo:
    def __init__(self, url):
        self.url = url


class MenuButtonWebApp:
    def __init__(self, text, web_app):
        self.text, self.web_app = text, web_app


class _Filter:
    class MessageFilter:
        pass


class _Err(Exception):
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
            m.WebAppInfo, m.MenuButtonWebApp = WebAppInfo, MenuButtonWebApp
        if spec.name == "telegram.error":
            for n in ("BadRequest", "Forbidden", "RetryAfter", "TelegramError", "Conflict", "NetworkError"):
                setattr(m, n, type(n, (_Err,), {}))
        if spec.name == "pymongo.errors":
            m.DuplicateKeyError = type("DupKey", (Exception,), {})
        if spec.name == "telegram.ext":
            m.filters = _Filter
            m.ExtBot = type("ExtBot", (), {})
        return m

    def exec_module(self, module):
        pass


sys.meta_path.insert(0, _Finder())

import config  # noqa: E402
from handlers import start  # noqa: E402
from utils import sitebutton  # noqa: E402

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def bot():
    b = MagicMock()
    b.set_chat_menu_button = AsyncMock()
    b.send_message = AsyncMock(return_value=MagicMock(message_id=1))
    return b


async def gate(site, **kw):
    start.channels_for = AsyncMock(return_value=[])
    start.render_caption = lambda text, user: text
    b = bot()
    await start.send_gate(MagicMock(bot=b), MagicMock(), 5, token=kw.get("token", ""), site=site)
    return [btn for row in b.send_message.call_args.kwargs["reply_markup"].inline_keyboard for btn in row]


async def main():
    print("1) defaults")
    check(config.NETX_SITE_URL == "https://netxstream.online/" and config.NETX_BUTTON_TEXT == "NetXStream", "default url + text")

    print("2) menu button")
    b = bot()
    check(await sitebutton.set_menu_button(b) is True, "menu button set")
    mb = b.set_chat_menu_button.call_args.kwargs["menu_button"]
    check(mb.text == "NetXStream" and mb.web_app.url == "https://netxstream.online/", "opens the homepage, text NetXStream")
    check("chat_id" not in b.set_chat_menu_button.call_args.kwargs, "no chat_id -> default for all private chats")
    await sitebutton.set_menu_button(b)
    check(b.set_chat_menu_button.await_count == 2, "idempotent: safe to run on every start-up")

    config.NETX_SITE_URL, config.NETX_BUTTON_TEXT = "https://example.com/", "Movies"
    b = bot()
    await sitebutton.set_menu_button(b)
    mb = b.set_chat_menu_button.call_args.kwargs["menu_button"]
    check(mb.text == "Movies" and mb.web_app.url == "https://example.com/", "env url + text are used")

    print("3) failures never crash the bot")
    for exc in (RuntimeError("boom"), _Err("flood"), asyncio.TimeoutError()):
        b = bot()
        b.set_chat_menu_button = AsyncMock(side_effect=exc)
        check(await sitebutton.set_menu_button(b) is False, f"{type(exc).__name__} -> False, no exception")

    print("4) feature off")
    for off in ("", "http://insecure.example/", "netxstream.online"):
        config.NETX_SITE_URL = off
        b = bot()
        check(await sitebutton.set_menu_button(b) is False and not b.set_chat_menu_button.await_count, f"{off!r} -> menu button off")
        check(sitebutton.rows() == [] and len(await gate(True)) == 1, f"{off!r} -> /start has no site button")

    print("5) /start welcome screen")
    config.NETX_SITE_URL, config.NETX_BUTTON_TEXT = "https://netxstream.online/", "NetXStream"
    btns = await gate(True)
    web = [x for x in btns if x.web_app]
    check(len(web) == 1 and web[0].text == "NetXStream" and web[0].web_app.url == "https://netxstream.online/", "one web_app NetXStream button")
    check(btns[-1] is web[0] and btns[0].callback_data == "chk:", "button is last, existing Verify button untouched")
    check(not any(x.web_app for x in await gate(False)), "other callers (channel bots) get no inline site button")
    check(not any(x.web_app for x in await gate(True, token="PACK01")), "link flow (with token) never gets the site button")

    print("6) file link logic untouched")
    src = open(os.path.join(ROOT, "utils", "miniapp.py")).read() + open(os.path.join(ROOT, "utils", "web.py")).read()
    check("sitebutton" not in src and "NETX_" not in src, "open_link / miniapp / web do not know the site button")


asyncio.run(main())
print()
if fails:
    print(f"{len(fails)} FAILED:", *fails, sep="\n  - ")
    sys.exit(1)
print("ALL OK")
