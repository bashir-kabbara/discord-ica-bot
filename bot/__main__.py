"""Start the always-on Discord bot. Loads .env if present, then requires real env vars.

BOT_MODE=profitbuddy (the default) is the ProfitBuddy access helper.
BOT_MODE=affiliate is a separate process: ICA Affiliate Link Helper only.
BOT_MODE=broadcast is a separate process: ICA Broadcast Bot only.
BOT_MODE=sidechat is a separate process: ICA SideChat Link Helper only.
BOT_MODE=base is a separate process: Base Access Helper (see base_bot/).
"""

from __future__ import annotations

import logging
import os
import sys

from bot.affiliate import build_affiliate_service
from bot.affiliate_app import AffiliateBot
from bot.allowlist import AllowlistStore
from bot.branding import is_ica_guild
from bot.assistant import Assistant
from bot.audit import JsonlAuditLog
from bot.broadcast_app import BroadcastBot
from bot.config import (
    BOT_MODE_AFFILIATE,
    BOT_MODE_BROADCAST,
    BOT_MODE_SIDECHAT,
    ConfigError,
    Settings,
    load_dotenv,
    load_settings,
)
from bot.discord_app import ProfitBuddyBot
from bot.handler import Handler
from bot.profitbuddy import ProfitBuddyClient
from bot.ratelimit import RateLimiter
from bot.report import build_report_service
from bot.sidechat import build_sidechat_service
from bot.sidechat_app import SidechatBot


class _RedactFilter(logging.Filter):
    def __init__(self, secrets: tuple[str, ...]):
        super().__init__()
        self._secrets = tuple(s for s in secrets if s and len(s) >= 8)

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        message = record.getMessage()
        redacted = message
        for secret in self._secrets:
            redacted = redacted.replace(secret, "***")
        if redacted != message:
            record.msg = redacted
            record.args = ()
        exc = record.exc_info[1] if record.exc_info else None
        if exc is not None and any(secret in str(exc) for secret in self._secrets):
            record.exc_info = None
            record.exc_text = None
        return True


def _configure_logging(settings: Settings) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    redact = _RedactFilter(settings.secrets)
    logging.getLogger().addFilter(redact)
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact)


def build_runtime(settings: Settings):
    """The Discord client for this process. Does not connect."""
    if settings.bot_mode == BOT_MODE_BROADCAST:
        return BroadcastBot(settings)
    allowlist = AllowlistStore(
        settings.current_creators_path,
        fallback_json=settings.current_creators_json,
    )
    if settings.bot_mode == BOT_MODE_AFFILIATE:
        affiliate = build_affiliate_service(settings, allowlist)
        affiliate.warn_if_unconfigured()
        reports = build_report_service(
            token=settings.clickup_api_token,
            list_id=settings.clickup_report_list_id,
        )
        return AffiliateBot(settings, affiliate, reports=reports)
    if settings.bot_mode == BOT_MODE_SIDECHAT:
        sidechat = build_sidechat_service(settings, allowlist)
        reports = build_report_service(
            token=settings.clickup_api_token,
            list_id=settings.clickup_report_list_id,
            enabled=settings.clickup_reports_enabled,
            task_prefix=settings.report_task_prefix,
            default_list=(
                not settings.sidechat_skip_allowlist and is_ica_guild(settings.guild_id)
            ),
        )
        return SidechatBot(settings, sidechat, reports=reports)
    client = ProfitBuddyClient(
        api_key=settings.profitbuddy_api_key,
        user_agent=settings.user_agent,
    )
    audit = JsonlAuditLog(settings.audit_log_path, secrets=settings.secrets)
    handler = Handler(
        allowlist=allowlist,
        client=client,
        rate_limiter=RateLimiter(
            max_actions=settings.rate_limit_max,
            window_seconds=settings.rate_limit_window_seconds,
        ),
        audit=audit,
    )
    reports = build_report_service(
        token=settings.clickup_api_token,
        list_id=settings.clickup_report_list_id,
        audit=audit,
    )
    assistant = None
    if settings.anthropic_api_key:
        assistant = Assistant(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            handler=handler,
            secrets=settings.secrets,
        )
    return ProfitBuddyBot(settings, handler, assistant=assistant, reports=reports)


def main() -> None:
    load_dotenv()
    if (os.environ.get("BOT_MODE") or "").strip().lower() == "base":
        from base_bot.__main__ import main as base_main

        base_main()
        return
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc

    _configure_logging(settings)
    bot = build_runtime(settings)
    bot.run(settings.discord_bot_token, log_handler=None)


if __name__ == "__main__":
    main()
