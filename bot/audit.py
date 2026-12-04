"""JSONL audit log. Records the action and result, never a token or API key."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class AuditEvent:
    timestamp: str
    discord_user_id: str
    canonical_email: str | None
    action: str
    result: str
    http_status: int | None = None

    def as_dict(self) -> dict:
        payload = {
            "timestamp": self.timestamp,
            "discord_user_id": self.discord_user_id,
            "canonical_email": self.canonical_email,
            "action": self.action,
            "result": self.result,
        }
        if self.http_status is not None:
            payload["http_status"] = self.http_status
        return payload


def format_staff_line(event: AuditEvent) -> str:
    email = event.canonical_email or "-"
    http = "" if event.http_status is None else f" http={event.http_status}"
    return (
        f"{event.timestamp} action={event.action} user={event.discord_user_id} "
        f"email={email} result={event.result}{http}"
    )


class JsonlAuditLog:
    def __init__(self, path: str, secrets: tuple[str, ...] | list[str] | None = None):
        self.path = path
        self._secrets = tuple(s for s in (secrets or ()) if s and len(s) >= 8)
        self._lock = threading.Lock()

    def write(self, event: AuditEvent) -> None:
        line = json.dumps(event.as_dict(), ensure_ascii=True, separators=(",", ":"))
        for secret in self._secrets:
            line = line.replace(secret, "***")
        directory = os.path.dirname(self.path)
        with self._lock:
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")


class MemoryAuditLog:
    """In-memory log used by tests and the dry run."""

    def __init__(self):
        self.events: list[AuditEvent] = []

    def write(self, event: AuditEvent) -> None:
        self.events.append(event)
