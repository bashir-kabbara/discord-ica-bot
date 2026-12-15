"""BOT_MODE keeps the ProfitBuddy bot and the affiliate bot apart."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord

from bot.affiliate_app import (
    AFFILIATE_BOT_PERMISSIONS,
    AFFILIATE_OAUTH_SCOPES,
    AffiliateBot,
    build_affiliate_intents,
)
from bot.config import load_settings
from bot.discord_app import ProfitBuddyBot
from bot.handler import Outcome
from tests.helpers import EXAMPLE

AFFILIATE_ID = 1582419838486188032


def _profitbuddy_env(**overrides):
    base = {
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "DISCORD_CHANNEL_ID": "123",
        "PROFITBUDDY_API_KEY": "test-api-key",
        "CURRENT_CREATORS_PATH": str(EXAMPLE),
    }
    base.update(overrides)
    return base


def _message(channel_id, name, content="hello"):
    return SimpleNamespace(
        author=SimpleNamespace(bot=False, id=15),
        guild=object(),
        channel=SimpleNamespace(id=channel_id, parent_id=None, name=name),
        content=content,
        type=discord.MessageType.default,
        mentions=[],
        reference=None,
    )


def test_profitbuddy_runtime_has_no_affiliate_command_and_ignores_that_channel():
    settings = load_settings(
        _profitbuddy_env(
            AFFILIATE_LOOKUP_URL="https://script.example/exec?key=super-secret-key",
            AFFILIATE_CHANNEL_ID="1582419838486188032",
        )
    )
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert isinstance(bot, ProfitBuddyBot)
    assert not isinstance(bot, AffiliateBot)
    assert sorted(command.name for command in bot.tree.get_commands()) == [
        "access",
        "recreate",
        "remove",
    ]
    calls = []

    def wrapped(**kwargs):
        calls.append(kwargs)
        return Outcome(reply=None)

    bot.handler.handle = wrapped
    asyncio.run(bot.on_message(_message(AFFILIATE_ID, "get-personal-affiliate-link", "creator.one@example.com")))
    assert calls == []
    asyncio.run(bot.on_message(_message(123, "profitbuddy-access-issues", "hello")))
    assert len(calls) == 1
    assert calls[0]["text"] == "hello"


def test_affiliate_runtime_does_not_construct_profitbuddy_or_claude(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("profitbuddy or claude was constructed")

    monkeypatch.setattr("bot.__main__.ProfitBuddyClient", boom)
    monkeypatch.setattr("bot.__main__.Assistant", boom)
    monkeypatch.setattr("bot.__main__.ProfitBuddyBot", boom)
    settings = load_settings(
        {
            "BOT_MODE": "affiliate",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "CURRENT_CREATORS_PATH": str(EXAMPLE),
            "PROFITBUDDY_API_KEY": "test-api-key",
            "ANTHROPIC_API_KEY": "test-anthropic-key",
            "DISCORD_CHANNEL_ID": "123",
            "AFFILIATE_LOOKUP_URL": "https://script.example/exec?key=super-secret-key",
        }
    )
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert isinstance(bot, AffiliateBot)
    assert [command.name for command in bot.tree.get_commands()] == ["affiliate-link"]
    assert bot.intents.guilds is True
    assert bot.intents.guild_messages is True
    assert bot.intents.message_content is True
    assert bot.intents.members is False
    assert bot.intents.presences is False
    assert bot.intents.dm_messages is False


def test_affiliate_invite_permissions_and_intents_are_minimal():
    intents = build_affiliate_intents()
    assert intents.guilds is True
    assert intents.guild_messages is True
    assert intents.message_content is True
    assert intents.members is False
    assert intents.presences is False
    permissions = discord.Permissions(
        view_channel=True,
        send_messages=True,
        manage_messages=True,
        embed_links=True,
        read_message_history=True,
    )
    assert permissions.value == AFFILIATE_BOT_PERMISSIONS == 93184
    assert permissions.create_public_threads is False
    assert permissions.send_messages_in_threads is False
    assert permissions.administrator is False
    assert AFFILIATE_OAUTH_SCOPES == ("bot", "applications.commands")
