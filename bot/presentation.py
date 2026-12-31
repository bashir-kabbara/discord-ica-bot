"""Branded Discord embeds. Creators never see raw API errors."""

from __future__ import annotations

import io
from pathlib import Path

import discord

from bot.branding import (
    SIDECHAT_BANNER_FILENAME as _SIDECHAT_BANNER_FILENAME,
    SIDECHAT_BANNER_PATH as _SIDECHAT_BANNER_PATH,
    BannerAsset,
    resolve_banner,
    sidechat_privacy_text,
)

BOT_NAME = "ProfitBuddy Access Helper"
FOOTER = "ProfitBuddy Access Helper • Inner Circle Academy"
NAP_TEXT = (
    "Taking a quick nap right now 😴 "
    "You can still fix your access with the buttons below, or try chatting again in a few minutes."
)
WELCOME_TITLE = "Need a hand with ProfitBuddy?"
WELCOME_DESCRIPTION = (
    "• Can't log in, or the invite never arrived\n"
    "• Want to start fresh with a new account\n"
    "• Need the account removed\n\n"
    "Just type your issue below, or tap a button 👇\n\n"
    "Use the email on your SideShift account. I only change your own access.\n\n"
    "Still stuck, or the bot isn't working? Tap 🛠️ Report a problem and the tech team will take a look."
)
ASK_EMAIL = "What's the email on your SideShift account, and what isn't working? ✉️"

# Invisible content marker plus the Fix button id. A restart edits that message.
WELCOME_MARKER = "\u200b\u2060\u200b"
WELCOME_BUTTON_ID = "pb:fix"
WELCOME_CONTENT = WELCOME_MARKER

# ProfitBuddy logo green, accent, and dark. Side bars use the greens, amber, or red.
COLOR_GREEN = 0x24E698
COLOR_ACCENT = 0x029564
COLOR_DARK = 0x181C1F
COLOR_WARNING = 0xE0A100
COLOR_ERROR = 0xD64545

COLORS = {
    "info": COLOR_GREEN,
    "success": COLOR_ACCENT,
    "warning": COLOR_WARNING,
    "error": COLOR_ERROR,
}
TITLES = {
    "info": "Here to help",
    "success": "You're set ✨",
    "warning": "Heads up",
    "error": "Let's try that again",
}

_ERROR_PHRASES = (
    "hiccuped",
    "setup is incomplete",
    "didn't go through",
    "did not send a new invite",
    "couldn't",
    "something went wrong",
)
_WARNING_PHRASES = (
    "isn't on the current",
    "wait a few minutes",
    "protected",
    "just your own",
    "paid plan",
    "can't invite",
    "include the email",
    "press confirm",
    "nothing was removed",
    "nothing was changed",
    "expired",
    "taking a quick nap",
    "wrong channel",
)
_SUCCESS_PHRASES = (
    "resent",
    "check your inbox",
    "sent a new",
    "removed",
    "cancelled the pending",
    "granted",
    "already",
)


def tone_for_reply(reply: str | None) -> str:
    lowered = (reply or "").lower()
    if any(phrase in lowered for phrase in _ERROR_PHRASES):
        return "error"
    if any(phrase in lowered for phrase in _WARNING_PHRASES):
        return "warning"
    if any(phrase in lowered for phrase in _SUCCESS_PHRASES):
        return "success"
    return "info"


def apply_avatar(embed: discord.Embed, avatar_url: str | None, *, name: str = BOT_NAME) -> discord.Embed:
    """Author name is the bot. Icon and thumbnail come from its live avatar."""
    if avatar_url:
        embed.set_author(name=name, icon_url=avatar_url)
        embed.set_thumbnail(url=avatar_url)
    else:
        embed.set_author(name=name)
    return embed


def avatar_url_from(client) -> str | None:
    user = getattr(client, "user", None)
    if user is None:
        return None
    avatar = getattr(user, "display_avatar", None)
    if avatar is None:
        return None
    url = getattr(avatar, "url", None)
    return str(url) if url else None


def make_embed(
    title: str,
    description: str,
    *,
    tone: str = "info",
    avatar_url: str | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title=(title or TITLES["info"])[:256],
        description=(description or "")[:4096],
        color=COLORS.get(tone, COLORS["info"]),
    )
    embed.set_footer(text=FOOTER)
    return apply_avatar(embed, avatar_url)


def embed_for_reply(reply: str, *, avatar_url: str | None = None) -> discord.Embed:
    tone = tone_for_reply(reply)
    return make_embed(TITLES[tone], reply, tone=tone, avatar_url=avatar_url)


def nap_embed(*, avatar_url: str | None = None) -> discord.Embed:
    return make_embed("Be right back 😴", NAP_TEXT, tone="warning", avatar_url=avatar_url)


def welcome_embed(*, avatar_url: str | None = None) -> discord.Embed:
    return make_embed(WELCOME_TITLE, WELCOME_DESCRIPTION, tone="info", avatar_url=avatar_url)


