"""
utils/miniapp_auth.py - check the signed `initData` that Telegram gives a Mini App.

Stdlib only on purpose, so it can be tested without the telegram / motor / aiohttp packages.
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE = 24 * 3600      # seconds: older initData is refused (a leaked copy stops working)


def validate_init_data(init_data: str, bot_token: str, max_age: int = MAX_AGE, now: float = None):
    """Return the Telegram user dict ({"id": ..., "first_name": ..., ...}) when init_data is genuine and fresh,
    otherwise None. Never raises."""
    try:
        if not init_data or not bot_token or len(init_data) > 8192:
            return None
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        got = pairs.pop("hash", "")
        if not got:
            return None
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, got):
            return None
        auth_date = int(pairs.get("auth_date", "0"))
        if auth_date <= 0 or (now if now is not None else time.time()) - auth_date > max_age:
            return None
        user = json.loads(pairs.get("user", "null"))
        if not isinstance(user, dict) or not isinstance(user.get("id"), int) or user.get("is_bot"):
            return None
        return user
    except (ValueError, TypeError):
        return None
