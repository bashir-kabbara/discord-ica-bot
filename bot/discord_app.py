"""discord.py wiring. Message Content Intent is required for plain sentences."""

from __future__ import annotations

import asyncio
import logging
import re

import discord
from discord import app_commands

from bot.assistant import AssistantResult
from bot.audit import format_staff_line
from bot.config import Settings
from bot.handler import REPLY_GENERIC_ERROR, Handler
from bot.pending import PendingStore
from bot.report import ReportService, open_report_modal
from bot.presentation import (
    BOT_NAME,
    NAP_TEXT,
    TITLES,
    WELCOME_BUTTON_ID,
    WELCOME_CONTENT,
    WELCOME_DESCRIPTION,
    WELCOME_MARKER,
    apply_avatar,
    embed_for_reply,
    make_embed,
    nap_embed,
    welcome_embed,
)
from bot.routing import accepts_context
from bot.views import AccessView, CancelButton, ConfirmButton, ConfirmView

logger = logging.getLogger(__name__)

_MENTION_RE = re.compile(r"<@[!&]?\d+>")
_LINK_RE = re.compile(r"https?://\S+")
_USER_MENTIONS = discord.AllowedMentions(users=True, everyone=False, roles=False)
_NO_MENTIONS = discord.AllowedMentions.none()
_OFFLINE_HINT = WELCOME_DESCRIPTION


def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.message_content = True
    return intents


def _visible_text(message: discord.Message, bot_id: int | None) -> str:
    text = message.content or ""
    if bot_id is not None:
        text = text.replace(f"<@{bot_id}>", " ").replace(f"<@!{bot_id}>", " ")
    return " ".join(text.split())


def _thread_name(text: str) -> str:
    cleaned = _MENTION_RE.sub("", text or "")
    cleaned = _LINK_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        cleaned = "ProfitBuddy access"
    if len(cleaned) > 80:
        cleaned = cleaned[:77].rstrip() + "..."
    return cleaned


def _is_welcome(message: discord.Message) -> bool:
    """True when this is the welcome message, so a restart edits it instead of posting another."""
    content = message.content or ""
    if WELCOME_MARKER and WELCOME_MARKER in content:
        return True
    for row in message.components:
        for child in getattr(row, "children", ()) or ():
            if getattr(child, "custom_id", None) == WELCOME_BUTTON_ID:
                return True
    return False


