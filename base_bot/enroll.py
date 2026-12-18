"""How a creator actually gets into the Base course, with the Base44 step skipped.

Three providers, picked with BASE_PROVIDER:

ica_hub (default when ICA_HUB_API_KEY is set, the real one)
    Eric's developer built this endpoint for UGC creators:
      POST https://backend.innercircleacd.com/api/v1/webhooks/signup-links
      Authorization: Bearer <ICA_HUB_API_KEY>
      {"email": "student@example.com"}
    201 -> {"success": true, "data": {"email", "program": "base_program",
            "link": "https://student.innercircleacd.com/?invite=...",
            "expiresAt": "...", "emailSent": true}}
    401 bad/missing key, 400 invalid email, 409 a student with that email already exists.
    The invite link skips Base44. It is personal, so it is only ever shown
    privately (ephemeral replies), never in a public thread.

manual  (default, works today)
    Creates a ClickUp task: "Enroll in Base, skip B44: <email>". Someone does
    what Eric's developer already does for sales reps, then closes the task.
    The creator is told their request is in.

webhook (switch on once Eric's developer tells us how)
    POSTs the creator to BASE_ENROLL_WEBHOOK_URL. That URL can be a GoHighLevel
    inbound-webhook workflow, a Zapier/Make hook, or an endpoint Eric's
    developer exposes. Whatever is on the other end enrolls the email in Base
    and applies the same "skip Base44" flag/tag the sales reps get.

    Payload (JSON):
      {"email", "name", "first_name", "last_name",
       "skip_base44": true, "tags": ["ica-ugc-creator", "skip-b44"],
       "source": "ica-ugc-discord", "discord_user_id"}

    Reply: any 2xx means enrolled. A JSON body with "result" or "status" of
    "already_enrolled" / "exists", or HTTP 409, means they already had access.
    5xx and 429 are retried with backoff.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from bot.clickup import ClickUpClient

logger = logging.getLogger(__name__)

USER_AGENT = "ica-discord-base-bot/1.0"
TAGS = ["ica-ugc-creator", "skip-b44"]

ENROLLED = "enrolled"
ALREADY = "already_enrolled"
QUEUED = "queued"
INVALID = "invalid_email"
ERROR = "error"

ICA_HUB_SIGNUP_URL = "https://backend.innercircleacd.com/api/v1/webhooks/signup-links"

_ALREADY_WORDS = {"already_enrolled", "already", "exists", "already_exists", "duplicate"}


@dataclass(frozen=True)
class EnrollResult:
    code: str
    status: int | None = None
    reference: str | None = None  # ClickUp task url for manual, never shown to creators
    link: str | None = None  # personal invite link (ica_hub); private replies only
    email_sent: bool | None = None
    expires_at: str | None = None


def _split_name(name: str) -> tuple[str, str]:
    parts = (name or "").split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


class ManualEnrollProvider:
    name = "manual"

    def __init__(self, clickup: ClickUpClient, list_id: str):
        self._clickup = clickup
        self._list_id = list_id

    def enroll(self, *, email: str, name: str, discord_user_id: str, discord_name: str = "") -> EnrollResult:
        markdown = "\n".join(
            [
                f"**Creator:** {name}",
                f"**Email (canonical, on the SideShift creator list):** {email}",
                f"**Discord:** {discord_name or '-'} (id {discord_user_id})",
                "",
                "**To do**",
                "1. Register this email in the **Base** course (Eric's entry-level training, not Base44).",
                "2. Skip the Base44 sign-up step, the same way Eric's developer does it for our sales reps.",
                "3. Close this task. The creator gets the Base login email directly.",
                "",
                "_Filed automatically by the Base Access Helper Discord bot._",
            ]
        )
        created = self._clickup.create_task(
            self._list_id,
            name=f"Enroll in Base, skip B44: {email}",
            markdown=markdown,
        )
        if created.ok:
            return EnrollResult(QUEUED, created.status, created.url)
        return EnrollResult(ERROR, created.status)


class WebhookEnrollProvider:
    name = "webhook"

    def __init__(
        self,
        url: str,
        *,
        token: str | None = None,
        opener=None,
        sleeper=None,
        retries: int = 3,
        timeout: int = 30,
    ):
        if not (url or "").startswith("https://"):
            raise ValueError("webhook url must be https")
        self._url = url
        self._token = (token or "").strip() or None
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._retries = max(1, retries)
        self._timeout = timeout

    def __repr__(self) -> str:
        return "WebhookEnrollProvider(url=***, token=***)"

    def enroll(self, *, email: str, name: str, discord_user_id: str, discord_name: str = "") -> EnrollResult:
        first, last = _split_name(name)
        payload = {
            "email": email,
            "name": name,
            "first_name": first,
            "last_name": last,
            "skip_base44": True,
            "tags": TAGS,
            "source": "ica-ugc-discord",
            "discord_user_id": str(discord_user_id),
        }
        data = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        status = 599
        body: dict = {}
        for attempt in range(self._retries):
            request = urllib.request.Request(self._url, data=data, method="POST", headers=headers)
            raw = ""
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8", errors="replace")
                    status = int(response.status)
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                try:
                    raw = (exc.read() or b"").decode("utf-8", errors="replace")
                except Exception:
                    raw = ""
            except Exception:
                status = 599
            body = {}
            if raw:
                try:
                    loaded = json.loads(raw)
                except json.JSONDecodeError:
                    loaded = None
                if isinstance(loaded, dict):
                    body = loaded
            if (status >= 500 or status == 429) and attempt < self._retries - 1:
                self._sleeper(3 * (attempt + 1))
                continue
            break
        word = str(body.get("result") or body.get("status") or "").strip().lower()
        if status == 409 or word in _ALREADY_WORDS:
            return EnrollResult(ALREADY, status)
        if 200 <= status < 300:
            return EnrollResult(ENROLLED, status)
        return EnrollResult(ERROR, status)


def _post_json(opener, sleeper, retries, timeout, url, payload, headers) -> tuple[int, dict]:
    """POST JSON, retry 5xx/429. Returns (status, parsed dict body or {})."""
    data = json.dumps(payload).encode("utf-8")
    status, body = 599, {}
    for attempt in range(max(1, retries)):
        request = urllib.request.Request(url, data=data, method="POST", headers=headers)
        raw = ""
        try:
            with opener(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                status = int(response.status)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                raw = (exc.read() or b"").decode("utf-8", errors="replace")
            except Exception:
                raw = ""
        except Exception:
            status = 599
        body = {}
        if raw:
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError:
                loaded = None
            if isinstance(loaded, dict):
                body = loaded
        if (status >= 500 or status == 429) and attempt < retries - 1:
            sleeper(3 * (attempt + 1))
            continue
        break
    return status, body


class IcaHubProvider:
    """Eric's developer's signup-links endpoint: invites the email to the Base program, Base44 skipped."""

    name = "ica_hub"

    def __init__(
        self,
        api_key: str,
        *,
        url: str = ICA_HUB_SIGNUP_URL,
        opener=None,
        sleeper=None,
        retries: int = 3,
        timeout: int = 30,
    ):
        key = (api_key or "").strip()
        if not key:
            raise ValueError("ICA_HUB_API_KEY is empty")
        if not (url or "").startswith("https://"):
            raise ValueError("ICA Hub url must be https")
        self._key = key
        self._url = url
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._retries = max(1, retries)
        self._timeout = timeout

    def __repr__(self) -> str:
        return "IcaHubProvider(api_key=***)"

    def enroll(self, *, email: str, name: str, discord_user_id: str, discord_name: str = "") -> EnrollResult:
        status, body = _post_json(
            self._opener,
            self._sleeper,
            self._retries,
            self._timeout,
            self._url,
            {"email": email},
            {
                "Authorization": "Bearer " + self._key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if status == 409:
            return EnrollResult(ALREADY, status)
        if status == 400:
            return EnrollResult(INVALID, status)
        if 200 <= status < 300 and body.get("success") is not False:
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            link = data.get("link")
            link = link if isinstance(link, str) and link.startswith("https://") else None
            sent = data.get("emailSent")
            expires = data.get("expiresAt")
            return EnrollResult(
                ENROLLED,
                status,
                link=link,
                email_sent=sent if isinstance(sent, bool) else None,
                expires_at=expires if isinstance(expires, str) else None,
            )
        if status == 401:
            logger.error("ICA Hub rejected the API key (401): check ICA_HUB_API_KEY")
        return EnrollResult(ERROR, status)
