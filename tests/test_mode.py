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
        "report",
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
    assert [command.name for command in bot.tree.get_commands()] == ["affiliate-link", "report"]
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


def test_affiliate_panel_has_a_report_button():
    from bot.views import AffiliateView

    view = AffiliateView()
    assert [c.custom_id for c in view.children] == ["aff:get", "aff:report"]
    assert view.children[1].label == "Report a problem"
    assert view.is_persistent()


def test_sidechat_runtime_does_not_construct_profitbuddy_or_affiliate(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("another bot was constructed")

    monkeypatch.setattr("bot.__main__.ProfitBuddyClient", boom)
    monkeypatch.setattr("bot.__main__.Assistant", boom)
    monkeypatch.setattr("bot.__main__.ProfitBuddyBot", boom)
    monkeypatch.setattr("bot.__main__.AffiliateBot", boom)
    settings = load_settings(
        {
            "BOT_MODE": "sidechat",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "CURRENT_CREATORS_PATH": str(EXAMPLE),
            "SIDECHAT_CHANNEL_ID": "222333444555666777",
            "SIDESHIFT_API_KEY": "sspk_live_test_key_not_real",
            "PROFITBUDDY_API_KEY": "test-api-key",
            "AFFILIATE_LOOKUP_URL": "https://script.example/exec?key=super-secret-key",
        }
    )
    from bot.__main__ import build_runtime
    from bot.sidechat_app import SidechatBot

    bot = build_runtime(settings)
    assert isinstance(bot, SidechatBot)
    assert [command.name for command in bot.tree.get_commands()] == ["sidechat-link", "report"]
    assert bot.intents.message_content is True
    assert bot.intents.members is False


def test_sidechat_panel_has_get_and_report_buttons():
    from bot.views import SidechatView

    view = SidechatView()
    assert [c.custom_id for c in view.children] == ["sidechat:get", "sidechat:report"]
    assert view.is_persistent()


def test_base_mode_is_accepted_and_uses_its_own_settings(monkeypatch):
    import bot.__main__ as entry

    calls = []
    monkeypatch.setattr(entry, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("BOT_MODE", "base")
    import base_bot.__main__ as base_entry

    monkeypatch.setattr(base_entry, "main", lambda: calls.append("base"))
    entry.main()
    assert calls == ["base"]


def test_base_settings_take_discord_bot_token_in_their_own_service():
    from base_bot.config import load_base_settings

    settings = load_base_settings(
        {
            "DISCORD_BOT_TOKEN": "own-service-token",
            "BASE_DISCORD_CHANNEL_ID": "123",
            "CURRENT_CREATORS_PATH": "x.json",
            "ICA_HUB_API_KEY": "test-key-0000000000",
        }
    )
    assert settings.discord_bot_token == "own-service-token"
    assert settings.provider == "ica_hub"
