"""Base bot buttons. custom_ids are fixed so the pinned panel works after a restart."""

from __future__ import annotations

import logging

import discord

from bot.report import REPORT_BUTTON_LABEL, open_report_modal

logger = logging.getLogger(__name__)


class BaseEmailModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Get my Base access", custom_id="base:modal")
        self.email = discord.ui.TextInput(
            label="Email on your SideShift account",
            placeholder="you@example.com",
            required=True,
            max_length=200,
            custom_id="base:email",
        )
        self.add_item(self.email)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.client.run_request(interaction, str(self.email.value or ""), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("base modal failed")
        await interaction.client.send_generic_error(interaction)


class BaseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Get my Base access",
        style=discord.ButtonStyle.success,
        custom_id="base:get",
        emoji="🎓",
    )
    async def get_access(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await interaction.client.interaction_in_scope(interaction):
            await interaction.client.send_wrong_channel(interaction)
            return
        await interaction.response.send_modal(BaseEmailModal())

    @discord.ui.button(
        label=REPORT_BUTTON_LABEL,
        style=discord.ButtonStyle.secondary,
        custom_id="base:report",
        emoji="🛠️",
    )
    async def report(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_report_modal(interaction, "base")
