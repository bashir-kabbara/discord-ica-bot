"""Buttons and modals. The three access buttons stay registered across restarts."""

from __future__ import annotations

import asyncio
import logging

import discord

from bot.affiliate import REPLY_ERROR as AFFILIATE_REPLY_ERROR
from bot.handler import REPLY_GENERIC_ERROR
from bot.presentation import (
    AFFILIATE_BUTTON_ID,
    SIDECHAT_BUTTON_ID,
    SIDECHAT_REPORT_ID,
    affiliate_reply_embed,
    brand_for_client,
    embed_for_reply,
    make_embed,
    sidechat_reply_embed,
)
from bot.sidechat import REPLY_RETRY as SIDECHAT_REPLY_ERROR
from bot.report import REPORT_BUTTON_LABEL, open_report_modal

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
                embed=_branded(
                    client,
                    make_embed(
                        "Wrong channel",
                        "This only works in the ProfitBuddy access channel.",
                        tone="warning",
                    ),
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
            await interaction.followup.send(
                embed=_branded(client, embed_for_reply(REPLY_GENERIC_ERROR)),
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            embed=_branded(client, embed_for_reply(outcome.reply or "Nothing to do.")),
            ephemeral=True,
        )
        await client._staff(outcome)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("modal submit failed")
        embed = _branded(interaction.client, embed_for_reply(REPLY_GENERIC_ERROR))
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
            embed=_branded(
                interaction.client,
                make_embed(
                    "Wrong channel",
                    "This only works in the ProfitBuddy access channel.",
                    tone="warning",
                ),
            ),
            ephemeral=True,
        )
        return
    await interaction.response.send_modal(EmailModal(action))


def _branded(client, embed: discord.Embed) -> discord.Embed:
    return brand_for_client(client, embed)


class AccessView(discord.ui.View):
    """Persistent controls. custom_ids are stable so they survive a restart."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Fix my access",
        style=discord.ButtonStyle.success,
        custom_id="pb:fix",
        emoji="🔑",
    )
    async def fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "resend")

    @discord.ui.button(
        label="Recreate account",
        style=discord.ButtonStyle.secondary,
        custom_id="pb:recreate",
        emoji="🔄",
    )
    async def recreate(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "recreate")

    @discord.ui.button(
        label="Remove account",
        style=discord.ButtonStyle.danger,
        custom_id="pb:remove",
        emoji="🗑️",
    )
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_email_modal(interaction, "delete")

    @discord.ui.button(
        label=REPORT_BUTTON_LABEL,
        style=discord.ButtonStyle.secondary,
        custom_id="pb:report",
        emoji="🛠️",
        row=1,
    )
    async def report(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_report_modal(interaction, "pb")


class ConfirmButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"pb:yes:(?P<token>[0-9a-f]{16})",
):
    def __init__(self, token: str):
        super().__init__(
            discord.ui.Button(
                label="Confirm",
                style=discord.ButtonStyle.success,
                emoji="✅",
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
                emoji="✖️",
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


class AffiliateEmailModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Your SideShift email")
        self.email = discord.ui.TextInput(
            label="Email you use with SideShift",
            placeholder="you@example.com",
            required=True,
            max_length=200,
            custom_id="aff:email",
        )
        self.add_item(self.email)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.client.answer_affiliate(interaction, str(self.email.value or ""))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("affiliate modal failed")
        embed = interaction.client.branded(
            affiliate_reply_embed("Let's try that again", AFFILIATE_REPLY_ERROR, tone="error")
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send affiliate modal error reply")


async def open_affiliate_modal(interaction: discord.Interaction) -> None:
    client = interaction.client
    if not await client.interaction_in_affiliate(interaction):
        await client.send_affiliate_wrong_channel(interaction)
        return
    await interaction.response.send_modal(AffiliateEmailModal())


class AffiliateView(discord.ui.View):
    """Persistent panel button. custom_id stays stable across restarts."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Get my affiliate link",
        style=discord.ButtonStyle.success,
        custom_id=AFFILIATE_BUTTON_ID,
        emoji="🔗",
    )
    async def get_link(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_affiliate_modal(interaction)

    @discord.ui.button(
        label=REPORT_BUTTON_LABEL,
        style=discord.ButtonStyle.secondary,
        custom_id="aff:report",
        emoji="🛠️",
    )
    async def report(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_report_modal(interaction, "aff")


class SidechatModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Your SideChat details")
        self.email = discord.ui.TextInput(
            label="Email you use with SideShift",
            placeholder="you@example.com",
            required=True,
            max_length=200,
            custom_id="sidechat:email",
        )
        self.handle = discord.ui.TextInput(
            label="Instagram handle (e.g. @yourhandle)",
            placeholder="@yourhandle",
            required=True,
            max_length=200,
            custom_id="sidechat:handle",
        )
        self.add_item(self.email)
        self.add_item(self.handle)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.client.answer_sidechat(
            interaction,
            str(self.email.value or ""),
            str(self.handle.value or ""),
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("sidechat modal failed")
        embed = interaction.client.branded(
            sidechat_reply_embed("Let's try that again", SIDECHAT_REPLY_ERROR, tone="error")
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send sidechat modal error reply")


async def open_sidechat_modal(interaction: discord.Interaction) -> None:
    client = interaction.client
    if not await client.interaction_in_sidechat(interaction):
        await client.send_sidechat_wrong_channel(interaction)
        return
    await interaction.response.send_modal(SidechatModal())


class SidechatLinkView(discord.ui.View):
    """Ephemeral success controls. The URL button is a Discord link button."""

    def __init__(self, url: str):
        super().__init__(timeout=300)
        self.add_item(
            discord.ui.Button(
                label="Open SideChat link",
                style=discord.ButtonStyle.link,
                url=url,
                emoji="💬",
            )
        )


class SidechatView(discord.ui.View):
    """Persistent panel buttons. custom_ids stay stable across restarts."""

    def __init__(self, *, include_report: bool = True):
        super().__init__(timeout=None)
        self.add_item(_SidechatGetButton())
        if include_report:
            self.add_item(_SidechatReportButton())


class _SidechatGetButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Get my SideChat link",
            style=discord.ButtonStyle.success,
            custom_id=SIDECHAT_BUTTON_ID,
            emoji="💬",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await open_sidechat_modal(interaction)


class _SidechatReportButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label=REPORT_BUTTON_LABEL,
            style=discord.ButtonStyle.secondary,
            custom_id=SIDECHAT_REPORT_ID,
            emoji="🛠️",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await open_report_modal(interaction, "sidechat")
