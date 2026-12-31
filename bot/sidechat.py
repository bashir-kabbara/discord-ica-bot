"""SideChat Instagram connection links for current SideShift creators.

The Platform API key is a secret. This module never logs it, never logs
response bodies, and never sends Authorization alongside x-api-key.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from bot.allowlist import AllowlistStore, normalize_email
from bot.branding import contact_manager_hint
from bot.parse import extract_emails
from bot.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

SIDECHAT_USER_AGENT = "ica-sidechat-link-helper/1.0"
SIDECHAT_RATE_LIMIT_MAX = 5
SIDECHAT_RATE_LIMIT_WINDOW_SECONDS = 600
DEFAULT_SIDESHIFT_API_BASE_URL = "https://app.sideshift.app/api/oauth/v1"

REPLY_NOT_FOUND = (
    "I couldn't find an active creator with that email. "
    "Double-check the email you use on SideShift, or tap 🛠️ **Report a problem**."
)
REPLY_RATE_LIMIT = (
    "You've asked for a few SideChat links already. Wait a few minutes and try again. ⏳"
)
REPLY_RETRY = "I couldn't look that up just now. Try again in a few minutes."
REPLY_CONFIG = (
    "There's a temporary configuration issue on our side. "
    "Tap 🛠️ **Report a problem** and the team will take a look."
)
REPLY_NEED_EMAIL = "Enter the email you use with SideShift. ✉️"
REPLY_NEED_HANDLE = "Enter the Instagram handle you want to connect, like @yourhandle."
REPLY_BAD_HANDLE = (
    "That doesn't look like an Instagram handle. "
    "Send it like @yourhandle, or paste your Instagram profile link."
)
REPLY_AMBIGUOUS = "Send just the one email you use with SideShift."
REPLY_SETUP = "Setup is incomplete, so I can't look up SideChat links right now."
REPLY_HANDLE_MISSING = (
    "@{handle} isn't listed as an active Instagram handle on your SideShift contract yet. "
    "If you recently switched or renamed your handle, tap 🛠️ **Report a problem** "
    "so the team can add it to your contract first."
)
REPLY_ENDED = (
    "That email doesn't have a live SideShift contract right now. "
    "If you think this is a mistake, tap 🛠️ **Report a problem**."
)

_ENDED_ROSTER = frozenset({"ended", "cancelled", "canceled", "declined", "expired"})
_OPEN_CONTRACTS = frozenset({"active", "pending"})
_ENDED_CONTRACTS = frozenset(
    {"ended", "cancelled", "canceled", "declined", "expired", "terminated", "inactive"}
)
REPLY_SUCCESS_NOTE = (
    "Open this link while you're logged into that Instagram account "
    "to connect SideChat comment-to-DM auto-replies."
)

_HANDLE_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")
_IG_HOSTS = frozenset({"instagram.com", "www.instagram.com", "instagr.am", "www.instagr.am"})
_IG_RESERVED = frozenset(
    {
        "p",
        "reel",
        "reels",
        "stories",
        "tv",
        "explore",
        "accounts",
        "about",
        "legal",
        "directory",
        "nametag",
        "direct",
        "share",
    }
)
_HANDLE_ERROR_HINTS = (
    "handle",
    "retired",
    "instagram",
    "not listed",
    "not found",
    "unknown handle",
)


@dataclass(frozen=True)
class ApiResult:
    status: int
    body: object
    code: str = ""

    def __repr__(self) -> str:
        return f"ApiResult(status={self.status}, code={self.code!r})"


@dataclass(frozen=True)
class ConnectionLink:
    url: str
    handle: str
    display_handle: str
    expires_at: str | None = None


@dataclass(frozen=True)
class SidechatOutcome:
    kind: str
    title: str
    reply: str
    tone: str = "info"
    link: str | None = None
    handle: str | None = None
    display_handle: str | None = None
    expires_at: str | None = None

    def __repr__(self) -> str:
        return f"SidechatOutcome(kind={self.kind!r})"


def normalize_instagram_handle(raw: str) -> str | None:
    """Strip @, whitespace, and Instagram profile URLs down to a bare handle."""
    text = (raw or "").strip()
    if not text:
        return None
    extracted = _handle_from_url(text)
    if extracted is not None:
        text = extracted
    text = text.strip().lstrip("@").strip().strip("/")
    if not text or not _HANDLE_RE.fullmatch(text):
        return None
    if text.lower() in _IG_RESERVED:
        return None
    return text


def _handle_from_url(text: str) -> str | None:
    candidate = text.strip()
    if "instagram.com" not in candidate.lower() and "instagr.am" not in candidate.lower():
        return None
    if "://" not in candidate:
        candidate = "https://" + candidate.lstrip("/")
    try:
        parsed = urllib.parse.urlparse(candidate)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if host not in _IG_HOSTS:
        return None
    parts = [part for part in (parsed.path or "").split("/") if part]
    if not parts:
        return None
    first = urllib.parse.unquote(parts[0]).strip().lstrip("@")
    if first.lower() in _IG_RESERVED:
        return None
    return first or None


def is_sidechat_context(
    *,
    channel_id: int | str | None,
    parent_channel_id: int | str | None,
    configured_channel_id: str,
    is_dm: bool = False,
) -> bool:
    """True only for the configured SideChat channel. Threads and DMs are ignored."""
    if is_dm or channel_id is None or parent_channel_id is not None:
        return False
    wanted = (configured_channel_id or "").strip()
    return bool(wanted) and str(channel_id) == wanted


def _plain(kind: str, title: str, reply: str, tone: str) -> SidechatOutcome:
    return SidechatOutcome(kind=kind, title=title, reply=reply, tone=tone)


def _handle_missing(handle: str, template: str = REPLY_HANDLE_MISSING) -> SidechatOutcome:
    shown = handle.lstrip("@")
    return _plain(
        "handle_missing",
        "Handle not on your contract",
        template.format(handle=shown),
        "warning",
    )


def format_expiry(expires_at: str | None) -> str:
    if not expires_at:
        return "This is a 30-day link."
    parsed = _parse_expiry(expires_at)
    if parsed is None:
        return "This is a 30-day link."
    stamp = parsed.astimezone(timezone.utc)
    return f"This 30-day link expires on {stamp.day} {stamp.strftime('%B %Y')}."


def _parse_expiry(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def success_reply(link: ConnectionLink) -> str:
    shown = (link.display_handle or link.handle or "").lstrip("@")
    handle_line = f"@{shown}" if shown else "your Instagram account"
    return (
        f"Here's your SideChat connection link for **{handle_line}** 🎉\n\n"
        f"{format_expiry(link.expires_at)}\n\n"
        f"[Open your SideChat connection link]({link.url})\n\n"
        f"```\n{link.url}\n```\n"
        f"{REPLY_SUCCESS_NOTE}\n\n"
        "🔒 Only you can see this message."
    )


def _found(link: ConnectionLink) -> SidechatOutcome:
    return SidechatOutcome(
        kind="found",
        title="Your SideChat link is ready ✨",
        reply=success_reply(link),
        tone="success",
        link=link.url,
        handle=link.handle,
        display_handle=link.display_handle,
        expires_at=link.expires_at,
    )


def _unwrap(payload):
    if isinstance(payload, dict) and "data" in payload:
        return payload.get("data")
    return payload


def _error_code(payload) -> str:
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        if isinstance(code, str):
            return code
    if isinstance(error, str):
        return error
    code = payload.get("code")
    return code if isinstance(code, str) else ""


def _error_message(payload) -> str:
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str):
            return message
    if isinstance(error, str):
        return error
    message = payload.get("message")
    return message if isinstance(message, str) else ""


def _creator_rows(payload) -> list[dict]:
    data = _unwrap(payload)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(data, dict) and isinstance(data.get("creators"), list):
        return [row for row in data["creators"] if isinstance(row, dict)]
    return []


def _creator_id(row: dict) -> str | None:
    for key in ("id", "contractorId", "userId", "creatorId"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, int):
            return str(value)
    return None


def _status_text(value) -> str:
    return str(value or "").strip().lower()


def _campaign_statuses(row: dict) -> list[str]:
    campaigns = row.get("campaigns")
    if not isinstance(campaigns, list):
        return []
    found: list[str] = []
    for campaign in campaigns:
        if not isinstance(campaign, dict):
            continue
        status = _status_text(campaign.get("contractStatus") or campaign.get("status"))
        if status:
            found.append(status)
    return found


def live_contract_state(row: dict) -> str:
    """Classify a roster row. Returns live, ended, or unknown.

    SideShift sets rosterStatus to active when any contract is active, invited
    when the only open contracts are pending, and ended when every contract has
    ended (cancelled, expired, declined). Search can still return an ended
    creator when no open contract matches, so rosterStatus and contractStatus
    both have to be read before a link is minted.
    """
    roster = _status_text(row.get("rosterStatus") or row.get("status"))
    statuses = _campaign_statuses(row)
    if roster in _ENDED_ROSTER or roster == "invited":
        return "ended"
    if statuses and "active" not in statuses:
        return "ended"
    if roster == "active" and (not statuses or "active" in statuses):
        return "live"
    if roster == "" and "active" in statuses:
        return "live"
    if roster or statuses:
        return "ended"
    return "unknown"


def _emails_in(row: dict) -> list[str]:
    found: list[str] = []
    for key in ("email", "creatorEmail", "userEmail", "contactEmail"):
        value = row.get(key)
        if isinstance(value, str) and "@" in value:
            found.append(normalize_email(value))
    nested = row.get("user")
    if isinstance(nested, dict):
        value = nested.get("email")
        if isinstance(value, str) and "@" in value:
            found.append(normalize_email(value))
    return found


def _row_has_email_field(row: dict) -> bool:
    if _emails_in(row):
        return True
    for key in ("email", "creatorEmail", "userEmail", "contactEmail"):
        if key in row:
            return True
    nested = row.get("user")
    return isinstance(nested, dict) and "email" in nested


def _link_from_payload(payload) -> ConnectionLink | None:
    data = _unwrap(payload)
    if not isinstance(data, dict):
        return None
    url = data.get("url")
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url.startswith(("https://", "http://")):
        return None
    handle = data.get("handle") if isinstance(data.get("handle"), str) else ""
    display = data.get("displayHandle") if isinstance(data.get("displayHandle"), str) else ""
    expires = data.get("expiresAt") if isinstance(data.get("expiresAt"), str) else None
    handle = (handle or "").strip().lstrip("@")
    display = (display or handle).strip().lstrip("@")
    return ConnectionLink(url=url, handle=handle, display_handle=display, expires_at=expires)


def _looks_like_handle_error(status: int, payload) -> bool:
    if status in {400, 404, 409}:
        blob = " ".join((_error_code(payload), _error_message(payload))).lower()
        if not blob:
            return True
        return any(hint in blob for hint in _HANDLE_ERROR_HINTS) or status in {404, 409}
    return False


class SideShiftClient:
    """Platform API client. Sends x-api-key only."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_SIDESHIFT_API_BASE_URL,
        user_agent: str = SIDECHAT_USER_AGENT,
        opener=None,
        sleeper=None,
        retries: int = 3,
        timeout: int = 30,
    ):
        key = (api_key or "").strip()
        if not key:
            raise ValueError("SIDESHIFT_API_KEY is empty")
        if key.startswith("/") or key.startswith("."):
            raise ValueError("SIDESHIFT_API_KEY must be the key itself, not a file path")
        self._api_key = key
        self._base_url = (base_url or DEFAULT_SIDESHIFT_API_BASE_URL).rstrip("/")
        self._user_agent = user_agent or SIDECHAT_USER_AGENT
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._retries = max(1, retries)
        self._timeout = timeout

    def __repr__(self) -> str:
        return "SideShiftClient(api_key=***)"

    def search_creators(self, email: str, *, cursor: str | None = None) -> ApiResult:
        query = {"search": email, "limit": "25"}
        if cursor:
            query["cursor"] = cursor
        return self._request("GET", "/creators?" + urllib.parse.urlencode(query))

    def get_creator(self, creator_id: str) -> ApiResult:
        safe_id = urllib.parse.quote(str(creator_id), safe="")
        return self._request("GET", f"/creators/{safe_id}")

    def create_connection_link(self, creator_id: str, handle: str) -> ApiResult:
        safe_id = urllib.parse.quote(str(creator_id), safe="")
        body = {
            "platform": "instagram",
            "handle": handle,
            "purpose": "sidechat",
            "sendDm": False,
        }
        return self._request("POST", f"/creators/{safe_id}/connection-links", body)

    def _request(self, method: str, path: str, body: dict | None = None) -> ApiResult:
        url = self._base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        last = ApiResult(status=599, body={}, code="error")
        for attempt in range(self._retries):
            headers = {
                "Accept": "application/json",
                "User-Agent": self._user_agent,
                "x-api-key": self._api_key,
            }
            if data is not None:
                headers["Content-Type"] = "application/json"
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    raw = response.read()
                    status = int(getattr(response, "status", None) or getattr(response, "code", 0))
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                try:
                    raw = exc.read() if exc.fp is not None else b""
                except Exception:
                    raw = b""
                try:
                    exc.close()
                except Exception:
                    pass
            except Exception:
                last = ApiResult(status=599, body={}, code="error")
                if attempt < self._retries - 1:
                    self._sleeper(3 * (attempt + 1))
                    continue
                return last
            parsed: object = {}
            if raw:
                try:
                    parsed = json.loads(raw.decode("utf-8", errors="replace"))
                except (UnicodeError, json.JSONDecodeError):
                    parsed = {}
            last = ApiResult(status=status, body=parsed, code=_error_code(parsed) or f"http_{status}")
            retryable = status >= 500 or status == 429
            if retryable and attempt < self._retries - 1:
                self._sleeper(3 * (attempt + 1))
                continue
            return last
        return last


