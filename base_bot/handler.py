"""Decide and run one Base access request. Shared by chat, buttons and /base.

Order of checks, and nothing reaches the provider until all pass:
  someone else's access?   refuse
  no email typed?          ask for it
  allowlist unreadable?    refuse (fail closed)
  not a current creator?   refuse
  several creators?        ask for just their own
  email tied to another Discord account?  refuse, point to Report a problem
  already requested / enrolled?           say so, no second call
  over the rate limit?     ask them to wait
  -> provider.enroll(canonical email, name)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from bot.allowlist import AllowlistStore
from bot.audit import AuditEvent, utc_now
from bot.parse import Intent, classify, extract_emails
from bot.ratelimit import RateLimiter
from base_bot.claims import ClaimStore
from base_bot.enroll import ALREADY, ENROLLED, ERROR, INVALID, QUEUED, EnrollResult

logger = logging.getLogger(__name__)

ACTION = "base_enroll"

REPLY_ASK_EMAIL = (
    "What's the email on your SideShift creator account? "
    "I'll use it to set up your free Base course access. ✉️"
)
REPLY_OTHER = (
    "I can only set up Base access for your own SideShift creator email. "
    "If a friend wants in, they need to join as an ICA creator first."
)
REPLY_NOT_CREATOR = (
    "That email isn't on the current ICA creator list, so I can't set up Base access for it. "
    "Use the email on your SideShift account. If you think this is a mistake, tap 🛠️ Report a problem."
)
REPLY_AMBIGUOUS = "Please send just your own SideShift email, one address only."
REPLY_SETUP = (
    "Setup is incomplete on our side, so I couldn't check that email right now. "
    "Please tap 🛠️ Report a problem so the team can fix it."
)
REPLY_CLAIMED = (
    "That email is already linked to a different Discord account. "
    "If it's yours, tap 🛠️ Report a problem and the team will sort it out."
)
REPLY_RATE = "You've made a few requests in a row. Please wait a few minutes and try again."
REPLY_ERROR = (
    "Something hiccuped on our side and your Base access didn't go through. "
    "Please try again in a few minutes, or tap 🛠️ Report a problem."
)
REPLY_INVALID = (
    "The course system didn't accept that email. "
    "Please tap 🛠️ Report a problem and the team will check it."
)
NO_B44 = "You don't need to sign up for or pay for Base44. That step is skipped for ICA creators."
LINK_HINT = "Tap **Get my Base access** to see your personal sign-up link privately."


def link_line(link: str) -> str:
    return f"🔗 Your personal sign-up link (only you can see this): {link}"


def _friendly_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return f"{parsed:%b} {parsed.day}"


@dataclass
class Outcome:
    reply: str
    tone: str = "info"
    events: list = field(default_factory=list)
    code: str | None = None
    private_link: str | None = None  # show only in ephemeral replies


class BaseHandler:
    def __init__(
        self,
        *,
        allowlist: AllowlistStore,
        claims: ClaimStore,
        provider,
        rate_limiter: RateLimiter,
        audit,
        course_url: str | None = None,
    ):
        self.allowlist = allowlist
        self.claims = claims
        self.provider = provider
        self.rate_limiter = rate_limiter
        self.audit = audit
        self.course_url = course_url

    # Replies that depend on the email or the course link.
    def _login_line(self) -> str:
        if self.course_url:
            return f"You can log in here once the email arrives: {self.course_url}"
        return "Watch that inbox (and spam) for your Base login email."

    def reply_enrolled(self, email: str) -> str:
        return f"You're in! 🎉 Base course access is set up for **{email}**. {self._login_line()}\n\n{NO_B44}"

    def reply_invited(self, email: str, result: EnrollResult) -> str:
        expires = _friendly_date(result.expires_at)
        when = f" It works until {expires}." if expires else ""
        if result.email_sent is False:
            first = f"You're in! 🎉 Your Base sign-up link for **{email}** is ready.{when}"
        else:
            first = (
                f"You're in! 🎉 I've emailed your Base sign-up link to **{email}**. "
                f"Open it to create your account.{when} Check spam if you don't see it."
            )
        return f"{first}\n\n{NO_B44}"

    def reply_already(self, email: str) -> str:
        login = (
            f"Log in at {self.course_url} (use \"Forgot password\" if you need to)."
            if self.course_url
            else "Log in with that email, or use \"Forgot password\" if you need to."
        )
        return (
            f"Good news: **{email}** already has an Inner Circle student account, so you can go "
            f"straight to Base. ✨ {login}\n\n{NO_B44}"
        )

    def reply_queued(self, email: str) -> str:
        return (
            f"Got it! ✅ Your Base access request for **{email}** is in. "
            "The team will set it up and you'll get a login email at that address. "
            f"No need to ask again.\n\n{NO_B44}"
        )

    def reply_still_queued(self, email: str) -> str:
        return (
            f"Your Base access request for **{email}** is already in, and the team is on it. ⏳ "
            "You'll get a login email at that address. If it's been more than 2 business days, "
            "tap 🛠️ Report a problem."
        )

    def handle(self, *, discord_user_id: str, text: str, discord_name: str = "") -> Outcome:
        user = str(discord_user_id)
        if classify(text) is Intent.OTHER_PERSON:
            return self._refuse(user, None, "other_person", REPLY_OTHER)

        typed = extract_emails(text)
        if not typed:
            return Outcome(REPLY_ASK_EMAIL, "info")

        allowlist = self.allowlist.load()
        if allowlist is None:
            return self._refuse(user, typed[0], "allowlist_unavailable", REPLY_SETUP, tone="error")

        creators = []
        for email in typed:
            creator = allowlist.resolve(email)
            if creator is not None and creator not in creators:
                creators.append(creator)
        if len(typed) > 1 and len(creators) != 1:
            return self._refuse(user, None, "ambiguous_email", REPLY_AMBIGUOUS)
        if not creators:
            return self._refuse(user, typed[0], "not_creator", REPLY_NOT_CREATOR)
        creator = creators[0]

        try:
            claim = self.claims.get(creator.email)
        except Exception:
            logger.error("claims file unreadable")
            return self._refuse(user, creator.email, "claims_unavailable", REPLY_SETUP, tone="error")
        if claim is not None and claim.discord_user_id and claim.discord_user_id != user:
            return self._refuse(user, creator.email, "other_account", REPLY_CLAIMED)
        if claim is not None and claim.status == QUEUED:
            return Outcome(self.reply_still_queued(creator.email), "info", code=QUEUED)
        if claim is not None and claim.status in {ENROLLED, ALREADY} and self.provider.name == "manual":
            return Outcome(self.reply_already(creator.email), "success", code=ALREADY)

        if not self.rate_limiter.allow(user):
            return self._refuse(user, creator.email, "rate_limited", REPLY_RATE)

        try:
            result: EnrollResult = self.provider.enroll(
                email=creator.email,
                name=creator.name,
                discord_user_id=user,
                discord_name=discord_name,
            )
        except Exception:
            logger.error("base provider failed")
            result = EnrollResult(ERROR, None)

        event = self._event(user, creator.email, result.code, result.status)
        if result.code not in (ERROR, INVALID):
            try:
                self.claims.put(creator.email, user, result.code)
            except Exception:
                logger.error("could not record base claim")
        if result.code == ENROLLED and self.provider.name == "ica_hub":
            return Outcome(
                self.reply_invited(creator.email, result), "success", [event], ENROLLED, result.link
            )
        if result.code == ENROLLED:
            return Outcome(self.reply_enrolled(creator.email), "success", [event], ENROLLED)
        if result.code == INVALID:
            return Outcome(REPLY_INVALID, "warning", [event], INVALID)
        if result.code == ALREADY:
            return Outcome(self.reply_already(creator.email), "success", [event], ALREADY)
        if result.code == QUEUED:
            return Outcome(self.reply_queued(creator.email), "success", [event], QUEUED)
        return Outcome(REPLY_ERROR, "error", [event], ERROR)

    def _event(self, user: str, email: str | None, result: str, status: int | None, action: str = ACTION):
        event = AuditEvent(
            timestamp=utc_now(),
            discord_user_id=user,
            canonical_email=email,
            action=action,
            result=result,
            http_status=status,
        )
        try:
            self.audit.write(event)
        except Exception:
            logger.warning("audit write failed")
        return event

    def _refuse(self, user: str, email: str | None, result: str, reply: str, tone: str = "warning") -> Outcome:
        event = self._event(user, email, result, None, action="refused")
        return Outcome(reply, tone, [event], "refused")
