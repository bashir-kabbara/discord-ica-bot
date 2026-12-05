"""Decide what a self-service message is allowed to do, then do only that.

POST /invite is used in exactly two cases:
  1. The person reported their own missing access, resend returned not_found,
     and the typed email is a current creator (repair invite).
  2. The second step of recreate, after remove of that same email succeeded.

A request to invite, add, or onboard someone else never calls the API.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from bot.allowlist import AllowlistStore, Creator
from bot.audit import AuditEvent, utc_now
from bot.parse import Intent, classify, extract_emails
from bot.profitbuddy import ApiResult, is_protected
from bot.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

NOTE_REPAIR = "ICA discord self-service repair"
NOTE_RECREATE = "ICA discord self-service recreate"

_REMOVE_OK = frozenset({"removed", "invite_cancelled"})
_FORCED = {
    "resend": Intent.RESEND,
    "recreate": Intent.RECREATE,
    "delete": Intent.DELETE,
}

REPLY_OTHER = (
    "I only fix a current creator's own ProfitBuddy account. "
    "I can't invite, add, or onboard anyone else."
)
REPLY_NEED_EMAIL = "Include the email on your SideShift creator account. ✉️"
REPLY_SETUP = "Setup is incomplete, so I can't change ProfitBuddy access right now."
REPLY_NOT_CREATOR = (
    "That email isn't on the current creator list, so I can't change it. "
    "Use the email on your SideShift creator account, or wait if you were just accepted."
)
REPLY_AMBIGUOUS = "Send just your own SideShift email in one message."
REPLY_PROTECTED = "That email is protected, so I won't remove it."
REPLY_RATE_LIMIT = "You've hit the limit for ProfitBuddy changes. Wait a few minutes and try again. ⏳"
REPLY_RESENT = "I resent the ProfitBuddy invite. Check your inbox. 📬"
REPLY_ALREADY_JOINED = "That ProfitBuddy account already exists. Try logging in to ProfitBuddy. ✨"
REPLY_REPAIR_INVITED = (
    "There wasn't an invite to resend, so I sent a new ProfitBuddy invite. Check your inbox. 📬"
)
REPLY_INVITED = "I sent a ProfitBuddy invite. Check your inbox. 📬"
REPLY_ACCESS_GRANTED = "ProfitBuddy granted creator access. Try logging in. ✨"
REPLY_ALREADY_CREATOR = "That email is already a ProfitBuddy creator. Try logging in. ✨"
REPLY_PAID_PLAN = (
    "ProfitBuddy says that email already has a paid plan, so creator access isn't added this way."
)
REPLY_INVALID = (
    "ProfitBuddy rejected that email as invalid. "
    "Check that it's the email on your SideShift creator account."
)
REPLY_API_FAILED = (
    "Something hiccuped on our side, please try again in a bit — "
    "if it keeps happening a team member will help."
)
REPLY_REMOVE_FAILED_NO_INVITE = (
    "I couldn't remove the ProfitBuddy account, so I did not send a new invite."
)
REPLY_RECREATED = "I removed the old ProfitBuddy account and sent a new invite. Check your inbox. ✨"
REPLY_REMOVED_INVITE_FAILED = (
    "I removed the old ProfitBuddy account, but the new invite didn't go through."
)
REPLY_REMOVED = "I removed that ProfitBuddy account."
REPLY_CANCELLED = "I cancelled the pending ProfitBuddy invite."
REPLY_REMOVE_MISSING = "ProfitBuddy didn't find an account for that email, so nothing was removed."
REPLY_GENERIC_ERROR = REPLY_API_FAILED
SYNC_WARNING = (
    "If you're still a current SideShift creator, the daily sync may send a new invite the next morning."
)


@dataclass
class Outcome:
    reply: str | None
    events: list[AuditEvent] = field(default_factory=list)
    # screen() sets these when the checks pass and nothing has been called yet.
    ready: bool = False
    email: str | None = None


@dataclass
class _Decision:
    outcome: Outcome | None = None
    intent: Intent | None = None
    creator: Creator | None = None


class Handler:
    def __init__(self, allowlist: AllowlistStore, client, rate_limiter: RateLimiter, audit):
        self._allowlist = allowlist
        self._client = client
        self._rates = rate_limiter
        self._audit = audit

    def handle(
        self,
        *,
        discord_user_id: str,
        text: str,
        forced_action: str | None = None,
    ) -> Outcome:
        try:
            return self._handle(
                discord_user_id=str(discord_user_id),
                text=text or "",
                forced_action=forced_action,
            )
        except Exception:
            # Log the failure without the exception text. That text can contain request details.
            logger.error("handler failed")
            try:
                return self._finish(
                    str(discord_user_id),
                    None,
                    "error",
                    "error",
                    None,
                    REPLY_GENERIC_ERROR,
                )
            except Exception:
                logger.error("handler failed while recording the error")
                return Outcome(REPLY_GENERIC_ERROR)

    def distinct_creators(self, emails: list[str]) -> set[str] | None:
        """Canonical current-creator emails. None means the allowlist could not be read."""
        allowlist = self._allowlist.load()
        if allowlist is None:
            return None
        found: set[str] = set()
        for email in emails:
            creator = allowlist.resolve(email)
            if creator is not None:
                found.add(creator.email)
        return found

    def screen(self, *, discord_user_id: str, text: str, forced_action: str) -> Outcome:
        """Run the same checks as handle, without calling ProfitBuddy or using a rate-limit slot.

        Refusals are audited. A ready result means a later handle() call may perform the action.
        """
        try:
            decision = self._resolve(
                discord_user_id=str(discord_user_id),
                text=text or "",
                forced_action=forced_action,
                consume_rate_limit=False,
            )
        except Exception:
            logger.error("handler failed")
            try:
                return self._finish(
                    str(discord_user_id),
                    None,
                    "error",
                    "error",
                    None,
                    REPLY_GENERIC_ERROR,
                )
            except Exception:
                logger.error("handler failed while recording the error")
                return Outcome(REPLY_GENERIC_ERROR)
        if decision.creator is None:
            return decision.outcome or Outcome(None)
        return Outcome(reply=None, ready=True, email=decision.creator.email)

    def _handle(self, *, discord_user_id: str, text: str, forced_action: str | None) -> Outcome:
        decision = self._resolve(
            discord_user_id=discord_user_id,
            text=text,
            forced_action=forced_action,
            consume_rate_limit=True,
        )
        if decision.creator is None or decision.intent is None:
            return decision.outcome or Outcome(None)
        if decision.intent is Intent.RESEND:
            return self._resend(discord_user_id, decision.creator)
        if decision.intent is Intent.RECREATE:
            return self._recreate(discord_user_id, decision.creator)
        if decision.intent is Intent.DELETE:
            return self._delete(discord_user_id, decision.creator)
        return Outcome(None)

    def _resolve(
        self,
        *,
        discord_user_id: str,
        text: str,
        forced_action: str | None,
        consume_rate_limit: bool,
    ) -> _Decision:
        if forced_action:
            intent = _FORCED.get(forced_action, Intent.NONE)
        else:
            intent = classify(text)

        if intent is Intent.NONE:
            return _Decision(outcome=Outcome(None))

        if intent is Intent.OTHER_PERSON:
            return _Decision(
                outcome=self._finish(
                    discord_user_id,
                    None,
                    "refused",
                    "other_person",
                    None,
                    REPLY_OTHER,
                )
            )

        emails = extract_emails(text)
        if not emails:
            return _Decision(outcome=Outcome(REPLY_NEED_EMAIL))

        allowlist = self._allowlist.load()
        if allowlist is None:
            return _Decision(
                outcome=self._finish(
                    discord_user_id,
                    None,
                    _action_name(intent),
                    "allowlist_unavailable",
                    None,
                    REPLY_SETUP,
                )
            )

        pairs: list[tuple[str, Creator | None]] = [
            (email, allowlist.resolve(email)) for email in emails
        ]

        if intent in (Intent.DELETE, Intent.RECREATE) and _mentions_protected(pairs):
            return _Decision(
                outcome=self._finish(
                    discord_user_id,
                    "daryl@scalingpartner.io",
                    "remove",
                    "skipped_protected",
                    0,
                    REPLY_PROTECTED,
                )
            )

        creators: list[Creator] = []
        seen: set[str] = set()
        for _typed, creator in pairs:
            if creator is not None and creator.email not in seen:
                seen.add(creator.email)
                creators.append(creator)

        if len(emails) >= 2:
            if len(creators) != 1:
                return _Decision(
                    outcome=self._finish(
                        discord_user_id,
                        None,
                        _action_name(intent),
                        "ambiguous_email",
                        None,
                        REPLY_AMBIGUOUS,
                    )
                )
            creator = creators[0]
        else:
            creator = creators[0] if creators else None
            if creator is None:
                return _Decision(
                    outcome=self._finish(
                        discord_user_id,
                        pairs[0][0],
                        _action_name(intent),
                        "not_creator",
                        None,
                        REPLY_NOT_CREATOR,
                    )
                )

        if is_protected(creator.email) and intent in (Intent.DELETE, Intent.RECREATE):
            return _Decision(
                outcome=self._finish(
                    discord_user_id,
                    creator.email,
                    "remove",
                    "skipped_protected",
                    0,
                    REPLY_PROTECTED,
                )
            )

        allowed = (
            self._rates.allow(discord_user_id)
            if consume_rate_limit
            else self._rates.would_allow(discord_user_id)
        )
        if not allowed:
            return _Decision(
                outcome=self._finish(
                    discord_user_id,
                    creator.email,
                    _action_name(intent),
                    "rate_limited",
                    None,
                    REPLY_RATE_LIMIT,
                )
            )

        return _Decision(intent=intent, creator=creator)

    def _resend(self, discord_user_id: str, creator: Creator) -> Outcome:
        result = self._client.resend(creator.email)
        events = [self._api_event(discord_user_id, creator.email, "resend", result)]
        if _is_not_found(result):
            # Repair invite of this same current-creator email. This is not onboarding.
            invite = self._client.invite(creator.email, creator.name, note=NOTE_REPAIR)
            events.append(self._api_event(discord_user_id, creator.email, "invite", invite))
            reply = _repair_invite_reply(invite)
            return self._return(reply, events)
        if result.code == "has_paid_plan":
            return self._return(REPLY_PAID_PLAN, events)
        if result.code == "already_joined":
            return self._return(REPLY_ALREADY_JOINED, events)
        if result.code == "resent":
            return self._return(REPLY_RESENT, events)
        if result.code == "already_creator":
            return self._return(REPLY_ALREADY_CREATOR, events)
        if result.code == "access_granted":
            return self._return(REPLY_ACCESS_GRANTED, events)
        if result.code == "invalid_email":
            return self._return(REPLY_INVALID, events)
        return self._return(REPLY_API_FAILED, events)

    def _recreate(self, discord_user_id: str, creator: Creator) -> Outcome:
        if is_protected(creator.email):
            return self._finish(
                discord_user_id,
                creator.email,
                "remove",
                "skipped_protected",
                0,
                REPLY_PROTECTED,
            )
        removed = self._client.remove(creator.email)
        events = [self._api_event(discord_user_id, creator.email, "remove", removed)]
        if removed.code == "skipped_protected" or is_protected(creator.email):
            return self._return(REPLY_PROTECTED, events)
        if removed.code not in _REMOVE_OK:
            # Remove failed: do not invite.
            return self._return(REPLY_REMOVE_FAILED_NO_INVITE, events)
        invite = self._client.invite(creator.email, creator.name, note=NOTE_RECREATE)
        events.append(self._api_event(discord_user_id, creator.email, "invite", invite))
        if invite.code == "has_paid_plan":
            reply = REPLY_REMOVED_INVITE_FAILED + " " + REPLY_PAID_PLAN
            return self._return(reply, events)
        if invite.code in {"invited", "access_granted"}:
            return self._return(REPLY_RECREATED, events)
        if invite.code == "already_creator":
            return self._return(
                "I removed the old ProfitBuddy account. " + REPLY_ALREADY_CREATOR,
                events,
            )
        return self._return(REPLY_REMOVED_INVITE_FAILED, events)

    def _delete(self, discord_user_id: str, creator: Creator) -> Outcome:
        if is_protected(creator.email):
            return self._finish(
                discord_user_id,
                creator.email,
                "remove",
                "skipped_protected",
                0,
                REPLY_PROTECTED,
            )
        removed = self._client.remove(creator.email)
        events = [self._api_event(discord_user_id, creator.email, "remove", removed)]
        if removed.code == "skipped_protected":
            return self._return(REPLY_PROTECTED, events)
        if removed.code == "removed":
            reply = f"{REPLY_REMOVED} {SYNC_WARNING}"
        elif removed.code == "invite_cancelled":
            reply = f"{REPLY_CANCELLED} {SYNC_WARNING}"
        elif _is_not_found(removed):
            reply = f"{REPLY_REMOVE_MISSING} {SYNC_WARNING}"
        else:
            reply = f"{REPLY_API_FAILED} {SYNC_WARNING}"
        return self._return(reply, events)

    def _finish(
        self,
        discord_user_id: str,
        email: str | None,
        action: str,
        result: str,
        http_status: int | None,
        reply: str,
    ) -> Outcome:
        event = self._event(discord_user_id, email, action, result, http_status)
        return self._return(reply, [event])

    def _return(self, reply: str | None, events: list[AuditEvent]) -> Outcome:
        for event in events:
            try:
                self._audit.write(event)
            except Exception:
                logger.exception("audit log write failed")
        return Outcome(reply, events)

    def _api_event(self, discord_user_id: str, email: str, action: str, result: ApiResult) -> AuditEvent:
        return self._event(discord_user_id, email, action, result.code, result.status)

    def _event(
        self,
        discord_user_id: str,
        email: str | None,
        action: str,
        result: str,
        http_status: int | None,
    ) -> AuditEvent:
        safe_result = result if _safe_code(result) else "error"
        safe_email = email if email is None or "@" in email else None
        return AuditEvent(
            timestamp=utc_now(),
            discord_user_id=discord_user_id,
            canonical_email=safe_email,
            action=action,
            result=safe_result,
            http_status=http_status,
        )


def _action_name(intent: Intent) -> str:
    if intent is Intent.RESEND:
        return "resend"
    if intent is Intent.RECREATE:
        return "recreate"
    if intent is Intent.DELETE:
        return "remove"
    return "refused"


def _mentions_protected(pairs: list[tuple[str, Creator | None]]) -> bool:
    for typed, creator in pairs:
        if is_protected(typed):
            return True
        if creator is not None and is_protected(creator.email):
            return True
    return False


def _is_not_found(result: ApiResult) -> bool:
    return result.code == "not_found" or result.status == 404


def _safe_code(code: str) -> bool:
    if code in {
        "resent",
        "already_joined",
        "not_found",
        "invited",
        "access_granted",
        "already_creator",
        "has_paid_plan",
        "invalid_email",
        "invite_cancelled",
        "removed",
        "skipped_protected",
        "error",
        "AUTH_ERROR",
        "other_person",
        "allowlist_unavailable",
        "not_creator",
        "ambiguous_email",
        "rate_limited",
    }:
        return True
    return code.startswith("http_") and code[5:].isdigit()


def _repair_invite_reply(invite: ApiResult) -> str:
    if invite.code == "invited":
        return REPLY_REPAIR_INVITED
    if invite.code == "access_granted":
        return REPLY_ACCESS_GRANTED
    if invite.code == "already_creator":
        return REPLY_ALREADY_CREATOR
    if invite.code == "has_paid_plan":
        return REPLY_PAID_PLAN
    if invite.code == "invalid_email":
        return REPLY_INVALID
    return REPLY_API_FAILED
