"""discord.py wiring for the Base Access Helper. Needs Message Content Intent."""

from __future__ import annotations

import asyncio
import logging
import re

import discord
from discord import app_commands

from bot.audit import format_staff_line
from bot.parse import extract_emails
from bot.report import ReportService, open_report_modal
from bot.routing import accepts_context
from base_bot.assistant import BaseAssistantResult
from base_bot.config import BaseSettings
from base_bot.handler import LINK_HINT, REPLY_ERROR, BaseHandler, link_line
from base_bot.presentation import (
    BOT_NAME,
    TITLES,
    WELCOME_BUTTON_ID,
    WELCOME_MARKER,
    make_embed,
    nap_embed,
    welcome_embed,
)
from base_bot.views import BaseView

logger = logging.getLogger(__name__)

_NO_MENTIONS = discord.AllowedMentions.none()
_USER_MENTIONS = discord.AllowedMentions(users=True, everyone=False, roles=False)
_TOPIC_RE = re.compile(r"\b(base|course|training|access|login|log in|sign ?up|enrol\w*|register\w*)\b", re.I)
_MENTION_RE = re.compile(r"<@[!&]?\d+>")


def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.message_content = True
    return intents


def _is_welcome(message: discord.Message) -> bool:
    if WELCOME_MARKER in (message.content or ""):
        return True
    for row in message.components:
        for child in getattr(row, "children", ()) or ():
            if getattr(child, "custom_id", None) == WELCOME_BUTTON_ID:
                return True
    return False


def wants_reply_without_ai(text: str) -> bool:
    """With no Claude key, only answer messages that carry an email or are about Base access."""
    return bool(extract_emails(text)) or bool(_TOPIC_RE.search(text or ""))