# ICA Affiliate Link Helper. Separate Discord app from ProfitBuddy Access Helper.
AFFILIATE_BOT_NAME = "ICA Affiliate Link Helper"
AFFILIATE_AUTHOR = "Inner Circle Academy"
AFFILIATE_FOOTER = "ICA Affiliate Link Helper \u2022 Inner Circle Academy"
AFFILIATE_BUTTON_ID = "aff:get"
# Older panels carried this hidden marker, with a visible "aff" in the middle.
# New panels have no message text. The marker is only used to find old ones.
AFFILIATE_LEGACY_MARKER = "\u200b\u2060aff\u2060\u200b"
AFFILIATE_CONTENT = None

# Inner Circle Academy gold on dark.
AFFILIATE_GOLD = 0xF2B632
AFFILIATE_AMBER = 0xE8872B
AFFILIATE_RED = 0xD64545
AFFILIATE_COLORS = {
    "info": AFFILIATE_GOLD,
    "success": AFFILIATE_GOLD,
    "warning": AFFILIATE_AMBER,
    "error": AFFILIATE_RED,
}

AFFILIATE_BANNER_FILENAME = "affiliate_banner.jpg"
AFFILIATE_BANNER_PATH = Path(__file__).resolve().parent.parent / "assets" / AFFILIATE_BANNER_FILENAME

AFFILIATE_TITLE = "\U0001f517  Get your personal affiliate link"
AFFILIATE_DESCRIPTION = (
    "Your SideShift affiliate link is **yours alone**, so I send it privately.\n\n"
    "1\ufe0f\u20e3  Tap **Get my affiliate link** below\n"
    "2\ufe0f\u20e3  Enter the email you use with SideShift\n"
    "3\ufe0f\u20e3  Get your private link, visible only to you \u2728\n\n"
    "Prefer typing? Use `/affiliate-link`.\n\n"
    "Something not working? Tap \U0001f6e0\ufe0f **Report a problem**."
)
AFFILIATE_PRIVACY_NAME = "\U0001f512  Private by design"
AFFILIATE_PRIVACY_TEXT = (
    "Links are never posted in this channel, and they are only available "
    "to current Inner Circle Academy creators."
)
AFFILIATE_POINTER = (
    "Tap **Get my affiliate link**, or use `/affiliate-link`. "
    "I'll send the link so only you can see it."
)
AFFILIATE_POINTER_DELETE_AFTER = 30
AFFILIATE_WRONG_CHANNEL = "This only works in #get-personal-affiliate-link."


def affiliate_banner_file():
    """The panel banner as an upload, or None when the file is not shipped."""
    try:
        if not AFFILIATE_BANNER_PATH.is_file():
            return None
        return discord.File(str(AFFILIATE_BANNER_PATH), filename=AFFILIATE_BANNER_FILENAME)
    except OSError:
        return None


def affiliate_reply_embed(
    title: str,
    description: str,
    *,
    tone: str = "info",
    avatar_url: str | None = None,
) -> discord.Embed:
    """Gold ICA styling for the private replies. Same look as the panel."""
    embed = discord.Embed(
        title=(title or "Your affiliate link")[:256],
        description=(description or "")[:4096],
        color=AFFILIATE_COLORS.get(tone, AFFILIATE_GOLD),
    )
    embed.set_footer(text=AFFILIATE_FOOTER)
    embed.set_author(name=AFFILIATE_AUTHOR, icon_url=avatar_url) if avatar_url else embed.set_author(name=AFFILIATE_AUTHOR)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    return embed


def affiliate_embed(*, avatar_url: str | None = None, with_banner: bool = True) -> discord.Embed:
    embed = discord.Embed(
        title=AFFILIATE_TITLE,
        description=AFFILIATE_DESCRIPTION,
        color=AFFILIATE_GOLD,
    )
    embed.add_field(name=AFFILIATE_PRIVACY_NAME, value=AFFILIATE_PRIVACY_TEXT, inline=False)
    embed.set_footer(text=AFFILIATE_FOOTER)
    if avatar_url:
        embed.set_author(name=AFFILIATE_AUTHOR, icon_url=avatar_url)
    else:
        embed.set_author(name=AFFILIATE_AUTHOR)
    if with_banner:
        embed.set_image(url=f"attachment://{AFFILIATE_BANNER_FILENAME}")
    return embed


def brand_for_client(client, embed: discord.Embed) -> discord.Embed:
    return apply_avatar(embed, avatar_url_from(client))


# ICA SideChat Link Helper. Separate Discord app from the other ICA bots.
SIDECHAT_BOT_NAME = "ICA SideChat Link Helper"
SIDECHAT_AUTHOR = "Inner Circle Academy"
SIDECHAT_FOOTER = "ICA SideChat Link Helper \u2022 Inner Circle Academy"
SIDECHAT_BUTTON_ID = "sidechat:get"
SIDECHAT_REPORT_ID = "sidechat:report"

