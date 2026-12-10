"""
utils/web.py - aiohttp server.

  GET /<token>[?c=<chan>] permanent share link -> redirects to the current bot (or the channel's own bot) on Telegram
  GET /                   landing page (utils/home.py)
  GET /health             health check (Koyeb / Render / Heroku / VPS)
  GET /support            permanent link to the Support Bot
  GET /api/miniapp/link/<token>   (secret) file count of a link, for the NetXStream Player mini app
  POST /api/miniapp/send          (secret) forward all files of a link to the user identified by signed initData

Files are never served from here: users receive them by forwarding inside Telegram.
"""
import hmac
import logging
import re
import time

from aiohttp import web

import config
from database import db
from utils import chanbots
from utils import home
from utils import miniapp

log = logging.getLogger(__name__)
LINK_TTL = 30  # seconds: cache link lookups so the redirect doesn't hit Mongo every time
_link_cache = db.LINK_CACHE   # shared with database.db: purge_link() clears it, so a deleted link dies instantly


async def _valid_link(token: str):
    hit = _link_cache.get(token)
    now = time.time()
    if hit and now - hit[0] < LINK_TTL:
        return hit[1]
    link = await db.get_link(token)
    _link_cache[token] = (now, link)
    if len(_link_cache) > 5000:
        _link_cache.clear()
    return link


async def open_link(request: web.Request) -> web.StreamResponse:
    """https://yourdomain/<token>  ->  the CURRENT bot (permanent link, survives a bot change).
    https://yourdomain/<token>?c=<channel id>  ->  the own bot of that Autoposter channel (else the link's channel, else the main bot)."""
    token = request.match_info["token"]
    link = await _valid_link(token)
    if not link:
        raise web.HTTPNotFound(text="This link is invalid or has been revoked.")
    c = request.query.get("c", "")
    if re.fullmatch(r"-?\d{1,20}", c):             # posted in this channel: ITS bot, or the main bot when it has none
        cb = chanbots.runtime.username(int(c))
        if not cb:                                # that channel was moved to a new one: its bot follows
            mv = await db.ap_channels_col.find_one({"moved_from": int(c)}, {"_id": 1})
            cb = chanbots.runtime.username(mv["_id"]) if mv else None
    else:                                         # old / worker links: the bot of the channel the link was made for
        cb = chanbots.runtime.handoff(link)
    if cb:
        raise web.HTTPFound(f"https://t.me/{cb}?start={token}", headers={"Cache-Control": "no-store"})
    bot = request.app.get("bot")
    if not bot or not bot.username:
        raise web.HTTPServiceUnavailable(text="Please try again in a moment.")
    if config.MINIAPP_SHORTNAME and config.MINIAPP_SECRET:      # NetXStream Player mini app opens the link
        raise web.HTTPFound(f"https://t.me/{bot.username}/{config.MINIAPP_SHORTNAME}?startapp={token}",
                            headers={"Cache-Control": "no-store"})
    raise web.HTTPFound(f"https://t.me/{bot.username}?start={token}",
                        headers={"Cache-Control": "no-store"})


async def open_support(request: web.Request) -> web.StreamResponse:
    """https://yourdomain/support  ->  the CURRENT Support Bot (permanent link, survives a Support Bot change)."""
    from utils import support as SUP
    target = SUP.url()
    if not target:
        raise web.HTTPNotFound(text="Support is not available right now.")
    raise web.HTTPFound(target, headers={"Cache-Control": "no-store"})


def _from_player(request: web.Request) -> bool:
    """Only the Player server knows MINIAPP_SECRET. Everybody else gets a plain 404 (the API looks like it does not exist)."""
    secret = config.MINIAPP_SECRET
    got = request.headers.get("X-Secret", "")
    return bool(secret) and hmac.compare_digest(got.encode(), secret.encode())


_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{6,64}")
_NO_STORE = {"Cache-Control": "no-store"}


async def api_miniapp_link(request: web.Request) -> web.StreamResponse:
    if not _from_player(request):
        raise web.HTTPNotFound()
    token = request.match_info["token"]
    bot = request.app.get("bot")
    if not bot or not bot.username:
        return web.json_response({"ok": False, "error": True}, status=503, headers=_NO_STORE)
    return web.json_response(await miniapp.link_info(bot, token), headers=_NO_STORE)


async def api_miniapp_send(request: web.Request) -> web.StreamResponse:
    if not _from_player(request):
        raise web.HTTPNotFound()
    try:
        data = await request.json()
        token, init_data = str(data.get("token", "")), str(data.get("initData", ""))
    except Exception:
        return web.json_response({"status": "error"}, status=400, headers=_NO_STORE)
    bot = request.app.get("bot")
    if not _TOKEN_RE.fullmatch(token):
        return web.json_response({"status": "invalid"}, headers=_NO_STORE)
    if not bot or not bot.username:
        return web.json_response({"status": "error"}, status=503, headers=_NO_STORE)
    try:
        res = await miniapp.send_files(bot, token, init_data)
    except Exception:
        log.exception("miniapp send failed")
        res = {"status": "error"}
    return web.json_response(res, headers=_NO_STORE)


async def start_web_server(port: int, bot=None):
    async def health(request):
        try:
            await db.db.command("ping")
            return web.json_response({"status": "ok"})
        except Exception as e:
            return web.json_response({"status": "db_error", "error": type(e).__name__}, status=503)

    app = web.Application(client_max_size=64 * 1024)
    app["bot"] = bot
    app.router.add_get("/", home.page)                       # landing page (utils/home.py)
    app.router.add_get("/assets/home-image", home.image)
    app.router.add_get("/health", health)
    app.router.add_get("/support", open_support)             # permanent link to the Support Bot
    app.router.add_get("/api/miniapp/link/{token:[A-Za-z0-9_-]{6,64}}", api_miniapp_link)   # NetXStream Player mini app
    app.router.add_post("/api/miniapp/send", api_miniapp_send)
    app.router.add_get("/{token:[A-Za-z0-9_-]{6,64}}", open_link)   # keep LAST: fixed routes above win
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner
