"""Branded Discord embeds. Creators never see raw API errors."""

from __future__ import annotations

import discord

from bot.branding import (
    AFFILIATE_AMBER,
    AFFILIATE_AUTHOR,
    AFFILIATE_BANNER_FILENAME,
    AFFILIATE_BANNER_PATH,
    AFFILIATE_BOT_NAME,
    AFFILIATE_COMMUNITY_NAME,
    AFFILIATE_FOOTER,
    AFFILIATE_GOLD,
    AFFILIATE_RED,
    BannerAsset,
    affiliate_privacy_text,
    resolve_banner,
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
# Branding defaults live in bot.branding and are re-exported here for existing imports.
AFFILIATE_BUTTON_ID = "aff:get"
# Older panels carried this hidden marker, with a visible "aff" in the middle.
# New panels have no message text. The marker is only used to find old ones.
AFFILIATE_LEGACY_MARKER = "\u200b\u2060aff\u2060\u200b"
AFFILIATE_CONTENT = None

AFFILIATE_COLORS = {
    "info": AFFILIATE_GOLD,
    "success": AFFILIATE_GOLD,
    "warning": AFFILIATE_AMBER,
    "error": AFFILIATE_RED,
}

AFFILIATE_TITLE = "\U0001f517  Get your personal affiliate link"
AFFILIATE_REPORT_LINE = "Something not working? Tap \U0001f6e0\ufe0f **Report a problem**."
AFFILIATE_DESCRIPTION_BASE = (
    "Your SideShift affiliate link is **yours alone**, so I send it privately.\n\n"
    "1\ufe0f\u20e3  Tap **Get my affiliate link** below\n"
    "2\ufe0f\u20e3  Enter the email you use with SideShift\n"
    "3\ufe0f\u20e3  Get your private link, visible only to you \u2728\n\n"
    "Prefer typing? Use `/affiliate-link`."
)
AFFILIATE_DESCRIPTION = f"{AFFILIATE_DESCRIPTION_BASE}\n\n{AFFILIATE_REPORT_LINE}"


def affiliate_panel_description(*, include_report: bool = True) -> str:
    if include_report:
        return AFFILIATE_DESCRIPTION
    return AFFILIATE_DESCRIPTION_BASE
AFFILIATE_PRIVACY_NAME = "\U0001f512  Private by design"
AFFILIATE_PRIVACY_TEXT = affiliate_privacy_text()
AFFILIATE_POINTER = (
    "Tap **Get my affiliate link**, or use `/affiliate-link`. "
    "I'll send the link so only you can see it."
)
AFFILIATE_POINTER_DELETE_AFTER = 30
AFFILIATE_WRONG_CHANNEL = "This only works in #get-personal-affiliate-link."


def affiliate_colors(brand_color: int = AFFILIATE_GOLD) -> dict[str, int]:
    return {
        "info": brand_color,
        "success": brand_color,
        "warning": AFFILIATE_AMBER,
        "error": AFFILIATE_RED,
    }


def affiliate_banner_asset(setting: str | None = None) -> BannerAsset | None:
    """Resolve the affiliate panel banner. None keeps the shipped ICA gold file."""
    return resolve_banner(
        setting,
        default_path=AFFILIATE_BANNER_PATH,
        default_filename=AFFILIATE_BANNER_FILENAME,
    )


def affiliate_banner_file(setting: str | None = None):
    """The panel banner as an upload, or None when there is no local file."""
    asset = affiliate_banner_asset(setting)
    if asset is None or asset.kind != "file" or not asset.filename or asset.data is None:
        return None
    import io

    buffer = io.BytesIO(asset.data)
    buffer.seek(0)
    return discord.File(buffer, filename=asset.filename)


def affiliate_reply_embed(
    title: str,
    description: str,
    *,
    tone: str = "info",
    avatar_url: str | None = None,
    author: str = AFFILIATE_AUTHOR,
    footer: str = AFFILIATE_FOOTER,
    color: int = AFFILIATE_GOLD,
) -> discord.Embed:
    """Gold ICA styling for the private replies. Same look as the panel."""
    colors = affiliate_colors(color)
    embed = discord.Embed(
        title=(title or "Your affiliate link")[:256],
        description=(description or "")[:4096],
        color=colors.get(tone, color),
    )
    embed.set_footer(text=footer)
    embed.set_author(name=author, icon_url=avatar_url) if avatar_url else embed.set_author(name=author)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    return embed


def affiliate_embed(
    *,
    avatar_url: str | None = None,
    with_banner: bool = True,
    author: str = AFFILIATE_AUTHOR,
    footer: str = AFFILIATE_FOOTER,
    color: int = AFFILIATE_GOLD,
    community_name: str = AFFILIATE_COMMUNITY_NAME,
    banner: BannerAsset | None = None,
    include_report: bool = True,
) -> discord.Embed:
    embed = discord.Embed(
        title=AFFILIATE_TITLE,
        description=affiliate_panel_description(include_report=include_report),
        color=color,
    )
    embed.add_field(
        name=AFFILIATE_PRIVACY_NAME,
        value=affiliate_privacy_text(community_name),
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
        embed.set_image(url=f"attachment://{AFFILIATE_BANNER_FILENAME}")
    return embed


def brand_for_client(client, embed: discord.Embed) -> discord.Embed:
    return apply_avatar(embed, avatar_url_from(client))


async def pin_panel_message(message, channel, *, label: str, reason: str | None = None) -> None:
    """Pin a panel. Discord now requires Pin Messages, which Manage Messages no longer grants."""
    import logging

    import discord

    logger = logging.getLogger(__name__)
    if getattr(message, "pinned", False):
        return
    guild = getattr(channel, "guild", None) or getattr(message, "guild", None)
    me = getattr(guild, "me", None)
    perms_for = getattr(channel, "permissions_for", None)
    if me is not None and callable(perms_for):
        try:
            perms = perms_for(me)
        except Exception:
            perms = None
        if perms is not None and not bool(getattr(perms, "pin_messages", False)):
            logger.warning(
                "cannot pin the %s in channel %s; grant Pin Messages. "
                "Manage Messages alone is no longer enough",
                label,
                getattr(channel, "id", "?"),
            )
    pin = getattr(message, "pin", None)
    if not callable(pin):
        logger.warning("could not pin the %s; message has no pin method", label)
        return
    try:
        await pin(reason=reason or label)
    except discord.Forbidden:
        logger.warning(
            "cannot pin the %s; grant Pin Messages. Manage Messages alone is no longer enough",
            label,
        )
    except discord.HTTPException:
        logger.warning("could not pin the %s", label)
