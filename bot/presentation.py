"""Branded Discord embeds. Creators never see raw API errors."""

from __future__ import annotations

import discord

FOOTER = "Inner Circle Academy • ProfitBuddy help"
NAP_TEXT = (
    "Our assistant is taking a quick nap right now 😴 "
    "You can still fix your access with the buttons below, or try chatting again in a few minutes."
)
WELCOME_DESCRIPTION = (
    "Just tell me what's wrong in plain words, or tap a button.\n\n"
    "I can resend your ProfitBuddy invite, recreate a broken account, or remove it. "
    "Use the email on your SideShift account. I only change a current creator's own access.\n\n"
    "Slash commands still work too: /access, /recreate, and /remove."
)
ASK_EMAIL = "What's the email on your SideShift account, and what isn't working?"

# The welcome message is recognized by this button id, so a restart updates it instead of posting another.
WELCOME_BUTTON_ID = "pb:fix"

COLORS = {
    "info": 0x1F4B99,
    "success": 0x1E7F4F,
    "warning": 0xC47B17,
    "error": 0xA33B4A,
}
TITLES = {
    "info": "ProfitBuddy help",
    "success": "You're set",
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


def make_embed(title: str, description: str, *, tone: str = "info") -> discord.Embed:
    embed = discord.Embed(
        title=(title or TITLES["info"])[:256],
        description=(description or "")[:4096],
        color=COLORS.get(tone, COLORS["info"]),
    )
    embed.set_footer(text=FOOTER)
    return embed


def embed_for_reply(reply: str) -> discord.Embed:
    tone = tone_for_reply(reply)
    return make_embed(TITLES[tone], reply, tone=tone)


def nap_embed() -> discord.Embed:
    return make_embed("Be right back", NAP_TEXT, tone="warning")


def welcome_embed() -> discord.Embed:
    return make_embed("ProfitBuddy access", WELCOME_DESCRIPTION, tone="info")
