"""Channel gating, panel, and ephemeral replies. Discord is mocked."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord

from bot.config import BOT_MODE_SIDECHAT, Settings
from bot.presentation import (
    SIDECHAT_AUTHOR,
    SIDECHAT_BANNER_FILENAME,
    SIDECHAT_BUTTON_ID,
    SIDECHAT_DESCRIPTION,
    SIDECHAT_FOOTER,
    SIDECHAT_POINTER,
    SIDECHAT_POINTER_DELETE_AFTER,
    SIDECHAT_REPORT_ID,
    sidechat_embed,
)
from bot.sidechat import SidechatOutcome
from bot.sidechat_app import SidechatBot
from bot.views import SidechatModal, SidechatView
from tests.helpers import EXAMPLE

LINK = "https://sideshift.example/connect/sidechat-one"
SIDECHAT_ID = 222333444555666777
OTHER_ID = 123


class FakeSidechat:
    def __init__(self, outcome=None):
        self.outcome = outcome or SidechatOutcome(
            kind="found",
            title="Your SideChat link is ready ✨",
            reply=f"Here's your SideChat connection link for **@creatorone** 🎉\n\n```\n{LINK}\n```",
            tone="success",
            link=LINK,
            handle="creatorone",
            display_handle="creatorone",
        )
        self.calls = []

    def lookup(self, *, discord_user_id, email, handle):
        self.calls.append((discord_user_id, email, handle))
        return self.outcome


class Response:
    def __init__(self):
        self.messages = []
        self.modals = []
        self.deferred = None
        self._done = False

    def is_done(self):
        return self._done

    async def send_message(self, **kwargs):
        self._done = True
        self.messages.append(kwargs)

    async def send_modal(self, modal):
        self._done = True
        self.modals.append(modal)

    async def defer(self, **kwargs):
        self._done = True
        self.deferred = kwargs


class Followup:
    def __init__(self):
        self.messages = []

    async def send(self, **kwargs):
        self.messages.append(kwargs)


class Interaction:
    def __init__(self, client, channel, user_id=15):
        self.client = client
        self.channel = channel
        self.channel_id = channel.id
        self.guild = object()
        self.user = SimpleNamespace(id=user_id, bot=False, mention=f"<@{user_id}>")
        self.response = Response()
        self.followup = Followup()


class Message:
    def __init__(self, channel, content="hello", author=None, message_type=None):
        self.channel = channel
        self.content = content
        self.author = author or SimpleNamespace(id=15, bot=False, mention="<@15>")
        self.type = message_type or discord.MessageType.default
        self.guild = object()
        self.mentions = []
        self.reference = None
        self.replies = []
        self.deleted = False
        self.delete_error = None

    async def reply(self, **kwargs):
        self.replies.append(kwargs)
        return self

    async def delete(self):
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted = True


class PanelMessage:
    def __init__(self, author, content="", view=None, components=None):
        self.author = author
        self.content = content
        self.pinned = False
        self.edits = []
        self.pin_calls = []
        self.pin_error = None
        self.components = components if components is not None else _rows(view)

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        if "content" in kwargs:
            self.content = kwargs["content"]
        if kwargs.get("view") is not None:
            self.components = _rows(kwargs["view"])

    async def pin(self, reason=None):
        if self.pin_error is not None:
            raise self.pin_error
        self.pinned = True
        self.pin_calls.append(reason)


def _rows(view):
    if view is None:
        return []
    return [SimpleNamespace(children=list(view.children))]


class PanelChannel:
    def __init__(self, channel_id, name, author):
        self.id = channel_id
        self.name = name
        self.parent_id = None
        self.author = author
        self.sent = []
        self._history = []
        self.guild = object()

    async def send(self, **kwargs):
        message = PanelMessage(self.author, content=kwargs.get("content", ""), view=kwargs.get("view"))
        message.kwargs = kwargs
        message.embed = kwargs.get("embed")
        self.sent.append(message)
        self._history.append(message)
        return message

    async def pins(self):
        return [message for message in self._history if message.pinned]

    def history(self, limit=200):
        async def _gen():
            for message in self._history[:limit]:
                yield message

        return _gen()


def _settings(**overrides):
    values = dict(
        discord_bot_token="test-discord-token",
        channel_id="",
        profitbuddy_api_key="",
        current_creators_path=str(EXAMPLE),
        bot_mode=BOT_MODE_SIDECHAT,
        sidechat_channel_id=str(SIDECHAT_ID),
        sideshift_api_key="sspk_live_test_key_not_real",
    )
    values.update(overrides)
    return Settings(**values)


def _bot(fake=None):
    fake = fake or FakeSidechat()
    bot = SidechatBot(_settings(), fake)
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    return bot, fake


def _channel(channel_id, name="sidechat-links"):
    return SimpleNamespace(id=channel_id, name=name, parent_id=None, guild=object())


def _run(coro):
    return asyncio.run(coro)


def test_panel_copy_buttons_and_branding():
    embed = sidechat_embed()
    assert embed.title == "💬 Get your SideChat connection link"
    assert embed.description == SIDECHAT_DESCRIPTION
    for step in ("1", "2", "3"):
        assert step in embed.description
    assert "Get my SideChat link" in embed.description
    assert "SideShift email and Instagram handle" in embed.description
    assert "30-day link" in embed.description
    assert "Report a problem" in embed.description
    assert embed.author.name == SIDECHAT_AUTHOR
    assert embed.footer.text == SIDECHAT_FOOTER
    assert embed.color.value == 0xF2B632
    view = SidechatView()
    assert view.timeout is None
    assert view.is_persistent()
    assert [child.custom_id for child in view.children] == [SIDECHAT_BUTTON_ID, SIDECHAT_REPORT_ID]
    assert view.children[0].label == "Get my SideChat link"
    assert view.children[0].style == discord.ButtonStyle.success
    assert view.children[1].label == "Report a problem"
    assert view.children[1].style == discord.ButtonStyle.secondary
    modal = SidechatModal()
    assert modal.email.label == "Email you use with SideShift"
    assert modal.handle.label == "Instagram handle (e.g. @yourhandle)"


def test_plain_messages_do_not_look_anyone_up():
    bot, fake = _bot()
    channel = _channel(SIDECHAT_ID)
    message = Message(channel, content="my email is creator.one@example.com @creatorone")
    _run(bot.on_message(message))
    assert fake.calls == []
    assert message.deleted is True
    assert message.replies[0]["delete_after"] == SIDECHAT_POINTER_DELETE_AFTER
    assert message.replies[0]["embed"].description == SIDECHAT_POINTER
    assert "creator.one@example.com" not in message.replies[0]["embed"].description


def test_sidechat_bot_ignores_other_channels_and_dms():
    bot, fake = _bot()
    other = Message(_channel(OTHER_ID, "general"), content="hello")
    direct = Message(_channel(SIDECHAT_ID), content="dm")
    direct.guild = None
    _run(bot.on_message(other))
    _run(bot.on_message(direct))
    assert other.replies == []
    assert direct.replies == []
    assert fake.calls == []
    assert bot.tree.get_command("sidechat-link") is not None
    assert bot.tree.get_command("affiliate-link") is None
    assert bot.tree.get_command("access") is None


def test_slash_command_and_modal_reply_ephemerally_only_in_the_sidechat_channel():
    bot, fake = _bot()
    command = bot.tree.get_command("sidechat-link")
    here = Interaction(bot, _channel(SIDECHAT_ID))
    _run(command.callback(here, "creator.one@example.com", "@creatorone"))
    assert fake.calls == [("15", "creator.one@example.com", "@creatorone")]
    assert here.response.deferred == {"ephemeral": True}
    sent = here.followup.messages[0]
    assert sent["ephemeral"] is True
    assert LINK in sent["embed"].description
    assert sent["embed"].author.name == SIDECHAT_AUTHOR
    assert sent["view"].children[0].url == LINK

    wrong = Interaction(bot, _channel(OTHER_ID, "general"))
    _run(command.callback(wrong, "creator.two@example.com", "other"))
    assert fake.calls == [("15", "creator.one@example.com", "@creatorone")]
    assert wrong.response.messages[0]["ephemeral"] is True
    assert LINK not in wrong.response.messages[0]["embed"].description

    button = Interaction(bot, _channel(SIDECHAT_ID))
    view = SidechatView()
    _run(view.children[0].callback(button))
    assert len(button.response.modals) == 1
    modal = button.response.modals[0]
    modal.email._value = "old.one@example.com"
    modal.handle._value = "https://instagram.com/creatorone/"
    submit = Interaction(bot, _channel(SIDECHAT_ID), user_id=15)
    _run(modal.on_submit(submit))
    assert fake.calls[-1] == ("15", "old.one@example.com", "https://instagram.com/creatorone/")
    assert submit.followup.messages[0]["ephemeral"] is True

    bare = Interaction(bot, _channel(SIDECHAT_ID))
    _run(command.callback(bare))
    assert len(bare.response.modals) == 1


def test_handle_missing_stays_ephemeral_and_points_to_report():
    fake = FakeSidechat(
        SidechatOutcome(
            kind="handle_missing",
            title="Handle not on your contract",
            reply="@ghost isn't listed as an active Instagram handle on your SideShift contract yet. If you recently switched or renamed your handle, tap 🛠️ **Report a problem** so the team can add it to your contract first.",
            tone="warning",
        )
    )
    bot, fake = _bot(fake)
    command = bot.tree.get_command("sidechat-link")
    missing = Interaction(bot, _channel(SIDECHAT_ID))
    _run(command.callback(missing, "creator.one@example.com", "@ghost"))
    body = missing.followup.messages[0]
    assert body["ephemeral"] is True
    assert "Report a problem" in body["embed"].description
    assert "view" not in body


def test_panel_is_edited_and_pinned_and_a_missing_pin_permission_is_tolerated():
    bot, _fake = _bot()
    channel = PanelChannel(SIDECHAT_ID, "sidechat-links", bot.user)
    _run(bot._install_sidechat_panel(channel))
    assert len(channel.sent) == 1
    panel = channel.sent[0]
    assert panel.kwargs["file"].filename == SIDECHAT_BANNER_FILENAME
    assert panel.embed.image.url == f"attachment://{SIDECHAT_BANNER_FILENAME}"
    assert panel.pinned is True
    assert panel.pin_calls == ["SideChat connection link"]
    assert any(child.custom_id == SIDECHAT_BUTTON_ID for child in panel.components[0].children)

    _run(bot._install_sidechat_panel(channel))
    assert len(channel.sent) == 1
    assert panel.edits
    assert panel.edits[-1]["attachments"][0].filename == SIDECHAT_BANNER_FILENAME

    fresh = PanelChannel(SIDECHAT_ID, "sidechat-links", bot.user)
    existing = PanelMessage(
        bot.user,
        content="old",
        components=[SimpleNamespace(children=[SimpleNamespace(custom_id=SIDECHAT_BUTTON_ID)])],
    )
    existing.pin_error = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden"),
        "Missing Permissions",
    )
    fresh._history.append(existing)
    _run(bot._install_sidechat_panel(fresh))
    assert fresh.sent == []
    assert existing.edits
    assert existing.pinned is False


def test_report_button_opens_the_shared_modal():
    bot, _fake = _bot()
    interaction = Interaction(bot, _channel(SIDECHAT_ID))
    view = SidechatView()
    _run(view.children[1].callback(interaction))
    assert len(interaction.response.modals) == 1
    assert interaction.response.modals[0].title == "Report a problem"
    assert bot.bot_display_name == "ICA SideChat Link Helper"
