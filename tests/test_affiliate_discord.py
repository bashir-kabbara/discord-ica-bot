"""Channel gating, panel, and ephemeral replies. Discord is mocked."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord

from bot.affiliate import AffiliateService, LookupResult
from bot.affiliate_app import AffiliateBot
from bot.allowlist import AllowlistStore
from bot.config import BOT_MODE_AFFILIATE, DEFAULT_AFFILIATE_CHANNEL_ID, Settings
from bot.discord_app import _is_welcome
from bot.presentation import (
    AFFILIATE_AUTHOR,
    AFFILIATE_BANNER_FILENAME,
    AFFILIATE_BUTTON_ID,
    AFFILIATE_LEGACY_MARKER,
    AFFILIATE_DESCRIPTION,
    AFFILIATE_FOOTER,
    AFFILIATE_POINTER,
    AFFILIATE_POINTER_DELETE_AFTER,
    WELCOME_CONTENT,
    affiliate_embed,
)
from bot.ratelimit import RateLimiter
from bot.views import AffiliateView
from tests.helpers import EXAMPLE

PERSONAL = "https://example.com/r/creator-one"
FALLBACK = "https://fallback.example/generic"
AFFILIATE_ID = int(DEFAULT_AFFILIATE_CHANNEL_ID)
PROFITBUDDY_ID = 123


class Script:
    def __init__(self, result=None):
        self.result = result if result is not None else LookupResult(kind="found", link=PERSONAL)
        self.calls = []

    @property
    def configured(self):
        return True

    def warn_if_unconfigured(self):
        return False

    def lookup(self, email):
        self.calls.append(email)
        return self.result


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
        self._pins = []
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
        bot_mode=BOT_MODE_AFFILIATE,
        affiliate_channel_id=str(AFFILIATE_ID),
    )
    values.update(overrides)
    return Settings(**values)


def _bot(script=None):
    script = script or Script()
    service = AffiliateService(
        AllowlistStore(str(EXAMPLE)),
        script,
        RateLimiter(max_actions=5, window_seconds=600),
    )
    bot = AffiliateBot(_settings(), service)
    bot._connection.user = SimpleNamespace(
        id=7,
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png"),
    )
    return bot, script


def _channel(channel_id, name):
    return SimpleNamespace(id=channel_id, name=name, parent_id=None, guild=object())


def _run(coro):
    return asyncio.run(coro)


def test_panel_copy_is_separate_from_the_profitbuddy_welcome():
    embed = affiliate_embed()
    assert "Get my affiliate link" in embed.description
    assert embed.description == AFFILIATE_DESCRIPTION
    for step in ("1", "2", "3"):
        assert step in embed.description
    assert "/affiliate-link" in embed.description
    assert any("private" in f.name.lower() for f in embed.fields)
    assert AFFILIATE_LEGACY_MARKER not in embed.description
    assert "private" in embed.description.lower()
    assert embed.author.name == AFFILIATE_AUTHOR
    assert embed.footer.text == AFFILIATE_FOOTER
    assert "ProfitBuddy" not in (embed.footer.text or "")
    view = AffiliateView()
    assert view.timeout is None
    assert view.is_persistent()
    assert view.children[0].label == "Get my affiliate link"
    assert view.children[0].custom_id == AFFILIATE_BUTTON_ID
    welcome = SimpleNamespace(content=WELCOME_CONTENT, components=[])
    panel = SimpleNamespace(
        content=AFFILIATE_LEGACY_MARKER,
        components=[SimpleNamespace(children=[SimpleNamespace(custom_id=AFFILIATE_BUTTON_ID)])],
    )
    assert _is_welcome(welcome)
    assert not _is_welcome(panel)


def test_plain_messages_in_the_affiliate_channel_do_not_run_profitbuddy():
    bot, script = _bot()
    channel = _channel(AFFILIATE_ID, "get-personal-affiliate-link")
    message = Message(channel, content="my link is creator.one@example.com https://example.com/secret")

    _run(bot.on_message(message))

    assert script.calls == []
    assert not hasattr(bot, "handler")
    assert not hasattr(bot, "assistant")
    assert message.deleted is True
    assert len(message.replies) == 1
    reply = message.replies[0]
    assert reply["delete_after"] == AFFILIATE_POINTER_DELETE_AFTER == 30
    assert reply["embed"].description == AFFILIATE_POINTER
    assert reply["embed"].author.name == AFFILIATE_AUTHOR
    assert reply["embed"].footer.text == AFFILIATE_FOOTER
    assert "http" not in reply["embed"].description
    assert "creator.one@example.com" not in reply["embed"].description
    assert "ProfitBuddy" not in reply["embed"].description


def test_a_missing_manage_messages_permission_is_ignored():
    bot, script = _bot()
    channel = _channel(999, "get-personal-affiliate-link")
    message = Message(channel, content="hello")
    message.delete_error = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden"),
        "Missing Permissions",
    )

    _run(bot.on_message(message))

    assert message.deleted is False
    assert message.replies
    assert script.calls == []


def test_affiliate_bot_ignores_every_channel_except_its_own():
    bot, script = _bot()
    profitbuddy = Message(
        _channel(PROFITBUDDY_ID, "profitbuddy-access-issues"),
        content="I can't log in. creator.one@example.com",
    )
    general = Message(_channel(8, "general"), content="hello")
    direct = Message(_channel(AFFILIATE_ID, "get-personal-affiliate-link"), content="dm")
    direct.guild = None

    _run(bot.on_message(profitbuddy))
    _run(bot.on_message(general))
    _run(bot.on_message(direct))

    assert profitbuddy.replies == []
    assert general.replies == []
    assert direct.replies == []
    assert script.calls == []
    assert bot.tree.get_command("access") is None
    assert bot.tree.get_command("recreate") is None
    assert bot.tree.get_command("remove") is None
    assert bot.tree.get_command("affiliate-link") is not None


def test_bot_messages_and_other_channels_are_ignored():
    bot, script = _bot()
    channel = _channel(AFFILIATE_ID, "get-personal-affiliate-link")
    own = Message(channel, author=SimpleNamespace(id=7, bot=True))
    _run(bot.on_message(own))
    assert own.replies == []
    assert script.calls == []


def test_slash_command_and_modal_reply_ephemerally_only_in_the_affiliate_channel():
    bot, script = _bot()
    command = bot.tree.get_command("affiliate-link")
    affiliate = Interaction(bot, _channel(AFFILIATE_ID, "renamed-for-id-match"))
    _run(command.callback(affiliate, "creator.one@example.com"))

    assert script.calls == ["creator.one@example.com"]
    assert affiliate.response.deferred == {"ephemeral": True}
    assert len(affiliate.followup.messages) == 1
    sent = affiliate.followup.messages[0]
    assert sent["ephemeral"] is True
    assert PERSONAL in sent["embed"].description
    assert FALLBACK not in sent["embed"].description
    assert sent["embed"].author.name == AFFILIATE_AUTHOR
    assert "ProfitBuddy" not in (sent["embed"].footer.text or "")

    wrong = Interaction(bot, _channel(PROFITBUDDY_ID, "profitbuddy-access-issues"))
    _run(command.callback(wrong, "creator.two@example.com"))
    assert script.calls == ["creator.one@example.com"]
    assert wrong.response.messages[0]["ephemeral"] is True
    assert "get-personal-affiliate-link" in wrong.response.messages[0]["embed"].description
    assert PERSONAL not in wrong.response.messages[0]["embed"].description

    button = Interaction(bot, _channel(AFFILIATE_ID, "get-personal-affiliate-link"))
    view = AffiliateView()
    _run(view.children[0].callback(button))
    assert len(button.response.modals) == 1
    assert script.calls == ["creator.one@example.com"]
    modal = button.response.modals[0]
    modal.email._value = "old.one@example.com"
    submit = Interaction(bot, _channel(AFFILIATE_ID, "get-personal-affiliate-link"), user_id=15)
    _run(modal.on_submit(submit))
    assert script.calls == ["creator.one@example.com", "creator.one@example.com"]
    assert submit.followup.messages[0]["ephemeral"] is True
    assert PERSONAL in submit.followup.messages[0]["embed"].description

    bare = Interaction(bot, _channel(AFFILIATE_ID, "get-personal-affiliate-link"))
    _run(command.callback(bare))
    assert len(bare.response.modals) == 1
    assert len(script.calls) == 2


def test_not_found_and_errors_stay_ephemeral_and_omit_fallback_links():
    script = Script(LookupResult(kind="not_found", link=FALLBACK))
    bot, script = _bot(script=script)
    command = bot.tree.get_command("affiliate-link")
    missing = Interaction(bot, _channel(AFFILIATE_ID, "get-personal-affiliate-link"))
    _run(command.callback(missing, "stranger@example.com"))
    assert script.calls == []
    body = missing.followup.messages[0]
    assert body["ephemeral"] is True
    assert "couldn't find an active creator" in body["embed"].description
    assert FALLBACK not in body["embed"].description

    script.result = LookupResult(kind="error")
    failed = Interaction(bot, _channel(AFFILIATE_ID, "get-personal-affiliate-link"))
    _run(command.callback(failed, "creator.one@example.com"))
    assert "try again in a few minutes" in failed.followup.messages[0]["embed"].description.lower()
    assert FALLBACK not in failed.followup.messages[0]["embed"].description
    assert failed.followup.messages[0]["ephemeral"] is True


def test_panel_is_edited_and_pinned_and_a_missing_pin_permission_is_tolerated():
    bot, _script = _bot()
    channel = PanelChannel(AFFILIATE_ID, "get-personal-affiliate-link", bot.user)
    _run(bot._install_affiliate_panel(channel))
    assert len(channel.sent) == 1
    panel = channel.sent[0]
    assert not panel.content
    assert "aff" not in (panel.content or "")
    assert panel.kwargs["file"].filename == AFFILIATE_BANNER_FILENAME
    assert panel.embed.image.url == f"attachment://{AFFILIATE_BANNER_FILENAME}"
    assert panel.pinned is True
    assert panel.pin_calls == ["Personal affiliate link"]
    assert any(child.custom_id == AFFILIATE_BUTTON_ID for child in panel.components[0].children)

    _run(bot._install_affiliate_panel(channel))
    assert len(channel.sent) == 1
    assert panel.edits
    assert panel.edits[-1]["content"] is None
    assert panel.edits[-1]["attachments"][0].filename == AFFILIATE_BANNER_FILENAME

    fresh = PanelChannel(AFFILIATE_ID, "get-personal-affiliate-link", bot.user)
    existing = PanelMessage(
        bot.user,
        content="old",
        components=[SimpleNamespace(children=[SimpleNamespace(custom_id=AFFILIATE_BUTTON_ID)])],
    )
    existing.pin_error = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden"),
        "Missing Permissions",
    )
    fresh._history.append(existing)
    _run(bot._install_affiliate_panel(fresh))
    assert fresh.sent == []
    assert existing.edits
    assert existing.pinned is False


def test_channel_id_is_used_before_the_name():
    bot, _script = _bot()
    found = SimpleNamespace(id=AFFILIATE_ID, name="some-other-name", send=lambda **kwargs: None)

    def get_channel(channel_id):
        if int(channel_id) == AFFILIATE_ID:
            return found
        return None

    async def fetch_channel(channel_id):
        raise AssertionError("fetch should not run when the id is cached")

    bot.get_channel = get_channel
    bot.fetch_channel = fetch_channel
    channel = _run(bot.resolve_affiliate_channel())
    assert channel is found
    assert bot._resolved_affiliate_channel_id == str(AFFILIATE_ID)


def test_missing_channel_id_falls_back_to_the_name_in_the_ica_guild():
    bot, _script = _bot()

    def get_channel(channel_id):
        return None

    async def fetch_channel(channel_id):
        raise discord.HTTPException(SimpleNamespace(status=404, reason="Not Found"), "Unknown Channel")

    bot.get_channel = get_channel
    bot.fetch_channel = fetch_channel
    named = SimpleNamespace(id=99, name="get-personal-affiliate-link", send=object())
    other = SimpleNamespace(
        id=1,
        text_channels=[SimpleNamespace(id=10, name="profitbuddy-access-issues")],
    )
    ica = SimpleNamespace(id=int("1577755767942029432"), text_channels=[named])
    bot._connection._guilds[other.id] = other
    bot._connection._guilds[ica.id] = ica

    channel = _run(bot.resolve_affiliate_channel())
    assert channel is named
    assert bot._resolved_affiliate_channel_id == "99"
