"""Buttons and modals. The three access buttons stay registered across restarts."""

from __future__ import annotations

import asyncio
import logging

import discord

from bot.handler import REPLY_GENERIC_ERROR
from bot.presentation import embed_for_reply, make_embed

logger = logging.getLogger(__name__)

_MODAL_TITLES = {
    "resend": "Fix my access",
    "recreate": "Recreate account",
    "delete": "Remove account",
}
_MODAL_PLACEHOLDERS = {
    "resend": "you@example.com",
    "recreate": "This rebuilds the account for this email",
    "delete": "This removes the account for this email",
}


class EmailModal(discord.ui.Modal):
    def __init__(self, action: str):
        super().__init__(title=_MODAL_TITLES.get(action, "ProfitBuddy access"))
        self.action = action
        self.email = discord.ui.TextInput(
            label="Email on your SideShift account",
            placeholder=_MODAL_PLACEHOLDERS.get(action, "you@example.com"),
            required=True,
            max_length=200,
            custom_id="pb:email",
        )
        self.add_item(self.email)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        client = interaction.client
        if not await client.interaction_in_scope(interaction):
            await interaction.response.send_message(
                embed=make_embed(
                    "Wrong channel",
                    "This only works in the ProfitBuddy access channel.",
                    tone="warning",
                ),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            outcome = await asyncio.to_thread(
                client.handler.handle,
                discord_user_id=str(interaction.user.id),
                text=str(self.email.value or ""),
                forced_action=self.action,
            )
        except Exception:
            logger.error("modal action failed")
            await interaction.followup.send(embed=embed_for_reply(REPLY_GENERIC_ERROR), ephemeral=True)
            return
        await interaction.followup.send(
            embed=embed_for_reply(outcome.reply or "Nothing to do."),
            ephemeral=True,
        )
        await client._staff(outcome)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("modal submit failed")
        embed = embed_for_reply(REPLY_GENERIC_ERROR)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send modal error reply")


async def open_email_modal(interaction: discord.Interaction, action: str) -> None:
    if not await interaction.client.interaction_in_scope(interaction):
        await interaction.response.send_message(
            embed=make_embed(
                "Wrong channel",
                "This only works in the ProfitBuddy access channel.",
                tone="warning",
            ),
            ephemeral=True,
        )
        return
    await interaction.response.send_modal(EmailModal(action))


class AccessView(discord.ui.View):
    """Persistent controls. custom_ids are stable so they survive a restart."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Fix my access", style=discord.ButtonStyle.primary, custom_id="pb:fix")
    async def fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "resend")

    @discord.ui.button(
        label="Recreate account",
        style=discord.ButtonStyle.secondary,
        custom_id="pb:recreate",
    )
    async def recreate(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "recreate")

    @discord.ui.button(label="Remove account", style=discord.ButtonStyle.danger, custom_id="pb:remove")
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "delete")


class ConfirmButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"pb:yes:(?P<token>[0-9a-f]{16})",
):
    def __init__(self, token: str):
        super().__init__(
            discord.ui.Button(
                label="Confirm",
                style=discord.ButtonStyle.success,
                custom_id=f"pb:yes:{token}",
            )
        )
        self.token = token

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["token"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.confirm_pending(interaction, self.token)


class CancelButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"pb:no:(?P<token>[0-9a-f]{16})",
):
    def __init__(self, token: str):
        super().__init__(
            discord.ui.Button(
                label="Cancel",
                style=discord.ButtonStyle.secondary,
                custom_id=f"pb:no:{token}",
            )
        )
        self.token = token

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["token"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.cancel_pending(interaction, self.token)


class ConfirmView(discord.ui.View):
    def __init__(self, token: str):
        super().__init__(timeout=1800)
        self.add_item(ConfirmButton(token))
        self.add_item(CancelButton(token))
