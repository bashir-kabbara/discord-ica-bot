"""Start the always-on Discord bot. Loads .env if present, then requires real env vars.

BOT_MODE=profitbuddy (the default) is the ProfitBuddy access helper.
BOT_MODE=affiliate is a separate process: ICA Affiliate Link Helper only.
BOT_MODE=broadcast is a separate process: ICA Broadcast Bot only.
"""

from __future__ import annotations

import logging
import sys

from bot.affiliate import build_affiliate_service
from bot.affiliate_app import AffiliateBot
from bot.allowlist import AllowlistStore
from bot.assistant import Assistant
from bot.audit import JsonlAuditLog
from bot.broadcast_app import BroadcastBot
from bot.config import (
    BOT_MODE_AFFILIATE,
    BOT_MODE_BROADCAST,
    ConfigError,
    Settings,
    load_dotenv,
    load_settings,
)
from bot.discord_app import ProfitBuddyBot
from bot.handler import Handler
from bot.profitbuddy import ProfitBuddyClient
from bot.ratelimit import RateLimiter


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
    allowlist = AllowlistStore(settings.current_creators_path)
    if settings.bot_mode == BOT_MODE_AFFILIATE:
        affiliate = build_affiliate_service(settings, allowlist)
        affiliate.warn_if_unconfigured()
        return AffiliateBot(settings, affiliate)
    client = ProfitBuddyClient(
        api_key=settings.profitbuddy_api_key,
        user_agent=settings.user_agent,
    )
    handler = Handler(
        allowlist=allowlist,
        client=client,
        rate_limiter=RateLimiter(
            max_actions=settings.rate_limit_max,
            window_seconds=settings.rate_limit_window_seconds,
        ),
        audit=JsonlAuditLog(settings.audit_log_path, secrets=settings.secrets),
    )
    assistant = None
    if settings.anthropic_api_key:
        assistant = Assistant(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            handler=handler,
            secrets=settings.secrets,
        )
    return ProfitBuddyBot(settings, handler, assistant=assistant)


def main() -> None:
    load_dotenv()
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
