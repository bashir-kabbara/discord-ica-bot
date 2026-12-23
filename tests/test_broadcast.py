"""ICA Broadcast Bot. Discord is mocked. Existing modes are not started."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import discord
import pytest

from bot.affiliate_app import build_affiliate_intents
from bot.broadcast import (
    BROADCAST_AMBER,
    BROADCAST_AUTHOR,
    BROADCAST_FOOTER,
    BROADCAST_GOLD,
    MEMBER_LIST_INTENT,
    DeliveryFailure,
    FilePayload,
    MemberRecord,
    Recipient,
    RecipientPlan,
    allowed_to_dm,
    audience_sentence,
    compose_broadcast_embeds,
    compose_preview_embeds,
    plan_outbound_messages,
    compose_report_embed,
    deliver_private_preview,
    enforce_test_recipients,
    exclusion_reason,
    estimate_send_seconds,
    explicit_parameter,
    failure_reason,
    format_eta,
    greeting_line,
    file_batches,
    is_allowed_poster,
    member_list_is_complete,
    message_jump_url,
    plan_recipients,
    rate_limit_wait,
    read_attachments,
    safe_filename,
    send_with_retries,
    should_preview,
    BROADCAST_DM_FOOTER,
    OPTIN_DM_CLOSED,
    can_manage_broadcast,
    message_mentions_everyone,
    optin_panel_embed,
)
from bot.broadcast_app import (
    BROADCAST_BOT_PERMISSIONS,
    BROADCAST_OAUTH_SCOPES,
    BroadcastBot,
    BroadcastOptInView,
    BroadcastPreviewView,
    build_broadcast_intents,
)
from bot.broadcast_store import BroadcastLog, OptInStore, PendingBroadcasts
from bot.config import BOT_MODE_BROADCAST, Settings, load_settings
from bot.discord_app import build_intents

GUILD = "1577755767942029432"
CHANNEL = "1583525192737751242"
POSTER = "1481074752406814810"
LUKE = "1579574759614845080"
CREATOR_MANAGER = "1579886919616041061"
CONTENT_MANAGER = "1582439061954498640"
LOOM = "Watch the breakdown https://www.loom.com/share/abc123"


def _settings(tmp_path, **overrides):
    values = dict(
        discord_bot_token="test-discord-token",
        channel_id="",
        profitbuddy_api_key="",
        current_creators_path="",
        bot_mode=BOT_MODE_BROADCAST,
        guild_id=GUILD,
        broadcast_channel_id=CHANNEL,
        broadcast_guild_id=GUILD,
        broadcast_poster_ids=(POSTER,),
        broadcast_test_mode=True,
        broadcast_test_recipient_ids=(POSTER,),
        broadcast_excluded_role_ids=(CREATOR_MANAGER, CONTENT_MANAGER),
        broadcast_dm_delay_seconds=0,
        broadcast_dm_jitter_seconds=0,
        broadcast_batch_size=0,
        broadcast_batch_pause_seconds=0,
        broadcast_batch_jitter_seconds=0,
        broadcast_log_path=str(tmp_path / "broadcast_log.jsonl"),
        broadcast_pending_path=str(tmp_path / "broadcast_pending.json"),
        broadcast_optins_path=str(tmp_path / "broadcast_optins.json"),
    )
    values.update(overrides)
    return Settings(**values)


class Response:
    def __init__(self):
        self.messages = []
        self.edits = []
        self.deferred = None
        self._done = False

    def is_done(self):
        return self._done

    async def send_message(self, **kwargs):
        self._done = True
        self.messages.append(kwargs)

    async def defer(self, **kwargs):
        self._done = True
        self.deferred = kwargs

    async def edit_message(self, **kwargs):
        self._done = True
        self.edits.append(kwargs)


class Followup:
    def __init__(self):
        self.messages = []

    async def send(self, **kwargs):
        self.messages.append(kwargs)


class PreviewMessage:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class Author:
    def __init__(self, user_id, *, bot=False, name="Bachir", username="scalingpartner_86538"):
        self.id = int(user_id)
        self.bot = bot
        self.display_name = name
        self.name = username
        self.sent = []
        self.dm_error = None

    async def send(self, **kwargs):
        if self.dm_error is not None:
            raise self.dm_error
        self.sent.append(kwargs)
        return SimpleNamespace(id=4242, channel=SimpleNamespace(id=5151))


class Attachment:
    def __init__(self, filename, data, size=None, content_type=""):
        self.filename = filename
        self.size = len(data) if size is None else size
        self.data = data
        self.content_type = content_type

    async def read(self):
        return self.data


class SourceMessage:
    def __init__(
        self,
        author,
        content=LOOM,
        *,
        channel_id=CHANNEL,
        message_id=999,
        attachments=(),
        guild=True,
        message_type=None,
    ):
        self.id = message_id
        self.author = author
        self.content = content
        self.attachments = list(attachments)
        self.channel = SimpleNamespace(id=int(channel_id))
        self.guild = SimpleNamespace(id=int(GUILD)) if guild else None
        self.type = discord.MessageType.default if message_type is None else message_type
        self.replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(kwargs)
        return SimpleNamespace(id=1, channel=self.channel)


class Interaction:
    def __init__(self, user_id, *, guild=None):
        self.user = SimpleNamespace(id=int(user_id), bot=False, name="someone", display_name="Someone", sent=[])

        async def send(**kwargs):
            self.user.sent.append(kwargs)
            return SimpleNamespace(id=2)

        self.user.send = send
        self.response = Response()
        self.followup = Followup()
        self.guild = guild
        self.channel = None
        self.message = PreviewMessage()


class DmUser:
    def __init__(self, user_id, name, username, send=None):
        self.id = int(user_id)
        self.display_name = name
        self.name = username
        self.sent = []
        self._send = send

    async def send(self, **kwargs):
        if self._send is not None:
            return await self._send(self, **kwargs)
        self.sent.append(kwargs)
        return SimpleNamespace(id=1)


def _bot(tmp_path, **overrides):
    bot = BroadcastBot(_settings(tmp_path, **overrides))
    bot.get_user = lambda user_id: None

    async def fetch_user(user_id):
        raise AssertionError(f"unexpected fetch_user {user_id}")

    async def fetch_channel(channel_id):
        raise AssertionError(f"unexpected fetch_channel {channel_id}")

    async def fetch_guild(guild_id):
        raise AssertionError(f"unexpected fetch_guild {guild_id}")

    def get_guild(guild_id):
        raise AssertionError(f"unexpected guild {guild_id}")

    bot.fetch_user = fetch_user
    bot.fetch_channel = fetch_channel
    bot.fetch_guild = fetch_guild
    bot.get_guild = get_guild
    bot.get_channel = lambda channel_id: None
    bot.shuffle = lambda items: None
    bot.uniform = lambda _low, _high: 0.0
    return bot


def _texts(interaction: Interaction) -> str:
    chunks = []
    buckets = [interaction.response.messages, interaction.followup.messages]
    sent = getattr(interaction.user, "sent", None)
    if sent:
        buckets.append(sent)
    for bucket in buckets:
        for item in bucket:
            embed = item.get("embed")
            if embed is not None:
                chunks.append(embed.description or "")
                chunks.extend(field.value or "" for field in embed.fields)
            if item.get("content"):
                chunks.append(str(item["content"]))
    return "\n".join(chunks)


def _records(path) -> list[dict]:
    text = open(path, encoding="utf-8").read()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _forbidden():
    response = SimpleNamespace(status=403, reason="Forbidden", headers={})
    return discord.Forbidden(response, {"code": 50007, "message": "Cannot send messages to this user"})


def _role(role_id, *, bot_managed=False):
    role = SimpleNamespace(id=int(role_id))
    role.is_bot_managed = lambda: bot_managed
    return role


def _member(user_id, name, username, *, roles=(), bot=False):
    return SimpleNamespace(
        id=int(user_id),
        display_name=name,
        name=username,
        roles=list(roles),
        bot=bot,
    )


def test_poster_authorization_is_config_and_ignores_bots():
    posters = (POSTER, LUKE)
    assert is_allowed_poster(POSTER, posters, is_bot=False)
    assert is_allowed_poster(LUKE, posters, is_bot=False)
    assert not is_allowed_poster("5", posters, is_bot=False)
    assert not is_allowed_poster(POSTER, posters, is_bot=True)
    assert should_preview(
        is_bot=False,
        author_id=POSTER,
        channel_id=CHANNEL,
        configured_channel_id=CHANNEL,
        poster_ids=(POSTER,),
        is_regular_message=True,
        has_body=True,
        already_handled=False,
        is_dm=False,
    )
    assert not should_preview(
        is_bot=False,
        author_id=LUKE,
        channel_id=CHANNEL,
        configured_channel_id=CHANNEL,
        poster_ids=(POSTER,),
        is_regular_message=True,
        has_body=True,
        already_handled=False,
        is_dm=False,
    )


def test_test_mode_never_adds_guild_members_and_live_mode_skips_managing_roles():
    owner = MemberRecord(POSTER, "Bachir", "scalingpartner_86538", False, frozenset(), False)
    luke = MemberRecord(LUKE, "Luke", "luke", False, frozenset({CREATOR_MANAGER}), False)
    admin = MemberRecord("3", "Ada", "ada", False, frozenset({CONTENT_MANAGER}), False)
    bot = MemberRecord("4", "Botty", "botty", True, frozenset(), False)
    bot_role = MemberRecord("5", "Pat", "pat", False, frozenset({"50"}), True)
    creator = MemberRecord("6", "Casey", "casey", False, frozenset({"111"}), False)
    owner_promoted = MemberRecord(POSTER, "Bachir", "scalingpartner_86538", False, frozenset({CREATOR_MANAGER}), False)
    members = [owner, luke, admin, bot, bot_role, creator]

    assert exclusion_reason(owner, (CREATOR_MANAGER, CONTENT_MANAGER)) is None
    assert exclusion_reason(luke, (CREATOR_MANAGER, CONTENT_MANAGER)) == "managing_role"
    assert exclusion_reason(admin, (CREATOR_MANAGER, CONTENT_MANAGER)) == "managing_role"
    assert exclusion_reason(bot, ()) == "bot"
    assert exclusion_reason(bot_role, ()) == "bot_role"
    assert exclusion_reason(owner_promoted, (CREATOR_MANAGER,)) == "managing_role"

    live = plan_recipients(
        test_mode=False,
        test_recipient_ids=(POSTER,),
        members=members,
        excluded_role_ids=(CREATOR_MANAGER, CONTENT_MANAGER),
        opted_in_ids=(POSTER, LUKE, "3", "4", "5", "6"),
        exclude_user_ids=(POSTER,),
    )
    assert [item.user_id for item in live.recipients] == ["6"]
    not_opted = plan_recipients(
        test_mode=False,
        test_recipient_ids=(POSTER,),
        members=members,
        excluded_role_ids=(CREATOR_MANAGER, CONTENT_MANAGER),
        opted_in_ids=(),
        exclude_user_ids=(POSTER,),
    )
    assert not_opted.recipients == ()

    test_plan = plan_recipients(
        test_mode=True,
        test_recipient_ids=(POSTER,),
        members=members,
        excluded_role_ids=(),
    )
    assert [item.user_id for item in test_plan.recipients] == [POSTER]
    poisoned = enforce_test_recipients(
        RecipientPlan(
            "live",
            (Recipient(POSTER, "Bachir", "scalingpartner_86538"), Recipient("999", "Stranger", "stranger")),
        ),
        test_mode=True,
        test_recipient_ids=(POSTER,),
    )
    assert [item.user_id for item in poisoned.recipients] == [POSTER]
    assert allowed_to_dm("999", test_mode=True, test_recipient_ids=(POSTER,)) is False
    assert allowed_to_dm(POSTER, test_mode=True, test_recipient_ids=(POSTER,)) is True
    assert allowed_to_dm("6", test_mode=False, test_recipient_ids=(), opted_in_ids=("6",), poster_id=POSTER) is True
    assert allowed_to_dm("7", test_mode=False, test_recipient_ids=(), opted_in_ids=("6",), poster_id=POSTER) is False
    assert allowed_to_dm(POSTER, test_mode=False, test_recipient_ids=(), opted_in_ids=(POSTER,), poster_id=POSTER) is False
    assert allowed_to_dm("6", test_mode=False, test_recipient_ids=()) is False
    assert member_list_is_complete(2, 2)
    assert not member_list_is_complete(1, 2)
    assert not member_list_is_complete(0, None)


def test_content_embed_keeps_links_attachments_and_the_jump_url():
    jump = message_jump_url(GUILD, CHANNEL, 999)
    image = FilePayload("image.png", b"png-bytes", "image/png")
    video = FilePayload("walkthrough.mp4", b"mp4", "video/mp4")
    photo = FilePayload("photo.jpg", b"jpg", "image/jpeg")
    embeds = compose_broadcast_embeds(
        text=LOOM,
        jump_url=jump,
        payloads=[image, video, photo],
        problems=["raw.mov was too large to re-upload"],
        avatar_url="https://cdn.example/avatar.png",
    )
    embed = embeds[0]
    assert "https://www.loom.com/share/abc123" in embed.description
    assert jump in embed.fields[0].value
    assert embed.url == jump
    assert embed.image.url == "attachment://image.png"
    assert embeds[1].image.url == "attachment://photo.jpg"
    notes = "\n".join(field.value for field in embed.fields)
    assert "raw.mov was too large to re-upload" in notes
    assert "image.png" not in notes
    assert "walkthrough.mp4" not in notes
    assert "photo.jpg" not in notes
    assert embed.author.name == BROADCAST_AUTHOR == "ICA Broadcast Bot"
    assert embed.footer.text == BROADCAST_FOOTER
    assert embed.color.value == BROADCAST_GOLD
    assert embed.thumbnail.url == "https://cdn.example/avatar.png"
    hidden = compose_preview_embeds(
        test_mode=True,
        recipients=(Recipient(POSTER, "Bachir", "scalingpartner_86538"),),
        expanded=False,
    )[0]
    assert "TEST MODE" in hidden.description
    assert "Will be sent to 1 creator." in hidden.description
    assert POSTER not in hidden.description
    assert "Bachir" not in hidden.description
    shown = compose_preview_embeds(
        test_mode=True,
        recipients=(Recipient(POSTER, "Bachir", "scalingpartner_86538"),),
        expanded=True,
    )[0]
    assert "Bachir (@scalingpartner_86538)" in shown.description
    assert POSTER not in shown.description
    live_preview = compose_preview_embeds(test_mode=False, recipients=(), expanded=False)[0]
    assert "TEST MODE" not in live_preview.description
    assert live_preview.description.count("Will be sent to 0 opted-in creators.") == 1
    assert "Nobody has opted in to DM alerts." in live_preview.description
    crowd = tuple(Recipient(str(9000 + index), f"Creator {index}", f"user{index}") for index in range(5))
    pages = compose_preview_embeds(test_mode=False, recipients=crowd, expanded=True, description_limit=180)
    assert len(pages) > 1
    listed = "\n".join(page.description or "" for page in pages)
    assert "Will be sent to 5 opted-in creators." in pages[0].description
    assert "Creator 0 (@user0)" in listed
    assert "9000" not in listed
    assert audience_sentence(87) == "Will be sent to 87 creators."
    assert audience_sentence(87, opted_in=True) == "Will be sent to 87 opted-in creators."
    assert audience_sentence(1, opted_in=True) == "Will be sent to 1 opted-in creator."
    assert hidden.color.value == BROADCAST_GOLD
    assert not pages[1].footer.text
    branded = compose_preview_embeds(
        test_mode=True,
        recipients=(Recipient(POSTER, "Bachir", "scalingpartner_86538"),),
        avatar_url="https://cdn.example/avatar.png",
        banner_filename="broadcast_banner.jpg",
    )[0]
    assert branded.image.url == "attachment://broadcast_banner.jpg"
    assert branded.author.name == "ICA Broadcast Bot"
    assert branded.author.icon_url == "https://cdn.example/avatar.png"
    assert branded.thumbnail.url == "https://cdn.example/avatar.png"
    assert branded.footer.text == BROADCAST_FOOTER
    bare = plan_outbound_messages(
        prefix_embeds=[],
        text=LOOM,
        jump_url=jump,
        payloads=[video],
        banner=FilePayload("broadcast_banner.jpg", b"banner", "image/jpeg"),
        banner_place="content",
    )
    assert bare[0].embeds[0].image.url == "attachment://broadcast_banner.jpg"
    assert [item.filename for item in bare[0].payloads] == ["broadcast_banner.jpg", "walkthrough.mp4"]
    preview_embeds = compose_preview_embeds(
        test_mode=True,
        recipients=(Recipient(POSTER, "Bachir", "scalingpartner_86538"),),
    )
    with_post = plan_outbound_messages(
        prefix_embeds=preview_embeds,
        text=LOOM,
        jump_url=jump,
        payloads=[image, video],
        banner=FilePayload("broadcast_banner.jpg", b"banner", "image/jpeg"),
        banner_place="prefix",
    )
    assert with_post[0].embeds[0].image.url == "attachment://broadcast_banner.jpg"
    assert with_post[0].embeds[1].image.url == "attachment://image.png"
    assert [item.filename for item in with_post[0].payloads] == [
        "broadcast_banner.jpg",
        "image.png",
        "walkthrough.mp4",
    ]
    assert with_post[0].embeds[0].footer.text == BROADCAST_FOOTER
    assert not with_post[0].embeds[1].footer.text
    crowded = plan_outbound_messages(
        prefix_embeds=[],
        text="hello",
        jump_url=jump,
        payloads=[FilePayload(f"file-{index}.txt", b"x") for index in range(11)],
        banner=FilePayload("broadcast_banner.jpg", b"banner", "image/jpeg"),
        banner_place="content",
    )
    assert len(crowded[0].payloads) == 10
    assert crowded[0].payloads[0].filename == "broadcast_banner.jpg"
    assert len(crowded[1].payloads) == 2
    report = compose_report_embed(
        test_mode=True,
        delivered=1,
        recipient_count=2,
        failed=[DeliveryFailure("42", "Casey", "casey", "DMs closed (error 50007)")],
        avatar_url="https://cdn.example/avatar.png",
    )
    assert "TEST MODE" in report.description
    assert "Casey (@casey): DMs closed (error 50007)" in report.fields[0].value
    assert report.author.name == "ICA Broadcast Bot"
    assert report.author.icon_url == "https://cdn.example/avatar.png"
    assert report.thumbnail.url == "https://cdn.example/avatar.png"
    assert report.footer.text == BROADCAST_FOOTER
    assert report.color.value == BROADCAST_AMBER


def test_failure_reasons_and_rate_limit_retry():
    forbidden = _forbidden()
    assert failure_reason(forbidden) == "DMs closed (error 50007)"
    limited = discord.RateLimited(0.4)
    assert failure_reason(limited) == "rate limited (429)"
    response = SimpleNamespace(status=429, reason="Too Many Requests", headers={"Retry-After": "2"})
    http_limited = discord.HTTPException(response, {"message": "slow down", "code": 0})
    assert rate_limit_wait(http_limited) == 2
    assert rate_limit_wait(limited) == 0.4
    assert rate_limit_wait(forbidden) is None

    calls = {"n": 0}
    slept = []

    async def send():
        calls["n"] += 1
        if calls["n"] == 1:
            raise discord.RateLimited(0.4)
        return "ok"

    async def sleep(seconds):
        slept.append(seconds)

    result = asyncio.run(send_with_retries(send, sleep=sleep, max_attempts=3))
    assert result == "ok"
    assert calls["n"] == 2
    assert slept == [0.4]

    async def always():
        raise discord.RateLimited(0.1)

    with pytest.raises(discord.RateLimited):
        asyncio.run(send_with_retries(always, sleep=sleep, max_attempts=2))


def test_attachment_bytes_are_rebuilt_per_send_and_paths_are_stripped():
    assert safe_filename("../../etc/passwd", 1) == "passwd"
    assert safe_filename("", 2) == "attachment-2"
    assert len(file_batches([FilePayload(str(i), b"x") for i in range(11)])) == 2

    class Good:
        filename = "clip.mp4"
        size = 3

        async def read(self):
            return b"mp4"

    class Broken:
        filename = "notes.txt"
        size = 1

        async def read(self):
            raise OSError("gone")

    class Huge:
        filename = "raw.mov"
        size = 26 * 1024 * 1024

        async def read(self):
            raise AssertionError("too large to read")

    payloads, lines = asyncio.run(read_attachments([Good(), Broken(), Huge()]))
    assert payloads == [FilePayload("clip.mp4", b"mp4")]
    assert lines == ["notes.txt could not be copied", "raw.mov was too large to re-upload"]
    assert "clip.mp4" not in "\n".join(lines)

    class Image:
        filename = "image.png"
        size = 4
        content_type = "image/png"

        async def read(self):
            return b"png1"

    class SameName:
        filename = "image.png"
        size = 4
        content_type = "image/png"

        async def read(self):
            return b"png2"

    images, image_notes = asyncio.run(read_attachments([Image(), SameName()]))
    assert [item.filename for item in images] == ["image.png", "image-2.png"]
    assert image_notes == []
    packed = plan_outbound_messages(
        prefix_embeds=[],
        text="hello",
        jump_url="https://discord.com/channels/1/2/3",
        payloads=[FilePayload(f"file-{index}.txt", b"x") for index in range(11)],
    )
    assert len(packed) == 2
    assert len(packed[0].payloads) == 10
    assert len(packed[1].payloads) == 1


def test_private_reply_is_used_only_when_it_is_actually_private():
    async def exercise():
        author = Author(POSTER)
        message = SourceMessage(author)

        async def public_reply(content=None, **kwargs):
            message.replies.append(kwargs)
            return SimpleNamespace(id=1, channel=message.channel)

        message.reply = public_reply
        assert explicit_parameter(message.reply, "ephemeral") is False
        sent = await deliver_private_preview(message, content="preview")
        assert sent.id == 4242
        assert author.sent[0]["content"] == "preview"
        assert message.replies == []

        private = SourceMessage(Author(POSTER))

        async def private_reply(content=None, *, ephemeral=False, **kwargs):
            private.replies.append({"ephemeral": ephemeral, **kwargs})
            return SimpleNamespace(id=9, channel=SimpleNamespace(id=8))

        private.reply = private_reply
        sent = await deliver_private_preview(private, content="preview")
        assert sent.id == 9
        assert private.replies[0]["ephemeral"] is True
        assert private.author.sent == []

    asyncio.run(exercise())


def test_pending_claim_is_durable_and_restart_does_not_resume(tmp_path):
    path = tmp_path / "pending.json"
    store = PendingBroadcasts(str(path))
    assert store.create(message_id="999", channel_id=CHANNEL, guild_id=GUILD, poster_id=POSTER)
    assert store.create(message_id="999", channel_id=CHANNEL, guild_id=GUILD, poster_id=POSTER) is False
    assert store.claim_send("999", LUKE) == "wrong_user"
    assert store.get("999")["status"] == "pending"
    assert store.claim_send("999", POSTER) == "ok"
    reloaded = PendingBroadcasts(str(path))
    assert reloaded.get("999")["status"] == "sending"
    assert reloaded.claim_send("999", POSTER) == "already"
    recovered = reloaded.recover_on_startup()
    assert recovered[0]["status"] == "interrupted"
    assert PendingBroadcasts(str(path)).get("999")["status"] == "interrupted"

    orphan = PendingBroadcasts(str(tmp_path / "orphan.json"))
    orphan.create(message_id="7", channel_id=CHANNEL, guild_id=GUILD, poster_id=POSTER)
    cancelled = orphan.recover_on_startup()
    assert cancelled[0]["status"] == "cancelled"
    assert orphan.cancel("7", POSTER) == "cancelled"


def test_only_an_allowed_human_in_the_source_channel_gets_a_preview(tmp_path):
    bot = _bot(tmp_path)
    poster = Author(POSTER)
    message = SourceMessage(poster, attachments=[Attachment("clip.mp4", b"mp4")])

    async def run():
        await bot.on_message(message)
        await bot.on_message(message)
        stranger = SourceMessage(Author(LUKE, name="Luke", username="luke"), message_id=1000)
        await bot.on_message(stranger)
        bot_author = SourceMessage(Author(POSTER, bot=True), message_id=1001)
        await bot.on_message(bot_author)
        other_channel = SourceMessage(Author(POSTER), message_id=1002, channel_id="1")
        await bot.on_message(other_channel)
        dm = SourceMessage(Author(POSTER), message_id=1003, guild=False)
        await bot.on_message(dm)

    asyncio.run(run())
    assert len(poster.sent) == 1
    preview, content = poster.sent[0]["embeds"]
    view = poster.sent[0]["view"]
    assert "TEST MODE" in preview.description
    assert "Will be sent to 1 creator." in preview.description
    assert POSTER not in preview.description
    assert "https://www.loom.com/share/abc123" in content.description
    jump = message_jump_url(GUILD, CHANNEL, 999)
    assert jump in content.fields[0].value
    assert all(field.name != "Attachments" for field in content.fields)
    names = [item.filename for item in poster.sent[0]["files"]]
    assert names[0] == "broadcast_banner.jpg"
    assert "clip.mp4" in names
    video = next(item for item in poster.sent[0]["files"] if item.filename == "clip.mp4")
    video.fp.seek(0)
    assert video.fp.read() == b"mp4"
    assert preview.image.url == "attachment://broadcast_banner.jpg"
    assert preview.author.name == "ICA Broadcast Bot"
    assert preview.footer.text == BROADCAST_FOOTER
    assert preview.color.value == BROADCAST_GOLD
    assert not content.footer.text
    assert [child.item.label for child in view.children] == ["Send", "Cancel", "Show recipients"]
    assert [child.custom_id for child in view.children] == ["bc:send:999", "bc:cancel:999", "bc:people:999"]
    assert message.replies == []
    assert BroadcastPreviewView("999").timeout is None


def test_cancel_discards_and_a_second_send_does_not_deliver(tmp_path):
    bot = _bot(tmp_path)
    poster = Author(POSTER)
    message = SourceMessage(poster)

    async def run():
        await bot.on_message(message)
        wrong = Interaction(LUKE)
        await bot.confirm_broadcast(wrong, message.id)
        cancel = Interaction(POSTER)
        await bot.cancel_broadcast(cancel, message.id)
        again = Interaction(POSTER)
        await bot.confirm_broadcast(again, message.id)
        return wrong, cancel, again

    wrong, cancel, again = asyncio.run(run())
    assert "Only the person who posted this" in _texts(wrong)
    assert "Nothing was sent" in _texts(cancel)
    assert "already" in _texts(again).lower() or "cancelled" in _texts(again).lower()
    records = _records(bot.log.path)
    assert records[-1]["cancelled"] is True
    assert records[-1]["poster_id"] == POSTER
    assert records[-1]["message_id"] == "999"
    assert records[-1]["delivered"] == 0
    assert records[-1]["mode"] == "test"
    assert bot.pending.get("999")["status"] == "cancelled"


def test_double_send_delivers_once(tmp_path):
    bot = _bot(tmp_path, broadcast_test_recipient_ids=("42",))
    poster = Author(POSTER)
    message = SourceMessage(poster, message_id=50)
    calls = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def send(user, **kwargs):
        calls.append(kwargs)
        started.set()
        await release.wait()
        return SimpleNamespace(id=1)

    user = DmUser(42, "Casey", "casey", send=send)

    async def fetch_user(user_id):
        assert str(user_id) == "42"
        return user

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(message)
        first = Interaction(POSTER)
        second = Interaction(POSTER)
        task = asyncio.create_task(bot.confirm_broadcast(first, message.id))
        await started.wait()
        other = asyncio.create_task(bot.confirm_broadcast(second, message.id))
        await asyncio.sleep(0)
        release.set()
        await task
        await other
        return first, second

    first, second = asyncio.run(run())
    assert len(calls) == 1
    assert "https://www.loom.com/share/abc123" in calls[0]["embeds"][0].description
    assert message_jump_url(GUILD, CHANNEL, 50) in calls[0]["embeds"][0].fields[0].value
    assert "already" in _texts(second).lower()
    assert bot.pending.get("50")["status"] == "sent"
    assert "TEST MODE" in _texts(first)


def test_send_reuploads_attachments_and_links_back(tmp_path):
    bot = _bot(tmp_path, broadcast_test_recipient_ids=("42",))
    attachment = Attachment("walkthrough.mp4", b"video-bytes")
    poster = Author(POSTER)
    message = SourceMessage(poster, attachments=[attachment], message_id=77)
    sent = []

    async def fetch_user(user_id):
        assert str(user_id) == "42"

        async def send(user, **kwargs):
            sent.append(kwargs)
            return SimpleNamespace(id=1)

        return DmUser(42, "Casey", "casey", send=send)

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(message)
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, message.id)
        return interaction

    interaction = asyncio.run(run())
    assert len(sent) == 1
    embed = sent[0]["embeds"][0]
    jump = message_jump_url(GUILD, CHANNEL, 77)
    assert "https://www.loom.com/share/abc123" in embed.description
    assert jump in embed.fields[0].value
    assert embed.url == jump
    assert all(field.name != "Attachments" for field in embed.fields)
    assert embed.image.url == "attachment://broadcast_banner.jpg"
    names = [item.filename for item in sent[0]["files"]]
    assert names[0] == "broadcast_banner.jpg"
    assert "walkthrough.mp4" in names
    video = next(item for item in sent[0]["files"] if item.filename == "walkthrough.mp4")
    video.fp.seek(0)
    assert video.fp.read() == b"video-bytes"
    assert embed.author.name == "ICA Broadcast Bot"
    assert "Opt out anytime" in (embed.footer.text or "")
    assert "TEST MODE" not in embed.description
    assert "TEST MODE" in _texts(interaction)
    record = _records(bot.log.path)[-1]
    assert record["status"] == "sent"
    assert record["delivered"] == 1
    assert record["recipient_count"] == 1
    assert record["cancelled"] is False


def test_test_mode_does_not_read_members_or_dm_anyone_else(tmp_path):
    bot = _bot(
        tmp_path,
        broadcast_test_recipient_ids=("42",),
        broadcast_excluded_role_ids=(),
    )
    fetched = []

    async def fetch_user(user_id):
        fetched.append(str(user_id))
        return DmUser(user_id, "Casey", "casey")

    bot.fetch_user = fetch_user

    async def chunk():
        raise AssertionError("test mode must not read the member list")

    bot.get_guild = lambda guild_id: SimpleNamespace(chunk=chunk, members=[], member_count=99)

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=8))
        await bot._dm_all(
            (Recipient("999", "Stranger", "stranger"), Recipient("42", "Casey", "casey")),
            [],
            text="x",
            jump_url="https://discord.com/channels/1/2/3",
            problems=[],
        )
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, 8)
        return interaction

    interaction = asyncio.run(run())
    assert fetched == ["42", "42"]
    assert "TEST MODE" in _texts(interaction)
    preview = bot._sources["8"].author.sent[0]["embeds"][0].description
    assert "Will be sent to 1 creator." in preview
    assert "42" not in preview


def test_live_mode_excludes_managers_bots_and_bot_roles(tmp_path):
    bot = _bot(tmp_path, broadcast_test_mode=False, broadcast_dm_delay_seconds=0)
    members = [
        _member(POSTER, "Bachir", "scalingpartner_86538"),
        _member(LUKE, "Luke", "luke", roles=[_role(CREATOR_MANAGER)]),
        _member("3", "Ada", "ada", roles=[_role(CONTENT_MANAGER)]),
        _member("4", "Botty", "botty", bot=True),
        _member("5", "Pat", "pat", roles=[_role("50", bot_managed=True)]),
        _member("6", "Casey", "casey"),
    ]
    guild = SimpleNamespace(id=int(GUILD), members=members, member_count=len(members))

    async def chunk():
        return members

    guild.chunk = chunk
    bot.get_guild = lambda guild_id: guild
    for user_id in (POSTER, LUKE, "3", "4", "5", "6", "7"):
        bot.optins.opt_in(user_id)
    fetched = []

    async def fetch_user(user_id):
        fetched.append(str(user_id))
        return DmUser(user_id, "Member", f"user{user_id}")

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=15))
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, 15)
        return interaction

    asyncio.run(run())
    assert fetched == ["6"]
    preview = bot._sources["15"].author.sent[0]["embeds"][0].description
    assert "TEST MODE" not in preview
    assert "Will be sent to 1 opted-in creator." in preview
    record = _records(bot.log.path)[-1]
    assert record["mode"] == "live"
    assert record["delivered"] == 1
    assert record["recipient_count"] == 1


def test_member_list_failure_sends_nothing_and_can_be_retried(tmp_path):
    bot = _bot(tmp_path, broadcast_test_mode=False)
    state = {"fail": True}
    members = [_member(POSTER, "Bachir", "scalingpartner_86538"), _member("6", "Casey", "casey")]
    guild = SimpleNamespace(id=int(GUILD), members=members, member_count=len(members))

    async def chunk():
        if state["fail"]:
            raise discord.ClientException("Intents.members is not enabled.")
        return members

    guild.chunk = chunk
    bot.get_guild = lambda guild_id: guild
    bot.optins.opt_in(POSTER)
    bot.optins.opt_in("6")
    fetched = []

    async def fetch_user(user_id):
        fetched.append(str(user_id))
        return DmUser(user_id, "Member", "member")

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=4))
        first = Interaction(POSTER)
        await bot.confirm_broadcast(first, 4)
        assert bot.pending.get("4")["status"] == "pending"
        state["fail"] = False
        second = Interaction(POSTER)
        await bot.confirm_broadcast(second, 4)
        return first

    first = asyncio.run(run())
    preview = bot._sources["4"].author.sent[0]["embeds"][0].description
    assert "can't say how many" in preview.lower()
    assert "Will be sent to" not in preview
    assert "server members" in preview.lower()
    assert "server members" in _texts(first).lower()
    assert "nothing was sent" in _texts(first).lower()
    assert fetched == ["6"]
    assert _records(bot.log.path)[0]["status"] == "not_sent"
    assert _records(bot.log.path)[-1]["status"] == "sent"

    incomplete = _bot(tmp_path, broadcast_test_mode=False)
    short = SimpleNamespace(id=int(GUILD), members=members[:1], member_count=10)

    async def chunk_ok():
        return short.members

    short.chunk = chunk_ok
    incomplete.get_guild = lambda guild_id: short
    incomplete.fetch_user = fetch_user
    incomplete.optins.opt_in("6")

    async def run_short():
        await incomplete.on_message(SourceMessage(Author(POSTER), message_id=5))
        interaction = Interaction(POSTER)
        await incomplete.confirm_broadcast(interaction, 5)
        return interaction

    blocked = asyncio.run(run_short())
    assert "nothing was sent" in _texts(blocked).lower()
    assert incomplete.pending.get("5")["status"] == "pending"


def test_failure_report_names_the_people_and_writes_the_log(tmp_path):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    log_channel = SimpleNamespace(sent=[])

    async def log_send(content, **kwargs):
        log_channel.sent.append(content)

    log_channel.send = log_send
    bot = _bot(
        tmp_path,
        broadcast_test_recipient_ids=("100", "200"),
        broadcast_dm_delay_seconds=1.5,
        broadcast_log_channel_id="999",
    )
    bot.sleep = sleep
    bot.get_channel = lambda channel_id: log_channel if int(channel_id) == 999 else None

    async def fetch_user(user_id):
        if str(user_id) == "100":
            return DmUser(100, "Ari", "ari")

        async def fail(user, **kwargs):
            raise _forbidden()

        return DmUser(200, "Casey", "casey", send=fail)

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=60))
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, 60)
        return interaction

    interaction = asyncio.run(run())
    report = _texts(interaction)
    assert "Casey (@casey): DMs closed (error 50007)" in report
    assert "TEST MODE" in report
    assert slept == [1.5]
    record = _records(bot.log.path)[-1]
    assert record["delivered"] == 1
    assert record["recipient_count"] == 2
    assert record["failed"][0]["username"] == "casey"
    assert record["failed"][0]["reason"] == "DMs closed (error 50007)"
    assert record["cancelled"] is False
    assert record["poster_id"] == POSTER
    assert record["message_id"] == "60"
    assert record["mode"] == "test"
    assert record["timestamp"]
    assert "Casey" in log_channel.sent[0]
    assert "50007" in log_channel.sent[0]
    assert LOOM not in log_channel.sent[0]
    assert LOOM not in open(bot.log.path, encoding="utf-8").read()


def test_rate_limit_is_retried_before_the_next_person(tmp_path):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    bot = _bot(tmp_path, broadcast_test_recipient_ids=("42",))
    bot.sleep = sleep
    attempts = {"n": 0}

    async def fetch_user(user_id):
        async def send(user, **kwargs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise discord.RateLimited(0.25)
            user.sent.append(kwargs)
            return SimpleNamespace(id=1)

        return DmUser(42, "Casey", "casey", send=send)

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=61))
        await bot.confirm_broadcast(Interaction(POSTER), 61)

    asyncio.run(run())
    assert attempts["n"] == 2
    assert slept == [0.25]
    assert _records(bot.log.path)[-1]["delivered"] == 1


def test_closed_preview_dm_does_not_publish_the_breakdown(tmp_path):
    bot = _bot(tmp_path)
    poster = Author(POSTER)
    poster.dm_error = _forbidden()
    message = SourceMessage(poster, message_id=70)

    async def run():
        await bot.on_message(message)

    asyncio.run(run())
    assert poster.sent == []
    assert message.replies
    hint = message.replies[0]["embed"].description
    assert "loom" not in hint.lower()
    assert "nothing was sent" in hint.lower()
    record = _records(bot.log.path)[-1]
    assert record["cancelled"] is True
    assert "loom.com" not in open(bot.log.path, encoding="utf-8").read()


def test_restart_keeps_a_pending_preview_and_drops_an_in_flight_send(tmp_path):
    settings = _settings(tmp_path)
    first = BroadcastBot(settings)
    first.get_user = lambda user_id: None
    first.get_channel = lambda channel_id: None
    first.get_guild = lambda guild_id: (_ for _ in ()).throw(AssertionError("guild"))

    async def fetch_user(user_id):
        raise AssertionError(f"unexpected fetch_user {user_id}")

    first.fetch_user = fetch_user

    async def preview():
        await first.on_message(SourceMessage(Author(POSTER), message_id=80))

    asyncio.run(preview())
    assert first.pending.get("80")["preview_message_id"] == "4242"

    resumed = BroadcastBot(settings)
    resumed.fetch_user = fetch_user
    resumed.get_user = lambda user_id: None
    resumed.get_guild = lambda guild_id: (_ for _ in ()).throw(AssertionError("guild"))

    async def cancel():
        interaction = Interaction(POSTER)
        await resumed.cancel_broadcast(interaction, 80)
        return interaction

    cancelled = asyncio.run(cancel())
    assert "Nothing was sent" in _texts(cancelled)
    assert resumed.pending.get("80")["status"] == "cancelled"

    inflight = PendingBroadcasts(settings.broadcast_pending_path)
    inflight.create(message_id="81", channel_id=CHANNEL, guild_id=GUILD, poster_id=POSTER)
    assert inflight.claim_send("81", POSTER) == "ok"
    restarted = BroadcastBot(settings)
    restarted.fetch_user = fetch_user
    assert restarted.pending.get("81")["status"] == "interrupted"
    assert any(record["status"] == "interrupted" for record in _records(settings.broadcast_log_path))

    async def confirm():
        interaction = Interaction(POSTER)
        await restarted.confirm_broadcast(interaction, 81)
        return interaction

    blocked = asyncio.run(confirm())
    assert "not resumed" in _texts(blocked).lower()


def test_a_logged_message_is_not_previewed_again(tmp_path):
    settings = _settings(tmp_path)
    log = BroadcastLog(settings.broadcast_log_path)
    log.write(
        {
            "timestamp": "2026-12-18T00:00:00Z",
            "poster_id": POSTER,
            "message_id": "90",
            "channel_id": CHANNEL,
            "guild_id": GUILD,
            "mode": "test",
            "status": "sent",
            "recipient_count": 1,
            "delivered": 1,
            "failed": [],
            "cancelled": False,
        }
    )
    bot = BroadcastBot(settings)
    poster = Author(POSTER)

    async def run():
        await bot.on_message(SourceMessage(poster, message_id=90))

    asyncio.run(run())
    assert poster.sent == []


def _image_url(embed):
    image = getattr(embed, "image", None)
    if image is None:
        return None
    return getattr(image, "url", None) or None


def test_preview_and_delivery_show_images_inline_and_attach_files(tmp_path):
    bot = _bot(tmp_path, broadcast_test_recipient_ids=("42",))
    image = Attachment("image.png", b"\x89PNG-bytes", content_type="image/png")
    video = Attachment("walkthrough.mp4", b"video-bytes", content_type="video/mp4")
    poster = Author(POSTER)
    message = SourceMessage(poster, attachments=[image, video], message_id=33)
    delivered = []

    async def fetch_user(user_id):
        assert str(user_id) == "42"

        async def send(user, **kwargs):
            delivered.append(kwargs)
            return SimpleNamespace(id=1)

        return DmUser(42, "Casey", "casey", send=send)

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(message)
        await bot.confirm_broadcast(Interaction(POSTER), 33)

    asyncio.run(run())
    preview_files = poster.sent[0]["files"]
    assert [item.filename for item in preview_files] == [
        "broadcast_banner.jpg",
        "image.png",
        "walkthrough.mp4",
    ]
    image_file = next(item for item in preview_files if item.filename == "image.png")
    image_file.fp.seek(0)
    assert image_file.fp.read() == b"\x89PNG-bytes"
    assert _image_url(poster.sent[0]["embeds"][0]) == "attachment://broadcast_banner.jpg"
    content = poster.sent[0]["embeds"][1]
    assert _image_url(content) == "attachment://image.png"
    notes = "\n".join(field.value for field in content.fields)
    assert "image.png" not in notes
    assert "walkthrough.mp4" not in notes
    assert _image_url(delivered[0]["embeds"][0]) == "attachment://image.png"
    assert [item.filename for item in delivered[0]["files"]] == ["image.png", "walkthrough.mp4"]
    assert "broadcast_banner.jpg" not in [item.filename for item in delivered[0]["files"]]
    delivered[0]["files"][1].fp.seek(0)
    assert delivered[0]["files"][1].fp.read() == b"video-bytes"


def test_show_recipients_toggles_names_without_ids_and_only_for_the_poster(tmp_path):
    bot = _bot(tmp_path)
    poster = Author(POSTER, name="Bachir", username="scalingpartner_86538")
    image = Attachment("image.png", b"png", content_type="image/png")
    message = SourceMessage(poster, attachments=[image], message_id=44)

    async def run():
        await bot.on_message(message)
        stranger = Interaction(LUKE)
        await bot.toggle_recipients(stranger, message.id)
        show = Interaction(POSTER)
        await bot.toggle_recipients(show, message.id)
        hide = Interaction(POSTER)
        await bot.toggle_recipients(hide, message.id)
        return stranger, show, hide

    stranger, show, hide = asyncio.run(run())
    collapsed = poster.sent[0]["embeds"][0].description
    assert "TEST MODE" in collapsed
    assert "Will be sent to 1 creator." in collapsed
    assert "Bachir" not in collapsed
    assert POSTER not in collapsed
    assert stranger.response.edits == []
    assert "Only the person who posted this" in _texts(stranger)
    shown = show.response.edits[0]
    shown_text = "\n".join(embed.description or "" for embed in shown["embeds"])
    assert "Bachir (@scalingpartner_86538)" in shown_text
    assert POSTER not in shown_text
    assert [child.item.label for child in shown["view"].children] == ["Send", "Cancel", "Hide recipients"]
    assert _image_url(shown["embeds"][1]) == "attachment://image.png"
    assert "attachments" not in shown
    hidden = hide.response.edits[0]
    hidden_text = hidden["embeds"][0].description
    assert "Bachir" not in hidden_text
    assert "Will be sent to 1 creator." in hidden_text
    assert [child.item.label for child in hidden["view"].children][2] == "Show recipients"
    assert bot.pending.get("44")["show_recipients"] is False


def test_broadcast_runtime_is_isolated_and_requests_the_member_intent(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("profitbuddy, affiliate, or the allowlist was constructed")

    monkeypatch.setattr("bot.__main__.AllowlistStore", boom)
    monkeypatch.setattr("bot.__main__.ProfitBuddyClient", boom)
    monkeypatch.setattr("bot.__main__.Assistant", boom)
    monkeypatch.setattr("bot.__main__.ProfitBuddyBot", boom)
    monkeypatch.setattr("bot.__main__.AffiliateBot", boom)
    settings = load_settings(
        {
            "BOT_MODE": "broadcast",
            "DISCORD_BOT_TOKEN": "test-discord-token",
            "PROFITBUDDY_API_KEY": "test-api-key",
            "ANTHROPIC_API_KEY": "test-anthropic-key",
            "CURRENT_CREATORS_PATH": "/tmp/creators.json",
            "BROADCAST_LOG_PATH": str(tmp_path / "broadcast_log.jsonl"),
            "BROADCAST_PENDING_PATH": str(tmp_path / "broadcast_pending.json"),
        }
    )
    from bot.__main__ import build_runtime

    bot = build_runtime(settings)
    assert isinstance(bot, BroadcastBot)
    assert sorted(command.name for command in bot.tree.get_commands()) == ["broadcast-optins", "broadcast-panel"]
    intents = build_broadcast_intents()
    assert intents.guilds is True
    assert intents.guild_messages is True
    assert intents.message_content is True
    assert intents.members is True
    assert intents.presences is False
    assert intents.dm_messages is False
    assert bot.intents.members is True
    profitbuddy = build_intents()
    affiliate = build_affiliate_intents()
    assert profitbuddy.members is False
    assert profitbuddy.presences is False
    assert profitbuddy.message_content is True
    assert affiliate.members is False
    permissions = discord.Permissions(
        view_channel=True,
        send_messages=True,
        manage_messages=True,
        embed_links=True,
        attach_files=True,
        read_message_history=True,
        pin_messages=True,
    )
    assert permissions.value == BROADCAST_BOT_PERMISSIONS == 2251799813811200
    assert permissions.administrator is False
    assert permissions.manage_messages is True
    assert permissions.pin_messages is True
    assert BROADCAST_OAUTH_SCOPES == ("bot", "applications.commands")

    async def hook():
        await bot.setup_hook()

    asyncio.run(hook())
    patterns = [pattern.pattern for pattern in bot._connection._view_store._dynamic_items]
    assert any("bc:send" in pattern for pattern in patterns)
    assert any("bc:cancel" in pattern for pattern in patterns)
    assert any("bc:people" in pattern for pattern in patterns)
    assert any(pattern == "bc:optin" or "bc:optin" in pattern for pattern in patterns)
    assert any(pattern == "bc:optout" or "bc:optout" in pattern for pattern in patterns)


def _http(status, code):
    response = SimpleNamespace(status=status, reason="error", headers={})
    if status == 403:
        return discord.Forbidden(response, {"code": code, "message": "nope"})
    return discord.HTTPException(response, {"code": code, "message": "nope"})


def test_error_labels_distinguish_closed_dms_from_anti_spam():
    assert failure_reason(_http(403, 50007)) == "DMs closed (error 50007)"
    assert failure_reason(_http(403, 20026)) == "Bot quarantined by Discord anti-spam (error 20026)"
    assert failure_reason(_http(403, 340002)) == "Bot DM access limited by Discord (error 340002)"
    assert failure_reason(_http(403, 50013)) == "Forbidden (error 50013)"
    assert "DMs closed" not in failure_reason(_http(403, 20026))
    assert greeting_line("Casey Nguyen") == "Hey Casey,"
    assert greeting_line("") == "Hey there,"
    assert greeting_line("1481074752406814810") == "Hey there,"
    seconds = estimate_send_seconds(
        90,
        delay=15,
        jitter=10,
        batch_size=10,
        batch_pause=75,
        batch_jitter=30,
    )
    assert format_eta(seconds).startswith("about ")
    assert "minute" in format_eta(seconds)


def test_pacing_jitter_batch_pause_and_shuffle(tmp_path):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    bot = _bot(
        tmp_path,
        broadcast_test_recipient_ids=("1", "2", "3"),
        broadcast_dm_delay_seconds=15,
        broadcast_dm_jitter_seconds=10,
        broadcast_batch_size=2,
        broadcast_batch_pause_seconds=75,
        broadcast_batch_jitter_seconds=30,
    )
    bot.sleep = sleep
    bot.uniform = lambda _low, high: high / 2
    bot.shuffle = lambda items: items.reverse()
    seen = []

    async def fetch_user(user_id):
        seen.append(str(user_id))
        return DmUser(user_id, f"Name{user_id}", f"user{user_id}")

    bot.fetch_user = fetch_user

    async def run():
        await bot._dm_all(
            (Recipient("1", "Ann", "ann"), Recipient("2", "Bea", "bea"), Recipient("3", "Cy", "cy")),
            [],
            text="Hello",
            jump_url="https://discord.com/channels/1/2/3",
            problems=[],
        )

    asyncio.run(run())
    assert seen == ["3", "2", "1"]
    assert slept == [20.0, 20.0, 90.0]


def test_circuit_breaker_stops_and_the_report_is_a_fresh_dm(tmp_path):
    bot = _bot(tmp_path, broadcast_test_recipient_ids=("1", "2", "3"))
    calls = []

    async def fetch_user(user_id):
        async def send(user, **kwargs):
            calls.append((str(user_id), kwargs.get("content")))
            if str(user_id) == "2":
                raise _http(403, 340002)
            user.sent.append(kwargs)
            return SimpleNamespace(id=1)

        return DmUser(user_id, "Casey" if str(user_id) != "1" else "Ari", "name", send=send)

    bot.fetch_user = fetch_user
    poster = Author(POSTER)
    cleared = []

    async def run():
        await bot.on_message(SourceMessage(poster, message_id=70))
        interaction = Interaction(POSTER)
        original_edit = interaction.message.edit

        async def edit(**kwargs):
            cleared.append(kwargs)
            return await original_edit(**kwargs)

        interaction.message.edit = edit
        interaction.followup.send = interaction.followup.send
        await bot.confirm_broadcast(interaction, 70)
        return interaction

    interaction = asyncio.run(run())
    assert [item[0] for item in calls] == ["1", "2"]
    assert calls[0][1] == "Hey Ari,"
    assert calls[1][1] == "Hey Casey,"
    assert any(item.get("view") is None for item in cleared)
    ack = _texts(interaction)
    assert "I'll DM you the report" in ack
    report = interaction.user.sent[-1]["embed"].description
    assert "error 340002" in report
    assert "stopped early" in report
    assert "1 people were not tried" in report or "1 person was not tried" in report
    assert "Delivered to 1" in report
    assert interaction.followup.messages
    assert all("340002" not in (item.get("embed").description or "") for item in interaction.followup.messages if item.get("embed"))


def _guild_interaction(user_id, *, manage_guild=False):
    interaction = Interaction(user_id, guild=SimpleNamespace(id=int(GUILD)))
    interaction.user.guild_permissions = SimpleNamespace(manage_guild=manage_guild)
    interaction.guild_id = int(GUILD)
    return interaction


def test_opt_in_store_survives_a_restart(tmp_path):
    path = tmp_path / "broadcast_optins.json"
    store = OptInStore(str(path))
    assert store.opt_in("42") is True
    assert store.opt_in("42") is False
    assert store.is_opted_in("42")
    restored = OptInStore(str(path))
    assert restored.ids() == frozenset({"42"})
    assert restored.opt_out("42") is True
    assert OptInStore(str(path)).count() == 0
    assert path.read_text(encoding="utf-8").startswith("{")


def test_opt_in_and_opt_out_buttons_and_closed_dms(tmp_path):
    bot = _bot(tmp_path)
    view = BroadcastOptInView()
    assert view.timeout is None
    assert [child.item.label for child in view.children] == ["Opt in to DM Alerts", "Opt out"]
    assert [child.item.style for child in view.children] == [
        discord.ButtonStyle.success,
        discord.ButtonStyle.secondary,
    ]
    assert [child.custom_id for child in view.children] == ["bc:optin", "bc:optout"]
    panel = optin_panel_embed(banner_filename="broadcast_banner.jpg")
    assert panel.title == "DM alerts"
    assert panel.image.url == "attachment://broadcast_banner.jpg"
    assert panel.color.value == BROADCAST_GOLD

    member = _guild_interaction("42")

    async def run():
        await bot.opt_in_alerts(member)
        again = _guild_interaction("42")
        await bot.opt_in_alerts(again)
        closed = _guild_interaction("77")

        async def closed_send(**kwargs):
            raise _forbidden()

        closed.user.send = closed_send
        await bot.opt_in_alerts(closed)
        outsider = Interaction("88")
        await bot.opt_in_alerts(outsider)
        leave = _guild_interaction("42")
        await bot.opt_out_alerts(leave)
        missing = _guild_interaction("42")
        await bot.opt_out_alerts(missing)
        return closed, outsider, leave, missing

    closed, outsider, leave, missing = asyncio.run(run())
    assert bot.optins.is_opted_in("42") is False
    assert bot.optins.is_opted_in("77") is False
    assert "opted in" in member.user.sent[0]["content"].lower()
    assert "Opted in" in _texts(member) or "opted in" in _texts(member).lower()
    assert OPTIN_DM_CLOSED in _texts(closed)
    assert "Privacy Settings" in _texts(closed)
    assert "only for this server" in _texts(outsider).lower()
    assert "opted out" in _texts(leave).lower()
    assert "weren't opted in" in _texts(missing).lower()
    restarted = OptInStore(bot.optins.path)
    assert restarted.count() == 0


def test_live_broadcast_dms_only_opted_in_members_still_in_the_server(tmp_path):
    bot = _bot(tmp_path, broadcast_test_mode=False)
    members = [
        _member(POSTER, "Bachir", "scalingpartner_86538"),
        _member("6", "Casey", "casey"),
        _member("8", "Riley", "riley"),
    ]
    guild = SimpleNamespace(id=int(GUILD), members=members, member_count=len(members))

    async def chunk():
        return members

    guild.chunk = chunk
    bot.get_guild = lambda guild_id: guild
    bot.optins.opt_in("6")
    bot.optins.opt_in("99")  # opted in, but no longer in the server
    fetched = []
    delivered = []
    channel_posts = []

    async def fetch_user(user_id):
        fetched.append(str(user_id))
        user = DmUser(user_id, "Casey", "casey")
        delivered.append(user)
        return user

    bot.fetch_user = fetch_user
    source = SourceMessage(Author(POSTER), content="@everyone " + LOOM, message_id=21)
    source.mention_everyone = True

    async def channel_send(**kwargs):
        channel_posts.append(kwargs)

    source.channel.send = channel_send

    async def run():
        await bot.on_message(source)
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, 21)
        return interaction

    interaction = asyncio.run(run())
    preview = source.author.sent[0]["embeds"][0].description
    assert "Will be sent to 1 opted-in creator." in preview
    assert fetched == ["6"]
    assert "8" not in fetched
    assert POSTER not in fetched
    assert "99" not in fetched
    assert channel_posts == []
    assert message_mentions_everyone(source) is True
    assert "Sending to 1 opted-in creator." in _texts(interaction)
    assert delivered[0].sent[0]["embeds"][0].footer.text == BROADCAST_DM_FOOTER
    record = _records(bot.log.path)[-1]
    assert record["recipient_count"] == 1
    assert record["delivered"] == 1


def test_zero_opted_in_does_not_start_a_broadcast(tmp_path):
    bot = _bot(tmp_path, broadcast_test_mode=False)
    members = [_member(POSTER, "Bachir", "scalingpartner_86538"), _member("6", "Casey", "casey")]
    guild = SimpleNamespace(id=int(GUILD), members=members, member_count=len(members))

    async def chunk():
        return members

    guild.chunk = chunk
    bot.get_guild = lambda guild_id: guild
    fetched = []

    async def fetch_user(user_id):
        fetched.append(str(user_id))
        return DmUser(user_id, "Casey", "casey")

    bot.fetch_user = fetch_user

    async def run():
        await bot.on_message(SourceMessage(Author(POSTER), message_id=22))
        interaction = Interaction(POSTER)
        await bot.confirm_broadcast(interaction, 22)
        return interaction

    interaction = asyncio.run(run())
    preview = bot._sources["22"].author.sent[0]["embeds"][0].description
    assert "Will be sent to 0 opted-in creators." in preview
    assert "Nobody has opted in to DM alerts." in preview
    assert fetched == []
    assert "Nobody is opted in to DM alerts" in _texts(interaction)
    assert "nothing was sent" in _texts(interaction).lower()
    assert bot.pending.get("22")["status"] == "pending"
    assert _records(bot.log.path)[-1]["status"] == "not_sent"


def test_admin_commands_post_the_panel_and_count_opt_ins(tmp_path):
    bot = _bot(tmp_path, broadcast_optin_channel_id=CHANNEL)
    bot._connection.user = SimpleNamespace(id=1)
    bot.optins.opt_in("6")
    bot.get_user = lambda user_id: SimpleNamespace(id=user_id, display_name="Casey", name="casey") if int(user_id) == 6 else None
    channel = SimpleNamespace(id=int(CHANNEL), sent=[], pins_list=[])

    async def send(**kwargs):
        message = SimpleNamespace(
            id=90,
            author=SimpleNamespace(id=1),
            components=[],
            pinned=False,
            edits=[],
            pins=[],
        )

        async def edit(**edit_kwargs):
            message.edits.append(edit_kwargs)

        async def pin(**pin_kwargs):
            message.pinned = True
            message.pins.append(pin_kwargs)
            channel.pins_list.append(message)

        message.edit = edit
        message.pin = pin
        # Components as Discord would expose them after send, so a later lookup finds the panel.
        message.components = [
            SimpleNamespace(children=[SimpleNamespace(custom_id="bc:optin"), SimpleNamespace(custom_id="bc:optout")])
        ]
        channel.sent.append(kwargs)
        channel.message = message
        return message

    async def pins():
        return list(channel.pins_list)

    async def history(limit=200):
        if getattr(channel, "message", None) is not None:
            yield channel.message

    channel.send = send
    channel.pins = pins
    channel.history = history
    bot.get_channel = lambda channel_id: channel if int(channel_id) == int(CHANNEL) else None

    stranger = _guild_interaction("5")
    manager = _guild_interaction("5", manage_guild=True)
    poster = _guild_interaction(POSTER)

    async def run():
        await bot.post_optin_panel(stranger, channel)
        await bot.show_optins(stranger)
        await bot.post_optin_panel(poster, channel)
        await bot.ensure_optin_panel()
        await bot.show_optins(manager)
        await bot.post_optin_panel(manager, channel)

    asyncio.run(run())
    assert "Manage Server" in _texts(stranger)
    assert len(channel.sent) == 1
    assert channel.sent[0]["view"].timeout is None
    assert [child.item.label for child in channel.sent[0]["view"].children] == ["Opt in to DM Alerts", "Opt out"]
    assert channel.message.pinned is True
    assert channel.message.edits  # startup and the second command refresh the existing panel
    summary = _texts(manager)
    assert "1 opted-in creator" in summary
    assert "Casey (@casey)" in summary
    assert can_manage_broadcast(user_id=POSTER, poster_ids=(POSTER,), manage_guild=False)
    assert can_manage_broadcast(user_id="5", poster_ids=(POSTER,), manage_guild=True)
    assert not can_manage_broadcast(user_id="5", poster_ids=(POSTER,), manage_guild=False)


def test_recipient_dm_footer_reminds_people_they_can_opt_out():
    batches = plan_outbound_messages(
        prefix_embeds=[],
        text=LOOM,
        jump_url=message_jump_url(GUILD, CHANNEL, 1),
        payloads=[],
        recipient_dm=True,
    )
    assert batches[0].embeds[0].footer.text == BROADCAST_DM_FOOTER
    assert "Opt out anytime" in batches[0].embeds[0].footer.text
    plain = compose_broadcast_embeds(text=LOOM, jump_url=message_jump_url(GUILD, CHANNEL, 1))
    assert plain[0].footer.text == BROADCAST_FOOTER
