"""Minimal ClickUp client: create one task in one list.

Used by the "Report a problem" button in every bot, and by the Base bot's
manual enrollment queue. The token comes from the environment and is never
logged or put in a result.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

API_BASE = "https://api.clickup.com/api/v2"
DEFAULT_USER_AGENT = "ica-discord-bots/1.0"


@dataclass(frozen=True)
class CreatedTask:
    ok: bool
    status: int
    task_id: str | None = None
    url: str | None = None


class ClickUpClient:
    def __init__(
        self,
        token: str,
        *,
        api_base: str = API_BASE,
        user_agent: str = DEFAULT_USER_AGENT,
        opener=None,
        sleeper=None,
        retries: int = 3,
        timeout: int = 30,
    ):
        value = (token or "").strip()
        if not value:
            raise ValueError("CLICKUP_API_TOKEN is empty")
        self._token = value
        self._api_base = api_base.rstrip("/")
        self._user_agent = user_agent
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._retries = max(1, retries)
        self._timeout = timeout

    def __repr__(self) -> str:
        return "ClickUpClient(token=***)"

    def create_task(
        self,
        list_id: str,
        *,
        name: str,
        markdown: str,
        tags: list[str] | None = None,
    ) -> CreatedTask:
        list_id = str(list_id or "").strip()
        if not list_id.isdigit():
            return CreatedTask(ok=False, status=0)
        body: dict = {
            "name": (name or "Discord report")[:250],
            "markdown_content": markdown or "",
        }
        if tags:
            body["tags"] = list(tags)
        data = json.dumps(body).encode("utf-8")
        url = f"{self._api_base}/list/{list_id}/task"
        status = 599
        parsed: dict = {}
        for attempt in range(self._retries):
            request = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Authorization": self._token,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": self._user_agent,
                },
            )
            raw = ""
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8", errors="replace")
                    status = int(response.status)
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
            except Exception:
                status = 599
            parsed = {}
            if raw:
                try:
                    loaded = json.loads(raw)
                except json.JSONDecodeError:
                    loaded = None
                if isinstance(loaded, dict):
                    parsed = loaded
            if (status >= 500 or status == 429) and attempt < self._retries - 1:
                self._sleeper(2 * (attempt + 1))
                continue
            break
        ok = 200 <= status < 300
        task_id = parsed.get("id") if isinstance(parsed.get("id"), str) else None
        task_url = parsed.get("url") if isinstance(parsed.get("url"), str) else None
        return CreatedTask(ok=ok, status=status, task_id=task_id, url=task_url)
