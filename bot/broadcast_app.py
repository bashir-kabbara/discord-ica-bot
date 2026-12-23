"""Discord app for ICA Broadcast Bot.

A separate process from ProfitBuddy Access Helper and ICA Affiliate Link Helper.
It watches #content-breakdowns, shows the poster a private preview, and DMs
the breakdown only after that poster presses Send. Live DMs go only to
members who opted in on the DM alerts panel.
"""

from __future__ import annotations

import asyncio
import logging
import random

import discord
from discord import app_commands

from bot.broadcast import (
    MEMBER_LIST_INCOMPLETE,
    MEMBER_LIST_INTENT,
    NOBODY_OPTED_IN,
    NOBODY_TO_SEND,
    NO_MENTIONS,
    OPTIN_BUTTON_ID,
    OPTIN_DM_CLOSED,
    OPTOUT_BUTTON_ID,
    PREVIEW_DM_FAILED,
    RATE_LIMIT_ATTEMPTS,
    SOURCE_MISSING,
    SOURCE_UNAVAILABLE,
    DeliveryFailure,
    MemberListUnavailable,
    OutboundBatch,
    PreviewDeliveryError,
    Recipient,
    SourceMissing,
    SourceUnavailable,
    allowed_to_dm,
    build_log_record,
    broadcast_banner_asset,
    broadcast_banner_payload,
    can_manage_broadcast,
    compose_preview_embeds,
    compose_report_embed,
    deliver_private_preview,
    enforce_test_recipients,
    estimate_send_seconds,
    failure_reason,
    files_from_payloads,
    format_eta,
    greeting_line,
    is_antispam_reason,
    format_log_line,
    member_list_is_complete,
    member_record,
    message_jump_url,
    message_mentions_everyone,
    mode_name,
    notice_embed,
    optin_panel_embed,
    optin_summary_lines,
    plan_outbound_messages,
    plan_recipients,
    preview_list_message,
    read_attachments,
    send_with_retries,
    should_preview,
)
from bot.broadcast_store import BroadcastLog, OptInStore, PendingBroadcasts
from bot.branding import broadcast_optin_confirmation
from bot.config import BOT_MODE_BROADCAST, Settings
from bot.presentation import avatar_url_from

logger = logging.getLogger(__name__)


class BroadcastDelivery:
    def __init__(self, delivered, failed, skipped: int = 0, stop_code: int | None = None):
        self.delivered = delivered
        self.failed = failed
        self.skipped = skipped
        self.stop_code = stop_code


class PreviewContext:
    def __init__(
        self,
        *,
        text: str,
        jump_url: str,
        payloads,
        problems,
        recipients,
        list_error: str | None,
        test_mode: bool,
    ):
        self.text = text
        self.jump_url = jump_url
        self.payloads = list(payloads)
        self.problems = list(problems)
        self.recipients = tuple(recipients)
        self.list_error = list_error
        self.test_mode = test_mode

# View Channel, Send Messages, Manage Messages, Embed Links, Attach Files, Read Message History.
# Manage Messages is what lets the bot pin the opt-in panel.
BROADCAST_BOT_PERMISSIONS = 125952
BROADCAST_OAUTH_SCOPES = ("bot", "applications.commands")


def build_broadcast_intents() -> discord.Intents:
    """Guilds, guild messages, message content, and the privileged member list.

    Server Members Intent must also be switched on for this application in the
    Discord developer portal. Presence Intent stays off. DM messages are not
    requested; the bot sends DMs, it does not read them.
    """
    intents = discord.Intents.none()
    intents.guilds = True
    intents.guild_messages = True
    intents.message_content = True
    intents.members = True
    return intents


class BroadcastSendButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bc:send:(?P<message_id>[0-9]+)",
):
    def __init__(self, message_id: str):
        super().__init__(
            discord.ui.Button(
                label="Send",
                style=discord.ButtonStyle.success,
                custom_id=f"bc:send:{message_id}",
            )
        )
        self.message_id = str(message_id)

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["message_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        confirm = getattr(interaction.client, "confirm_broadcast", None)
        if confirm is not None:
            await confirm(interaction, self.message_id)


class BroadcastCancelButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bc:cancel:(?P<message_id>[0-9]+)",
):
    def __init__(self, message_id: str):
        super().__init__(
            discord.ui.Button(
                label="Cancel",
                style=discord.ButtonStyle.secondary,
                custom_id=f"bc:cancel:{message_id}",
            )
        )
        self.message_id = str(message_id)

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["message_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cancel = getattr(interaction.client, "cancel_broadcast", None)
        if cancel is not None:
            await cancel(interaction, self.message_id)


class BroadcastPeopleButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bc:people:(?P<message_id>[0-9]+)",
):
    def __init__(self, message_id: str, *, expanded: bool = False):
        super().__init__(
            discord.ui.Button(
                label="Hide recipients" if expanded else "Show recipients",
                style=discord.ButtonStyle.primary,
                custom_id=f"bc:people:{message_id}",
            )
        )
        self.message_id = str(message_id)

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["message_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        toggle = getattr(interaction.client, "toggle_recipients", None)
        if toggle is not None:
            await toggle(interaction, self.message_id)


class BroadcastPreviewView(discord.ui.View):
    """Send, Cancel, and the recipient list toggle. custom_ids survive a restart."""

    def __init__(self, message_id: str, *, expanded: bool = False, include_people: bool = True):
        super().__init__(timeout=None)
        self.add_item(BroadcastSendButton(str(message_id)))
        self.add_item(BroadcastCancelButton(str(message_id)))
        if include_people:
            self.add_item(BroadcastPeopleButton(str(message_id), expanded=expanded))


class BroadcastOptInButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bc:optin",
):
    def __init__(self):
        super().__init__(
            discord.ui.Button(
                label="Opt in to DM Alerts",
                style=discord.ButtonStyle.success,
                custom_id=OPTIN_BUTTON_ID,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        handler = getattr(interaction.client, "opt_in_alerts", None)
        if handler is not None:
            await handler(interaction)


class BroadcastOptOutButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bc:optout",
):
    def __init__(self):
        super().__init__(
            discord.ui.Button(
                label="Opt out",
                style=discord.ButtonStyle.secondary,
                custom_id=OPTOUT_BUTTON_ID,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        handler = getattr(interaction.client, "opt_out_alerts", None)
        if handler is not None:
            await handler(interaction)


class BroadcastOptInView(discord.ui.View):
    """Persistent opt-in panel. custom_ids survive a restart."""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(BroadcastOptInButton())
        self.add_item(BroadcastOptOutButton())


class BroadcastBot(discord.Client):
    def __init__(
        self,
        settings: Settings,
        *,
        log: BroadcastLog | None = None,
        pending: PendingBroadcasts | None = None,
        optins: OptInStore | None = None,
        sleep=None,
    ):
        super().__init__(intents=build_broadcast_intents())
        if settings.bot_mode != BOT_MODE_BROADCAST:
            raise RuntimeError("BroadcastBot requires BOT_MODE=broadcast")
        self.settings = settings
        self.sleep = sleep or asyncio.sleep
        self.log = log or BroadcastLog(settings.broadcast_log_path, secrets=settings.secrets)
        self.pending = pending or PendingBroadcasts(settings.broadcast_pending_path)
        self.optins = optins or OptInStore(settings.broadcast_optins_path or "broadcast_optins.json")
        self.tree = app_commands.CommandTree(self)
        _register_broadcast_commands(self)
        self._sources: dict[str, discord.Message] = {}
        self._contexts: dict[str, PreviewContext] = {}
        self.bot_display_name = settings.broadcast_bot_name
        self._recovered = self.pending.recover_on_startup()
        for item in self._recovered:
            try:
                self.log.write(self._record_for_recovered(item))
            except Exception:
                logger.exception("could not record an interrupted broadcast")

    def _banner_parts(self):
        asset = broadcast_banner_asset(self.settings.broadcast_banner)
        if asset is None:
            return None, None
        if asset.kind == "url":
            return None, asset.url
        return broadcast_banner_payload(self.settings.broadcast_banner), None

    def _notice(self, title: str, description: str, tone: str):
        return notice_embed(
            title,
            description,
            tone=tone,
            avatar_url=avatar_url_from(self),
            author=self.settings.broadcast_author,
            footer=self.settings.broadcast_footer,
            color=self.settings.broadcast_embed_color,
        )

    async def setup_hook(self) -> None:
        self._register_buttons()
        guild_id = self.settings.broadcast_guild_id or self.settings.guild_id
        try:
            if guild_id:
                guild = discord.Object(id=int(guild_id))
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                logger.info("synced broadcast slash commands to guild %s", guild_id)
            else:
                await self.tree.sync()
                logger.info("synced global broadcast slash commands")
        except Exception:
            logger.exception("could not sync broadcast slash commands")

    async def on_ready(self) -> None:
        user = self.user
        if self.settings.broadcast_test_mode:
            logger.info(
                "logged in as %s (broadcast TEST MODE, recipients=%s)",
                user,
                ",".join(self.settings.broadcast_test_recipient_ids),
            )
        else:
            logger.warning(
                "logged in as %s (broadcast LIVE MODE, guild=%s, opted_in=%s)",
                user,
                self.settings.broadcast_guild_id,
                self.optins.count(),
            )
        for item in self._recovered:
            await self._try_clear_preview(item)
        if self.settings.broadcast_optin_channel_id:
            try:
                await self.ensure_optin_panel()
            except Exception:
                logger.exception("opt-in panel setup failed")

    def _register_buttons(self) -> None:
        self.add_dynamic_items(
            BroadcastSendButton,
            BroadcastCancelButton,
            BroadcastPeopleButton,
            BroadcastOptInButton,
            BroadcastOptOutButton,
        )

    async def on_message(self, message: discord.Message) -> None:
        if not self._accepts(message):
            return
        message_id = str(message.id)
        if self.log.blocks(message_id) or self.pending.blocks(message_id):
            return
        guild = getattr(message, "guild", None)
        guild_id = str(getattr(guild, "id", "") or self.settings.broadcast_guild_id)
        if not self.pending.create(
            message_id=message_id,
            channel_id=str(message.channel.id),
            guild_id=guild_id,
            poster_id=str(message.author.id),
        ):
            return
        self._sources[message_id] = message
        jump = message_jump_url(guild_id, message.channel.id, message.id)
        context = await self._build_context(message, jump)
        self._contexts[message_id] = context
        batches = self._batches_for(context, expanded=False)
        view = self._preview_view(message_id, context, expanded=False)
        try:
            sent = await self._deliver_batches(message, batches, view)
        except PreviewDeliveryError:
            self.pending.mark(message_id, "cancelled")
            record = self._record(
                message_id,
                status="cancelled",
                recipient_count=0,
                delivered=0,
                failed=[],
                cancelled=True,
                reason="preview could not be delivered",
                poster_id=str(message.author.id),
                channel_id=str(message.channel.id),
                guild_id=guild_id,
            )
            self._write(record)
            await self._public_hint(message)
            await self._post_log(record)
            return
        preview_message_id = str(getattr(sent, "id", "") or "")
        preview_channel = getattr(sent, "channel", None)
        preview_channel_id = str(getattr(preview_channel, "id", "") or "")
        self.pending.attach_preview(
            message_id,
            preview_message_id=preview_message_id,
            preview_channel_id=preview_channel_id,
        )

    async def confirm_broadcast(self, interaction: discord.Interaction, message_id: str) -> None:
        message_id = str(message_id)
        user_id = str(interaction.user.id)
        item = self.pending.get(message_id)
        if item is not None and str(item.get("poster_id")) != user_id:
            await self._ephemeral(interaction, *self._claim_copy("wrong_user"))
            return
        if item is not None and item.get("status") == "interrupted":
            await self._ephemeral(
                interaction,
                "Not sent",
                "A restart interrupted this send, so it was not resumed. Nothing more will be sent.",
                "warning",
            )
            await self._clear_buttons(interaction)
            return
        if item is not None and item.get("status") == "cancelled":
            await self._ephemeral(interaction, *self._claim_copy("cancelled"))
            return
        if self.log.blocks(message_id) or (item is not None and item.get("status") in {"sent", "sending"}):
            if item is not None and item.get("status") == "pending":
                self.pending.seal(message_id)
            await self._ephemeral(
                interaction,
                "Already sent",
                "This broadcast was already sent or is already going out.",
                "warning",
            )
            await self._clear_buttons(interaction)
            return
        claim = self.pending.claim_send(message_id, user_id)
        if claim != "ok":
            await self._ephemeral(interaction, *self._claim_copy(claim))
            return
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not defer broadcast confirmation")
        try:
            await self._execute_send(interaction, message_id)
        except Exception:
            logger.exception("broadcast send failed")
            item = self.pending.get(message_id)
            if item is not None and item.get("status") == "sending":
                self.pending.revert_to_pending(message_id)
            await self._ephemeral(
                interaction,
                "Not sent",
                "Something went wrong before anyone was messaged. Nothing was sent. Press Send to try again.",
                "error",
            )

    async def cancel_broadcast(self, interaction: discord.Interaction, message_id: str) -> None:
        message_id = str(message_id)
        user_id = str(interaction.user.id)
        result = self.pending.cancel(message_id, user_id)
        if result == "wrong_user":
            await self._ephemeral(interaction, *self._claim_copy(result))
            return
        if result == "missing":
            await self._ephemeral(interaction, *self._claim_copy(result))
            return
        if result != "ok":
            await self._ephemeral(interaction, *self._claim_copy(result))
            return
        item = self.pending.get(message_id) or {}
        record = self._record(
            message_id,
            status="cancelled",
            recipient_count=0,
            delivered=0,
            failed=[],
            cancelled=True,
            poster_id=str(item.get("poster_id") or user_id),
            channel_id=str(item.get("channel_id") or ""),
            guild_id=str(item.get("guild_id") or self.settings.broadcast_guild_id),
        )
        self._write(record)
        await self._ephemeral(interaction, "Cancelled", "Cancelled. Nothing was sent.", "info")
        await self._clear_buttons(interaction)
        await self._post_log(record)

    def _accepts(self, message: discord.Message) -> bool:
        author = getattr(message, "author", None)
        channel = getattr(message, "channel", None)
        if author is None or channel is None:
            return False
        content = str(getattr(message, "content", "") or "").strip()
        attachments = list(getattr(message, "attachments", ()) or ())
        message_type = getattr(message, "type", None)
        is_regular = message_type in (discord.MessageType.default, discord.MessageType.reply)
        message_id = str(getattr(message, "id", "") or "")
        return should_preview(
            is_bot=bool(getattr(author, "bot", False)),
            author_id=str(getattr(author, "id", "")),
            channel_id=str(getattr(channel, "id", "")),
            configured_channel_id=self.settings.broadcast_channel_id,
            poster_ids=self.settings.broadcast_poster_ids,
            is_regular_message=is_regular,
            has_body=bool(content or attachments),
            already_handled=bool(message_id) and (self.log.blocks(message_id) or self.pending.blocks(message_id)),
            is_dm=getattr(message, "guild", None) is None,
        )

    def _named(self, recipients: tuple[Recipient, ...], hint=None) -> tuple[Recipient, ...]:
        named: list[Recipient] = []
        for recipient in recipients:
            user = self._cached_user(recipient.user_id)
            if user is None and hint is not None and str(getattr(hint, "id", "")) == str(recipient.user_id):
                user = hint
            if user is None:
                named.append(recipient)
                continue
            username = str(getattr(user, "name", "") or "")
            display = str(
                getattr(user, "display_name", None)
                or getattr(user, "global_name", None)
                or username
                or recipient.user_id
            )
            named.append(Recipient(recipient.user_id, display, username))
        return tuple(named)

    def _cached_user(self, user_id: str):
        try:
            return self.get_user(int(user_id))
        except Exception:
            return None

    async def _execute_send(self, interaction: discord.Interaction, message_id: str) -> None:
        item = self.pending.get(message_id)
        if item is None:
            await self._ephemeral(interaction, "Not sent", "This preview is no longer active. Nothing was sent.", "warning")
            return
        try:
            source = await self._load_source(item)
        except SourceMissing:
            self.pending.mark(message_id, "cancelled")
            record = self._record_from_item(item, status="cancelled", cancelled=True, reason="source message was deleted")
            self._write(record)
            await self._ephemeral(interaction, "Not sent", SOURCE_MISSING, "warning")
            await self._clear_buttons(interaction)
            await self._post_log(record)
            return
        except SourceUnavailable:
            self.pending.revert_to_pending(message_id)
            record = self._record_from_item(
                item,
                status="not_sent",
                cancelled=False,
                reason="source message could not be read",
            )
            self._write(record)
            await self._ephemeral(interaction, "Not sent", SOURCE_UNAVAILABLE, "warning")
            await self._post_log(record)
            return

        context = self._contexts.get(message_id)
        if context is not None:
            payloads, problems = context.payloads, context.problems
        else:
            try:
                payloads, problems = await read_attachments(getattr(source, "attachments", ()) or ())
            except Exception:
                logger.exception("could not read broadcast attachments")
                payloads, problems = [], ["attachments could not be copied"]

        try:
            recipients = await self._resolve_recipients(str(item.get("poster_id") or ""))
        except MemberListUnavailable as exc:
            self.pending.revert_to_pending(message_id)
            record = self._record_from_item(item, status="not_sent", cancelled=False, reason=exc.user_message)
            self._write(record)
            await self._ephemeral(interaction, "Not sent", exc.user_message, "warning")
            await self._post_log(record)
            return

        if not recipients:
            self.pending.revert_to_pending(message_id)
            nobody = NOBODY_TO_SEND if self.settings.broadcast_test_mode else NOBODY_OPTED_IN
            record = self._record_from_item(item, status="not_sent", cancelled=False, reason=nobody)
            self._write(record)
            await self._ephemeral(interaction, "Not sent", nobody, "warning")
            await self._post_log(record)
            return

        jump = message_jump_url(item.get("guild_id"), item.get("channel_id"), message_id)
        text = context.text if context is not None else str(getattr(source, "content", "") or "")
        await self._ack_send(interaction, len(recipients))
        await self._clear_buttons(interaction)
        try:
            outcome = await self._dm_all(
                recipients,
                payloads,
                text=text,
                jump_url=jump,
                problems=problems,
                poster_id=str(item.get("poster_id") or ""),
            )
            if message_mentions_everyone(source):
                logger.info(
                    "source message %s already mentions everyone; not sending another channel ping",
                    message_id,
                )
        except Exception:
            logger.exception("broadcast stopped during delivery")
            self.pending.mark(message_id, "sent")
            record = self._record_from_item(
                item,
                status="sent",
                recipient_count=len(recipients),
                delivered=0,
                failed=[],
                cancelled=False,
                reason="the send stopped early and will not be repeated",
            )
            self._write(record)
            await self._ephemeral(
                interaction,
                "Broadcast stopped",
                "The send stopped early. It will not be repeated.",
                "error",
            )
            await self._post_log(record)
            return
        self.pending.mark(message_id, "sent")
        reason = None
        if outcome.stop_code:
            reason = (
                f"stopped early, Discord anti-spam error {outcome.stop_code}, "
                f"skipped {outcome.skipped}"
            )
        record = self._record_from_item(
            item,
            status="sent",
            recipient_count=len(recipients),
            delivered=len(outcome.delivered),
            failed=list(outcome.failed),
            cancelled=False,
            reason=reason,
        )
        self._write(record)
        try:
            report = compose_report_embed(
                test_mode=self.settings.broadcast_test_mode,
                delivered=len(outcome.delivered),
                recipient_count=len(recipients),
                failed=list(outcome.failed),
                avatar_url=avatar_url_from(self),
                skipped=outcome.skipped,
                stop_code=outcome.stop_code,
                author=self.settings.broadcast_author,
                footer=self.settings.broadcast_footer,
                color=self.settings.broadcast_embed_color,
            )
            await self._send_report(interaction, report, item=item)
            await self._post_log(record)
        except Exception:
            logger.exception("broadcast finished but the report could not be delivered")

    async def _resolve_recipients(self, poster_id: str | None = None) -> tuple[Recipient, ...]:
        settings = self.settings
        if settings.broadcast_test_mode:
            plan = plan_recipients(
                test_mode=True,
                test_recipient_ids=settings.broadcast_test_recipient_ids,
                members=None,
                excluded_role_ids=settings.broadcast_excluded_role_ids,
            )
        else:
            records = await self._live_members()
            bot_id = str(self.user.id) if self.user is not None else None
            plan = plan_recipients(
                test_mode=False,
                test_recipient_ids=settings.broadcast_test_recipient_ids,
                members=records,
                excluded_role_ids=settings.broadcast_excluded_role_ids,
                bot_user_id=bot_id,
                opted_in_ids=self.optins.ids(),
                exclude_user_ids=(poster_id,) if poster_id else (),
            )
        plan = enforce_test_recipients(
            plan,
            test_mode=settings.broadcast_test_mode,
            test_recipient_ids=settings.broadcast_test_recipient_ids,
        )
        return self._named(plan.recipients)

    async def _live_members(self):
        guild = await self._guild()
        chunk = getattr(guild, "chunk", None)
        if not callable(chunk):
            raise MemberListUnavailable(MEMBER_LIST_INCOMPLETE)
        try:
            result = chunk()
            if hasattr(result, "__await__"):
                await result
        except discord.ClientException as exc:
            raise MemberListUnavailable(MEMBER_LIST_INTENT) from exc
        except discord.DiscordException as exc:
            raise MemberListUnavailable(MEMBER_LIST_INCOMPLETE) from exc
        members = list(getattr(guild, "members", ()) or ())
        expected = getattr(guild, "member_count", None)
        try:
            expected_count = int(expected) if expected is not None else None
        except (TypeError, ValueError):
            expected_count = None
        if not member_list_is_complete(len(members), expected_count):
            raise MemberListUnavailable(MEMBER_LIST_INCOMPLETE)
        bot_id = str(self.user.id) if self.user is not None else None
        return [member_record(member, bot_user_id=bot_id) for member in members]

    async def _guild(self):
        guild_id = int(self.settings.broadcast_guild_id)
        try:
            guild = self.get_guild(guild_id)
        except Exception:
            guild = None
        if guild is None:
            try:
                guild = await self.fetch_guild(guild_id)
            except discord.DiscordException as exc:
                raise MemberListUnavailable(MEMBER_LIST_INCOMPLETE) from exc
        if guild is None:
            raise MemberListUnavailable(MEMBER_LIST_INCOMPLETE)
        return guild

    def _dm_order(self, recipients) -> list[Recipient]:
        order = list(recipients)
        shuffle = getattr(self, "shuffle", None)
        if shuffle is None:
            random.shuffle(order)
        else:
            shuffle(order)
        return order

    def _jitter(self, span: float) -> float:
        if span <= 0:
            return 0.0
        uniform = getattr(self, "uniform", None) or random.uniform
        return max(0.0, float(uniform(0.0, span)))

    async def _pause_before(self, index: int) -> None:
        """Wait before recipient `index` (the first DM is not delayed)."""
        if index <= 0:
            return
        settings = self.settings
        gap = float(settings.broadcast_dm_delay_seconds) + self._jitter(
            float(settings.broadcast_dm_jitter_seconds)
        )
        if gap > 0:
            await self.sleep(gap)
        batch = int(settings.broadcast_batch_size)
        if batch > 0 and index % batch == 0:
            pause = float(settings.broadcast_batch_pause_seconds) + self._jitter(
                float(settings.broadcast_batch_jitter_seconds)
            )
            if pause > 0:
                await self.sleep(pause)

    async def _dm_all(self, recipients, payloads, *, text: str, jump_url: str, problems, poster_id: str | None = None):
        delivered: list[str] = []
        failed: list[DeliveryFailure] = []
        order = self._dm_order(recipients)
        for index, recipient in enumerate(order):
            try:
                await self._pause_before(index)
                if not allowed_to_dm(
                    recipient.user_id,
                    test_mode=self.settings.broadcast_test_mode,
                    test_recipient_ids=self.settings.broadcast_test_recipient_ids,
                    opted_in_ids=None if self.settings.broadcast_test_mode else self.optins.ids(),
                    poster_id=None if self.settings.broadcast_test_mode else poster_id,
                ):
                    logger.error(
                        "blocked a broadcast DM outside the test recipient list user=%s",
                        recipient.user_id,
                    )
                    continue
                failure = await self._dm_recipient(recipient, text, jump_url, payloads, problems)
            except Exception as exc:
                logger.exception("broadcast DM failed user=%s", recipient.user_id)
                failure = self._failure(recipient, failure_reason(exc))
            if failure is None:
                delivered.append(recipient.user_id)
                continue
            failed.append(failure)
            if is_antispam_reason(failure.reason):
                code = 20026 if "20026" in failure.reason else 340002
                return BroadcastDelivery(
                    tuple(delivered),
                    tuple(failed),
                    skipped=len(order) - index - 1,
                    stop_code=code,
                )
        return BroadcastDelivery(tuple(delivered), tuple(failed))

    async def _dm_recipient(self, recipient: Recipient, text: str, jump_url: str, payloads, problems) -> DeliveryFailure | None:
        try:
            user = await self._user_for_dm(recipient.user_id)
        except discord.NotFound:
            return self._failure(recipient, "user not found")
        except Exception as exc:
            logger.warning("could not open a DM user=%s", recipient.user_id)
            return self._failure(recipient, failure_reason(exc))
        if user is None or not callable(getattr(user, "send", None)):
            return self._failure(recipient, "user not found")
        recipient = self._with_user_name(recipient, user)
        banner_file, banner_url = self._banner_parts()
        batches = plan_outbound_messages(
            prefix_embeds=[],
            text=text,
            jump_url=jump_url,
            payloads=payloads,
            problems=problems,
            avatar_url=avatar_url_from(self),
            banner=banner_file,
            banner_place="content",
            recipient_dm=True,
            author=self.settings.broadcast_author,
            footer=self.settings.broadcast_footer,
            color=self.settings.broadcast_embed_color,
            banner_url=banner_url,
        )
        for batch in batches:
            current = batch

            greeting = greeting_line(recipient.display_name)

            async def attempt(current=current, user=user, greeting=greeting):
                kwargs = {"content": greeting, "allowed_mentions": NO_MENTIONS}
                if current.embeds:
                    kwargs["embeds"] = list(current.embeds)
                files = files_from_payloads(list(current.payloads))
                if files:
                    kwargs["files"] = files
                await user.send(**kwargs)

            try:
                await send_with_retries(attempt, sleep=self.sleep, max_attempts=RATE_LIMIT_ATTEMPTS)
            except Exception as exc:
                logger.info("broadcast DM failed user=%s reason=%s", recipient.user_id, failure_reason(exc))
                return self._failure(recipient, failure_reason(exc))
        return None

    async def _user_for_dm(self, user_id: str):
        cached = self._cached_user(user_id)
        if cached is not None and callable(getattr(cached, "send", None)):
            return cached
        return await self.fetch_user(int(user_id))

    def _with_user_name(self, recipient: Recipient, user) -> Recipient:
        if user is None:
            return recipient
        username = str(getattr(user, "name", "") or recipient.username)
        display = str(
            getattr(user, "display_name", None)
            or getattr(user, "global_name", None)
            or username
            or recipient.display_name
        )
        return Recipient(recipient.user_id, display, username)

    def _failure(self, recipient: Recipient, reason: str) -> DeliveryFailure:
        return DeliveryFailure(
            user_id=recipient.user_id,
            name=recipient.display_name,
            username=recipient.username,
            reason=reason,
        )

    async def _load_source(self, item: dict):
        message_id = str(item.get("message_id"))
        cached = self._sources.get(message_id)
        if cached is not None:
            return cached
        channel = await self._channel(str(item.get("channel_id") or ""))
        fetch = getattr(channel, "fetch_message", None)
        if channel is None or not callable(fetch):
            raise SourceUnavailable()
        try:
            return await fetch(int(message_id))
        except discord.NotFound as exc:
            raise SourceMissing() from exc
        except discord.HTTPException as exc:
            raise SourceUnavailable() from exc

    async def _channel(self, channel_id: str):
        if not str(channel_id).isdigit():
            return None
        try:
            channel = self.get_channel(int(channel_id))
        except Exception:
            channel = None
        if channel is not None:
            return channel
        try:
            return await self.fetch_channel(int(channel_id))
        except discord.HTTPException:
            return None
        except Exception:
            return None

    async def _public_hint(self, message) -> None:
        embed = self._notice("I couldn't DM you", PREVIEW_DM_FAILED, "warning")
        reply = getattr(message, "reply", None)
        if not callable(reply):
            return
        try:
            await reply(embed=embed, mention_author=False, allowed_mentions=NO_MENTIONS)
        except (TypeError, discord.HTTPException):
            logger.warning("could not tell the poster that the preview DM failed")

    async def _ack_send(self, interaction: discord.Interaction, count: int) -> None:
        settings = self.settings
        seconds = estimate_send_seconds(
            count,
            delay=settings.broadcast_dm_delay_seconds,
            jitter=settings.broadcast_dm_jitter_seconds,
            batch_size=settings.broadcast_batch_size,
            batch_pause=settings.broadcast_batch_pause_seconds,
            batch_jitter=settings.broadcast_batch_jitter_seconds,
        )
        noun = "creator" if count == 1 else "creators"
        audience = f"{count} opted-in {noun}" if not self.settings.broadcast_test_mode else f"{count} {noun}"
        await self._ephemeral(
            interaction,
            "Sending",
            (
                f"Sending to {audience}. This will take {format_eta(seconds)}. "
                "I'll DM you the report when it is done."
            ),
            "info",
        )

    async def _send_report(self, interaction: discord.Interaction, embed: discord.Embed, *, item: dict) -> None:
        """DM the report. The interaction token expires after 15 minutes, so do not use followup."""
        channel_id = str((item or {}).get("preview_channel_id") or "")
        channel = await self._channel(channel_id) if channel_id else None
        if channel is None:
            channel = getattr(interaction, "channel", None)
        send = getattr(channel, "send", None)
        if callable(send):
            try:
                await send(embed=embed, allowed_mentions=NO_MENTIONS)
                return
            except discord.HTTPException:
                logger.warning("could not send the broadcast report in the preview channel")
        user = getattr(interaction, "user", None)
        user_send = getattr(user, "send", None)
        if callable(user_send):
            try:
                await user_send(embed=embed, allowed_mentions=NO_MENTIONS)
                return
            except discord.HTTPException:
                logger.warning("could not DM the broadcast report to the poster")
        poster_id = str((item or {}).get("poster_id") or getattr(user, "id", "") or "")
        if poster_id.isdigit():
            try:
                fetched = await self.fetch_user(int(poster_id))
            except discord.HTTPException:
                fetched = None
            fetched_send = getattr(fetched, "send", None)
            if callable(fetched_send):
                try:
                    await fetched_send(embed=embed, allowed_mentions=NO_MENTIONS)
                    return
                except discord.HTTPException:
                    logger.warning("could not DM the broadcast report after fetching the poster")
        logger.warning("broadcast report was not delivered")

    async def _ephemeral(self, interaction: discord.Interaction, title: str, description: str, tone: str) -> None:
        embed = self._notice(title, description, tone)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not reply to a broadcast button")

    async def _clear_buttons(self, interaction: discord.Interaction) -> None:
        message = getattr(interaction, "message", None)
        edit = getattr(message, "edit", None)
        if callable(edit):
            try:
                await edit(view=None)
            except discord.HTTPException:
                logger.warning("could not clear broadcast buttons")
        self._register_buttons()

    async def toggle_recipients(self, interaction: discord.Interaction, message_id: str) -> None:
        message_id = str(message_id)
        user_id = str(interaction.user.id)
        item = self.pending.get(message_id)
        if item is None:
            await self._ephemeral(interaction, *self._claim_copy("missing"))
            return
        if str(item.get("poster_id")) != user_id:
            await self._ephemeral(interaction, *self._claim_copy("wrong_user"))
            return
        if item.get("status") != "pending":
            await self._ephemeral(interaction, "Not available", "This preview is no longer active.", "warning")
            return
        try:
            context = await self._context_for(message_id, item)
        except (SourceMissing, SourceUnavailable):
            await self._ephemeral(
                interaction,
                "Not available",
                "I couldn't read the original post, so I can't list the recipients.",
                "warning",
            )
            return
        if context.list_error or not context.recipients:
            await self._ephemeral(
                interaction,
                "Recipients",
                context.list_error or "There is nobody to list.",
                "warning",
            )
            return
        visible = not bool(item.get("show_recipients"))
        if not self.pending.set_show_recipients(message_id, visible):
            await self._ephemeral(interaction, "Not available", "This preview is no longer active.", "warning")
            return
        batches = self._batches_for(context, expanded=visible)
        view = self._preview_view(message_id, context, expanded=visible)
        embeds = list(batches[0].embeds) if batches else []
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(embeds=embeds, view=view)
            elif interaction.message is not None:
                await interaction.message.edit(embeds=embeds, view=view)
        except (discord.HTTPException, AttributeError):
            logger.warning("could not update the recipient list")
            await self._ephemeral(interaction, "Not updated", "I couldn't update the recipient list.", "warning")

    async def _try_clear_preview(self, item: dict) -> None:
        channel_id = item.get("preview_channel_id")
        message_id = item.get("preview_message_id")
        if not channel_id or not message_id:
            return
        channel = await self._channel(str(channel_id))
        fetch = getattr(channel, "fetch_message", None)
        if not callable(fetch):
            return
        try:
            message = await fetch(int(message_id))
            await message.edit(view=None)
        except (discord.HTTPException, TypeError, ValueError):
            logger.warning("could not clear a preview after restart")
        self._register_buttons()

    async def _build_context(self, message, jump: str) -> PreviewContext:
        try:
            payloads, problems = await read_attachments(getattr(message, "attachments", ()) or ())
        except Exception:
            logger.exception("could not read preview attachments")
            payloads, problems = [], ["attachments could not be copied"]
        list_error = None
        try:
            recipients = await self._resolve_recipients(str(getattr(getattr(message, "author", None), "id", "") or ""))
        except MemberListUnavailable as exc:
            recipients = ()
            list_error = preview_list_message(exc)
        recipients = self._named(recipients, hint=getattr(message, "author", None))
        return PreviewContext(
            text=str(getattr(message, "content", "") or ""),
            jump_url=jump,
            payloads=payloads,
            problems=problems,
            recipients=recipients,
            list_error=list_error,
            test_mode=self.settings.broadcast_test_mode,
        )

    async def _context_for(self, message_id: str, item: dict) -> PreviewContext:
        cached = self._contexts.get(message_id)
        if cached is not None:
            return cached
        source = await self._load_source(item)
        jump = message_jump_url(item.get("guild_id"), item.get("channel_id"), message_id)
        context = await self._build_context(source, jump)
        self._contexts[message_id] = context
        self._sources[message_id] = source
        return context

    def _batches_for(self, context: PreviewContext, *, expanded: bool) -> list[OutboundBatch]:
        banner_file, banner_url = self._banner_parts()
        preview = compose_preview_embeds(
            test_mode=context.test_mode,
            recipients=context.recipients,
            expanded=expanded,
            list_error=context.list_error,
            avatar_url=avatar_url_from(self),
            author=self.settings.broadcast_author,
            footer=self.settings.broadcast_footer,
            color=self.settings.broadcast_embed_color,
        )
        return plan_outbound_messages(
            prefix_embeds=preview,
            text=context.text,
            jump_url=context.jump_url,
            payloads=context.payloads,
            problems=context.problems,
            avatar_url=avatar_url_from(self),
            banner=banner_file,
            banner_place="prefix",
            author=self.settings.broadcast_author,
            footer=self.settings.broadcast_footer,
            color=self.settings.broadcast_embed_color,
            banner_url=banner_url,
        )

    def _preview_view(self, message_id: str, context: PreviewContext, *, expanded: bool) -> BroadcastPreviewView:
        include = context.list_error is None and len(context.recipients) > 0
        return BroadcastPreviewView(message_id, expanded=expanded, include_people=include)

    async def _deliver_batches(self, message, batches: list[OutboundBatch], view):
        if not batches:
            raise PreviewDeliveryError(PREVIEW_DM_FAILED)
        first, *rest = batches
        kwargs = {
            "embeds": list(first.embeds),
            "view": view,
            "allowed_mentions": NO_MENTIONS,
        }
        files = files_from_payloads(list(first.payloads))
        if files:
            kwargs["files"] = files
        sent = await deliver_private_preview(message, **kwargs)
        for batch in rest:
            await self._send_extra(message, sent, batch)
        return sent

    async def _send_extra(self, message, sent, batch: OutboundBatch) -> None:
        kwargs = {"allowed_mentions": NO_MENTIONS}
        if batch.embeds:
            kwargs["embeds"] = list(batch.embeds)
        files = files_from_payloads(list(batch.payloads))
        if files:
            kwargs["files"] = files
        channel = getattr(sent, "channel", None)
        send = getattr(channel, "send", None)
        try:
            if callable(send):
                await send(**kwargs)
                return
            author_send = getattr(getattr(message, "author", None), "send", None)
            if callable(author_send):
                await author_send(**kwargs)
        except discord.HTTPException:
            logger.warning("could not send the rest of the preview files")

    async def _post_log(self, record: dict) -> None:
        channel_id = self.settings.broadcast_log_channel_id
        if not channel_id:
            return
        if str(channel_id) == str(self.settings.broadcast_channel_id):
            logger.warning("refusing to post broadcast logs in the source channel")
            return
        channel = await self._channel(str(channel_id))
        send = getattr(channel, "send", None)
        if not callable(send):
            logger.warning("broadcast log channel unavailable")
            return
        text = format_log_line(record)
        for secret in self.settings.secrets:
            if secret and len(secret) >= 8:
                text = text.replace(secret, "***")
        try:
            await send(text[:1900], allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            logger.warning("broadcast log channel send failed")

    def _write(self, record: dict) -> None:
        try:
            self.log.write(record)
        except Exception:
            logger.exception("could not write the broadcast log")

    def _record(self, message_id: str, **kwargs) -> dict:
        return build_log_record(
            poster_id=kwargs.pop("poster_id"),
            message_id=message_id,
            channel_id=kwargs.pop("channel_id"),
            guild_id=kwargs.pop("guild_id"),
            mode=mode_name(self.settings.broadcast_test_mode),
            **kwargs,
        )

    def _record_from_item(self, item: dict, **kwargs) -> dict:
        return self._record(
            str(item.get("message_id")),
            poster_id=str(item.get("poster_id") or ""),
            channel_id=str(item.get("channel_id") or ""),
            guild_id=str(item.get("guild_id") or self.settings.broadcast_guild_id),
            recipient_count=kwargs.pop("recipient_count", 0),
            delivered=kwargs.pop("delivered", 0),
            failed=kwargs.pop("failed", []),
            **kwargs,
        )

    def _record_for_recovered(self, item: dict) -> dict:
        status = str(item.get("status") or "interrupted")
        cancelled = status == "cancelled"
        reason = item.get("reason")
        if status == "interrupted":
            reason = reason or "restarted while sending; not resumed"
        return self._record_from_item(
            item,
            status=status,
            cancelled=cancelled,
            reason=reason,
        )

    def _claim_copy(self, status: str) -> tuple[str, str, str]:
        if status == "wrong_user":
            return ("Not for you", "Only the person who posted this can send or cancel it.", "warning")
        if status == "cancelled":
            return ("Cancelled", "This was cancelled. Nothing was sent.", "info")
        if status == "already":
            return ("Already sent", "This broadcast was already sent or is already going out.", "warning")
        return ("Not sent", "This preview is no longer active. Nothing was sent.", "warning")

    def _in_broadcast_guild(self, interaction: discord.Interaction) -> bool:
        guild = getattr(interaction, "guild", None)
        guild_id = str(getattr(guild, "id", "") or getattr(interaction, "guild_id", "") or "")
        return bool(guild_id) and guild_id == str(self.settings.broadcast_guild_id)

    def _manage_guild(self, interaction: discord.Interaction) -> bool:
        perms = getattr(getattr(interaction, "user", None), "guild_permissions", None)
        return bool(getattr(perms, "manage_guild", False))

    def _can_manage(self, interaction: discord.Interaction) -> bool:
        user = getattr(interaction, "user", None)
        return can_manage_broadcast(
            user_id=str(getattr(user, "id", "") or ""),
            poster_ids=self.settings.broadcast_poster_ids,
            manage_guild=self._manage_guild(interaction),
        )

    async def opt_in_alerts(self, interaction: discord.Interaction) -> None:
        if not self._in_broadcast_guild(interaction):
            await self._ephemeral(interaction, "Not available", "DM alerts are only for this server.", "warning")
            return
        user = getattr(interaction, "user", None)
        if user is None or bool(getattr(user, "bot", False)):
            await self._ephemeral(interaction, "Not available", "This button is for members.", "warning")
            return
        user_id = str(user.id)
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not defer an opt-in click")
        send = getattr(user, "send", None)
        if not callable(send):
            await self._ephemeral(
                interaction,
                "Not opted in",
                "I couldn't open a DM with you, so you are not opted in. Press Opt in to DM Alerts again.",
                "warning",
            )
            return
        try:
            await send(
                content=broadcast_optin_confirmation(self.settings.broadcast_alerts_label),
                allowed_mentions=NO_MENTIONS,
            )
        except Exception as exc:
            reason = failure_reason(exc)
            logger.info("opt-in confirmation DM failed user=%s reason=%s", user_id, reason)
            if "50007" in reason or "DMs closed" in reason:
                await self._ephemeral(interaction, "DMs are closed", OPTIN_DM_CLOSED, "warning")
                return
            await self._ephemeral(
                interaction,
                "Not opted in",
                "I couldn't send the confirmation DM, so you are not opted in. Press Opt in to DM Alerts again.",
                "warning",
            )
            return
        already = self.optins.is_opted_in(user_id)
        self.optins.opt_in(user_id)
        if already:
            await self._ephemeral(
                interaction,
                "Already opted in",
                "You're already opted in to DM alerts. I sent the confirmation DM again.",
                "success",
            )
            return
        await self._ephemeral(
            interaction,
            "Opted in",
            "You're opted in to DM alerts. Check your DMs for the confirmation.",
            "success",
        )

    async def opt_out_alerts(self, interaction: discord.Interaction) -> None:
        if not self._in_broadcast_guild(interaction):
            await self._ephemeral(interaction, "Not available", "DM alerts are only for this server.", "warning")
            return
        user_id = str(getattr(getattr(interaction, "user", None), "id", "") or "")
        removed = self.optins.opt_out(user_id)
        if removed:
            await self._ephemeral(
                interaction,
                "Opted out",
                "You're opted out. You won't get DM alerts. You can opt in again anytime.",
                "info",
            )
            return
        await self._ephemeral(
            interaction,
            "Not opted in",
            "You weren't opted in to DM alerts.",
            "info",
        )

    async def post_optin_panel(self, interaction: discord.Interaction, channel=None) -> None:
        if not self._can_manage(interaction):
            await self._ephemeral(
                interaction,
                "Not allowed",
                "Only a broadcast poster or someone with Manage Server can post the DM alerts panel.",
                "warning",
            )
            return
        target = channel or getattr(interaction, "channel", None)
        if target is None or not hasattr(target, "send"):
            await self._ephemeral(interaction, "Not posted", "I couldn't find a channel for the panel.", "warning")
            return
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not defer the panel command")
        posted = await self._install_optin_panel(target)
        if posted:
            await self._ephemeral(interaction, "Panel ready", "The DM alerts panel is in that channel.", "success")
            return
        await self._ephemeral(interaction, "Not posted", "I couldn't post the DM alerts panel.", "error")

    async def show_optins(self, interaction: discord.Interaction) -> None:
        if not self._can_manage(interaction):
            await self._ephemeral(
                interaction,
                "Not allowed",
                "Only a broadcast poster or someone with Manage Server can see who opted in.",
                "warning",
            )
            return
        records = self.optins.records()
        names = {}
        for item in records:
            user_id = str(item.get("user_id") or "")
            user = self._cached_user(user_id)
            if user is None:
                continue
            username = str(getattr(user, "name", "") or "")
            display = str(getattr(user, "display_name", None) or getattr(user, "global_name", None) or username)
            if display and username:
                names[user_id] = f"{display} (@{username})"
            elif display or username:
                names[user_id] = display or f"@{username}"
        count = len(records)
        noun = "creator" if count == 1 else "creators"
        body = f"{count} opted-in {noun}.\n\n{optin_summary_lines(records, names)}"
        await self._ephemeral(interaction, "DM alert opt-ins", body, "info")

    async def ensure_optin_panel(self) -> None:
        channel_id = self.settings.broadcast_optin_channel_id
        if not channel_id:
            return
        channel = await self._channel(str(channel_id))
        if channel is None or not hasattr(channel, "send"):
            logger.warning("opt-in channel %s is not available", channel_id)
            return
        await self._install_optin_panel(channel)

    def _from_us(self, message) -> bool:
        return self.user is not None and getattr(getattr(message, "author", None), "id", None) == self.user.id

    def _is_optin_panel(self, message) -> bool:
        if not self._from_us(message):
            return False
        for row in getattr(message, "components", ()) or ():
            for child in getattr(row, "children", ()) or ():
                custom_id = getattr(child, "custom_id", None)
                if custom_id in {OPTIN_BUTTON_ID, OPTOUT_BUTTON_ID}:
                    return True
        return False

    async def _find_optin_panel(self, channel):
        pins = getattr(channel, "pins", None)
        if callable(pins):
            try:
                pinned = pins()
                if hasattr(pinned, "__await__"):
                    pinned = await pinned
            except discord.HTTPException:
                logger.warning("could not read pins in the opt-in channel")
                pinned = []
            for message in pinned or ():
                if self._is_optin_panel(message):
                    return message
        history = getattr(channel, "history", None)
        if not callable(history):
            return None
        try:
            async for message in history(limit=200):
                if self._is_optin_panel(message):
                    return message
        except discord.HTTPException:
            logger.warning("could not read opt-in channel history")
        except TypeError:
            return None
        return None

    async def _install_optin_panel(self, channel) -> bool:
        existing = await self._find_optin_panel(channel)
        banner_file, banner_url = self._banner_parts()
        embed = optin_panel_embed(
            avatar_url=avatar_url_from(self),
            banner_filename=banner_file.filename if banner_file is not None else None,
            banner_url=banner_url,
            author=self.settings.broadcast_author,
            footer=self.settings.broadcast_footer,
            color=self.settings.broadcast_embed_color,
        )
        view = BroadcastOptInView()
        files = files_from_payloads([banner_file]) if banner_file is not None else []
        if existing is not None:
            edit_args = {"content": None, "embed": embed, "view": view}
            if files:
                edit_args["attachments"] = files
            try:
                await existing.edit(**edit_args)
            except discord.HTTPException:
                logger.exception("could not update the opt-in panel")
                return False
            message = existing
        else:
            send_args = {"embed": embed, "view": view, "allowed_mentions": NO_MENTIONS}
            if files:
                send_args["file"] = files[0]
            try:
                message = await channel.send(**send_args)
            except discord.HTTPException:
                logger.exception("could not post the opt-in panel")
                return False
        if getattr(message, "pinned", False):
            return True
        pin = getattr(message, "pin", None)
        if not callable(pin):
            return True
        try:
            await pin(reason="DM alerts opt-in")
        except discord.Forbidden:
            logger.warning("cannot pin the opt-in panel; grant Manage Messages")
        except discord.HTTPException:
            logger.warning("could not pin the opt-in panel")
        return True


def _register_broadcast_commands(bot: BroadcastBot) -> None:
    @bot.tree.command(name="broadcast-panel", description="Post or refresh the DM alerts opt-in panel")
    @app_commands.describe(channel="Channel for the panel. Defaults to this channel.")
    async def broadcast_panel(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        await bot.post_optin_panel(interaction, channel)

    @bot.tree.command(name="broadcast-optins", description="Show how many creators opted in to DM alerts")
    async def broadcast_optins(interaction: discord.Interaction) -> None:
        await bot.show_optins(interaction)
