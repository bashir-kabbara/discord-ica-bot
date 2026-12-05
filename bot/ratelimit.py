"""Per Discord user limit so one person cannot hammer remove/invite."""

from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, max_actions: int = 3, window_seconds: float = 600, clock=None):
        if max_actions < 1:
            raise ValueError("max_actions must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.max_actions = max_actions
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, user_id: str) -> bool:
        """Return True and record the action, or False if this user is over the limit."""
        now = float(self._clock())
        with self._lock:
            hits = [stamp for stamp in self._hits.get(user_id, []) if now - stamp < self.window_seconds]
            if len(hits) >= self.max_actions:
                self._hits[user_id] = hits
                return False
            hits.append(now)
            self._hits[user_id] = hits
            return True

    def would_allow(self, user_id: str) -> bool:
        """Return whether this user could take another action, without recording one."""
        now = float(self._clock())
        with self._lock:
            hits = [stamp for stamp in self._hits.get(user_id, []) if now - stamp < self.window_seconds]
            return len(hits) < self.max_actions
