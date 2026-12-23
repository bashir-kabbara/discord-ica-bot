"""Personal affiliate links for current SideShift creators.

The lookup URL is a secret (it includes the Apps Script key). This module
never logs it and never logs response bodies. A missing URL does not crash
the bot: lookups reply that the feature is temporarily unavailable.

Google Apps Script web apps answer a POST with 302 to script.googleusercontent.com.
The redirect target is fetched with GET. The JSON `affiliate_link` is shown
only when `found` is true. A false result carries a generic fallback link,
and that fallback is discarded.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from bot.allowlist import AllowlistStore, normalize_email
from bot.branding import ICA_CREATORS_GUILD_ID
from bot.parse import extract_emails
from bot.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

AFFILIATE_CHANNEL_NAME = "get-personal-affiliate-link"
AFFILIATE_USER_AGENT = "ica-affiliate-link-helper/1.0"
# ICA Creators. Used only when the channel id cannot be fetched and the bot
# has to find #get-personal-affiliate-link by name.

AFFILIATE_RATE_LIMIT_MAX = 5
AFFILIATE_RATE_LIMIT_WINDOW_SECONDS = 600

REPLY_NOT_FOUND = (
    "I couldn't find an active creator with that email; "
    "double-check the email you use on SideShift or ask the team."
)
REPLY_RATE_LIMIT = (
    "You've looked up a few emails already. Wait a few minutes and try again. ⏳"
)
REPLY_UNAVAILABLE = (
    "Affiliate links are temporarily unavailable. Try again in a few minutes."
)
REPLY_ERROR = "I couldn't look that up just now. Try again in a few minutes."
REPLY_NEED_EMAIL = "Enter the email you use with SideShift. ✉️"
REPLY_AMBIGUOUS = "Send just the one email you use with SideShift."
REPLY_SETUP = "Setup is incomplete, so I can't look up affiliate links right now."
REPLY_FOUND = (
    "Here's your personal SideShift affiliate link 🎉\n\n"
    "{link}\n\n"
    "🔒 Only you can see this message. Share the link with the people you refer."
)

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_KEEP_BODY = frozenset({307, 308})


@dataclass(frozen=True)
class LookupResult:
    kind: str
    link: str | None = None

    def __repr__(self) -> str:
        return f"LookupResult(kind={self.kind!r})"


@dataclass(frozen=True)
class AffiliateOutcome:
    kind: str
    title: str
    reply: str
    tone: str = "info"
    link: str | None = None

    def __repr__(self) -> str:
        return f"AffiliateOutcome(kind={self.kind!r})"


def preferred_guild_ids(
    configured_guild_id: str | None,
    *,
    allow_ica_fallback: bool = True,
) -> tuple[str, ...]:
    ordered: list[str] = []
    if configured_guild_id:
        ordered.append(str(configured_guild_id))
    if allow_ica_fallback and ICA_CREATORS_GUILD_ID not in ordered:
        ordered.append(ICA_CREATORS_GUILD_ID)
    return tuple(ordered)


def find_named_channel(guilds, name: str, guild_ids: tuple[str, ...]):
    """First text channel whose name matches, preferring the given guild ids."""
    target = (name or "").strip().lstrip("#").lower()
    if not target:
        return None
    by_id: dict[str, object] = {}
    for guild in guilds:
        by_id.setdefault(str(getattr(guild, "id", "")), guild)
    ordered = []
    seen: set[int] = set()
    for gid in guild_ids:
        guild = by_id.get(str(gid))
        if guild is not None and id(guild) not in seen:
            ordered.append(guild)
            seen.add(id(guild))
    for guild in guilds:
        if id(guild) not in seen:
            ordered.append(guild)
            seen.add(id(guild))
    for guild in ordered:
        channels = getattr(guild, "text_channels", None)
        if channels is None:
            channels = getattr(guild, "channels", ()) or ()
        for channel in channels:
            channel_name = (getattr(channel, "name", "") or "").lower()
            if channel_name == target:
                return channel
    return None


def is_affiliate_context(
    *,
    channel_id: int | str | None,
    channel_name: str | None,
    parent_channel_id: int | str | None,
    configured_channel_id: str,
    affiliate_channel_id: str,
    resolved_channel_id: str | None = None,
    is_dm: bool = False,
    match_channel_name: bool = True,
) -> bool:
    """True for the affiliate channel itself.

    The ProfitBuddy channel always wins if the ids collide, and threads and
    DMs are left alone so this flow cannot run inside the access channel.
    """
    if is_dm or channel_id is None or parent_channel_id is not None:
        return False
    profitbuddy = (configured_channel_id or "").strip()
    if profitbuddy and str(channel_id) == profitbuddy:
        return False
    ids = {(affiliate_channel_id or "").strip(), (resolved_channel_id or "").strip()}
    ids.discard("")
    if str(channel_id) in ids:
        return True
    if not match_channel_name:
        return False
    name = (channel_name or "").strip().lstrip("#").lower()
    return name == AFFILIATE_CHANNEL_NAME


def _open_without_redirects():
    """Open HTTP(S) without urllib's redirect handler, so a 302 stays visible.

    Apps Script returns 302 after doPost. Following that hop ourselves keeps
    the POST body on the first request and reads the JSON from the GET.
    """
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler())
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    return opener.open


def _header(source, name: str) -> str | None:
    headers = getattr(source, "headers", None)
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    value = getter(name)
    if not value:
        value = getter(name.lower())
    if not value:
        return None
    text = str(value).strip()
    return text or None


def _safe_next_url(current: str, location: str) -> str | None:
    nxt = urllib.parse.urljoin(current, location)
    scheme = urllib.parse.urlparse(nxt).scheme
    if scheme not in {"http", "https"}:
        return None
    return nxt


def _link_from_body(raw: bytes) -> LookupResult:
    try:
        loaded = json.loads(raw.decode("utf-8", errors="replace"))
    except (UnicodeError, json.JSONDecodeError):
        return LookupResult(kind="error")
    if not isinstance(loaded, dict):
        return LookupResult(kind="error")
    # Only an explicit true is a hit. Anything else, including a fallback link, is not shown.
    if loaded.get("found") is not True:
        return LookupResult(kind="not_found")
    link = loaded.get("affiliate_link")
    if not isinstance(link, str):
        return LookupResult(kind="error")
    link = link.strip()
    if not link.startswith(("http://", "https://")):
        return LookupResult(kind="error")
    return LookupResult(kind="found", link=link)


class AffiliateLookup:
    """POST an email to the Apps Script web app. The URL is never logged."""

    def __init__(
        self,
        url: str | None,
        *,
        user_agent: str = AFFILIATE_USER_AGENT,
        opener=None,
        timeout: int = 30,
    ):
        self._url = (url or "").strip() or None
        self._user_agent = user_agent or AFFILIATE_USER_AGENT
        self._opener = opener or _open_without_redirects()
        self._timeout = timeout
        self._warned = False

    def __repr__(self) -> str:
        state = "set" if self._url else "unset"
        return f"AffiliateLookup(url={state})"

    @property
    def configured(self) -> bool:
        return self._url is not None

    def warn_if_unconfigured(self) -> bool:
        """Log once when the URL is missing. Returns True when unconfigured."""
        if self._url:
            return False
        if not self._warned:
            logger.warning(
                "AFFILIATE_LOOKUP_URL is unset; affiliate links are temporarily unavailable"
            )
            self._warned = True
        return True

    def lookup(self, email: str) -> LookupResult:
        if self.warn_if_unconfigured() or not self._url:
            return LookupResult(kind="unavailable")
        payload = json.dumps({"email": email}).encode("utf-8")
        url = self._url
        method = "POST"
        data: bytes | None = payload
        for _hop in range(5):
            headers = {
                "Accept": "application/json",
                "User-Agent": self._user_agent,
            }
            if data is not None:
                headers["Content-Type"] = "application/json"
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    raw = response.read()
                    status = int(getattr(response, "status", None) or getattr(response, "code", 0))
                    location = _header(response, "Location")
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                location = _header(exc, "Location")
                try:
                    exc.close()
                except Exception:
                    pass
                raw = b""
            except Exception:
                # The exception text can contain the secret URL. Do not log it.
                return LookupResult(kind="error")
            if status in _REDIRECTS and location:
                nxt = _safe_next_url(url, location)
                if nxt is None:
                    return LookupResult(kind="error")
                url = nxt
                if status in _KEEP_BODY:
                    method = "POST"
                    data = payload
                else:
                    method = "GET"
                    data = None
                continue
            if status < 200 or status >= 300:
                return LookupResult(kind="error")
            return _link_from_body(raw)
        return LookupResult(kind="error")


def _found(link: str) -> AffiliateOutcome:
    return AffiliateOutcome(
        kind="found",
        title="Your affiliate link is ready ✨",
        reply=REPLY_FOUND.format(link=link),
        tone="success",
        link=link,
    )


def _plain(kind: str, title: str, reply: str, tone: str) -> AffiliateOutcome:
    return AffiliateOutcome(kind=kind, title=title, reply=reply, tone=tone, link=None)


class AffiliateService:
    """Allowlist, rate limit, then lookup. Never calls the script for a non-creator.

    When skip_allowlist is true, the lookup endpoint decides eligibility and the
    SideShift allowlist is never read.
    """

    def __init__(
        self,
        allowlist: AllowlistStore | None,
        lookup: AffiliateLookup,
        rate_limiter: RateLimiter,
        *,
        skip_allowlist: bool = False,
    ):
        self._allowlist = allowlist
        self._lookup = lookup
        self._rates = rate_limiter
        self._skip_allowlist = bool(skip_allowlist)

    def warn_if_unconfigured(self) -> bool:
        return self._lookup.warn_if_unconfigured()

    def lookup(self, *, discord_user_id: str, email: str) -> AffiliateOutcome:
        try:
            return self._lookup_email(discord_user_id=str(discord_user_id), email=email or "")
        except Exception:
            logger.error("affiliate lookup failed")
            return _plain("error", "Let's try that again", REPLY_ERROR, "error")

    def _lookup_email(self, *, discord_user_id: str, email: str) -> AffiliateOutcome:
        emails = extract_emails(email)
        if len(emails) != 1:
            if not emails:
                return _plain("need_email", "Need your email", REPLY_NEED_EMAIL, "warning")
            if not self._rates.allow(self._key(discord_user_id)):
                return _plain("rate_limited", "Heads up", REPLY_RATE_LIMIT, "warning")
            return _plain("ambiguous", "One email only", REPLY_AMBIGUOUS, "warning")

        if not self._rates.allow(self._key(discord_user_id)):
            return _plain("rate_limited", "Heads up", REPLY_RATE_LIMIT, "warning")

        if self._skip_allowlist:
            lookup_email = normalize_email(emails[0])
        else:
            if self._allowlist is None:
                return _plain("setup", "Setup is incomplete", REPLY_SETUP, "error")
            allowlist = self._allowlist.load()
            if allowlist is None:
                return _plain("setup", "Setup is incomplete", REPLY_SETUP, "error")

            creator = allowlist.resolve(emails[0])
            if creator is None:
                return _plain("not_found", "Check that email", REPLY_NOT_FOUND, "warning")
            lookup_email = creator.email

        if not self._lookup.configured:
            self._lookup.warn_if_unconfigured()
            return _plain("unavailable", "Temporarily unavailable", REPLY_UNAVAILABLE, "warning")

        result = self._lookup.lookup(lookup_email)
        if result.kind == "found" and result.link:
            return _found(result.link)
        if result.kind == "not_found":
            return _plain("not_found", "Check that email", REPLY_NOT_FOUND, "warning")
        if result.kind == "unavailable":
            return _plain("unavailable", "Temporarily unavailable", REPLY_UNAVAILABLE, "warning")
        return _plain("error", "Let's try that again", REPLY_ERROR, "error")

    @staticmethod
    def _key(discord_user_id: str) -> str:
        return "affiliate:" + str(discord_user_id)


def build_affiliate_service(settings, allowlist: AllowlistStore | None) -> AffiliateService:
    lookup = AffiliateLookup(settings.affiliate_lookup_url)
    limiter = RateLimiter(
        max_actions=AFFILIATE_RATE_LIMIT_MAX,
        window_seconds=AFFILIATE_RATE_LIMIT_WINDOW_SECONDS,
    )
    return AffiliateService(
        allowlist,
        lookup,
        limiter,
        skip_allowlist=bool(getattr(settings, "affiliate_skip_allowlist", False)),
    )
