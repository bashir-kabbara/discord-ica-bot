"""Second-community isolation. ICA defaults stay unchanged when env vars are unset."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord
import pytest

from bot.affiliate import LookupResult, REPLY_NOT_FOUND
from bot.affiliate_app import AffiliateBot
from bot.broadcast_app import BroadcastBot
from bot.config import ConfigError, load_settings
from bot.presentation import affiliate_banner_asset
from bot.broadcast import broadcast_banner_asset
from tests.test_affiliate_discord import (
    Interaction as AffiliateInteraction,
    PanelChannel,
    Script,
)
from tests.test_broadcast import Author, Interaction as BroadcastInteraction, SourceMessage

ICA_MARKERS = (
    "Inner Circle Academy",
    "ICA Affiliate",
    "ICA Broadcast",
    "ICA DM alerts",
    "1577755767942029432",
    "1582419838486188032",
    "1583525192737751242",
    "1579886919616041061",
    "1582439061954498640",
    "affiliate_banner.jpg",
    "broadcast_banner.jpg",
)

RBC_GUILD = "111111111111111111"
RBC_AFFILIATE_CHANNEL = "222222222222222222"
RBC_BROADCAST_CHANNEL = "333333333333333333"
RBC_POSTER = "444444444444444444"
PERSONAL = "https://example.com/r/robby-creator"
FALLBACK = "https://fallback.example/generic"


def _blob(*parts) -> str:
    chunks: list[str] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, (list, tuple)):
            chunks.append(_blob(*part))
            continue
        if isinstance(part, dict):
            chunks.append(_blob(*part.values()))
            continue
        embed = part
        title = getattr(embed, "title", None)
        if title or getattr(embed, "description", None) or getattr(embed, "footer", None):
            chunks.extend(
                [
                    str(title or ""),
                    str(getattr(embed, "description", "") or ""),
                    str(getattr(getattr(embed, "footer", None), "text", "") or ""),
                    str(getattr(getattr(embed, "author", None), "name", "") or ""),
                    str(getattr(getattr(embed, "image", None), "url", "") or ""),
                ]
            )
            for field in getattr(embed, "fields", ()) or ():
                chunks.append(str(getattr(field, "name", "") or ""))
                chunks.append(str(getattr(field, "value", "") or ""))
            continue
        filename = getattr(part, "filename", None)
        if filename:
            chunks.append(str(filename))
            continue
        chunks.append(str(part))
    return "\n".join(chunks)


def _assert_no_ica(text: str) -> None:
    for marker in ICA_MARKERS:
        assert marker not in text, marker


def _affiliate_env(**overrides):
    base = {
        "BOT_MODE": "affiliate",
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "AFFILIATE_SKIP_ALLOWLIST": "true",
        "DISCORD_GUILD_ID": RBC_GUILD,
        "AFFILIATE_CHANNEL_ID": RBC_AFFILIATE_CHANNEL,
        "AFFILIATE_LOOKUP_URL": "https://script.example/macros/s/robby/exec?key=robby-secret-key",
        "AFFILIATE_BOT_NAME": "RBC Affiliate Link Helper",
        "AFFILIATE_AUTHOR": "Commission Hero",
        "AFFILIATE_FOOTER": "RBC Affiliate Link Helper • Commission Hero",
        "AFFILIATE_COMMUNITY_NAME": "Commission Hero",
        "AFFILIATE_EMBED_COLOR": "1A73E8",
        "AFFILIATE_BANNER": "none",
        "CLICKUP_REPORTS": "false",
        "REPORT_CHANNEL_ID": "555555555555555555",
        "REPORT_TASK_PREFIX": "[RBC report]",
    }
    base.update(overrides)
    return base


def _broadcast_env(**overrides):
    base = {
        "BOT_MODE": "broadcast",
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "BROADCAST_GUILD_ID": RBC_GUILD,
        "BROADCAST_CHANNEL_ID": RBC_BROADCAST_CHANNEL,
        "BROADCAST_POSTER_IDS": RBC_POSTER,
        "BROADCAST_TEST_RECIPIENT_IDS": RBC_POSTER,
        "BROADCAST_EXCLUDED_ROLE_IDS": "",
        "BROADCAST_BOT_NAME": "RBC Broadcast Bot",
        "BROADCAST_AUTHOR": "Commission Hero",
        "BROADCAST_FOOTER": "RBC Broadcast Bot • Commission Hero",
        "BROADCAST_ALERTS_LABEL": "Commission Hero DM alerts",
        "BROADCAST_EMBED_COLOR": "#1A73E8",
        "BROADCAST_BANNER": "",
        "BROADCAST_LOG_PATH": "rbc-broadcast.jsonl",
        "BROADCAST_OPTIN_CHANNEL_ID": "666666666666666666",
    }
    base.update(overrides)
    return base


def test_ica_affiliate_and_broadcast_defaults_are_unchanged():
    affiliate = load_settings(
        {
            "BOT_MODE": "affiliate",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "CURRENT_CREATORS_PATH": "/data/current_creators.json",
        }
    )
    assert affiliate.affiliate_skip_allowlist is False
    assert affiliate.affiliate_channel_id == "1582419838486188032"
    assert affiliate.affiliate_bot_name == "ICA Affiliate Link Helper"
    assert affiliate.affiliate_author == "Inner Circle Academy"
    assert affiliate.affiliate_footer == "ICA Affiliate Link Helper • Inner Circle Academy"
    assert affiliate.affiliate_community_name == "Inner Circle Academy"
    assert affiliate.affiliate_banner is None
    assert affiliate.clickup_reports_enabled is True
    assert affiliate.report_button is True
    banner = affiliate_banner_asset(affiliate.affiliate_banner)
    assert banner is not None and banner.filename == "affiliate_banner.jpg"

    broadcast = load_settings(
        {
            "BOT_MODE": "broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "BROADCAST_LOG_PATH": "custom.jsonl",
        }
    )
    assert broadcast.broadcast_guild_id == "1577755767942029432"
    assert broadcast.broadcast_channel_id == "1583525192737751242"
    assert broadcast.broadcast_excluded_role_ids == (
        "1579886919616041061",
        "1582439061954498640",
    )
    assert broadcast.broadcast_bot_name == "ICA Broadcast Bot"
    assert broadcast.broadcast_alerts_label == "ICA DM alerts"
    gold = broadcast_banner_asset(broadcast.broadcast_banner)
    assert gold is not None and gold.filename == "broadcast_banner.jpg"


def test_empty_broadcast_excluded_roles_are_respected():
    settings = load_settings(
        {
            "BOT_MODE": "broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "BROADCAST_EXCLUDED_ROLE_IDS": "",
            "BROADCAST_LOG_PATH": "custom.jsonl",
        }
    )
    assert settings.broadcast_excluded_role_ids == ()
    assert "1579886919616041061" not in settings.broadcast_excluded_role_ids


def test_non_ica_startup_fails_without_required_ids():
    with pytest.raises(ConfigError) as affiliate_guild:
        load_settings(
            {
                "BOT_MODE": "affiliate",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "AFFILIATE_SKIP_ALLOWLIST": "true",
                "AFFILIATE_CHANNEL_ID": RBC_AFFILIATE_CHANNEL,
            }
        )
    assert "DISCORD_GUILD_ID" in str(affiliate_guild.value)

    with pytest.raises(ConfigError) as affiliate_channel:
        load_settings(
            {
                "BOT_MODE": "affiliate",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "DISCORD_GUILD_ID": RBC_GUILD,
                "CURRENT_CREATORS_PATH": "/data/current_creators.json",
            }
        )
    assert "AFFILIATE_CHANNEL_ID" in str(affiliate_channel.value)
    assert "1582419838486188032" not in str(affiliate_channel.value)

    with pytest.raises(ConfigError) as broadcast_channel:
        load_settings(
            {
                "BOT_MODE": "broadcast",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "BROADCAST_GUILD_ID": RBC_GUILD,
                "BROADCAST_LOG_PATH": "custom.jsonl",
            }
        )
    assert "BROADCAST_CHANNEL_ID" in str(broadcast_channel.value)
    assert "1583525192737751242" not in str(broadcast_channel.value)
    assert "1577755767942029432" not in str(broadcast_channel.value)


def test_affiliate_skip_allowlist_uses_lookup_and_hides_ica_branding(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("ICA allowlist was consulted")

    monkeypatch.setattr("bot.__main__.AllowlistStore", boom)
    settings = load_settings(_affiliate_env())
    assert settings.current_creators_path == ""
    assert settings.affiliate_skip_allowlist is True
    assert settings.guild_id == RBC_GUILD
    assert settings.affiliate_channel_id == RBC_AFFILIATE_CHANNEL
    assert settings.report_button is True

    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert isinstance(bot, AffiliateBot)
    script = Script(LookupResult(kind="found", link=PERSONAL))
    bot.affiliate._lookup = script
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )

    channel = PanelChannel(int(RBC_AFFILIATE_CHANNEL), "affiliate-links", bot.user)
    asyncio.run(bot._install_affiliate_panel(channel))
    panel = channel.sent[0]
    assert "file" not in panel.kwargs
    assert panel.embed.image is None or not panel.embed.image.url
    assert panel.embed.author.name == "Commission Hero"
    assert panel.embed.footer.text == "RBC Affiliate Link Helper • Commission Hero"
    assert panel.embed.color.value == 0x1A73E8
    assert "Commission Hero" in panel.embed.fields[0].value
    _assert_no_ica(_blob(panel.kwargs, panel.embed, [child.custom_id for child in panel.components[0].children]))

    found = AffiliateInteraction(
        bot,
        SimpleNamespace(id=int(RBC_AFFILIATE_CHANNEL), name="affiliate-links", parent_id=None, guild=object()),
    )
    asyncio.run(bot.answer_affiliate(found, "robby.creator@example.com"))
    reply = found.followup.messages[0]["embed"]
    assert PERSONAL in reply.description
    assert reply.color.value == 0x1A73E8
    assert script.calls == ["robby.creator@example.com"]
    _assert_no_ica(_blob(reply))

    script.result = LookupResult(kind="not_found", link=FALLBACK)
    missing = AffiliateInteraction(
        bot,
        SimpleNamespace(id=int(RBC_AFFILIATE_CHANNEL), name="affiliate-links", parent_id=None, guild=object()),
    )
    asyncio.run(bot.answer_affiliate(missing, "stranger@example.com"))
    denied = missing.followup.messages[0]["embed"]
    assert denied.description == REPLY_NOT_FOUND
    assert FALLBACK not in denied.description
    assert script.calls == ["robby.creator@example.com", "stranger@example.com"]
    _assert_no_ica(_blob(denied))


def test_broadcast_custom_community_emits_no_ica_copy(tmp_path):
    settings = load_settings(
        _broadcast_env(
            BROADCAST_LOG_PATH=str(tmp_path / "broadcast_log.jsonl"),
            BROADCAST_PENDING_PATH=str(tmp_path / "broadcast_pending.json"),
            BROADCAST_OPTINS_PATH=str(tmp_path / "broadcast_optins.json"),
        )
    )
    assert settings.broadcast_guild_id == RBC_GUILD
    assert settings.broadcast_channel_id == RBC_BROADCAST_CHANNEL
    assert settings.broadcast_excluded_role_ids == ()
    assert settings.broadcast_banner == ""

    bot = BroadcastBot(settings)
    bot._connection.user = SimpleNamespace(
        id=9,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/1.png"),
    )

    class OptinChannel:
        def __init__(self):
            self.id = 666666666666666666
            self.sent = []
            self._history = []

        async def send(self, **kwargs):
            message = SimpleNamespace(
                author=bot.user,
                components=[],
                pinned=False,
                kwargs=kwargs,
                embed=kwargs.get("embed"),
            )

            async def pin(reason=None):
                message.pinned = True

            async def edit(**edit_kwargs):
                message.kwargs = edit_kwargs

            message.pin = pin
            message.edit = edit
            self.sent.append(message)
            self._history.append(message)
            return message

        async def pins(self):
            return []

        def history(self, limit=200):
            async def _gen():
                for message in self._history[:limit]:
                    yield message

            return _gen()

    channel = OptinChannel()
    bot.get_channel = lambda channel_id: channel if int(channel_id) == channel.id else None
    asyncio.run(bot.ensure_optin_panel())
    panel = channel.sent[0]
    assert "file" not in panel.kwargs
    assert panel.embed.image is None or not getattr(panel.embed.image, "url", None)
    assert panel.embed.author.name == "Commission Hero"
    assert panel.embed.footer.text == "RBC Broadcast Bot • Commission Hero"
    _assert_no_ica(_blob(panel.kwargs, panel.embed))

    member = BroadcastInteraction(RBC_POSTER, guild=SimpleNamespace(id=int(RBC_GUILD)))
    member.guild_id = int(RBC_GUILD)
    asyncio.run(bot.opt_in_alerts(member))
    confirmation = member.user.sent[0]["content"]
    assert "Commission Hero DM alerts" in confirmation
    _assert_no_ica(confirmation)
    _assert_no_ica(_blob(member.followup.messages, member.response.messages))

    poster = Author(RBC_POSTER, name="Robby", username="robby")
    source = SourceMessage(
        poster,
        content="Watch this https://www.loom.com/share/rbc",
        channel_id=RBC_BROADCAST_CHANNEL,
        message_id=77,
    )
    source.guild = SimpleNamespace(id=int(RBC_GUILD))
    delivered = []

    async def fetch_user(user_id):
        async def send(user, **kwargs):
            delivered.append(kwargs)
            return SimpleNamespace(id=1)

        return SimpleNamespace(
            id=int(user_id),
            display_name="Robby",
            name="robby",
            send=lambda **kwargs: send(None, **kwargs),
        )

    bot.fetch_user = fetch_user
    bot.get_user = lambda user_id: None

    async def run():
        await bot.on_message(source)
        await bot.confirm_broadcast(BroadcastInteraction(RBC_POSTER), 77)

    asyncio.run(run())
    preview = poster.sent[0]
    assert "file" not in preview or not preview.get("files")
    preview_embeds = preview["embeds"]
    assert preview_embeds[0].author.name == "Commission Hero"
    _assert_no_ica(_blob(preview, preview_embeds, preview.get("files")))
    assert delivered
    dm = delivered[0]
    _assert_no_ica(_blob(dm, dm.get("embeds"), dm.get("files"), dm.get("content")))
    assert dm["embeds"][0].footer.text.startswith("RBC Broadcast Bot • Commission Hero")


def test_affiliate_panel_omits_report_copy_when_button_is_hidden():
    from bot.presentation import AFFILIATE_DESCRIPTION, affiliate_embed

    shown = affiliate_embed()
    hidden = affiliate_embed(include_report=False)
    assert shown.description == AFFILIATE_DESCRIPTION
    assert "Report a problem" in shown.description
    assert "Report a problem" not in hidden.description
    assert "Get my affiliate link" in hidden.description

    settings = load_settings(_affiliate_env(REPORT_BUTTON="false", AFFILIATE_BANNER="none"))
    assert settings.report_button is False
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    channel = PanelChannel(int(RBC_AFFILIATE_CHANNEL), "affiliate-links", bot.user)
    asyncio.run(bot._install_affiliate_panel(channel))
    panel = channel.sent[0]
    assert "Report a problem" not in (panel.embed.description or "")
    assert [child.custom_id for child in panel.components[0].children] == ["aff:get"]


def test_rbc_banner_assets_load_and_refresh_existing_panels(tmp_path):
    from bot.branding import resolve_banner
    from bot.broadcast import broadcast_banner_asset, broadcast_banner_payload
    from bot.presentation import affiliate_banner_asset, affiliate_banner_file
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "assets"
    affiliate_asset = resolve_banner(
        "assets/rbc_affiliate_banner.jpg",
        default_path=root / "affiliate_banner.jpg",
        default_filename="affiliate_banner.jpg",
    )
    broadcast_asset = resolve_banner(
        "assets/rbc_broadcast_banner.jpg",
        default_path=root / "broadcast_banner.jpg",
        default_filename="broadcast_banner.jpg",
    )
    assert affiliate_asset is not None and affiliate_asset.filename == "rbc_affiliate_banner.jpg"
    assert broadcast_asset is not None and broadcast_asset.filename == "rbc_broadcast_banner.jpg"
    assert affiliate_asset.data and affiliate_asset.data[:2] == b"\xff\xd8"
    assert broadcast_asset.data and broadcast_asset.data[:2] == b"\xff\xd8"
    assert affiliate_banner_asset("assets/rbc_affiliate_banner.jpg").filename == "rbc_affiliate_banner.jpg"
    assert broadcast_banner_asset("assets/rbc_broadcast_banner.jpg").filename == "rbc_broadcast_banner.jpg"
    assert affiliate_banner_file("assets/rbc_affiliate_banner.jpg").filename == "rbc_affiliate_banner.jpg"
    assert broadcast_banner_payload("assets/rbc_broadcast_banner.jpg").filename == "rbc_broadcast_banner.jpg"

    settings = load_settings(_affiliate_env(AFFILIATE_BANNER="none", REPORT_BUTTON="false"))
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    channel = PanelChannel(int(RBC_AFFILIATE_CHANNEL), "affiliate-links", bot.user)
    asyncio.run(bot._install_affiliate_panel(channel))
    panel = channel.sent[0]
    assert "file" not in panel.kwargs
    assert panel.embed.image is None or not panel.embed.image.url

    branded = load_settings(
        _affiliate_env(
            AFFILIATE_BANNER="assets/rbc_affiliate_banner.jpg",
            AFFILIATE_EMBED_COLOR="188BF6",
            REPORT_BUTTON="false",
        )
    )
    refreshed = build_runtime(branded)
    refreshed._connection.user = bot.user
    asyncio.run(refreshed._install_affiliate_panel(channel))
    assert len(channel.sent) == 1
    assert panel.edits
    edit = panel.edits[-1]
    assert edit["attachments"][0].filename == "rbc_affiliate_banner.jpg"
    assert edit["embed"].image.url == "attachment://rbc_affiliate_banner.jpg"
    assert edit["embed"].color.value == 0x188BF6

    broadcast_settings = load_settings(
        _broadcast_env(
            BROADCAST_BANNER="none",
            BROADCAST_LOG_PATH=str(tmp_path / "broadcast_log.jsonl"),
            BROADCAST_PENDING_PATH=str(tmp_path / "broadcast_pending.json"),
            BROADCAST_OPTINS_PATH=str(tmp_path / "broadcast_optins.json"),
        )
    )
    broadcast = BroadcastBot(broadcast_settings)
    broadcast._connection.user = SimpleNamespace(
        id=9,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/1.png"),
    )

    class OptinChannel:
        def __init__(self):
            self.id = 666666666666666666
            self.sent = []
            self._history = []

        async def send(self, **kwargs):
            message = SimpleNamespace(
                author=broadcast.user,
                components=[
                    SimpleNamespace(
                        children=[
                            SimpleNamespace(custom_id="bc:optin"),
                            SimpleNamespace(custom_id="bc:optout"),
                        ]
                    )
                ],
                pinned=False,
                kwargs=kwargs,
                embed=kwargs.get("embed"),
                edits=[],
            )

            async def pin(reason=None):
                message.pinned = True

            async def edit(**edit_kwargs):
                message.edits.append(edit_kwargs)
                message.embed = edit_kwargs.get("embed")
                return message

            message.pin = pin
            message.edit = edit
            self.sent.append(kwargs)
            self._history.append(message)
            return message

        async def pins(self):
            return [message for message in self._history if message.pinned]

        def history(self, limit=200):
            async def _gen():
                for message in self._history[:limit]:
                    yield message

            return _gen()

    optin = OptinChannel()
    broadcast.get_channel = lambda channel_id: optin if int(channel_id) == optin.id else None
    asyncio.run(broadcast.ensure_optin_panel())
    first = optin._history[0]
    assert "file" not in optin.sent[0]
    assert first.pinned is True

    updated = load_settings(
        _broadcast_env(
            BROADCAST_BANNER="assets/rbc_broadcast_banner.jpg",
            BROADCAST_EMBED_COLOR="188BF6",
            BROADCAST_LOG_PATH=str(tmp_path / "broadcast_log.jsonl"),
            BROADCAST_PENDING_PATH=str(tmp_path / "broadcast_pending.json"),
            BROADCAST_OPTINS_PATH=str(tmp_path / "broadcast_optins.json"),
        )
    )
    again = BroadcastBot(updated)
    again._connection.user = broadcast.user
    again.get_channel = broadcast.get_channel
    asyncio.run(again._install_optin_panel(optin))
    assert first.edits
    edit = first.edits[-1]
    assert edit["attachments"][0].filename == "rbc_broadcast_banner.jpg"
    assert edit["embed"].image.url == "attachment://rbc_broadcast_banner.jpg"
    assert edit["embed"].color.value == 0x188BF6


def test_custom_embed_colors_reach_affiliate_and_broadcast_embeds():
    from bot.broadcast import compose_broadcast_embeds, compose_preview_embeds, optin_panel_embed
    from bot.presentation import affiliate_embed, affiliate_reply_embed

    blurple = load_settings(_affiliate_env(AFFILIATE_EMBED_COLOR="5865F2", AFFILIATE_BANNER="none"))
    royal = load_settings(_affiliate_env(AFFILIATE_EMBED_COLOR="188BF6", AFFILIATE_BANNER="none"))
    assert blurple.affiliate_embed_color == 0x5865F2
    assert royal.affiliate_embed_color == 0x188BF6
    panel = affiliate_embed(color=royal.affiliate_embed_color, include_report=False)
    reply = affiliate_reply_embed("Ready", "Here is your link", color=royal.affiliate_embed_color)
    assert panel.color.value == 0x188BF6
    assert reply.color.value == 0x188BF6
    washed = affiliate_embed(color=blurple.affiliate_embed_color)
    assert washed.color.value == 0x5865F2

    broadcast = load_settings(
        _broadcast_env(BROADCAST_EMBED_COLOR="5865F2", BROADCAST_BANNER="none")
    )
    royal_bc = load_settings(
        _broadcast_env(BROADCAST_EMBED_COLOR="#188BF6", BROADCAST_BANNER="none")
    )
    assert broadcast.broadcast_embed_color == 0x5865F2
    assert royal_bc.broadcast_embed_color == 0x188BF6
    optin = optin_panel_embed(color=royal_bc.broadcast_embed_color)
    preview = compose_preview_embeds(test_mode=True, recipients=(), color=royal_bc.broadcast_embed_color)[0]
    content = compose_broadcast_embeds(
        text="hello",
        jump_url="https://discord.com/channels/1/2/3",
        color=royal_bc.broadcast_embed_color,
    )[0]
    assert optin.color.value == 0x188BF6
    assert preview.color.value == 0x188BF6
    assert content.color.value == 0x188BF6
    assert optin_panel_embed(color=broadcast.broadcast_embed_color).color.value == 0x5865F2