class ProfitBuddyBot(discord.Client):
    bot_display_name = BOT_NAME

    def __init__(self, settings: Settings, handler: Handler, assistant=None, reports: ReportService | None = None):
        super().__init__(intents=build_intents())
        self.settings = settings
        self.handler = handler
        self.assistant = assistant
        self.reports = reports or ReportService(clickup=None, list_id=None)
        self.report_channel_id = settings.report_channel_id
        self.pending = PendingStore()
        self.tree = app_commands.CommandTree(self)
        _register_commands(self)

    async def setup_hook(self) -> None:
        self.add_view(AccessView())
        self.add_dynamic_items(ConfirmButton, CancelButton)
        if self.settings.guild_id:
            guild = discord.Object(id=int(self.settings.guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("synced slash commands to guild %s", self.settings.guild_id)
        else:
            await self.tree.sync()
            logger.info("synced global slash commands")

    async def on_ready(self) -> None:
        user = self.user
        logger.info("logged in as %s", user)
        try:
            await self.ensure_welcome()
        except Exception:
            logger.exception("welcome message setup failed")

    async def on_message(self, message: discord.Message) -> None:
        if not self._message_in_scope(message):
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        text = _visible_text(message, self.user.id if self.user else None)
        addressed = self._addressed(message)
        if self.assistant is not None:
            if not text and not addressed:
                return
            try:
                result = await self.assistant.respond(
                    user_id=str(message.author.id),
                    text=text or "Hello",
                )
            except Exception:
                logger.exception("assistant failed")
                result = AssistantResult(
                    text=NAP_TEXT,
                    tone="warning",
                    napping=True,
                    staff_note="assistant failed",
                )
            await self._deliver_assistant(message, result)
            return
        if not text:
            return
        try:
            outcome = await asyncio.to_thread(
                self.handler.handle,
                discord_user_id=str(message.author.id),
                text=text,
            )
        except Exception:
            logger.error("message handling failed")
            return
        if outcome.reply:
            await self._deliver(message, embed_for_reply(outcome.reply), None)
            await self._staff(outcome)
            return
        if addressed:
            await self._deliver(
                message,
                make_embed("Here to help", _OFFLINE_HINT, tone="info"),
                AccessView(),
            )

    async def confirm_pending(self, interaction: discord.Interaction, token: str) -> None:
        if not await self.interaction_in_scope(interaction):
            await interaction.response.send_message(
                embed=self.branded(
                    make_embed(
                        "Wrong channel",
                        "This only works in the ProfitBuddy access channel.",
                        tone="warning",
                    )
                ),
                ephemeral=True,
            )
            return
        taken = self.pending.take(token, str(interaction.user.id))
        if taken.status != "ok" or taken.action is None:
            notice = (
                "That confirmation is for the person who asked."
                if taken.status == "wrong_user"
                else "That confirmation expired. Ask again if you still want to change the account."
            )
            await interaction.response.send_message(
                embed=self.branded(make_embed("Heads up", notice, tone="warning")),
                ephemeral=True,
            )
            if taken.status != "wrong_user":
                await self._clear_buttons(interaction)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            outcome = await asyncio.to_thread(
                self.handler.handle,
                discord_user_id=str(interaction.user.id),
                text=taken.action.email,
                forced_action=taken.action.action,
            )
        except Exception:
            logger.error("confirmed action failed")
            await interaction.followup.send(
                embed=self.branded(embed_for_reply(REPLY_GENERIC_ERROR)),
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            embed=self.branded(embed_for_reply(outcome.reply or "Nothing to do.")),
            ephemeral=True,
        )
        await self._clear_buttons(interaction)
        await self._staff(outcome)

    async def cancel_pending(self, interaction: discord.Interaction, token: str) -> None:
        if not await self.interaction_in_scope(interaction):
            await interaction.response.send_message(
                embed=self.branded(
                    make_embed(
                        "Wrong channel",
                        "This only works in the ProfitBuddy access channel.",
                        tone="warning",
                    )
                ),
                ephemeral=True,
            )
            return
        taken = self.pending.take(token, str(interaction.user.id))
        if taken.status == "wrong_user":
            await interaction.response.send_message(
                embed=self.branded(
                    make_embed(
                        "Heads up",
                        "That confirmation is for the person who asked.",
                        tone="warning",
                    )
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=self.branded(make_embed("Cancelled", "Nothing was changed. ✨", tone="info")),
            ephemeral=True,
        )
        await self._clear_buttons(interaction)

    async def interaction_in_scope(self, interaction: discord.Interaction) -> bool:
        channel = interaction.channel
        if channel is None and interaction.channel_id is not None:
            channel = self.get_channel(interaction.channel_id)
            if channel is None:
                try:
                    channel = await self.fetch_channel(interaction.channel_id)
                except discord.HTTPException:
                    channel = None
        parent = getattr(channel, "parent_id", None) if channel is not None else None
        return accepts_context(
            author_is_bot=False,
            is_dm=interaction.guild is None,
            channel_id=interaction.channel_id,
            configured_channel_id=self.settings.channel_id,
            parent_channel_id=parent,
        )

    async def ensure_welcome(self) -> None:
        channel = self.get_channel(int(self.settings.channel_id))
        if channel is None:
            channel = await self.fetch_channel(int(self.settings.channel_id))
        if not hasattr(channel, "send") or not hasattr(channel, "history"):
            logger.warning("access channel cannot take a welcome message")
            return
        existing = await self._find_welcome(channel)
        embed = self.branded(welcome_embed())
        view = AccessView()
        if existing is not None:
            try:
                await existing.edit(content=WELCOME_CONTENT, embed=embed, view=view)
            except discord.HTTPException:
                logger.exception("could not update welcome message")
                return
            message = existing
        else:
            try:
                message = await channel.send(content=WELCOME_CONTENT, embed=embed, view=view)
            except discord.HTTPException:
                logger.exception("could not post welcome message")
                return
        if getattr(message, "pinned", False):
            return
        try:
            await message.pin(reason="ProfitBuddy access help")
        except discord.Forbidden:
            logger.warning("cannot pin the welcome message; grant Manage Messages")
        except discord.HTTPException:
            logger.warning("could not pin the welcome message")

    async def _find_welcome(self, channel):
        try:
            pins = await channel.pins()
        except discord.HTTPException:
            logger.warning("could not read pins in the access channel")
            pins = []
        for message in pins:
            if self._from_us(message) and _is_welcome(message):
                return message
        try:
            async for message in channel.history(limit=200):
                if self._from_us(message) and _is_welcome(message):
                    return message
        except discord.HTTPException:
            logger.warning("could not read channel history for the welcome message")
        return None

    def reply_embed(self, title: str, text: str, tone: str = "info") -> discord.Embed:
        return self.branded(make_embed(title, text, tone=tone))

    def branded(self, embed: discord.Embed) -> discord.Embed:
        url = None
        if self.user is not None:
            url = self.user.display_avatar.url
        return apply_avatar(embed, url)

    def _from_us(self, message: discord.Message) -> bool:
        return self.user is not None and message.author.id == self.user.id

    def _message_in_scope(self, message: discord.Message) -> bool:
        return accepts_context(
            author_is_bot=message.author.bot,
            is_dm=message.guild is None,
            channel_id=message.channel.id,
            configured_channel_id=self.settings.channel_id,
            parent_channel_id=getattr(message.channel, "parent_id", None),
        )

    def _addressed(self, message: discord.Message) -> bool:
        me = self.user
        if me is None:
            return False
        if me in message.mentions:
            return True
        reference = message.reference
        resolved = getattr(reference, "resolved", None) if reference is not None else None
        author = getattr(resolved, "author", None)
        return author is not None and author.id == me.id

    async def _deliver_assistant(self, message: discord.Message, result: AssistantResult) -> None:
        view = None
        if result.napping:
            embed = nap_embed()
            view = AccessView()
        elif result.pending_action and result.pending_email:
            token = self.pending.put(
                user_id=str(message.author.id),
                email=result.pending_email,
                action=result.pending_action,
            )
            embed = make_embed("Please confirm", result.text, tone="warning")
            view = ConfirmView(token)
        else:
            embed = make_embed(TITLES.get(result.tone, TITLES["info"]), result.text, tone=result.tone)
        await self._deliver(message, embed, view)
        if result.staff_note:
            await self._staff_note(result.staff_note)
        if result.events:
            await self._staff(result)

    async def _deliver(self, message: discord.Message, embed: discord.Embed, view) -> None:
        embed = self.branded(embed)
        if isinstance(message.channel, discord.Thread):
            try:
                await message.channel.send(embed=embed, view=view, allowed_mentions=_NO_MENTIONS)
            except discord.HTTPException:
                logger.exception("failed to send thread reply")
            return
        existing = getattr(message, "thread", None)
        if existing is not None:
            try:
                await existing.send(embed=embed, view=view, allowed_mentions=_NO_MENTIONS)
                return
            except discord.HTTPException:
                logger.warning("could not send into the existing thread")
        try:
            thread = await message.create_thread(
                name=_thread_name(message.content),
                auto_archive_duration=1440,
            )
            await thread.send(embed=embed, view=view, allowed_mentions=_NO_MENTIONS)
            return
        except discord.HTTPException as exc:
            logger.warning(
                "could not open a thread (status=%s); replying in the channel",
                getattr(exc, "status", None),
            )
        try:
            await message.reply(
                content=message.author.mention,
                embed=embed,
                view=view,
                mention_author=False,
                allowed_mentions=_USER_MENTIONS,
            )
        except discord.HTTPException:
            logger.exception("failed to send reply")

    async def _clear_buttons(self, interaction: discord.Interaction) -> None:
        try:
            if interaction.message is not None:
                await interaction.message.edit(view=None)
        except discord.HTTPException:
            logger.warning("could not clear confirmation buttons")

    async def _staff(self, outcome) -> None:
        if not outcome.events:
            return
        channel = await self._log_channel()
        if channel is None:
            return
        lines = [format_staff_line(event) for event in outcome.events]
        try:
            await channel.send("\n".join(lines)[:1900])
        except discord.HTTPException:
            logger.warning("staff log send failed")

    async def _staff_note(self, text: str) -> None:
        channel = await self._log_channel()
        if channel is None:
            return
        if str(channel.id) == str(self.settings.channel_id):
            logger.warning("refusing to post assistant errors in the public access channel")
            return
        try:
            await channel.send(text[:1900])
        except discord.HTTPException:
            logger.warning("staff log send failed")

    async def _log_channel(self):
        log_id = self.settings.log_channel_id
        if not log_id:
            return None
        channel = self.get_channel(int(log_id))
        if channel is None:
            try:
                channel = await self.fetch_channel(int(log_id))
            except discord.HTTPException:
                logger.warning("staff log channel unavailable")
                return None
        return channel


def _register_commands(bot: ProfitBuddyBot) -> None:
    handler = bot.handler

    async def run(interaction: discord.Interaction, action: str, email: str) -> None:
        if not await bot.interaction_in_scope(interaction):
            await interaction.response.send_message(
                embed=bot.branded(
                    make_embed(
                        "Wrong channel",
                        "This only works in the ProfitBuddy access channel.",
                        tone="warning",
                    )
                ),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        try:
            outcome = await asyncio.to_thread(
                handler.handle,
                discord_user_id=str(interaction.user.id),
                text=email,
                forced_action=action,
            )
        except Exception:
            logger.error("slash command failed")
            try:
                await interaction.followup.send(
                    content=interaction.user.mention,
                    embed=bot.branded(embed_for_reply(REPLY_GENERIC_ERROR)),
                    allowed_mentions=_USER_MENTIONS,
                )
            except discord.HTTPException:
                logger.error("failed to send slash command reply")
            return
        text = outcome.reply or "Nothing to do."
        try:
            await interaction.followup.send(
                content=interaction.user.mention,
                embed=bot.branded(embed_for_reply(text)),
                allowed_mentions=_USER_MENTIONS,
            )
        except discord.HTTPException:
            logger.error("failed to send slash command reply")
        await bot._staff(outcome)

    @bot.tree.command(
        name="access",
        description="Resend ProfitBuddy access for your own SideShift email",
    )
    @app_commands.describe(email="Email on your SideShift creator account")
    async def access(interaction: discord.Interaction, email: str) -> None:
        await run(interaction, "resend", email)

    @bot.tree.command(
        name="recreate",
        description="Recreate your own ProfitBuddy account if it is broken",
    )
    @app_commands.describe(email="Email on your SideShift creator account")
    async def recreate(interaction: discord.Interaction, email: str) -> None:
        await run(interaction, "recreate", email)

    @bot.tree.command(
        name="remove",
        description="Remove your own ProfitBuddy account",
    )
    @app_commands.describe(email="Email on your SideShift creator account")
    async def remove(interaction: discord.Interaction, email: str) -> None:
        await run(interaction, "delete", email)

    @bot.tree.command(
        name="report",
        description="Tell the tech team something isn't working",
    )
    async def report(interaction: discord.Interaction) -> None:
        await open_report_modal(interaction, "pb")
