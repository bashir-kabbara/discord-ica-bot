"""Shared fakes. Nothing here opens a network connection."""

from __future__ import annotations

from pathlib import Path

from bot.allowlist import AllowlistStore
from bot.audit import MemoryAuditLog
from bot.handler import Handler
from bot.profitbuddy import ApiResult
from bot.ratelimit import RateLimiter

EXAMPLE = Path(__file__).resolve().parents[1] / "current_creators.example.json"


class FakeProfitBuddy:
    def __init__(self, resend=None, invite=None, remove=None):
        self.calls: list[tuple] = []
        self.resend_result = resend or ApiResult(200, "resent", {"result": "resent"})
        self.invite_result = invite or ApiResult(201, "invited", {"result": "invited"})
        self.remove_result = remove or ApiResult(200, "removed", {"result": "removed"})

    def resend(self, email: str) -> ApiResult:
        self.calls.append(("resend", email))
        return self.resend_result

    def invite(self, email: str, name: str, note: str | None = None) -> ApiResult:
        self.calls.append(("invite", email, name, note))
        return self.invite_result

    def remove(self, email: str) -> ApiResult:
        self.calls.append(("remove", email))
        return self.remove_result


def make_handler(path=None, client=None, max_actions=3, window_seconds=600, clock=None, audit=None):
    client = client or FakeProfitBuddy()
    audit = audit or MemoryAuditLog()
    handler = Handler(
        AllowlistStore(str(path or EXAMPLE)),
        client,
        RateLimiter(max_actions=max_actions, window_seconds=window_seconds, clock=clock),
        audit,
    )
    return handler, client, audit
