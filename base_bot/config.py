"""Base bot settings. All BASE_* names, so the bots can share one .env file.

Shared with the ProfitBuddy bot: CURRENT_CREATORS_PATH, DISCORD_GUILD_ID,
DISCORD_LOG_CHANNEL_ID, ANTHROPIC_API_KEY, ANTHROPIC_MODEL, CLICKUP_API_TOKEN,
CLICKUP_REPORT_LIST_ID, REPORT_CHANNEL_ID.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from bot.config import ConfigError, _optional, _optional_snowflake, _positive_int, _required
from bot.report import DEFAULT_REPORT_LIST_ID

PROVIDERS = ("ica_hub", "manual", "webhook")
ICA_HUB_STUDENT_URL = "https://student.innercircleacd.com"
DEFAULT_AUDIT_PATH = "base_audit.jsonl"
DEFAULT_CLAIMS_PATH = "base_claims.json"
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5"


@dataclass(frozen=True)
class BaseSettings:
    discord_bot_token: str
    channel_id: str
    current_creators_path: str
    provider: str = "manual"
    ica_hub_api_key: str | None = None
    ica_hub_url: str | None = None
    webhook_url: str | None = None
    webhook_token: str | None = None
    clickup_api_token: str | None = None
    manual_list_id: str = DEFAULT_REPORT_LIST_ID
    report_list_id: str = DEFAULT_REPORT_LIST_ID
    course_url: str | None = None
    log_channel_id: str | None = None
    report_channel_id: str | None = None
    guild_id: str | None = None
    audit_log_path: str = DEFAULT_AUDIT_PATH
    claims_path: str = DEFAULT_CLAIMS_PATH
    rate_limit_max: int = 3
    rate_limit_window_seconds: int = 600
    anthropic_api_key: str | None = None
    anthropic_model: str = DEFAULT_ANTHROPIC_MODEL

    @property
    def secrets(self) -> tuple[str, ...]:
        values = [
            self.discord_bot_token,
            self.webhook_token or "",
            self.ica_hub_api_key or "",
            self.clickup_api_token or "",
            self.anthropic_api_key or "",
        ]
        return tuple(v for v in values if v)


def _base_token(env) -> str:
    """BASE_DISCORD_BOT_TOKEN when sharing one .env; DISCORD_BOT_TOKEN in its own Railway service."""
    value = (env.get("BASE_DISCORD_BOT_TOKEN") or env.get("DISCORD_BOT_TOKEN") or "").strip()
    if not value:
        raise ConfigError("Missing required environment variable BASE_DISCORD_BOT_TOKEN (or DISCORD_BOT_TOKEN)")
    return value


def load_base_settings(environ: dict[str, str] | None = None) -> BaseSettings:
    env = os.environ if environ is None else environ
    channel_id = _required(env, "BASE_DISCORD_CHANNEL_ID")
    if not channel_id.isdigit():
        raise ConfigError("BASE_DISCORD_CHANNEL_ID must be a numeric Discord channel id")

    ica_key = _optional(env, "ICA_HUB_API_KEY")
    ica_url = _optional(env, "ICA_HUB_SIGNUP_URL")
    default_provider = "ica_hub" if ica_key else "manual"
    provider = (env.get("BASE_PROVIDER") or default_provider).strip().lower()
    if provider not in PROVIDERS:
        raise ConfigError("BASE_PROVIDER must be 'ica_hub', 'manual' or 'webhook'")
    if provider == "ica_hub" and not ica_key:
        raise ConfigError("BASE_PROVIDER=ica_hub needs ICA_HUB_API_KEY")
    if ica_url and not ica_url.startswith("https://"):
        raise ConfigError("ICA_HUB_SIGNUP_URL must start with https://")
    webhook_url = _optional(env, "BASE_ENROLL_WEBHOOK_URL")
    webhook_token = _optional(env, "BASE_ENROLL_WEBHOOK_TOKEN")
    clickup_token = _optional(env, "CLICKUP_API_TOKEN")
    if provider == "webhook":
        if not webhook_url or not webhook_url.startswith("https://"):
            raise ConfigError("BASE_PROVIDER=webhook needs BASE_ENROLL_WEBHOOK_URL (https://...)")
    if provider == "manual" and not clickup_token:
        raise ConfigError(
            "BASE_PROVIDER=manual needs CLICKUP_API_TOKEN so requests land in ClickUp for the team"
        )

    course_url = _optional(env, "BASE_COURSE_URL")
    if not course_url and provider == "ica_hub":
        course_url = ICA_HUB_STUDENT_URL
    if course_url and not course_url.startswith("https://"):
        raise ConfigError("BASE_COURSE_URL must start with https://")

    log_channel = _optional_snowflake(env, "DISCORD_LOG_CHANNEL_ID")
    return BaseSettings(
        discord_bot_token=_base_token(env),
        channel_id=channel_id,
        current_creators_path=_required(env, "CURRENT_CREATORS_PATH"),
        provider=provider,
        ica_hub_api_key=ica_key,
        ica_hub_url=ica_url,
        webhook_url=webhook_url,
        webhook_token=webhook_token,
        clickup_api_token=clickup_token,
        manual_list_id=_optional_snowflake(env, "BASE_MANUAL_LIST_ID") or DEFAULT_REPORT_LIST_ID,
        report_list_id=_optional_snowflake(env, "CLICKUP_REPORT_LIST_ID") or DEFAULT_REPORT_LIST_ID,
        course_url=course_url,
        log_channel_id=log_channel,
        report_channel_id=_optional_snowflake(env, "REPORT_CHANNEL_ID") or log_channel,
        guild_id=_optional_snowflake(env, "DISCORD_GUILD_ID"),
        audit_log_path=(env.get("BASE_AUDIT_LOG_PATH") or "").strip() or DEFAULT_AUDIT_PATH,
        claims_path=(env.get("BASE_CLAIMS_PATH") or "").strip() or DEFAULT_CLAIMS_PATH,
        rate_limit_max=_positive_int(env, "BASE_RATE_LIMIT_MAX", 3),
        rate_limit_window_seconds=_positive_int(env, "BASE_RATE_LIMIT_WINDOW_SECONDS", 600),
        anthropic_api_key=_optional(env, "ANTHROPIC_API_KEY"),
        anthropic_model=(env.get("ANTHROPIC_MODEL") or "").strip() or DEFAULT_ANTHROPIC_MODEL,
    )
