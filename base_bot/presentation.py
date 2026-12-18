"""Base Access Helper embeds."""

from __future__ import annotations

import discord

BOT_NAME = "Base Access Helper"
FOOTER = "Base Access Helper • Inner Circle Academy"

COLOR_BLUE = 0x3B82F6
COLOR_SUCCESS = 0x16A34A
COLOR_WARNING = 0xE0A100
COLOR_ERROR = 0xD64545
COLORS = {"info": COLOR_BLUE, "success": COLOR_SUCCESS, "warning": COLOR_WARNING, "error": COLOR_ERROR}
TITLES = {
    "info": "Here to help",
    "success": "You're set ✨",
    "warning": "Heads up",
    "error": "Let's try that again",
}

WELCOME_TITLE = "Get your free Base course access 🎓"
WELCOME_DESCRIPTION = (
    "**Base** is our free entry-level training, and every ICA UGC creator gets it.\n\n"
    "• Tap **Get my Base access** and enter the email on your SideShift account\n"
    "• Or just type your question or email below\n\n"
    "You do **not** need to sign up for or pay for **Base44**. That step is skipped for ICA creators.\n\n"
    "Something not working? Tap 🛠️ **Report a problem**."
)
NAP_TEXT = (
    "Taking a quick nap right now 😴 "
    "You can still get your Base access with the button below, or try chatting again in a few minutes."
)
WELCOME_BUTTON_ID = "base:get"
WELCOME_MARKER = "​⁠⁠​"


def make_embed(title: str, description: str, *, tone: str = "info", avatar_url: str | None = None) -> discord.Embed:
    embed = discord.Embed(
        title=(title or TITLES["info"])[:256],
        description=(description or "")[:4096],
        color=COLORS.get(tone, COLOR_BLUE),
    )
    embed.set_footer(text=FOOTER)
    if avatar_url:
        embed.set_author(name=BOT_NAME, icon_url=avatar_url)
    else:
        embed.set_author(name=BOT_NAME)
    return embed


def welcome_embed(avatar_url: str | None = None) -> discord.Embed:
    return make_embed(WELCOME_TITLE, WELCOME_DESCRIPTION, tone="info", avatar_url=avatar_url)


def nap_embed(avatar_url: str | None = None) -> discord.Embed:
    return make_embed("Be right back 😴", NAP_TEXT, tone="warning", avatar_url=avatar_url)
