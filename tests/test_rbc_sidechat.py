"""RBC SideChat isolation. ICA defaults stay unchanged when the new vars are unset."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from bot.config import ConfigError, load_settings
from bot.presentation import sidechat_banner_asset, sidechat_embed
from bot.sidechat import live_contract_state
from bot.sidechat_app import SidechatBot
from bot.views import SidechatView
from tests.test_sidechat import (
    CREATOR_ID,
    HANDLE,
    LINK,
    _client,
    _link_payload,
    _Response,
    _service,
)
from tests.test_sidechat_discord import Interaction, PanelChannel, _channel

ICA_MARKERS = (
    "Inner Circle Academy",
    "ICA SideChat",
    "ICA Creators",
    "1577755767942029432",
    "attachment://sidechat_banner.jpg",
    "Report a problem",
    "#contact-your-manager",
    "901414426097",
)

RBC_GUILD = "1585055835351031840"
RBC_SIDECHAT_CHANNEL = "1585330000000000001"
RBC_CONTACT_CHANNEL = "1585334636119199875"


def _blob(*parts) -> str:
    chunks: list[str] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, (list, tuple)):
            chunks.append(_blob(*part))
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
        label = getattr(part, "label", None)
        if isinstance(label, str):
            chunks.append(label)
            continue
        chunks.append(str(part))
    return "\n".join(chunks)


def _assert_no_ica(text: str) -> None:
    for marker in ICA_MARKERS:
        assert marker not in text, marker


def _rbc_env(**overrides):
    base = {
        "BOT_MODE": "sidechat",
        "DISCORD_BOT_TOKEN": "test-discord-token",
        "DISCORD_GUILD_ID": RBC_GUILD,
        "SIDECHAT_CHANNEL_ID": RBC_SIDECHAT_CHANNEL,
        "SIDESHIFT_API_KEY": "sspk_live_test_key_not_real",
        "SIDECHAT_SKIP_ALLOWLIST": "true",
        "SIDECHAT_BOT_NAME": "RBC SideChat Link Helper",
        "SIDECHAT_AUTHOR": "Commission Hero",
        "SIDECHAT_FOOTER": "RBC SideChat Link Helper • Commission Hero",
        "SIDECHAT_COMMUNITY_NAME": "Commission Hero",
        "SIDECHAT_EMBED_COLOR": "188BF6",
        "SIDECHAT_BANNER": "assets/rbc_sidechat_banner.jpg",
        "SIDECHAT_CONTACT_CHANNEL_ID": RBC_CONTACT_CHANNEL,
        "REPORT_BUTTON": "false",
        "CLICKUP_REPORTS": "false",
    }
    base.update(overrides)
    return base


def _live_row(**overrides):
    row = {
        "id": CREATOR_ID,
        "email": "creator.one@example.com",
        "name": "Creator One",
        "rosterStatus": "active",
        "campaigns": [{"programId": "prog_1", "contractId": "ctr_1", "contractStatus": "active"}],
    }
    row.update(overrides)
    return row


def test_ica_sidechat_defaults_are_unchanged():
    settings = load_settings(
        {
            "BOT_MODE": "sidechat",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "CURRENT_CREATORS_PATH": "/data/current_creators.json",
            "SIDECHAT_CHANNEL_ID": "222333444555666777",
            "SIDESHIFT_API_KEY": "sspk_live_test_key_not_real",
        }
    )
    assert settings.sidechat_skip_allowlist is False
    assert settings.sidechat_bot_name == "ICA SideChat Link Helper"
    assert settings.sidechat_author == "Inner Circle Academy"
    assert settings.sidechat_footer == "ICA SideChat Link Helper • Inner Circle Academy"
    assert settings.sidechat_community_name == "Inner Circle Academy"
    assert settings.sidechat_embed_color == 0xF2B632
    assert settings.sidechat_banner is None
    assert settings.report_button is True
    assert settings.clickup_reports_enabled is True
    banner = sidechat_banner_asset(settings.sidechat_banner)
    assert banner is not None and banner.filename == "sidechat_banner.jpg"
    embed = sidechat_embed()
    assert "Inner Circle Academy" in (embed.footer.text or "")
    assert "Report a problem" in (embed.description or "")


def test_non_ica_startup_fails_without_required_ids():
    with pytest.raises(ConfigError) as missing_guild:
        load_settings(
            {
                "BOT_MODE": "sidechat",
                "DISCORD_BOT_TOKEN": "test-discord-token",
                "SIDECHAT_SKIP_ALLOWLIST": "true",
                "SIDECHAT_CHANNEL_ID": RBC_SIDECHAT_CHANNEL,
                "SIDESHIFT_API_KEY": "sspk_live_test_key_not_real",
                "SIDECHAT_BANNER": "assets/rbc_sidechat_banner.jpg",
            }
        )
    assert "DISCORD_GUILD_ID" in str(missing_guild.value)
    assert "1577755767942029432" not in str(missing_guild.value)

    hidden = load_settings(_rbc_env(SIDECHAT_BANNER=""))
    assert hidden.sidechat_banner == ""

    env = _rbc_env()
    del env["SIDECHAT_BANNER"]
    with pytest.raises(ConfigError) as unset_banner:
        load_settings(env)
    assert "SIDECHAT_BANNER" in str(unset_banner.value)
    assert "sidechat_banner.jpg" not in str(unset_banner.value)

    env = _rbc_env()
    del env["SIDECHAT_CONTACT_CHANNEL_ID"]
    with pytest.raises(ConfigError) as missing_contact:
        load_settings(env)
    assert "SIDECHAT_CONTACT_CHANNEL_ID" in str(missing_contact.value)


def test_rbc_config_hides_ica_branding_and_reports(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("ICA allowlist was consulted")

    monkeypatch.setattr("bot.__main__.AllowlistStore.load", boom)
    settings = load_settings(_rbc_env())
    assert settings.current_creators_path == ""
    assert settings.current_creators_json is None
    assert settings.sidechat_skip_allowlist is True
    assert settings.guild_id == RBC_GUILD
    assert settings.sidechat_channel_id == RBC_SIDECHAT_CHANNEL
    assert settings.report_button is False
    assert settings.clickup_reports_enabled is False
    assert settings.clickup_api_token is None
    assert settings.sidechat_embed_color == 0x188BF6

    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert isinstance(bot, SidechatBot)
    assert bot.bot_display_name == "RBC SideChat Link Helper"
    assert bot.reports.clickup_enabled is False
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )

    channel = PanelChannel(int(RBC_SIDECHAT_CHANNEL), "sidechat-links", bot.user)
    asyncio.run(bot._install_sidechat_panel(channel))
    panel = channel.sent[0]
    assert panel.kwargs["file"].filename == "rbc_sidechat_banner.jpg"
    assert panel.embed.image.url == "attachment://rbc_sidechat_banner.jpg"
    assert panel.embed.author.name == "Commission Hero"
    assert panel.embed.footer.text == "RBC SideChat Link Helper • Commission Hero"
    assert panel.embed.color.value == 0x188BF6
    assert "Commission Hero" in panel.embed.fields[0].value
    assert f"<#{RBC_CONTACT_CHANNEL}>" in panel.embed.description
    view = panel.kwargs["view"]
    assert [child.custom_id for child in view.children] == ["sidechat:get"]
    _assert_no_ica(_blob(panel.embed, panel.kwargs.get("file"), bot.bot_display_name, view.children[0].label))

    command = bot.tree.get_command("sidechat-link")
    _assert_no_ica(_blob(command.description, bot.tree.get_command("report").description))
    reply = bot.reply_embed("Your SideChat link is ready ✨", "Here's your private link.", "success")
    _assert_no_ica(_blob(reply))
    assert reply.author.name == "Commission Hero"
    assert reply.footer.text == "RBC SideChat Link Helper • Commission Hero"


def test_rbc_reports_off_copy_points_at_the_manager_channel():
    settings = load_settings(_rbc_env())
    from bot.sidechat import build_sidechat_service, sidechat_replies
    from bot.allowlist import AllowlistStore

    replies = sidechat_replies(
        report_button=False,
        contact_channel_id=RBC_CONTACT_CHANNEL,
    )
    for text in replies.values():
        assert "Report a problem" not in text
        assert f"<#{RBC_CONTACT_CHANNEL}>" in text
        _assert_no_ica(text)

    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, {"data": []})
        raise AssertionError("should not mint")

    service = build_sidechat_service(settings, AllowlistStore(""))
    service._client = _client(opener)
    outcome = service.lookup(
        discord_user_id="15",
        email="stranger@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "not_found"
    assert "Report a problem" not in outcome.reply
    assert f"<#{RBC_CONTACT_CHANNEL}>" in outcome.reply
    _assert_no_ica(outcome.reply)


def test_skip_allowlist_requires_a_live_active_contract():
    minted = []

    def opener_for(row):
        def opener(request, timeout=30):
            if request.get_method() == "GET" and "/creators?" in request.full_url:
                return _Response(200, {"data": [row]})
            if request.get_method() == "GET":
                return _Response(200, {"data": row})
            minted.append(request.full_url)
            return _Response(200, _link_payload())

        return opener

    live = _service(_client(opener_for(_live_row())), skip=True).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle=HANDLE,
    )
    assert live.kind == "found"
    assert live.link == LINK
    assert minted

    for status in ("ended", "cancelled", "declined", "expired"):
        minted.clear()
        row = _live_row(
            rosterStatus="ended",
            campaigns=[{"contractId": "ctr_old", "contractStatus": status}],
        )
        outcome = _service(_client(opener_for(row)), skip=True).lookup(
            discord_user_id="15",
            email="creator.one@example.com",
            handle=HANDLE,
        )
        assert outcome.kind == "ended", status
        assert minted == []
        assert "live SideShift contract" in outcome.reply

    minted.clear()
    invited = _live_row(
        rosterStatus="invited",
        campaigns=[{"contractId": "ctr_pending", "contractStatus": "pending"}],
    )
    pending = _service(_client(opener_for(invited)), skip=True).lookup(
        discord_user_id="16",
        email="creator.one@example.com",
        handle=HANDLE,
    )
    assert pending.kind == "ended"
    assert minted == []


def test_live_contract_state_reads_roster_and_campaign_status():
    assert live_contract_state(_live_row()) == "live"
    assert live_contract_state(_live_row(rosterStatus="ended", campaigns=[])) == "ended"
    assert live_contract_state({"id": CREATOR_ID, "email": "a@example.com"}) == "unknown"
    assert (
        live_contract_state(
            _live_row(
                rosterStatus="active",
                campaigns=[{"contractStatus": "cancelled"}],
            )
        )
        == "ended"
    )


def test_rbc_runtime_does_not_use_ica_clickup_list():
    settings = load_settings(_rbc_env(CLICKUP_API_TOKEN="pk_test_not_real"))
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert bot.reports.clickup_enabled is False
    assert SidechatView(include_report=False).children[0].custom_id == "sidechat:get"
    assert len(SidechatView(include_report=False).children) == 1
