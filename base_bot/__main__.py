"""Start the Base Access Helper bot: python -m base_bot"""

from __future__ import annotations

import logging
import os
import sys

from bot.__main__ import _RedactFilter
from bot.allowlist import AllowlistStore
from bot.audit import JsonlAuditLog
from bot.clickup import ClickUpClient
from bot.config import ConfigError, load_dotenv
from bot.ratelimit import RateLimiter
from bot.report import ReportService
from base_bot.assistant import BaseAssistant
from base_bot.claims import ClaimStore
from base_bot.config import BaseSettings, load_base_settings
from base_bot.discord_app import BaseAccessBot
from base_bot.enroll import ICA_HUB_SIGNUP_URL, IcaHubProvider, ManualEnrollProvider, WebhookEnrollProvider
from base_bot.handler import BaseHandler


def build_provider(settings: BaseSettings, clickup: ClickUpClient | None):
    if settings.provider == "ica_hub":
        return IcaHubProvider(settings.ica_hub_api_key, url=settings.ica_hub_url or ICA_HUB_SIGNUP_URL)
    if settings.provider == "webhook":
        return WebhookEnrollProvider(settings.webhook_url, token=settings.webhook_token)
    return ManualEnrollProvider(clickup, settings.manual_list_id)


def main() -> None:
    load_dotenv()
    try:
        settings = load_base_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    redact = _RedactFilter(settings.secrets)
    logging.getLogger().addFilter(redact)
    for log_handler in logging.getLogger().handlers:
        log_handler.addFilter(redact)

    clickup = ClickUpClient(settings.clickup_api_token) if settings.clickup_api_token else None
    audit = JsonlAuditLog(settings.audit_log_path, secrets=settings.secrets)
    handler = BaseHandler(
        allowlist=AllowlistStore(
            settings.current_creators_path,
            fallback_json=os.environ.get("CURRENT_CREATORS_JSON"),
        ),
        claims=ClaimStore(settings.claims_path),
        provider=build_provider(settings, clickup),
        rate_limiter=RateLimiter(
            max_actions=settings.rate_limit_max, window_seconds=settings.rate_limit_window_seconds
        ),
        audit=audit,
        course_url=settings.course_url,
    )
    reports = ReportService(clickup=clickup, list_id=settings.report_list_id, audit=audit)
    assistant = None
    if settings.anthropic_api_key:
        assistant = BaseAssistant(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            handler=handler,
            secrets=settings.secrets,
        )
    bot = BaseAccessBot(settings, handler, assistant=assistant, reports=reports)
    bot.run(settings.discord_bot_token, log_handler=None)


if __name__ == "__main__":
    main()
