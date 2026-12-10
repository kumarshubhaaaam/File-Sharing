"""
utils/sitebutton.py - the NetXStream site button.

  set_menu_button(bot)  chat Menu Button (next to the message input) that opens the site inside Telegram, for ALL private chats
  rows()                inline keyboard rows with one web_app "NetXStream" button (main bot /start welcome screen)

Env: NETX_SITE_URL (default https://netxstream.online/, empty = feature off), NETX_BUTTON_TEXT (default NetXStream).

File links are NOT affected: https://<domain>/<token> -> t.me/<bot>/<shortname>?startapp=<token> opens the files mini app
directly; the menu button only opens the site when the user taps it in the chat.
"""
import asyncio
import logging

from telegram import InlineKeyboardButton, MenuButtonWebApp, WebAppInfo

import config

log = logging.getLogger(__name__)


def site_url() -> str:
    """The site URL, or "" when the feature is off (empty / not https - Telegram web apps need https)."""
    url = config.NETX_SITE_URL
    return url if url.startswith("https://") else ""


def button_text() -> str:
    return config.NETX_BUTTON_TEXT[:32]


def rows() -> list:
    """[[web_app button]] for an inline keyboard, or [] when the feature is off."""
    url = site_url()
    return [[InlineKeyboardButton(button_text(), web_app=WebAppInfo(url))]] if url else []


async def set_menu_button(bot) -> bool:
    """Set the default chat menu button of `bot`. Safe to run on every start-up; never raises. True = set."""
    url = site_url()
    if not url:
        return False
    try:
        await asyncio.wait_for(
            bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text=button_text(), web_app=WebAppInfo(url))), 20)
        return True
    except Exception as e:                    # network, flood, bad url ... the bot must keep starting
        log.warning("Menu button not set (%s: %s)", type(e).__name__, e)
        return False
