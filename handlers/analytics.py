"""
handlers/analytics.py
Traffic screens of the admin panel (owner only).

  Panel -> 📊 Statistics -> 📈 Traffic
      📊 Traffic      views, new users, links, files (today / 7 days / 30 days / all time)
      📅 Daily        last 14 days        🗓 Monthly   last 12 months
      🏆 Top Links    most opened links

Where the numbers come from
  * views                         counted per day by the bot (collection daily_stats)
  * new users, links, files       computed from the existing data, so their history is complete
"""
import datetime as dt
import html
import logging

from database import db
from handlers.admin import action, show
from utils.helpers import owner_only
from utils.keyboards import grid, kb, ub
from utils.ui import table as _table

log = logging.getLogger(__name__)
TZ_NAME = "Asia/Kolkata"


# ------------------------------------------------------------------ formatting
def _n(x) -> str:
    x = int(x or 0)
    if x < 1000:
        return str(x)
    if x < 10000:
        return f"{x / 1000:.1f}k"
    if x < 1_000_000:
        return f"{x / 1000:.0f}k"
    return f"{x / 1_000_000:.1f}M"


# ------------------------------------------------------------------ data
def _today() -> dt.date:
    return dt.datetime.now(db.IST).date()


def _since_ts(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time.min, tzinfo=db.IST).timestamp()


async def _per_period(col, field: str, since: float, fmt: str) -> dict:
    """{'2026-11-14': count} grouped in IST from a unix-time field (users.joined, links.created, files.date)."""
    pipe = [
        {"$match": {field: {"$gte": since}}},
        {"$group": {"_id": {"$dateToString": {"format": fmt, "timezone": TZ_NAME,
                                              "date": {"$toDate": {"$multiply": [f"${field}", 1000]}}}},
                    "n": {"$sum": 1}}},
    ]
    try:
        return {d["_id"]: d["n"] async for d in col.aggregate(pipe)}
    except Exception:
        log.exception("Analytics aggregation failed")
        return {}


async def _views_by_day(first: str = "") -> dict:
    """{'2026-11-14': views} from the daily counters (IST days), from `first` on."""
    q = {"_id": {"$gte": first}} if first else {}
    return {d["_id"]: d.get("views", 0) or 0 async for d in db.stats_col.find(q)}


def _sum_map(m: dict, days) -> int:
    return sum(m.get(str(d), 0) for d in days)


def _range(n: int):
    t = _today()
    return [t - dt.timedelta(days=i) for i in range(n)]


# ------------------------------------------------------------------ screens
def _kb(active: str):
    return kb(grid([("📊 Traffic", "adm:an:x"), ("📅 Daily", "adm:an:d"), ("🗓 Monthly", "adm:an:m"),
                    ("🏆 Top Links", "adm:an:t"), ("🔄 Refresh", f"adm:an:{active}")]),
              ub("🔙 Back", "adm:stats"))


@action("an")
@owner_only
async def a_an(update, context, args):
    view = args[0] if args else "x"
    await {"d": _daily, "m": _monthly, "t": _top}.get(view, _traffic)(update)


async def _traffic(update):
    d30 = _range(30)
    views = await _views_by_day(str(d30[-1]))
    since = _since_ts(d30[-1])
    users30 = await _per_period(db.users_col, "joined", since, "%Y-%m-%d")
    links30 = await _per_period(db.links_col, "created", since, "%Y-%m-%d")
    files30 = await _per_period(db.files_col, "date", since, "%Y-%m-%d")
    views_all = 0
    try:
        async for r in db.links_col.aggregate([{"$group": {"_id": None, "v": {"$sum": "$views"}}}]):
            views_all = r["v"]
    except Exception:
        pass
    views_all = max(views_all, sum((await _views_by_day()).values()))
    n_users, n_links, n_files = (await db.users_col.count_documents({}), await db.links_col.count_documents({}),
                                 await db.files_col.count_documents({}))
    cols = [_range(1), _range(7), d30]

    def row(label, by_day, all_val):
        return [label] + [_n(_sum_map(by_day, c)) for c in cols] + [_n(all_val)]

    rows = [["", "TODAY", "7D", "30D", "ALL"],
            row("VIEWS", views, views_all),
            row("USERS", users30, n_users),
            row("LINKS", links30, n_links),
            row("FILES", files30, n_files)]
    await show(update, "📊 <b>TRAFFIC</b>\n\n" + _table(rows, [9, 7, 6, 6, 6]), _kb("x"))


async def _daily(update):
    days = _range(14)
    views = await _views_by_day(str(days[-1]))
    users = await _per_period(db.users_col, "joined", _since_ts(days[-1]), "%Y-%m-%d")
    rows = [["DATE", "VIEWS", "USERS"]]
    rows += [[d.strftime("%d %b"), _n(views.get(str(d))), _n(users.get(str(d), 0))] for d in days]
    await show(update, "📅 <b>LAST 14 DAYS</b>\n\n" + _table(rows, [7, 8, 8]), _kb("d"))


async def _monthly(update):
    t = _today()
    months = []
    y, m = t.year, t.month
    for _ in range(12):
        months.append(f"{y}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    first = months[-1] + "-01"
    views = {}
    for day, v in (await _views_by_day(first)).items():
        views[day[:7]] = views.get(day[:7], 0) + v
    users = await _per_period(db.users_col, "joined", _since_ts(dt.date.fromisoformat(first)), "%Y-%m")
    rows = [["MONTH", "VIEWS", "USERS"]]
    rows += [[dt.date.fromisoformat(mo + "-01").strftime("%b %y"), _n(views.get(mo)), _n(users.get(mo, 0))]
             for mo in months]
    await show(update, "🗓 <b>LAST 12 MONTHS</b>\n\n" + _table(rows, [7, 8, 8]), _kb("m"))


async def _top(update):
    top = await db.links_col.find({"views": {"$gt": 0}}).sort("views", -1).limit(10).to_list(10)
    if not top:
        text = "🏆 <b>TOP LINKS</b>\n\nNO LINK HAS BEEN OPENED YET."
    else:
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [f"{medal.get(i, f'{i}.')} {html.escape((l.get('label') or 'Link')[:30])} ▸ <b>{_n(l.get('views'))}</b>"
                 for i, l in enumerate(top, 1)]
        text = "🏆 <b>TOP LINKS</b>\n\n" + "\n".join(lines)
    await show(update, text, _kb("t"))