class SidechatService:
    """Allowlist, rate limit, roster lookup, then mint a SideChat link."""

    def __init__(
        self,
        allowlist: AllowlistStore,
        client: SideShiftClient,
        rate_limiter: RateLimiter,
        *,
        skip_allowlist: bool = False,
        require_live_contract: bool | None = None,
        reply_not_found: str = REPLY_NOT_FOUND,
        reply_config: str = REPLY_CONFIG,
        reply_handle_missing: str = REPLY_HANDLE_MISSING,
        reply_ended: str = REPLY_ENDED,
    ):
        self._allowlist = allowlist
        self._client = client
        self._rates = rate_limiter
        self._skip_allowlist = skip_allowlist
        self._require_live_contract = (
            skip_allowlist if require_live_contract is None else require_live_contract
        )
        self._reply_not_found = reply_not_found
        self._reply_config = reply_config
        self._reply_handle_missing = reply_handle_missing
        self._reply_ended = reply_ended

    def _not_found(self) -> SidechatOutcome:
        return _plain("not_found", "Check that email", self._reply_not_found, "warning")

    def _ended(self) -> SidechatOutcome:
        return _plain("ended", "No live contract", self._reply_ended, "warning")

    def lookup(self, *, discord_user_id: str, email: str, handle: str) -> SidechatOutcome:
        try:
            return self._lookup(
                discord_user_id=str(discord_user_id),
                email=email or "",
                handle=handle or "",
            )
        except Exception:
            logger.error("sidechat lookup failed")
            return _plain("error", "Let's try that again", REPLY_RETRY, "error")

    def _lookup(self, *, discord_user_id: str, email: str, handle: str) -> SidechatOutcome:
        emails = extract_emails(email)
        if len(emails) != 1:
            if not emails:
                return _plain("need_email", "Need your email", REPLY_NEED_EMAIL, "warning")
            if not self._rates.allow(self._key(discord_user_id)):
                return _plain("rate_limited", "Heads up", REPLY_RATE_LIMIT, "warning")
            return _plain("ambiguous", "One email only", REPLY_AMBIGUOUS, "warning")

        clean_handle = normalize_instagram_handle(handle)
        if not (handle or "").strip():
            return _plain("need_handle", "Need your Instagram handle", REPLY_NEED_HANDLE, "warning")
        if clean_handle is None:
            return _plain("bad_handle", "Check that handle", REPLY_BAD_HANDLE, "warning")

        if not self._rates.allow(self._key(discord_user_id)):
            return _plain("rate_limited", "Heads up", REPLY_RATE_LIMIT, "warning")

        submitted = emails[0]
        canonical = submitted
        if not self._skip_allowlist:
            allowlist = self._allowlist.load()
            if allowlist is None:
                return _plain("setup", "Setup is incomplete", REPLY_SETUP, "error")
            creator = allowlist.resolve(submitted)
            if creator is None:
                return self._not_found()
            canonical = creator.email

        resolved = self._resolve_creator_id(submitted=submitted, canonical=canonical)
        if resolved.kind != "found":
            return resolved.outcome

        minted = self._client.create_connection_link(resolved.creator_id, clean_handle)
        return self._outcome_for_mint(minted, clean_handle)

    def _resolve_creator_id(self, *, submitted: str, canonical: str) -> "_Resolved":
        wanted = {normalize_email(submitted), normalize_email(canonical)}
        wanted.discard("")
        search_terms = []
        for email in (canonical, submitted):
            normalized = normalize_email(email)
            if normalized and normalized not in search_terms:
                search_terms.append(normalized)

        last_error: SidechatOutcome | None = None
        for term in search_terms:
            matched, error = self._search_email(term, wanted)
            if error is not None:
                last_error = error
                if error.kind in {"config", "rate_limited", "error"}:
                    return _Resolved(kind=error.kind, outcome=error)
                continue
            if matched:
                return _Resolved(kind="found", creator_id=matched)
        if last_error is not None and last_error.kind != "not_found":
            return _Resolved(kind=last_error.kind, outcome=last_error)
        return _Resolved(
            kind="not_found",
            outcome=self._not_found(),
        )

    def _eligible_id(
        self, row: dict, fallback_id: str | None = None
    ) -> tuple[str | None, str, SidechatOutcome | None]:
        creator_id = _creator_id(row) or fallback_id
        if not creator_id:
            return None, "unknown", None
        if not self._require_live_contract:
            return creator_id, "live", None
        state = live_contract_state(row)
        if state == "unknown":
            detail = self._client.get_creator(creator_id)
            mapped = self._map_http(detail, lookup="detail")
            if mapped is not None:
                if mapped.kind == "not_found":
                    return None, "unknown", None
                return None, "error", mapped
            data = _unwrap(detail.body)
            if isinstance(data, dict):
                state = live_contract_state(data)
                creator_id = _creator_id(data) or creator_id
        if state == "live":
            return creator_id, "live", None
        if state == "ended":
            return None, "ended", None
        # Fail closed: a skip-allowlist lookup never mints without a live contract.
        return None, "ended", None

    def _search_email(self, email: str, wanted: set[str]) -> tuple[str | None, SidechatOutcome | None]:
        cursor = None
        saw_email_field = False
        pending_ids: list[str] = []
        saw_ended = False
        for _page in range(5):
            result = self._client.search_creators(email, cursor=cursor)
            mapped = self._map_http(result, lookup="search")
            if mapped is not None:
                return None, mapped
            rows = _creator_rows(result.body)
            for row in rows:
                if _row_has_email_field(row):
                    saw_email_field = True
                    if wanted.intersection(_emails_in(row)):
                        creator_id, state, error = self._eligible_id(row)
                        if error is not None:
                            return None, error
                        if state == "live" and creator_id:
                            return creator_id, None
                        if state == "ended":
                            saw_ended = True
                else:
                    creator_id = _creator_id(row)
                    if creator_id:
                        pending_ids.append(creator_id)
            payload = result.body if isinstance(result.body, dict) else {}
            if payload.get("hasMore") and payload.get("nextCursor"):
                cursor = str(payload.get("nextCursor"))
                continue
            break

        if not saw_email_field:
            for creator_id in pending_ids[:10]:
                detail = self._client.get_creator(creator_id)
                mapped = self._map_http(detail, lookup="detail")
                if mapped is not None:
                    if mapped.kind == "not_found":
                        continue
                    return None, mapped
                data = _unwrap(detail.body)
                if isinstance(data, dict) and wanted.intersection(_emails_in(data)):
                    found_id, state, error = self._eligible_id(data, fallback_id=creator_id)
                    if error is not None:
                        return None, error
                    if state == "live" and found_id:
                        return found_id, None
                    if state == "ended":
                        saw_ended = True
        if saw_ended:
            return None, self._ended()
        return None, self._not_found()

    def _outcome_for_mint(self, result: ApiResult, handle: str) -> SidechatOutcome:
        mapped = self._map_http(result, lookup="mint", handle=handle)
        if mapped is not None:
            return mapped
        link = _link_from_payload(result.body)
        if link is None:
            logger.error("sidechat connection link response was missing a url")
            return _plain("error", "Let's try that again", REPLY_RETRY, "error")
        if not link.handle:
            link = ConnectionLink(
                url=link.url,
                handle=handle,
                display_handle=link.display_handle or handle,
                expires_at=link.expires_at,
            )
        return _found(link)

    def _map_http(
        self,
        result: ApiResult,
        *,
        lookup: str,
        handle: str | None = None,
    ) -> SidechatOutcome | None:
        status = result.status
        if 200 <= status < 300:
            return None
        if status in {401, 403}:
            logger.error(
                "sidechat SideShift auth/scope failure status=%s code=%s lookup=%s",
                status,
                result.code,
                lookup,
            )
            return _plain("config", "Temporary issue", self._reply_config, "error")
        if status == 429 or status >= 500:
            logger.warning("sidechat SideShift retryable failure status=%s lookup=%s", status, lookup)
            return _plain("error", "Let's try that again", REPLY_RETRY, "warning")
        if lookup == "mint" and handle and _looks_like_handle_error(status, result.body):
            return _handle_missing(handle, self._reply_handle_missing)
        if lookup in {"search", "detail"} and status == 404:
            return self._not_found()
        logger.warning("sidechat SideShift request failed status=%s lookup=%s", status, lookup)
        return _plain("error", "Let's try that again", REPLY_RETRY, "error")

    @staticmethod
    def _key(discord_user_id: str) -> str:
        return "sidechat:" + str(discord_user_id)


