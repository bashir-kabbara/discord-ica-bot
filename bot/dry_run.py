"""Run the handler against a fake ProfitBuddy. No Discord token and no network.

Examples:
  python -m bot.dry_run
  python -m bot.dry_run --message "I can't log in. creator.one@example.com"
  python -m bot.dry_run --resend-code not_found --message "didn't get the email old.one@example.com"
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field

from bot.allowlist import AllowlistStore
from bot.audit import MemoryAuditLog
from bot.handler import Handler
from bot.profitbuddy import ApiResult
from bot.ratelimit import RateLimiter

_STATUS = {
    "resent": 200,
    "already_joined": 200,
    "not_found": 404,
    "invited": 201,
    "access_granted": 201,
    "already_creator": 200,
    "has_paid_plan": 409,
    "invalid_email": 400,
    "removed": 200,
    "invite_cancelled": 200,
    "error": 500,
    "AUTH_ERROR": 401,
}


@dataclass
class FakeProfitBuddy:
    resend_code: str = "resent"
    invite_code: str = "invited"
    remove_code: str = "removed"
    calls: list[tuple] = field(default_factory=list)

    def resend(self, email: str) -> ApiResult:
        self.calls.append(("resend", email))
        return self._result(self.resend_code)

    def invite(self, email: str, name: str, note: str | None = None) -> ApiResult:
        self.calls.append(("invite", email, name, note))
        return self._result(self.invite_code)

    def remove(self, email: str) -> ApiResult:
        self.calls.append(("remove", email))
        return self._result(self.remove_code)

    @staticmethod
    def _result(code: str) -> ApiResult:
        status = _STATUS.get(code, 500)
        return ApiResult(status=status, code=code, body={"result": code})


def _print_turn(
    message: str,
    handler: Handler,
    client: FakeProfitBuddy,
    user: str,
    forced: str | None,
) -> None:
    start = len(client.calls)
    outcome = handler.handle(discord_user_id=user, text=message, forced_action=forced)
    print(f"> {message}")
    if outcome.reply:
        print(f"< {outcome.reply}")
    else:
        print("< (no reply)")
    calls = client.calls[start:]
    if not calls:
        print("api: (none)")
    for call in calls:
        print("api: " + " ".join(str(part) for part in call))
    for event in outcome.events:
        http = "" if event.http_status is None else f" http={event.http_status}"
        email = event.canonical_email or "-"
        print(f"audit: action={event.action} email={email} result={event.result}{http}")
    print()


def _canned(allowlist_path: str, user: str) -> int:
    # (message, resend result, invite result, remove result, forced slash action)
    scenarios = [
        ("hello everyone", "resent", "invited", "removed", None),
        ("I can't log in", "resent", "invited", "removed", None),
        ("I can't log in. creator.one@example.com", "resent", "invited", "removed", None),
        ("didn't get the email old.one@example.com", "not_found", "invited", "removed", None),
        ("invite my friend creator.two@example.com", "resent", "invited", "removed", None),
        ("invite creator.two@example.com", "resent", "invited", "removed", None),
        ("recreate creator.one@example.com", "resent", "invited", "removed", None),
        ("reset my account creator.one@example.com", "resent", "invited", "not_found", None),
        ("delete creator.one@example.com", "resent", "invited", "removed", None),
        ("please remove daryl@scalingpartner.io", "removed", "invited", "removed", None),
        ("resend nope@example.com", "resent", "invited", "removed", None),
        ("need an invite creator.one@example.com", "not_found", "has_paid_plan", "removed", None),
        ("can't log in creator.one@example.com", "already_joined", "invited", "removed", None),
    ]
    print("Dry run. No Discord connection and no ProfitBuddy calls.\n")
    for message, resend_code, invite_code, remove_code, forced in scenarios:
        client = FakeProfitBuddy(resend_code, invite_code, remove_code)
        handler = _handler(allowlist_path, client)
        _print_turn(message, handler, client, user, forced)
    return 0


def _handler(allowlist_path: str, client: FakeProfitBuddy) -> Handler:
    return Handler(
        AllowlistStore(allowlist_path),
        client,
        RateLimiter(max_actions=3, window_seconds=600),
        MemoryAuditLog(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Dry-run ProfitBuddy self-service handling without Discord or the ProfitBuddy API."
    )
    parser.add_argument(
        "--allowlist",
        default=os.environ.get("CURRENT_CREATORS_PATH", "current_creators.example.json"),
        help="Path to a current-creators JSON file (default: current_creators.example.json)",
    )
    parser.add_argument("--message", action="append", default=None, help="Message text. Repeatable.")
    parser.add_argument("--user", default="100", help="Fake Discord user id")
    parser.add_argument("--action", choices=("resend", "recreate", "delete"), default=None)
    parser.add_argument("--resend-code", default="resent")
    parser.add_argument("--invite-code", default="invited")
    parser.add_argument("--remove-code", default="removed")
    args = parser.parse_args(argv)

    if not args.message:
        return _canned(args.allowlist, args.user)

    client = FakeProfitBuddy(args.resend_code, args.invite_code, args.remove_code)
    handler = _handler(args.allowlist, client)
    for message in args.message:
        _print_turn(message, handler, client, args.user, args.action)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
