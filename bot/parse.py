"""Natural-language intent and email extraction.

Emails are taken only from what the person typed. Nothing here guesses an
address from a Discord username.

Inviting, adding, or onboarding someone else is its own intent and is always
refused. The repair invite happens later, only after a resend comes back not_found.
"""

from __future__ import annotations

import enum
import re

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_MARKUP_RE = re.compile(r"<@[!&]?\d+>|<#[0-9]+>|<:[A-Za-z0-9_]+:\d+>")

# Explicit "do this for somebody else" cues. These win over a self-issue phrase
# in the same message ("I need an invite for my friend").
_EXPLICIT_OTHER_RE = re.compile(
    r"\bonboards?\b"
    r"|\bprovision(?:ing)?\b"
    r"|\binvit(?:e|ing)\s+(?:my\s+|a\s+|the\s+)?(?:friend|friends|someone|somebody|him|her|them|people)\b"
    r"|\badd(?:ing)?\s+(?:my\s+|a\s+|the\s+)?(?:friend|friends|someone|somebody|him|her|them|people|a\s+creator|new\s+creator)\b"
    r"|\b(?:for|to)\s+(?:my\s+friend|someone\s+else|somebody\s+else|another\s+(?:person|human|creator|user))\b"
    r"|\banother\s+(?:person|human|creator|user)\b"
    r"|\bsomeone\s+else\b"
    r"|\bsomebody\s+else\b"
    r"|\bother\s+person\b"
    r"|\bnot\s+me\b"
    r"|\bnew\s+(?:person|human|creator)\b"
)

# "invite jane@..." / "add jane@" with no self-issue phrase. "invite me" is excluded.
_IMPERATIVE_OTHER_RE = re.compile(
    r"\b(?:please\s+)?(?:can\s+you\s+|could\s+you\s+|would\s+you\s+)?(?:invite|add)\s+"
    r"(?!me\b|myself\b|my\b|again\b|the\b|an\b|a\b|for\b|to\b|please\b)\S+"
)

_RECREATE_WORD_RE = re.compile(
    r"\bre-?create\b"
    r"|\breset(?:ting)?\s+my\s+(?:account|access)\b"
    r"|\breset\s+(?:the\s+)?(?:account|access)\b"
    r"|\bmake\s+(?:me\s+)?a\s+new\s+(?:one|account)\b"
)
_BROKEN_ACCOUNT_RE = re.compile(r"\baccount\s+is\s+broken\b|\bbroken\s+account\b")

_DELETE_RE = re.compile(
    r"\bde-?activat\w*\b"
    r"|\bdelete\b"
    r"|\bremove\s+my\b"
    r"|\bremove\s+me\b"
    r"|\bcancel\s+my\s+(?:account|access|invite)\b"
    r"|\bclose\s+my\s+account\b"
    r"|\bremove\s+\S+@"
)

_RESEND_RE = re.compile(
    r"\b(?:don't|do not|dont)\s+have\s+access\b"
    r"|\bno\s+access\b"
    r"|\bwithout\s+access\b"
    r"|\b(?:can't|cannot|cant|can not)\s+access\b"
    r"|\bnever\s+had\s+access\b"
    r"|\black(?:ing)?\s+access\b"
    r"|\blost\s+access\b"
    r"|\b(?:can't|cannot|cant|can not|unable to|couldn't|could not)\s+(?:log\s*in|login|sign\s*in|signin)\b"
    r"|\blocked\s+out\b"
    r"|\b(?:didn't|did not|never|haven't|havent|hasn't|has not)\s+(?:get|got|receive|received)\b"
    r"|\bresend\w*\b"
    r"|\bsend\s+(?:me\s+)?(?:the\s+|my\s+|an\s+|another\s+)?invite(?:\s+again)?\b"
    r"|\binvite\s+me\b"
    r"|\binvite\s+again\b"
    r"|\bneed(?:s|ed)?\s+(?:an?\s+|the\s+|my\s+)?invite\b"
    r"|\bno\s+invite\b"
    r"|\bmissing\s+(?:the\s+)?(?:invite|email|access)\b"
    r"|\bwhere(?:'s| is)\s+(?:my\s+)?invite\b"
    r"|\b(?:link|email|invite)\s+is\s+broken\b"
    r"|\bbroken\s+(?:link|invite|email)\b"
    r"|\badd\s+me\b"
    r"|\badd\s+my\s+(?:email|account|access)\b"
    r"|\baccess\s+(?:problem|issue)\b"
)


class Intent(enum.Enum):
    NONE = "none"
    RESEND = "resend"
    RECREATE = "recreate"
    DELETE = "delete"
    OTHER_PERSON = "other_person"


def normalize_text(text: str) -> str:
    cleaned = (text or "").replace("\u2019", "'").replace("\u2018", "'")
    cleaned = _MARKUP_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def extract_emails(text: str) -> list[str]:
    """Unique emails in the order typed, trimmed and lowercased."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _EMAIL_RE.findall(text or ""):
        email = match.strip(".").lower()
        if email not in seen:
            seen.add(email)
            found.append(email)
    return found


def classify(text: str) -> Intent:
    """Classify a channel message. OTHER_PERSON must be refused with no API call."""
    normalized = normalize_text(text)
    if not normalized:
        return Intent.NONE
    if _EXPLICIT_OTHER_RE.search(normalized):
        return Intent.OTHER_PERSON

    recreate_word = _RECREATE_WORD_RE.search(normalized) is not None
    broken_account = _BROKEN_ACCOUNT_RE.search(normalized) is not None
    delete = _DELETE_RE.search(normalized) is not None
    resend = _RESEND_RE.search(normalized) is not None

    if recreate_word:
        return Intent.RECREATE
    if delete and broken_account:
        # "my account is broken, please delete it" is a removal, not a recreate.
        return Intent.DELETE
    if broken_account:
        return Intent.RECREATE
    if delete:
        return Intent.DELETE
    if resend:
        return Intent.RESEND
    if _IMPERATIVE_OTHER_RE.search(normalized):
        return Intent.OTHER_PERSON
    return Intent.NONE