@dataclass(frozen=True)
class _Resolved:
    kind: str
    creator_id: str | None = None
    outcome: SidechatOutcome | None = None


def sidechat_help_clause(*, report_button: bool, contact_channel_id: str | None) -> str:
    if report_button:
        return "tap 🛠️ **Report a problem**"
    return contact_manager_hint(contact_channel_id)


def sidechat_replies(*, report_button: bool = True, contact_channel_id: str | None = None) -> dict[str, str]:
    help_clause = sidechat_help_clause(
        report_button=report_button,
        contact_channel_id=contact_channel_id,
    )
    manager_help = help_clause[0].upper() + help_clause[1:]
    return {
        "not_found": (
            "I couldn't find an active creator with that email. "
            f"Double-check the email you use on SideShift, or {help_clause}."
        ),
        "config": (
            "There's a temporary configuration issue on our side. "
            f"{manager_help} and the team will take a look."
        ),
        "handle_missing": (
            "@{handle} isn't listed as an active Instagram handle on your SideShift contract yet. "
            f"If you recently switched or renamed your handle, {help_clause} "
            "so the team can add it to your contract first."
        ),
        "ended": (
            "That email doesn't have a live SideShift contract right now. "
            f"If you think this is a mistake, {help_clause}."
        ),
    }


def build_sidechat_service(settings, allowlist: AllowlistStore) -> SidechatService:
    client = SideShiftClient(
        settings.sideshift_api_key,
        base_url=settings.sideshift_api_base_url,
    )
    limiter = RateLimiter(
        max_actions=SIDECHAT_RATE_LIMIT_MAX,
        window_seconds=SIDECHAT_RATE_LIMIT_WINDOW_SECONDS,
    )
    replies = sidechat_replies(
        report_button=bool(getattr(settings, "report_button", True)),
        contact_channel_id=getattr(settings, "sidechat_contact_channel_id", None),
    )
    skip = bool(settings.sidechat_skip_allowlist)
    return SidechatService(
        allowlist,
        client,
        limiter,
        skip_allowlist=skip,
        require_live_contract=skip,
        reply_not_found=replies["not_found"],
        reply_config=replies["config"],
        reply_handle_missing=replies["handle_missing"],
        reply_ended=replies["ended"],
    )
