"""Branded Discord embeds. Creators never see raw API errors."""

from __future__ import annotations

import discord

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
    "Use the email on your SideShift account. I only change your own access."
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
AFFILIATE_FOOTER = "ICA Affiliate Link Helper • Inner Circle Academy"
AFFILIATE_BUTTON_ID = "aff:get"
AFFILIATE_MARKER = "\u200b\u2060aff\u2060\u200b"
AFFILIATE_CONTENT = AFFILIATE_MARKER
AFFILIATE_TITLE = "Your personal affiliate link"
AFFILIATE_DESCRIPTION = (
    "Your SideShift affiliate link is personal, so it is never posted in this channel.\n\n"
    "Tap **Get my affiliate link** and enter the email you use with SideShift. "
    "I'll reply so only you can see the link.\n\n"
    "You can also use `/affiliate-link`."
)
AFFILIATE_POINTER = (
    "Tap **Get my affiliate link**, or use `/affiliate-link`. "
    "I'll send the link so only you can see it."
)
AFFILIATE_POINTER_DELETE_AFTER = 30
AFFILIATE_WRONG_CHANNEL = "This only works in #get-personal-affiliate-link."


def affiliate_embed(*, avatar_url: str | None = None) -> discord.Embed:
    embed = make_embed(AFFILIATE_TITLE, AFFILIATE_DESCRIPTION, tone="info", avatar_url=avatar_url)
    embed.set_footer(text=AFFILIATE_FOOTER)
    return apply_avatar(embed, avatar_url, name=AFFILIATE_BOT_NAME)


def brand_for_client(client, embed: discord.Embed) -> discord.Embed:
    return apply_avatar(embed, avatar_url_from(client))