class BaseAccessBot(discord.Client):
    bot_display_name = BOT_NAME

    def __init__(
        self,
        settings: BaseSettings,
        handler: BaseHandler,
        *,
        assistant=None,
        reports: ReportService | None = None,
    ):
        super().__init__(intents=build_intents())
        self.settings = settings
        self.handler = handler
        self.assistant = assistant
        self.reports = reports or ReportService(clickup=None, list_id=None)
        self.report_channel_id = settings.report_channel_id
        self.tree = app_commands.CommandTree(self)
        _register_commands(self)

    # ---- lifecycle -------------------------------------------------------
    async def setup_hook(self) -> None:
        self.add_view(BaseView())
        if self.settings.guild_id:
            guild = discord.Object(id=int(self.settings.guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self) -> None:
        logger.info("logged in as %s (provider=%s)", self.user, self.settings.provider)
        try:
            await self.ensure_welcome()
        except Exception:
            logger.exception("welcome message setup failed")

    # ---- branding ----------------------------------------------------------
    def _avatar(self) -> str | None:
        return str(self.user.display_avatar.url) if self.user is not None else None

    def reply_embed(self, title: str, text: str, tone: str = "info") -> discord.Embed:
        return make_embed(title, text, tone=tone, avatar_url=self._avatar())

    def outcome_embed(self, text: str, tone: str) -> discord.Embed:
        return self.reply_embed(TITLES.get(tone, TITLES["info"]), text, tone)

    # ---- scope -------------------------------------------------------------
    async def interaction_in_scope(self, interaction: discord.Interaction) -> bool:
        channel = interaction.channel
        if channel is None and interaction.channel_id is not None:
            channel = self.get_channel(interaction.channel_id)
        parent = getattr(channel, "parent_id", None) if channel is not None else None
        return accepts_context(
            author_is_bot=False,
            is_dm=interaction.guild is None,
            channel_id=interaction.channel_id,
            configured_channel_id=self.settings.channel_id,
            parent_channel_id=parent,
        )

    async def send_wrong_channel(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=self.reply_embed("Wrong channel", "This only works in the Base access channel.", "warning"),
            ephemeral=True,
        )

    async def send_generic_error(self, interaction: discord.Interaction) -> None:
        embed = self.outcome_embed(REPLY_ERROR, "error")
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send error reply")

    # ---- the one action ------------------------------------------------------
    async def run_request(self, interaction: discord.Interaction, text: str, *, ephemeral: bool) -> None:
        if not await self.interaction_in_scope(interaction):
            await self.send_wrong_channel(interaction)
            return
        await interaction.response.defer(ephemeral=ephemeral)
        try:
            outcome = await asyncio.to_thread(
                self.handler.handle,
                discord_user_id=str(interaction.user.id),
                text=text,
                discord_name=str(interaction.user.name),
            )
        except Exception:
            logger.error("base request failed")
            await self.send_generic_error(interaction)
            return
        text = outcome.reply
        if outcome.private_link:
            text = f"{text}\n\n{link_line(outcome.private_link) if ephemeral else LINK_HINT}"
        kwargs = {"embed": self.outcome_embed(text, outcome.tone), "view": BaseView()}
        if ephemeral:
            await interaction.followup.send(ephemeral=True, **kwargs)
        else:
            await interaction.followup.send(
                content=interaction.user.mention, allowed_mentions=_USER_MENTIONS, **kwargs
            )
        await self._staff_events(outcome.events)

    # ---- chat ------------------------------------------------------------------
    async def on_message(self, message: discord.Message) -> None:
        if not accepts_context(
            author_is_bot=message.author.bot,
            is_dm=message.guild is None,
            channel_id=message.channel.id,
            configured_channel_id=self.settings.channel_id,
            parent_channel_id=getattr(message.channel, "parent_id", None),
        ):
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        text = " ".join(_MENTION_RE.sub(" ", message.content or "").split())
        mentioned = self.user is not None and self.user in message.mentions
        if not text and not mentioned:
            return

        if self.assistant is not None:
            result: BaseAssistantResult = await self.assistant.respond(
                user_id=str(message.author.id), text=text or "Hello", discord_name=str(message.author.name)
            )
            if result.napping:
                await self._deliver(message, nap_embed(self._avatar()), BaseView())
            else:
                text = f"{result.text}\n\n{LINK_HINT}" if result.private_link else result.text
                await self._deliver(message, self.outcome_embed(text, result.tone), BaseView())
            if result.staff_note:
                await self._staff_text(result.staff_note)
            await self._staff_events(result.events)
            return

        if not (mentioned or wants_reply_without_ai(text)):
            return
        outcome = await asyncio.to_thread(
            self.handler.handle,
            discord_user_id=str(message.author.id),
            text=text,
            discord_name=str(message.author.name),
        )
        text = f"{outcome.reply}\n\n{LINK_HINT}" if outcome.private_link else outcome.reply
        await self._deliver(message, self.outcome_embed(text, outcome.tone), BaseView())
        await self._staff_events(outcome.events)

    async def _deliver(self, message: discord.Message, embed: discord.Embed, view) -> None:
        """Reply in a thread on their message, so emails don't clutter the channel."""
        if isinstance(message.channel, discord.Thread):
            target = message.channel
        else:
            target = getattr(message, "thread", None)
            if target is None:
                name = " ".join((message.content or "Base access").split())[:80] or "Base access"
                try:
                    target = await message.create_thread(name=name, auto_archive_duration=1440)
                except discord.HTTPException:
                    target = None
        try:
            if target is not None:
                await target.send(embed=embed, view=view, allowed_mentions=_NO_MENTIONS)
            else:
                await message.reply(embed=embed, view=view, mention_author=True)
        except discord.HTTPException:
            logger.exception("failed to send reply")

    # ---- welcome panel -----------------------------------------------------------
    async def ensure_welcome(self) -> None:
        channel = self.get_channel(int(self.settings.channel_id)) or await self.fetch_channel(
            int(self.settings.channel_id)
        )
        existing = None
        try:
            for message in await channel.pins():
                if self._from_us(message) and _is_welcome(message):
                    existing = message
                    break
            if existing is None:
                async for message in channel.history(limit=200):
                    if self._from_us(message) and _is_welcome(message):
                        existing = message
                        break
        except discord.HTTPException:
            logger.warning("could not read the Base channel to find the welcome panel")
        embed = welcome_embed(self._avatar())
        if existing is not None:
            await existing.edit(content=WELCOME_MARKER, embed=embed, view=BaseView())
            message = existing
        else:
            message = await channel.send(content=WELCOME_MARKER, embed=embed, view=BaseView())
        if not getattr(message, "pinned", False):
            try:
                await message.pin(reason="Base access help")
            except discord.HTTPException:
                logger.warning("cannot pin the Base welcome panel; grant Manage Messages")

    def _from_us(self, message: discord.Message) -> bool:
        return self.user is not None and message.author.id == self.user.id

    # ---- staff log -----------------------------------------------------------------
    async def _log_channel(self):
        log_id = self.settings.log_channel_id
        if not log_id or str(log_id) == str(self.settings.channel_id):
            return None
        channel = self.get_channel(int(log_id))
        if channel is None:
            try:
                channel = await self.fetch_channel(int(log_id))
            except discord.HTTPException:
                return None
        return channel

    async def _staff_events(self, events) -> None:
        if not events:
            return
        await self._staff_text("\n".join("[base] " + format_staff_line(e) for e in events))

    async def _staff_text(self, text: str) -> None:
        channel = await self._log_channel()
        if channel is None:
            return
        try:
            await channel.send(text[:1900], allowed_mentions=_NO_MENTIONS)
        except discord.HTTPException:
            logger.warning("staff log send failed")


def _register_commands(bot: BaseAccessBot) -> None:
    @bot.tree.command(name="base", description="Get free Base course access for your own SideShift email")
    @app_commands.describe(email="Email on your SideShift creator account")
    async def base(interaction: discord.Interaction, email: str) -> None:
        await bot.run_request(interaction, email, ephemeral=True)

    @bot.tree.command(name="report", description="Tell the tech team something isn't working")
    async def report(interaction: discord.Interaction) -> None:
        await open_report_modal(interaction, "base")
