"""Process settings. Secrets come from the environment, never from a file path baked into code."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_USER_AGENT = "ica-discord-profitbuddy-bot/1.0"
DEFAULT_AUDIT_PATH = "audit.jsonl"
DEFAULT_RATE_LIMIT_MAX = 3
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 600
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5"
# ICA Creators #get-personal-affiliate-link. Used only when BOT_MODE=affiliate.
DEFAULT_AFFILIATE_CHANNEL_ID = "1582419838486188032"
BOT_MODE_PROFITBUDDY = "profitbuddy"
BOT_MODE_AFFILIATE = "affiliate"


class ConfigError(Exception):
    """Raised when required configuration is missing or unusable."""


@dataclass(frozen=True)
class Settings:
    discord_bot_token: str
    channel_id: str
    profitbuddy_api_key: str
    current_creators_path: str
    log_channel_id: str | None = None
    guild_id: str | None = None
    audit_log_path: str = DEFAULT_AUDIT_PATH
    user_agent: str = DEFAULT_USER_AGENT
    rate_limit_max: int = DEFAULT_RATE_LIMIT_MAX
    rate_limit_window_seconds: int = DEFAULT_RATE_LIMIT_WINDOW_SECONDS
    anthropic_api_key: str | None = None
    anthropic_model: str = DEFAULT_ANTHROPIC_MODEL
    bot_mode: str = BOT_MODE_PROFITBUDDY
    affiliate_channel_id: str = DEFAULT_AFFILIATE_CHANNEL_ID
    affiliate_lookup_url: str | None = None
    clickup_api_token: str | None = None
    clickup_report_list_id: str | None = None
    report_channel_id: str | None = None

    @property
    def secrets(self) -> tuple[str, ...]:
        values = [
            self.discord_bot_token,
            self.profitbuddy_api_key,
            self.anthropic_api_key or "",
            self.affiliate_lookup_url or "",
            self.clickup_api_token or "",
        ]
        return tuple(v for v in values if v)


def load_dotenv(path: str = ".env", environ: dict[str, str] | None = None) -> None:
    """Fill missing keys from a local .env file. Does not override real environment values."""
    env = os.environ if environ is None else environ
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key and key not in env:
            env[key] = value


def _required(env: dict[str, str], name: str) -> str:
    value = (env.get(name) or "").strip()
    if not value:
        raise ConfigError(f"Missing required environment variable {name}")
    return value


def _optional_snowflake(env: dict[str, str], name: str) -> str | None:
    value = (env.get(name) or "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ConfigError(f"{name} must be a numeric Discord id")
    return value


def _optional(env: dict[str, str], name: str) -> str | None:
    value = (env.get(name) or "").strip()
    return value or None


def _positive_int(env: dict[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a positive integer") from exc
    if value < 1:
        raise ConfigError(f"{name} must be a positive integer")
    return value


def _user_agent(env: dict[str, str]) -> str:
    value = (env.get("PROFITBUDDY_USER_AGENT") or "").strip() or DEFAULT_USER_AGENT
    if "python-urllib" in value.lower():
        raise ConfigError(
            "PROFITBUDDY_USER_AGENT is blocked by Cloudflare. Use a custom user agent."
        )
    return value


def _affiliate_channel_id(env: dict[str, str]) -> str:
    value = (env.get("AFFILIATE_CHANNEL_ID") or "").strip()
    if not value:
        return DEFAULT_AFFILIATE_CHANNEL_ID
    if not value.isdigit():
        raise ConfigError("AFFILIATE_CHANNEL_ID must be a numeric Discord channel id")
    return value


def _api_key(env: dict[str, str]) -> str:
    value = _required(env, "PROFITBUDDY_API_KEY")
    if value.startswith("/") or value.startswith("."):
        raise ConfigError(
            "PROFITBUDDY_API_KEY must be the key itself, not a file path"
        )
    return value


def _bot_mode(env: dict[str, str]) -> str:
    value = (env.get("BOT_MODE") or BOT_MODE_PROFITBUDDY).strip().lower()
    if value not in {BOT_MODE_PROFITBUDDY, BOT_MODE_AFFILIATE}:
        raise ConfigError("BOT_MODE must be profitbuddy, affiliate or base")
    return value


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    if _bot_mode(env) == BOT_MODE_AFFILIATE:
        return _load_affiliate_settings(env)
    return _load_profitbuddy_settings(env)


def _load_profitbuddy_settings(env: dict[str, str]) -> Settings:
    """Current ProfitBuddy process. Affiliate env vars are ignored."""
    channel_id = _required(env, "DISCORD_CHANNEL_ID")
    if not channel_id.isdigit():
        raise ConfigError("DISCORD_CHANNEL_ID must be a numeric Discord channel id")
    return Settings(
        discord_bot_token=_required(env, "DISCORD_BOT_TOKEN"),
        channel_id=channel_id,
        profitbuddy_api_key=_api_key(env),
        current_creators_path=_required(env, "CURRENT_CREATORS_PATH"),
        log_channel_id=_optional_snowflake(env, "DISCORD_LOG_CHANNEL_ID"),
        guild_id=_optional_snowflake(env, "DISCORD_GUILD_ID"),
        audit_log_path=(env.get("AUDIT_LOG_PATH") or "").strip() or DEFAULT_AUDIT_PATH,
        user_agent=_user_agent(env),
        rate_limit_max=_positive_int(env, "RATE_LIMIT_MAX", DEFAULT_RATE_LIMIT_MAX),
        rate_limit_window_seconds=_positive_int(
            env, "RATE_LIMIT_WINDOW_SECONDS", DEFAULT_RATE_LIMIT_WINDOW_SECONDS
        ),
        anthropic_api_key=_optional(env, "ANTHROPIC_API_KEY"),
        anthropic_model=(env.get("ANTHROPIC_MODEL") or "").strip() or DEFAULT_ANTHROPIC_MODEL,
        clickup_api_token=_optional(env, "CLICKUP_API_TOKEN"),
        clickup_report_list_id=_optional_snowflake(env, "CLICKUP_REPORT_LIST_ID"),
        report_channel_id=(
            _optional_snowflake(env, "REPORT_CHANNEL_ID")
            or _optional_snowflake(env, "DISCORD_LOG_CHANNEL_ID")
        ),
        bot_mode=BOT_MODE_PROFITBUDDY,
    )


def _load_affiliate_settings(env: dict[str, str]) -> Settings:
    """Second Railway service. Does not read ProfitBuddy or Anthropic settings."""
    return Settings(
        discord_bot_token=_required(env, "DISCORD_BOT_TOKEN"),
        channel_id="",
        profitbuddy_api_key="",
        current_creators_path=_required(env, "CURRENT_CREATORS_PATH"),
        guild_id=_optional_snowflake(env, "DISCORD_GUILD_ID"),
        bot_mode=BOT_MODE_AFFILIATE,
        affiliate_channel_id=_affiliate_channel_id(env),
        affiliate_lookup_url=_optional(env, "AFFILIATE_LOOKUP_URL"),
        clickup_api_token=_optional(env, "CLICKUP_API_TOKEN"),
        clickup_report_list_id=_optional_snowflake(env, "CLICKUP_REPORT_LIST_ID"),
        report_channel_id=(
            _optional_snowflake(env, "REPORT_CHANNEL_ID")
            or _optional_snowflake(env, "DISCORD_LOG_CHANNEL_ID")
        ),
    )
