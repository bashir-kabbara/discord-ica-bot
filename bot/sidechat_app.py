"""Discord app for ICA SideChat Link Helper.

A separate bot from the other ICA helpers. It only listens in the SideChat
channel. ProfitBuddy access, affiliate links, threads, and Claude are not
part of this process.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from bot.config import Settings
from bot.branding import contact_manager_hint
from bot.presentation import (
    SIDECHAT_AUTHOR,
    SIDECHAT_BOT_NAME,
    SIDECHAT_BUTTON_ID,
    SIDECHAT_FOOTER,
    SIDECHAT_POINTER,
    SIDECHAT_POINTER_DELETE_AFTER,
    SIDECHAT_WRONG_CHANNEL,
    avatar_url_from,
    sidechat_banner_asset,
    sidechat_banner_file,
    sidechat_embed,
    sidechat_reply_embed,
)
from bot.report import ReportService, open_report_modal
from bot.sidechat import REPLY_RETRY, is_sidechat_context
from bot.views import SidechatLinkView, SidechatModal, SidechatView

logger = logging.getLogger(__name__)

# View Channel, Send Messages, Manage Messages, Embed Links, Read Message History.
SIDECHAT_BOT_PERMISSIONS = 93184
SIDECHAT_OAUTH_SCOPES = ("bot", "applications.commands")

_NO_MENTIONS = discord.AllowedMentions.none()


def build_sidechat_intents() -> discord.Intents:
    """Guilds, guild messages, and message content. No member or presence intents."""
    intents = discord.Intents.none()
    intents.guilds = True
    intents.guild_messages = True
    intents.message_content = True
    return intents


class SidechatBot(discord.Client):
    def __init__(self, settings: Settings, sidechat, reports: ReportService | None = None):
        super().__init__(intents=build_sidechat_intents())
        self.settings = settings
        self.sidechat = sidechat
        self.reports = reports or ReportService(clickup=None, list_id=None)
        self.report_channel_id = settings.report_channel_id
        self.bot_display_name = settings.sidechat_bot_name or SIDECHAT_BOT_NAME
        self.report_button = bool(settings.report_button)
        contact = settings.sidechat_contact_channel_id
        self.contact_manager_reply = (
            f"Please {contact_manager_hint(contact)} so this still reaches the team."
        )
        self.report_failed_reply = (
            "I couldn't send that report right now. " + self.contact_manager_reply
            if not self.report_button
            else None
        )
        self.tree = app_commands.CommandTree(self)
        _register_commands(self)

    def _sidechat_view(self) -> SidechatView:
        return SidechatView(include_report=self.report_button)

    async def setup_hook(self) -> None:
        self.add_view(self._sidechat_view())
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
            await self.ensure_sidechat_panel()
        except Exception:
            logger.exception("sidechat panel setup failed")

    async def on_message(self, message: discord.Message) -> None:
        if getattr(message.author, "bot", False):
            return
        if not self._message_in_sidechat(message):
            return
        await self._sidechat_pointer(message)

    def reply_embed(self, title: str, text: str, tone: str = "info") -> discord.Embed:
        return self.branded(
            sidechat_reply_embed(
                title,
                text,
                tone=tone,
                author=self.settings.sidechat_author,
                footer=self.settings.sidechat_footer,
                color=self.settings.sidechat_embed_color,
            )
        )

    def branded(self, embed: discord.Embed) -> discord.Embed:
        url = None
        if self.user is not None:
            avatar = getattr(self.user, "display_avatar", None)
            url = getattr(avatar, "url", None)
        embed.set_footer(text=self.settings.sidechat_footer or SIDECHAT_FOOTER)
        author = self.settings.sidechat_author or SIDECHAT_AUTHOR
        embed.set_author(name=author, icon_url=url) if url else embed.set_author(name=author)
        if url:
            embed.set_thumbnail(url=url)
        return embed

    def _message_in_sidechat(self, message: discord.Message) -> bool:
        channel = message.channel
        return is_sidechat_context(
            channel_id=getattr(channel, "id", None),
            parent_channel_id=getattr(channel, "parent_id", None),
            configured_channel_id=self.settings.sidechat_channel_id,
            is_dm=message.guild is None,
        )

    async def interaction_in_sidechat(self, interaction: discord.Interaction) -> bool:
        channel = interaction.channel
        if channel is None and interaction.channel_id is not None:
            channel = self.get_channel(interaction.channel_id)
            if channel is None:
                try:
                    channel = await self.fetch_channel(interaction.channel_id)
                except discord.HTTPException:
                    channel = None
        channel_id = interaction.channel_id if channel is None else getattr(channel, "id", None)
        return is_sidechat_context(
            channel_id=channel_id,
            parent_channel_id=getattr(channel, "parent_id", None),
            configured_channel_id=self.settings.sidechat_channel_id,
            is_dm=interaction.guild is None,
        )

    async def send_sidechat_wrong_channel(self, interaction: discord.Interaction) -> None:
        embed = self.branded(sidechat_reply_embed("Wrong channel", SIDECHAT_WRONG_CHANNEL, tone="warning"))
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send sidechat channel warning")

    async def answer_sidechat(self, interaction: discord.Interaction, email: str, handle: str) -> None:
        if not await self.interaction_in_sidechat(interaction):
            await self.send_sidechat_wrong_channel(interaction)
            return
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        try:
            outcome = await asyncio.to_thread(
                self.sidechat.lookup,
                discord_user_id=str(interaction.user.id),
                email=email,
                handle=handle,
            )
        except Exception:
            logger.error("sidechat lookup failed")
            embed = self.branded(sidechat_reply_embed("Let's try that again", REPLY_RETRY, tone="error"))
            try:
                await interaction.followup.send(embed=embed, ephemeral=True)
            except discord.HTTPException:
                logger.error("failed to send sidechat link reply")
            return
        embed = self.branded(sidechat_reply_embed(outcome.title, outcome.reply, tone=outcome.tone))
        send_args = {"embed": embed, "ephemeral": True}
        if outcome.kind == "found" and outcome.link:
            send_args["view"] = SidechatLinkView(outcome.link)
        try:
            await interaction.followup.send(**send_args)
        except discord.HTTPException:
            logger.error("failed to send sidechat link reply")

    async def ensure_sidechat_panel(self) -> None:
        channel = await self.resolve_sidechat_channel()
        if channel is None or not hasattr(channel, "send") or not hasattr(channel, "history"):
            if channel is None:
                return
            logger.warning("sidechat channel cannot take a panel")
            return
        await self._install_sidechat_panel(channel)

    async def resolve_sidechat_channel(self):
        channel = await self._channel_for_id(self.settings.sidechat_channel_id)
        if channel is not None and hasattr(channel, "send"):
            return channel
        logger.warning("sidechat channel id %s is not available", self.settings.sidechat_channel_id)
        return None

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

    def _from_us(self, message: discord.Message) -> bool:
        return self.user is not None and message.author.id == self.user.id

    def _is_sidechat_panel(self, message: discord.Message) -> bool:
        if not self._from_us(message):
            return False
        for row in getattr(message, "components", ()) or ():
            for child in getattr(row, "children", ()) or ():
                if getattr(child, "custom_id", None) == SIDECHAT_BUTTON_ID:
                    return True
        return False

    async def _install_sidechat_panel(self, channel) -> None:
        existing = await self._find_sidechat_panel(channel)
        banner_asset = sidechat_banner_asset(self.settings.sidechat_banner)
        banner = sidechat_banner_file(self.settings.sidechat_banner)
        embed = sidechat_embed(
            avatar_url=avatar_url_from(self),
            with_banner=banner_asset is not None,
            author=self.settings.sidechat_author,
            footer=self.settings.sidechat_footer,
            color=self.settings.sidechat_embed_color,
            community_name=self.settings.sidechat_community_name,
            banner=banner_asset,
            include_report=self.report_button,
            contact_channel_id=self.settings.sidechat_contact_channel_id,
        )
        view = self._sidechat_view()
        if existing is not None:
            edit_args = dict(content=None, embed=embed, view=view)
            if banner is not None:
                edit_args["attachments"] = [banner]
            try:
                await existing.edit(**edit_args)
            except discord.HTTPException:
                logger.exception("could not update sidechat panel")
                return
            message = existing
        else:
            try:
                send_args = dict(embed=embed, view=view)
                if banner is not None:
                    send_args["file"] = banner
                message = await channel.send(**send_args)
            except discord.HTTPException:
                logger.exception("could not post sidechat panel")
                return
        if getattr(message, "pinned", False):
            return
        try:
            await message.pin(reason="SideChat connection link")
        except discord.Forbidden:
            logger.warning("cannot pin the sidechat panel; grant Manage Messages")
        except discord.HTTPException:
            logger.warning("could not pin the sidechat panel")

    async def _find_sidechat_panel(self, channel):
        try:
            pins = await channel.pins()
        except discord.HTTPException:
            logger.warning("could not read pins in the sidechat channel")
            pins = []
        for message in pins:
            if self._is_sidechat_panel(message):
                return message
        try:
            async for message in channel.history(limit=200):
                if self._is_sidechat_panel(message):
                    return message
        except discord.HTTPException:
            logger.warning("could not read sidechat channel history")
        return None

    async def _sidechat_pointer(self, message: discord.Message) -> None:
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        embed = self.branded(sidechat_reply_embed("Use the button", SIDECHAT_POINTER, tone="info"))
        try:
            await message.reply(
                embed=embed,
                mention_author=False,
                allowed_mentions=_NO_MENTIONS,
                delete_after=SIDECHAT_POINTER_DELETE_AFTER,
            )
        except discord.HTTPException:
            logger.warning("could not send sidechat channel hint")
        try:
            await message.delete()
        except discord.HTTPException:
            return


def _register_commands(bot: SidechatBot) -> None:
    @bot.tree.command(
        name="sidechat-link",
        description="Get your personal SideChat Instagram connection link",
    )
    @app_commands.describe(
        email="Email you use with SideShift",
        handle="Instagram handle (e.g. @yourhandle)",
    )
    async def sidechat_link(
        interaction: discord.Interaction,
        email: str | None = None,
        handle: str | None = None,
    ) -> None:
        if not await bot.interaction_in_sidechat(interaction):
            await bot.send_sidechat_wrong_channel(interaction)
            return
        if email is None or not str(email).strip() or handle is None or not str(handle).strip():
            await interaction.response.send_modal(SidechatModal())
            return
        await bot.answer_sidechat(interaction, email, handle)

    @bot.tree.command(name="report", description="Tell the tech team something isn't working")
    async def report(interaction: discord.Interaction) -> None:
        await open_report_modal(interaction, "sidechat")
