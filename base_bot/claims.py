"""Who asked for Base access with which email.

One SideShift email belongs to one Discord account. That stops someone using a
creator's email (or one email for a group of friends) from a second Discord
account. Staff can clear a row by editing the JSON file; the bot rereads it
on every request.

File shape: {"emails": {"creator@x.com": {"discord_user_id": "1", "status": "queued", "at": "..."}}}
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass

from bot.audit import utc_now


@dataclass(frozen=True)
class Claim:
    email: str
    discord_user_id: str
    status: str
    at: str


class ClaimStore:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return {"emails": {}}
        except (OSError, json.JSONDecodeError, UnicodeError):
            raise
        if not isinstance(raw, dict) or not isinstance(raw.get("emails"), dict):
            raise ValueError("bad claims file")
        return raw

    def get(self, email: str) -> Claim | None:
        with self._lock:
            row = self._read()["emails"].get(email)
        if not isinstance(row, dict):
            return None
        return Claim(
            email=email,
            discord_user_id=str(row.get("discord_user_id") or ""),
            status=str(row.get("status") or ""),
            at=str(row.get("at") or ""),
        )

    def put(self, email: str, discord_user_id: str, status: str) -> None:
        with self._lock:
            data = self._read()
            data["emails"][email] = {
                "discord_user_id": str(discord_user_id),
                "status": status,
                "at": utc_now(),
            }
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=1, sort_keys=True)
                handle.write("\n")
            os.replace(tmp, self.path)