SIDECHAT_GOLD = 0xF2B632
SIDECHAT_AMBER = 0xE8872B
SIDECHAT_RED = 0xD64545
SIDECHAT_COLORS = {
    "info": SIDECHAT_GOLD,
    "success": SIDECHAT_GOLD,
    "warning": SIDECHAT_AMBER,
    "error": SIDECHAT_RED,
}

SIDECHAT_BANNER_FILENAME = _SIDECHAT_BANNER_FILENAME
SIDECHAT_BANNER_PATH = _SIDECHAT_BANNER_PATH

SIDECHAT_TITLE = "\U0001f4ac Get your SideChat connection link"
SIDECHAT_REPORT_LINE = "Something not working? Tap \U0001f6e0\ufe0f **Report a problem**."
SIDECHAT_DESCRIPTION_BASE = (
    "Your SideChat connection link is **private**, so I send it only to you.\n\n"
    "1\ufe0f\u20e3  Tap **Get my SideChat link** below\n"
    "2\ufe0f\u20e3  Enter your SideShift email and Instagram handle\n"
    "3\ufe0f\u20e3  Open your private 30-day link while logged into that Instagram account "
    "to connect SideChat comment-to-DM auto-replies.\n\n"
    "Prefer typing? Use `/sidechat-link`."
)
SIDECHAT_DESCRIPTION = f"{SIDECHAT_DESCRIPTION_BASE}\n\n{SIDECHAT_REPORT_LINE}"
SIDECHAT_PRIVACY_NAME = "\U0001f512  Private by design"
SIDECHAT_PRIVACY_TEXT = sidechat_privacy_text()
SIDECHAT_POINTER = (
    "Tap **Get my SideChat link**, or use `/sidechat-link`. "
    "I'll send the link so only you can see it."
)
SIDECHAT_POINTER_DELETE_AFTER = 30
SIDECHAT_WRONG_CHANNEL = "This only works in the SideChat link channel."


def sidechat_panel_description(*, include_report: bool = True, contact_channel_id: str | None = None) -> str:
    if include_report:
        return SIDECHAT_DESCRIPTION
    channel = (contact_channel_id or "").strip()
    if channel:
        help_line = f"Something not working? Message your manager in <#{channel}>."
    else:
        help_line = "Something not working? Message your manager."
    return f"{SIDECHAT_DESCRIPTION_BASE}\n\n{help_line}"


def sidechat_colors(brand_color: int = SIDECHAT_GOLD) -> dict[str, int]:
    return {
        "info": brand_color,
        "success": brand_color,
        "warning": SIDECHAT_AMBER,
        "error": SIDECHAT_RED,
    }


def sidechat_banner_asset(setting: str | None = None) -> BannerAsset | None:
    """Resolve the SideChat panel banner. None keeps the shipped ICA gold file."""
    return resolve_banner(
        setting,
        default_path=SIDECHAT_BANNER_PATH,
        default_filename=SIDECHAT_BANNER_FILENAME,
    )


def sidechat_banner_file(setting: str | None = None):
    """The panel banner as an upload, or None when there is no local file."""
    asset = sidechat_banner_asset(setting)
    if asset is None or asset.kind != "file" or not asset.filename or asset.data is None:
        return None
    buffer = io.BytesIO(asset.data)
    buffer.seek(0)
    return discord.File(buffer, filename=asset.filename)


def sidechat_reply_embed(
    title: str,
    description: str,
    *,
    tone: str = "info",
    avatar_url: str | None = None,
    author: str = SIDECHAT_AUTHOR,
    footer: str = SIDECHAT_FOOTER,
    color: int = SIDECHAT_GOLD,
) -> discord.Embed:
    """Brand styling for the private SideChat replies. Same look as the panel."""
    colors = sidechat_colors(color)
    embed = discord.Embed(
        title=(title or "Your SideChat link")[:256],
        description=(description or "")[:4096],
        color=colors.get(tone, color),
    )
    embed.set_footer(text=footer)
    embed.set_author(name=author, icon_url=avatar_url) if avatar_url else embed.set_author(name=author)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    return embed


def sidechat_embed(
    *,
    avatar_url: str | None = None,
    with_banner: bool = True,
    author: str = SIDECHAT_AUTHOR,
    footer: str = SIDECHAT_FOOTER,
    color: int = SIDECHAT_GOLD,
    community_name: str = "Inner Circle Academy",
    banner: BannerAsset | None = None,
    include_report: bool = True,
    contact_channel_id: str | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title=SIDECHAT_TITLE,
        description=sidechat_panel_description(
            include_report=include_report,
            contact_channel_id=contact_channel_id,
        ),
        color=color,
    )
    embed.add_field(
        name=SIDECHAT_PRIVACY_NAME,
        value=sidechat_privacy_text(community_name),
        inline=False,
    )
    embed.set_footer(text=footer)
    if avatar_url:
        embed.set_author(name=author, icon_url=avatar_url)
    else:
        embed.set_author(name=author)
    if banner is not None and banner.image_url:
        embed.set_image(url=banner.image_url)
    elif with_banner and banner is None:
        embed.set_image(url=f"attachment://{SIDECHAT_BANNER_FILENAME}")
    return embed
