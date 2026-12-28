"""Current SideShift creator allowlist.

The daily sync overwrites the JSON file. This module reads it on every lookup
so a replace is picked up without a restart. A missing or unreadable file
fails closed: callers must not touch ProfitBuddy.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


@dataclass(frozen=True)
class Creator:
    email: str
    name: str


@dataclass(frozen=True)
class Allowlist:
    updated: str | None
    creators_by_email: dict[str, Creator]
    aliases: dict[str, str]

    def resolve(self, email: str) -> Creator | None:
        """Apply aliases, then return the canonical creator, if they are current."""
        current = normalize_email(email)
        if not current:
            return None
        seen: set[str] = set()
        for _ in range(5):
            if current in seen:
                return None
            seen.add(current)
            nxt = self.aliases.get(current)
            if not nxt:
                break
            current = nxt
        return self.creators_by_email.get(current)


class AllowlistStore:
    """Load the allowlist file fresh on each call. None means refuse (fail closed).

    fallback_json is the same JSON as a string (e.g. the CURRENT_CREATORS_JSON
    variable). It is used only when the file does not exist, for a service the
    daily sync does not write a file into. A file that exists but is broken is
    still refused, never replaced by the fallback.
    """

    def __init__(self, path: str, fallback_json: str | None = None):
        self.path = path
        self._fallback = (fallback_json or "").strip() or None

    def load(self) -> Allowlist | None:
        try:
            with open(self.path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            if self._fallback is None:
                return None
            try:
                raw = json.loads(self._fallback.lstrip("\ufeff"))
            except json.JSONDecodeError:
                return None
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        return _parse(raw)


def _parse(raw) -> Allowlist | None:
    if not isinstance(raw, dict):
        return None
    rows = raw.get("creators")
    if not isinstance(rows, list):
        return None
    aliases_raw = raw.get("aliases", {})
    if aliases_raw is None:
        aliases_raw = {}
    if not isinstance(aliases_raw, dict):
        return None
    # Some exports name the same map email_aliases. Merge both when present.
    email_aliases_raw = raw.get("email_aliases", {})
    if email_aliases_raw is None:
        email_aliases_raw = {}
    if not isinstance(email_aliases_raw, dict):
        return None

    creators: dict[str, Creator] = {}
    recognized = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        email = normalize_email(str(row.get("email") or ""))
        if "@" not in email:
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            name = email.split("@", 1)[0]
        creators.setdefault(email, Creator(email=email, name=name))
        recognized += 1
    # A non-empty file that yields nobody is a bad export, not an empty roster.
    if rows and recognized == 0:
        return None

    aliases: dict[str, str] = {}
    for mapping in (aliases_raw, email_aliases_raw):
        for key, value in mapping.items():
            source = normalize_email(str(key))
            target = normalize_email(str(value))
            if "@" not in source or "@" not in target:
                continue
            aliases[source] = target

    updated = raw.get("updated")
    if updated is not None and not isinstance(updated, str):
        updated = None
    return Allowlist(updated=updated, creators_by_email=creators, aliases=aliases)
