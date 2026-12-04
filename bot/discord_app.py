"""discord.py wiring. Message Content Intent is required for plain sentences."""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from bot.audit import format_staff_line
from bot.config import Settings
from bot.handler import Handler
from bot.routing import accepts_context, format_public_reply

logger = logging.getLogger(__name__)


def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.message_content = True
    return intents


class ProfitBuddyBot(discord.Client):
    def __init__(self, settings: Settings, handler: Handler):
        super().__init__(intents=build_intents())
        self.settings = settings
        self.handler = handler
        self.tree = app_commands.CommandTree(self)
        _register_commands(self)

    async def setup_hook(self) -> None:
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

    async def on_message(self, message: discord.Message) -> None:
        if not accepts_context(
            author_is_bot=message.author.bot,
            is_dm=message.guild is None,
            channel_id=message.channel.id,
            configured_channel_id=self.settings.channel_id,
        ):
            return
        content = message.content or ""
        if not content.strip():
            return
        try:
            outcome = await asyncio.to_thread(
                self.handler.handle,
                discord_user_id=str(message.author.id),
                text=content,
            )
        except Exception:
            logger.exception("message handling failed")
            return
        if outcome.reply:
            try:
                await message.channel.send(
                    format_public_reply(message.author.mention, outcome.reply)
                )
            except discord.HTTPException:
                logger.exception("failed to send reply")
        await self._staff(outcome)

    async def _staff(self, outcome) -> None:
        log_id = self.settings.log_channel_id
        if not log_id or not outcome.events:
            return
        channel = self.get_channel(int(log_id))
        if channel is None:
            try:
                channel = await self.fetch_channel(int(log_id))
            except discord.HTTPException:
                logger.warning("staff log channel unavailable")
                return
        lines = [format_staff_line(event) for event in outcome.events]
        blob = "\n".join(lines)
        try:
            await channel.send(blob[:1900])
        except discord.HTTPException:
            logger.warning("staff log send failed")


def _register_commands(bot: ProfitBuddyBot) -> None:
    settings = bot.settings
    handler = bot.handler

    async def run(interaction: discord.Interaction, action: str, email: str) -> None:
        in_scope = accepts_context(
            author_is_bot=False,
            is_dm=interaction.guild is None,
            channel_id=interaction.channel_id,
            configured_channel_id=settings.channel_id,
        )
        if not in_scope:
            await interaction.response.send_message(
                "This command only works in the ProfitBuddy access channel.",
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
                    format_public_reply(
                        interaction.user.mention,
                        "Something went wrong handling that. Try again in a few minutes.",
                    )
                )
            except discord.HTTPException:
                logger.error("failed to send slash command reply")
            return
        text = outcome.reply or "Nothing to do."
        try:
            await interaction.followup.send(format_public_reply(interaction.user.mention, text))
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
