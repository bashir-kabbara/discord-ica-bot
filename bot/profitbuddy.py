"""ProfitBuddy creators webhook client.

The API key is passed in by the caller (from the environment). This module
never opens a secret file and never logs the key.

POST /invite, /resend, and /remove only. The GET list endpoint is intentionally
unused: it returns 500 "Failed to load creators."

daryl@scalingpartner.io is a protected test account and is never removed.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

BASE_URL = "https://api.profitbuddy.ai/api/v1/webhooks/creators"
PROTECTED_EMAILS = frozenset({"daryl@scalingpartner.io"})
_CODE_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


@dataclass(frozen=True)
class ApiResult:
    status: int
    code: str
    body: dict


def is_protected(email: str) -> bool:
    return (email or "").strip().lower() in PROTECTED_EMAILS


def _extract_code(data: dict, status: int) -> str:
    if isinstance(data, dict):
        for key in ("result", "code", "error"):
            value = data.get(key)
            if isinstance(value, str) and _CODE_RE.fullmatch(value):
                return value
    return f"http_{status}"


class ProfitBuddyClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        user_agent: str,
        opener=None,
        sleeper=None,
        retries: int = 3,
        timeout: int = 60,
    ):
        key = (api_key or "").strip()
        if not key:
            raise ValueError("PROFITBUDDY_API_KEY is empty")
        if key.startswith("/") or key.startswith("."):
            raise ValueError("PROFITBUDDY_API_KEY must be the key itself, not a file path")
        if "python-urllib" in (user_agent or "").lower():
            raise ValueError("User-Agent must not be Python's default urllib agent")
        self._api_key = key
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._retries = max(1, retries)
        self._timeout = timeout

    def __repr__(self) -> str:
        return "ProfitBuddyClient(api_key=***)"

    def invite(self, email: str, name: str, note: str | None = None) -> ApiResult:
        body: dict[str, str] = {"email": email, "name": name}
        if note:
            body["note"] = note
        return self._post("/invite", body)

    def resend(self, email: str) -> ApiResult:
        return self._post("/resend", {"email": email})

    def remove(self, email: str) -> ApiResult:
        # Belt and braces: never remove the protected test account, even if a caller forgets.
        if is_protected(email):
            return ApiResult(status=0, code="skipped_protected", body={})
        return self._post("/remove", {"email": email})

    def _post(self, path: str, body: dict) -> ApiResult:
        data = json.dumps(body).encode("utf-8")
        url = self._base_url + path
        last: ApiResult | None = None
        for attempt in range(self._retries):
            request = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Authorization": "Bearer " + self._api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": self._user_agent,
                },
            )
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8", errors="replace")
                    status = int(response.status)
            except urllib.error.HTTPError as exc:
                raw_bytes = exc.read() if exc.fp is not None else b""
                raw = raw_bytes.decode("utf-8", errors="replace")
                status = int(exc.code)
            except Exception:
                # Do not put the exception text in the result. It can contain the URL.
                raw = ""
                status = 599
            parsed: dict = {}
            if raw:
                try:
                    loaded = json.loads(raw)
                except json.JSONDecodeError:
                    loaded = None
                if isinstance(loaded, dict):
                    parsed = loaded
            last = ApiResult(status=status, code=_extract_code(parsed, status), body=parsed)
            retryable = status >= 500 or status == 429
            if retryable and attempt < self._retries - 1:
                self._sleeper(3 * (attempt + 1))
                continue
            return last
        return last or ApiResult(status=599, code="error", body={})
