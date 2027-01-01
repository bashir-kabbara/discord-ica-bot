"""The "Report a problem" button: a creator tells the tech team a bot isn't working.

Shared by the ProfitBuddy, Affiliate, SideChat and Base bots. A report becomes a task in the
ClickUp "Inner Circle Academy Tech Request" list (when a token is set) and a
post in a staff Discord channel (when one is set). Creators never see the
ClickUp link or any API error.

The bot using this needs these attributes:
  client.reports            a ReportService
  client.bot_display_name   e.g. "ProfitBuddy Access Helper"
  client.report_channel_id  staff channel id or None
  client.reply_embed(title, text, tone) -> discord.Embed
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import discord

from bot.audit import AuditEvent, utc_now
from bot.clickup import ClickUpClient, CreatedTask
from bot.parse import extract_emails
from bot.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

# ClickUp list "Inner Circle Academy Tech Request" (space ScalingPartner.io).
DEFAULT_REPORT_LIST_ID = "901414426097"
REPORT_RATE_MAX = 3
REPORT_RATE_WINDOW_SECONDS = 60 * 60
REPORT_BUTTON_LABEL = "Report a problem"

REPLY_REPORT_SENT = (
    "Thanks! Your report is with the tech team. 🛠️ "
    "They'll look into it, and someone will reach out here if they need more details."
)
REPLY_REPORT_LIMITED = (
    "You've already sent a few reports this hour, and the team has them. "
    "Please give them a little time. 🙏"
)
REPLY_REPORT_FAILED = (
    "I couldn't send that report right now. "
    "Please message your Creator Manager in #contact-your-manager so it still reaches the team."
)
REPLY_REPORT_EMPTY = "Tell me what isn't working so the team knows where to look."


@dataclass(frozen=True)
class TechReport:
    bot_name: str
    discord_user_id: str
    discord_username: str
    display_name: str
    message: str
    email: str | None = None
    where: str | None = None
    created_at: str = ""


def clean_email(raw: str) -> str | None:
    found = extract_emails(raw or "")
    return found[0] if found else None


def report_task_name(report: TechReport, prefix: str = "[Discord report]") -> str:
    first = " ".join((report.message or "").split())
    if len(first) > 70:
        first = first[:67].rstrip() + "..."
    label = (prefix or "[Discord report]").strip() or "[Discord report]"
    return f"{label} {report.bot_name}: {first or 'problem reported'}"


def report_markdown(report: TechReport) -> str:
    lines = [
        f"**Bot:** {report.bot_name}",
        f"**Reported by:** {report.display_name} (@{report.discord_username}, id {report.discord_user_id})",
        f"**Email given:** {report.email or 'not given'}",
        f"**Where:** {report.where or 'unknown'}",
        f"**When:** {report.created_at}",
        "",
        "**What they said:**",
        "",
        "> " + "\n> ".join((report.message or "").splitlines() or [""]),
        "",
        "_Filed automatically from the Discord “Report a problem” button._",
    ]
    return "\n".join(lines)


class ReportService:
    """Files reports. Sync on purpose: callers run file() in a worker thread."""

    def __init__(
        self,
        *,
        clickup: ClickUpClient | None,
        list_id: str | None,
        audit=None,
        limiter: RateLimiter | None = None,
        task_prefix: str = "[Discord report]",
    ):
        self._clickup = clickup
        self._list_id = (list_id or "").strip() or None
        self._audit = audit
        self._task_prefix = (task_prefix or "").strip() or "[Discord report]"
        self._limiter = limiter or RateLimiter(
            max_actions=REPORT_RATE_MAX, window_seconds=REPORT_RATE_WINDOW_SECONDS
        )

    @property
    def clickup_enabled(self) -> bool:
        return self._clickup is not None and self._list_id is not None

    def allow(self, user_id: str) -> bool:
        return self._limiter.allow(str(user_id))

    def file(self, report: TechReport) -> CreatedTask | None:
        if not self.clickup_enabled:
            return None
        try:
            created = self._clickup.create_task(
                self._list_id,
                name=report_task_name(report, self._task_prefix),
                markdown=report_markdown(report),
            )
        except Exception:
            logger.error("clickup report failed")
            created = CreatedTask(ok=False, status=599)
        if not created.ok:
            logger.warning("clickup report not created (status=%s)", created.status)
        return created

    def audit(self, report: TechReport, result: str, status: int | None = None) -> None:
        if self._audit is None:
            return
        try:
            self._audit.write(
                AuditEvent(
                    timestamp=utc_now(),
                    discord_user_id=report.discord_user_id,
                    canonical_email=report.email,
                    action="report",
                    result=result,
                    http_status=status,
                )
            )
        except Exception:
            logger.warning("could not write report audit line")


def _where(interaction: discord.Interaction) -> str | None:
    if interaction.guild_id is None or interaction.channel_id is None:
        return None
    name = getattr(interaction.channel, "name", None)
    link = f"https://discord.com/channels/{interaction.guild_id}/{interaction.channel_id}"
    return f"#{name} {link}" if name else link


def build_report(interaction: discord.Interaction, bot_name: str, message: str, email_raw: str) -> TechReport:
    user = interaction.user
    return TechReport(
        bot_name=bot_name,
        discord_user_id=str(user.id),
        discord_username=str(getattr(user, "name", "") or user.id),
        display_name=str(getattr(user, "display_name", "") or getattr(user, "name", "") or user.id),
        message=(message or "").replace("\r", "").strip()[:1500],
        email=clean_email(email_raw),
        where=_where(interaction),
        created_at=utc_now(),
    )


async def post_report_to_staff(client, report: TechReport, created: CreatedTask | None) -> bool:
    channel_id = getattr(client, "report_channel_id", None)
    if not channel_id:
        return False
    channel = client.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await client.fetch_channel(int(channel_id))
        except discord.HTTPException:
            logger.warning("report channel unavailable")
            return False
    embed = discord.Embed(
        title=f"🛠️ Tech report: {report.bot_name}"[:256],
        description=(report.message or "(no details)")[:3500],
        color=0xE0A100,
    )
    embed.add_field(name="From", value=f"<@{report.discord_user_id}> ({report.discord_username})", inline=True)
    embed.add_field(name="Email", value=report.email or "not given", inline=True)
    if report.where:
        embed.add_field(name="Where", value=report.where[:1000], inline=False)
    if created is not None:
        value = created.url if created.ok and created.url else ("created" if created.ok else "failed to create")
        embed.add_field(name="ClickUp", value=value, inline=False)
    embed.set_footer(text=report.created_at)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        return True
    except discord.HTTPException:
        logger.warning("could not post report to staff channel")
        return False


async def submit_report(client, report: TechReport) -> tuple[str, str]:
    """File the report. Returns (reply text, tone) for the creator."""
    service: ReportService = client.reports
    if not report.message:
        return REPLY_REPORT_EMPTY, "warning"
    if not service.allow(report.discord_user_id):
        service.audit(report, "rate_limited")
        return REPLY_REPORT_LIMITED, "warning"
    created = await asyncio.to_thread(service.file, report)
    posted = await post_report_to_staff(client, report, created)
    filed = created is not None and created.ok
    service.audit(report, "filed" if (filed or posted) else "failed", created.status if created else None)
    if filed or posted:
        return REPLY_REPORT_SENT, "success"
    failed = getattr(client, "report_failed_reply", None) or REPLY_REPORT_FAILED
    return failed, "error"


class ReportModal(discord.ui.Modal):
    def __init__(self, bot_name: str, custom_prefix: str):
        super().__init__(title="Report a problem", custom_id=f"{custom_prefix}:report_modal")
        self.bot_name = bot_name
        self.details = discord.ui.TextInput(
            label="What isn't working?",
            style=discord.TextStyle.paragraph,
            placeholder="e.g. I tapped the button and nothing happened / the login email never came",
            required=True,
            max_length=1000,
            custom_id=f"{custom_prefix}:report_details",
        )
        self.email = discord.ui.TextInput(
            label="Your SideShift email (optional)",
            placeholder="you@example.com",
            required=False,
            max_length=200,
            custom_id=f"{custom_prefix}:report_email",
        )
        self.add_item(self.details)
        self.add_item(self.email)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        client = interaction.client
        await interaction.response.defer(ephemeral=True)
        report = build_report(
            interaction, self.bot_name, str(self.details.value or ""), str(self.email.value or "")
        )
        try:
            text, tone = await submit_report(client, report)
        except Exception:
            logger.exception("report submit failed")
            failed = getattr(client, "report_failed_reply", None) or REPLY_REPORT_FAILED
            text, tone = failed, "error"
        title = {"success": "Report sent 🛠️", "warning": "Heads up", "error": "Couldn't send that"}.get(
            tone, "Report"
        )
        await interaction.followup.send(embed=client.reply_embed(title, text, tone), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("report modal failed")
        failed = getattr(interaction.client, "report_failed_reply", None) or REPLY_REPORT_FAILED
        embed = interaction.client.reply_embed("Couldn't send that", failed, "error")
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("could not send report error reply")


async def open_report_modal(interaction: discord.Interaction, custom_prefix: str) -> None:
    """Report works from anywhere the bot's buttons appear, including ephemeral replies."""
    client = interaction.client
    if getattr(client, "report_button", True) is False:
        hint = getattr(client, "contact_manager_reply", None) or (
            "Please message your manager so this still reaches the team."
        )
        embed = client.reply_embed("Message your manager", hint, "warning")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return
    await interaction.response.send_modal(ReportModal(client.bot_display_name, custom_prefix))


def build_report_service(
    *,
    token: str | None,
    list_id: str | None,
    audit=None,
    enabled: bool = True,
    task_prefix: str = "[Discord report]",
    default_list: bool = True,
) -> ReportService:
    if not enabled:
        return ReportService(clickup=None, list_id=None, audit=audit)
    clickup = ClickUpClient(token) if (token or "").strip() else None
    resolved = list_id or (DEFAULT_REPORT_LIST_ID if default_list else None)
    return ReportService(
        clickup=clickup,
        list_id=resolved,
        audit=audit,
        task_prefix=task_prefix,
    )
