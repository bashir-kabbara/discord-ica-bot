"""Short-lived confirmation tokens for remove and recreate.

The model can ask for those actions. Nothing calls ProfitBuddy until the same
Discord user presses Confirm.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class PendingAction:
    user_id: str
    email: str
    action: str
    created: float


@dataclass(frozen=True)
class TakeResult:
    status: str
    action: PendingAction | None = None


class PendingStore:
    def __init__(self, ttl_seconds: float = 1800, clock=None):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._items: dict[str, PendingAction] = {}

    def put(self, *, user_id: str, email: str, action: str) -> str:
        token = secrets.token_hex(8)
        now = float(self._clock())
        with self._lock:
            self._prune(now)
            self._items[token] = PendingAction(
                user_id=str(user_id),
                email=email,
                action=action,
                created=now,
            )
        return token

    def take(self, token: str, user_id: str) -> TakeResult:
        now = float(self._clock())
        with self._lock:
            item = self._items.get(token)
            if item is not None and now - item.created >= self.ttl_seconds:
                self._items.pop(token, None)
                item = None
                expired = True
            else:
                expired = False
            self._prune(now)
            if item is None:
                return TakeResult("expired" if expired else "missing")
            if item.user_id != str(user_id):
                return TakeResult("wrong_user")
            self._items.pop(token, None)
            return TakeResult("ok", item)

    def _prune(self, now: float) -> None:
        expired = [token for token, item in self._items.items() if now - item.created >= self.ttl_seconds]
        for token in expired:
            self._items.pop(token, None)
