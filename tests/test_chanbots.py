"""
tests/test_chanbots.py - one OWN bot (token) per Autoposter channel.
Reuses the in-memory Mongo / Telegram stubs of test_delivery.py. Run:  python tests/test_chanbots.py
"""
import asyncio, os
from unittest.mock import AsyncMock, MagicMock

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_delivery.py"), encoding="utf-8").read()
exec(compile(src.split("fails = []")[0], "test_delivery_preamble", "exec"))   # stubs + fake Mongo + imports

from utils import chanbots, links  # noqa: E402
import config  # noqa: E402

fails = []
def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)

UID, CH_A, CH_B = 555, -1001, -1002
TOK_MAIN, TOK_A = config.BOT_TOKEN, "777777:" + "A" * 35
config.BASE_URL = "https://x.example"
config.WORKER_URL = ""
chans = {CH_A: {"_id": CH_A, "title": "A", "bot": {"token": TOK_A, "username": "abot"}},
         CH_B: {"_id": CH_B, "title": "B"}}
async def get_ch(cid): return chans.get(cid)
async def noop(*a, **k): return None
db.ap_get_channel = get_ch
db.ap_set_bot = noop
db.bot_stat_inc = noop; db.stat_inc = noop

def mk_bot(tok, name):
    b = MagicMock(); b.token, b.username, b.id = tok, name, 1
    b.send_message = AsyncMock(return_value=MagicMock(message_id=9)); b.delete_message = AsyncMock()
    return b
main_b, a_b = mk_bot(TOK_MAIN, "mainbot"), mk_bot(TOK_A, "abot")
app = MagicMock(); app.bot = a_b
chanbots.runtime.apps[CH_A] = app; chanbots.runtime.names[CH_A] = "abot"; chanbots.runtime.by_token[TOK_A] = CH_A

async def main():
    print("1) links: a channel's bot opens its posts")
    check(links.share_link("mainbot", "T", CH_A) == f"https://x.example/T?c={CH_A}", "channel with bot -> ?c= link")
    check(links.share_link("mainbot", "T", CH_B) == f"https://x.example/T?c={CH_B}", "channel without bot -> ?c= (main bot)")
    check(chanbots.runtime.username(CH_A) == "abot" and chanbots.runtime.username(CH_B) is None, "username lookup")
    check(chanbots.runtime.handoff({"chan": CH_A}) == "abot" and chanbots.runtime.handoff({"chan": CH_B}) is None, "hand-off only for channels with a bot")
    check(chanbots.runtime.chan_of(a_b) == CH_A and chanbots.runtime.chan_of(main_b) is None, "bot object -> channel")

    print("2) the channel bot delivers with its own bot object")
    import handlers.start as H
    H.deliver_forward = AsyncMock(return_value=1)
    async def gl(t): return {"_id": t, "ids": [1]}
    db.get_link = gl
    await H.deliver(a_b, UID, {"_id": "TOK", "ids": [1]})
    check(H.deliver_forward.await_args.args[0] is a_b, "files come from the channel bot")
    check(not main_b.send_message.await_count, "main bot sends nothing")

asyncio.run(main())
print("\nFAILED: %d" % len(fails) if fails else "\nALL OK")
raise SystemExit(1 if fails else 0)
