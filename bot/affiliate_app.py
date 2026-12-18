"""Discord app for ICA Affiliate Link Helper.

A separate bot from ProfitBuddy Access Helper. It only listens in
#get-personal-affiliate-link. ProfitBuddy access, threads, and Claude are not
part of this process.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from bot.affiliate import (
    AFFILIATE_CHANNEL_NAME,
    REPLY_ERROR,
    find_named_channel,
    is_affiliate_context,
    preferred_guild_ids,
)
from bot.config import Settings
from bot.presentation import (
    AFFILIATE_AUTHOR,
    AFFILIATE_BOT_NAME,
    AFFILIATE_BUTTON_ID,
    AFFILIATE_FOOTER,
    AFFILIATE_LEGACY_MARKER,
    AFFILIATE_POINTER,
    AFFILIATE_POINTER_DELETE_AFTER,
    AFFILIATE_WRONG_CHANNEL,
    affiliate_banner_file,
    affiliate_embed,
    affiliate_reply_embed,
    avatar_url_from,
)
from bot.report import ReportService, open_report_modal
from bot.views import AffiliateEmailModal, AffiliateView

logger = logging.getLogger(__name__)

# View Channel, Send Messages, Manage Messages, Embed Links, Read Message History.
AFFILIATE_BOT_PERMISSIONS = 93184
AFFILIATE_OAUTH_SCOPES = ("bot", "applications.commands")

_NO_MENTIONS = discord.AllowedMentions.none()


def build_affiliate_intents() -> discord.Intents:
    """Guilds, guild messages, and message content. No member or presence intents."""
    intents = discord.Intents.none()
    intents.guilds = True
    intents.guild_messages = True
    intents.message_content = True
    return intents


class AffiliateBot(discord.Client):
    bot_display_name = AFFILIATE_BOT_NAME

    def __init__(self, settings: Settings, affiliate, reports: ReportService | None = None):
        super().__init__(intents=build_affiliate_intents())
        self.settings = settings
        self.affiliate = affiliate
        self.reports = reports or ReportService(clickup=None, list_id=None)
        self.report_channel_id = settings.report_channel_id
        self._resolved_affiliate_channel_id: str | None = None
        self.tree = app_commands.CommandTree(self)
        _register_commands(self)

    async def setup_hook(self) -> None:
        self.add_view(AffiliateView())
        if self.settings.guild_id:
            guild = discord.Object(id=int(self.settings.guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("synced slash commands to guild %s", self.settings.guild_id)
        else:
            await self.tree.sync()
            logger.info("synced global slash commands")

    async def on_ready(self) -> None:
        logger.info("logged in as %s", self.user)
        try:
            await self.ensure_affiliate_panel()
        except Exception:
            logger.exception("affiliate panel setup failed")

    async def on_message(self, message: discord.Message) -> None:
        if getattr(message.author, "bot", False):
            return
        if not self._message_in_affiliate(message):
            return
        await self._affiliate_pointer(message)

    def reply_embed(self, title: str, text: str, tone: str = "info") -> discord.Embed:
        return self.branded(affiliate_reply_embed(title, text, tone=tone))

    def branded(self, embed: discord.Embed) -> discord.Embed:
        url = None
        if self.user is not None:
            avatar = getattr(self.user, "display_avatar", None)
            url = getattr(avatar, "url", None)
        embed.set_footer(text=AFFILIATE_FOOTER)
        embed.set_author(name=AFFILIATE_AUTHOR, icon_url=url) if url else embed.set_author(name=AFFILIATE_AUTHOR)
        if url:
            embed.set_thumbnail(url=url)
        return embed

    def _message_in_affiliate(self, message: discord.Message) -> bool:
        channel = message.channel
        return is_affiliate_context(
            channel_id=getattr(channel, "id", None),
            channel_name=getattr(channel, "name", None),
            parent_channel_id=getattr(channel, "parent_id", None),
            configured_channel_id="",
            affiliate_channel_id=self.settings.affiliate_channel_id,
            resolved_channel_id=self._resolved_affiliate_channel_id,
            is_dm=message.guild is None,
        )

    async def interaction_in_affiliate(self, interaction: discord.Interaction) -> bool:
        channel = interaction.channel
        if channel is None and interaction.channel_id is not None:
            channel = self.get_channel(interaction.channel_id)
            if channel is None:
                try:
                    channel = await self.fetch_channel(interaction.channel_id)
                except discord.HTTPException:
                    channel = None
        channel_id = interaction.channel_id if channel is None else getattr(channel, "id", None)
        return is_affiliate_context(
            channel_id=channel_id,
            channel_name=getattr(channel, "name", None),
            parent_channel_id=getattr(channel, "parent_id", None),
            configured_channel_id="",
            affiliate_channel_id=self.settings.affiliate_channel_id,
            resolved_channel_id=self._resolved_affiliate_channel_id,
            is_dm=interaction.guild is None,
        )

    async def send_affiliate_wrong_channel(self, interaction: discord.Interaction) -> None:
        embed = self.branded(affiliate_reply_embed("Wrong channel", AFFILIATE_WRONG_CHANNEL, tone="warning"))
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send affiliate channel warning")

    async def answer_affiliate(self, interaction: discord.Interaction, email: str) -> None:
        if not await self.interaction_in_affiliate(interaction):
            await self.send_affiliate_wrong_channel(interaction)
            return
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        try:
            outcome = await asyncio.to_thread(
                self.affiliate.lookup,
                discord_user_id=str(interaction.user.id),
                email=email,
            )
        except Exception:
            logger.error("affiliate lookup failed")
            embed = self.branded(affiliate_reply_embed("Let's try that again", REPLY_ERROR, tone="error"))
            try:
                await interaction.followup.send(embed=embed, ephemeral=True)
            except discord.HTTPException:
                logger.error("failed to send affiliate link reply")
            return
        embed = self.branded(affiliate_reply_embed(outcome.title, outcome.reply, tone=outcome.tone))
        try:
            await interaction.followup.send(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.error("failed to send affiliate link reply")

    async def ensure_affiliate_panel(self) -> None:
        channel = await self.resolve_affiliate_channel()
        if channel is None or not hasattr(channel, "send") or not hasattr(channel, "history"):
            if channel is None:
                return
            logger.warning("affiliate channel cannot take a panel")
            return
        await self._install_affiliate_panel(channel)

    async def resolve_affiliate_channel(self):
        """Id from the env or the ICA default, then #get-personal-affiliate-link by name."""
        channel = await self._channel_for_id(self.settings.affiliate_channel_id)
        if channel is not None and hasattr(channel, "send"):
            self._resolved_affiliate_channel_id = str(channel.id)
            return channel
        logger.warning(
            "affiliate channel id %s is not available; looking up #%s",
            self.settings.affiliate_channel_id,
            AFFILIATE_CHANNEL_NAME,
        )
        guild_ids = preferred_guild_ids(self.settings.guild_id)
        found = find_named_channel(self.guilds, AFFILIATE_CHANNEL_NAME, guild_ids)
        if found is None:
            found = await self._fetch_named_affiliate_channel(guild_ids)
        if found is None:
            logger.warning("no channel named #%s", AFFILIATE_CHANNEL_NAME)
            return None
        self._resolved_affiliate_channel_id = str(found.id)
        return found

    async def _channel_for_id(self, channel_id: str):
        try:
            cid = int(str(channel_id))
        except (TypeError, ValueError):
            return None
        channel = self.get_channel(cid)
        if channel is not None:
            return channel
        try:
            return await self.fetch_channel(cid)
        except discord.HTTPException:
            return None

    async def _fetch_named_affiliate_channel(self, guild_ids: tuple[str, ...]):
        by_id = {str(getattr(guild, "id", "")): guild for guild in self.guilds}
        ordered = []
        seen: set[int] = set()
        for gid in guild_ids:
            guild = by_id.get(str(gid))
            if guild is not None and id(guild) not in seen:
                ordered.append(guild)
                seen.add(id(guild))
        for guild in self.guilds:
            if id(guild) not in seen:
                ordered.append(guild)
                seen.add(id(guild))
        for guild in ordered:
            fetch = getattr(guild, "fetch_channels", None)
            if fetch is None:
                continue
            try:
                channels = await fetch()
            except discord.HTTPException:
                continue
            for channel in channels or ():
                if (getattr(channel, "name", "") or "").lower() == AFFILIATE_CHANNEL_NAME:
                    return channel
        return None

    def _from_us(self, message: discord.Message) -> bool:
        return self.user is not None and message.author.id == self.user.id

    def _is_affiliate_panel(self, message: discord.Message) -> bool:
        if not self._from_us(message):
            return False
        content = message.content or ""
        if AFFILIATE_LEGACY_MARKER in content:
            return True
        for row in getattr(message, "components", ()) or ():
            for child in getattr(row, "children", ()) or ():
                if getattr(child, "custom_id", None) == AFFILIATE_BUTTON_ID:
                    return True
        return False

    async def _install_affiliate_panel(self, channel) -> None:
        existing = await self._find_affiliate_panel(channel)
        banner = affiliate_banner_file()
        embed = affiliate_embed(avatar_url=avatar_url_from(self), with_banner=banner is not None)
        view = AffiliateView()
        if existing is not None:
            edit_args = dict(content=None, embed=embed, view=view)
            if banner is not None:
                edit_args["attachments"] = [banner]
            try:
                await existing.edit(**edit_args)
            except discord.HTTPException:
                logger.exception("could not update affiliate panel")
                return
            message = existing
        else:
            try:
                send_args = dict(embed=embed, view=view)
                if banner is not None:
                    send_args["file"] = banner
                message = await channel.send(**send_args)
            except discord.HTTPException:
                logger.exception("could not post affiliate panel")
                return
        if getattr(message, "pinned", False):
            return
        try:
            await message.pin(reason="Personal affiliate link")
        except discord.Forbidden:
            logger.warning("cannot pin the affiliate panel; grant Manage Messages")
        except discord.HTTPException:
            logger.warning("could not pin the affiliate panel")

    async def _find_affiliate_panel(self, channel):
        try:
            pins = await channel.pins()
        except discord.HTTPException:
            logger.warning("could not read pins in the affiliate channel")
            pins = []
        for message in pins:
            if self._is_affiliate_panel(message):
                return message
        try:
            async for message in channel.history(limit=200):
                if self._is_affiliate_panel(message):
                    return message
        except discord.HTTPException:
            logger.warning("could not read affiliate channel history")
        return None

    async def _affiliate_pointer(self, message: discord.Message) -> None:
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        embed = self.branded(affiliate_reply_embed("Use the button", AFFILIATE_POINTER, tone="info"))
        try:
            await message.reply(
                embed=embed,
                mention_author=False,
                allowed_mentions=_NO_MENTIONS,
                delete_after=AFFILIATE_POINTER_DELETE_AFTER,
            )
        except discord.HTTPException:
            logger.warning("could not send affiliate channel hint")
        try:
            await message.delete()
        except discord.HTTPException:
            return


def _register_commands(bot: AffiliateBot) -> None:
    @bot.tree.command(
        name="affiliate-link",
        description="Get your personal SideShift affiliate link",
    )
    @app_commands.describe(email="Email you use with SideShift")
    async def affiliate_link(interaction: discord.Interaction, email: str | None = None) -> None:
        if not await bot.interaction_in_affiliate(interaction):
            await bot.send_affiliate_wrong_channel(interaction)
            return
        if email is None or not str(email).strip():
            await interaction.response.send_modal(AffiliateEmailModal())
            return
        await bot.answer_affiliate(interaction, email)

    @bot.tree.command(name="report", description="Tell the tech team something isn't working")
    async def report(interaction: discord.Interaction) -> None:
        await open_report_modal(interaction, "aff")
