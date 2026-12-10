"""
utils/miniapp.py - what the NetXStream Player mini app asks the bot to do.

  link_info(bot, token)           -> {"ok": True, "count": N, "label": "...", "open_url": ..., "start_url": ...}
  send_files(bot, token, initData) -> {"status": ...}

status:  sent | join_required | start_required | banned | invalid | auth | busy | error

The user is identified ONLY by the signed initData (utils/miniapp_auth.py), never by an id the page sends.
Force-subscribe works exactly like the normal /start flow: not joined -> the join screen is sent to the user's chat.
"""
import asyncio
import logging
from types import SimpleNamespace

from telegram import User
from telegram.error import BadRequest, Forbidden, TelegramError

import config
from database import db
from utils.helpers import is_admin
from utils.membership import get_missing
from utils.miniapp_auth import validate_init_data

log = logging.getLogger(__name__)

_busy: set = set()          # user ids whose files are being sent right now (a double tap must not send them twice)
_tasks: set = set()         # keeps background send tasks alive until they finish


def _urls(bot, token: str) -> dict:
    out = {"start_url": f"https://t.me/{bot.username}?start={token}"}
    if config.MINIAPP_SHORTNAME:
        out["open_url"] = f"https://t.me/{bot.username}/{config.MINIAPP_SHORTNAME}?startapp={token}"
    return out


_VIDEO_EXT = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts", ".flv", ".3gp", ".wmv", ".mpg", ".mpeg")
_IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".tif", ".tiff")
_AUDIO_EXT = (".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".aac")


def _category(kind, name) -> str:
    """video | image | audio | other, from the stored Telegram kind (documents: from the file extension)."""
    if kind in ("video", "animation", "video_note"):
        return "video"
    if kind == "photo":
        return "image"
    if kind in ("audio", "voice"):
        return "audio"
    n = str(name or "").lower()
    if n.endswith(_VIDEO_EXT):
        return "video"
    if n.endswith(_IMAGE_EXT):
        return "image"
    if n.endswith(_AUDIO_EXT):
        return "audio"
    return "other"


async def _type_counts(ids: list):
    """{"video": n, "image": n, "audio": n, "other": n} for a link's files, or None if it cannot be worked out (the page then shows only the total)."""
    try:
        seen = {}
        async for d in db.files_col.find({"msg_id": {"$in": ids}}, {"msg_id": 1, "kind": 1, "name": 1}):
            seen.setdefault(d["msg_id"], (d.get("kind"), d.get("name")))
        out = {"video": 0, "image": 0, "audio": 0, "other": 0}
        for i in ids:
            out[_category(*seen[i]) if i in seen else "other"] += 1
        return out
    except Exception:
        log.exception("Mini app type counts failed")
        return None


async def link_info(bot, token: str) -> dict:
    link = await db.get_link(token)
    if not link:
        return {"ok": False}
    ids = [i for i in link.get("ids", []) if i]
    if not ids:
        return {"ok": False}
    info = {"ok": True, "count": len(ids), "label": str(link.get("label") or "")[:80], **_urls(bot, token)}
    types = await _type_counts(ids)
    if types:
        info["types"] = types
    return info


async def _deliver_task(bot, uid: int, link: dict):
    from handlers import start as start_h            # imported here: handlers import utils, not the other way round
    try:
        await start_h.deliver(bot, uid, link)
    except Exception:
        log.exception("Mini app delivery failed for %s", uid)
    finally:
        _busy.discard(uid)


async def send_files(bot, token: str, init_data: str) -> dict:
    u = validate_init_data(init_data, config.BOT_TOKEN)
    if not u:
        return {"status": "auth"}
    uid = u["id"]
    link = await db.get_link(token)
    if not link or not [i for i in link.get("ids", []) if i]:
        return {"status": "invalid"}
    if await db.touch_user(uid) and not is_admin(uid):
        return {"status": "banned"}
    if uid in _busy:
        return {"status": "busy"}

    # can the bot write to this user at all? (it cannot start a chat by itself)
    try:
        await bot.send_chat_action(uid, "typing")
    except (Forbidden, BadRequest):
        return {"status": "start_required"}
    except TelegramError as e:
        log.warning("Mini app probe failed: %s", e)
        return {"status": "error"}

    # force-subscribe: same rule as handle_token() in handlers/start.py (admins skip it)
    if not is_admin(uid):
        from handlers import start as start_h
        cid = link.get("chan")
        missing = await get_missing(bot, uid, cid)
        if missing:
            user = User(id=uid, first_name=u.get("first_name", ""), is_bot=False, username=u.get("username"))
            await start_h.send_gate(SimpleNamespace(bot=bot), user, uid, token, missing, cid=cid)
            return {"status": "join_required", "channels": [c.get("title", "") for c in missing][:10]}

    _busy.add(uid)
    task = asyncio.create_task(_deliver_task(bot, uid, link))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"status": "sent"}
