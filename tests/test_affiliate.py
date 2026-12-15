"""Affiliate lookup, allowlist, and rate limit. HTTP is mocked."""

from __future__ import annotations

import io
import json
import logging
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from bot.affiliate import (
    AFFILIATE_CHANNEL_NAME,
    AFFILIATE_RATE_LIMIT_MAX,
    ICA_CREATORS_GUILD_ID,
    REPLY_ERROR,
    REPLY_NOT_FOUND,
    REPLY_UNAVAILABLE,
    AffiliateLookup,
    AffiliateService,
    LookupResult,
    find_named_channel,
    is_affiliate_context,
    preferred_guild_ids,
)
from bot.allowlist import AllowlistStore
from bot.ratelimit import RateLimiter
from tests.helpers import EXAMPLE

FALLBACK = "https://fallback.example/generic"
PERSONAL = "https://example.com/r/creator-one"
LOOKUP_URL = "https://script.example/macros/s/deploy/exec?key=super-secret-key"


class _Response:
    def __init__(self, status, payload: bytes, headers=None):
        self.status = status
        self.headers = headers or {}
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(status, payload: bytes = b"", headers=None):
    return urllib.error.HTTPError(
        LOOKUP_URL,
        status,
        "error",
        hdrs=headers or {},
        fp=io.BytesIO(payload),
    )


def _service(lookup, *, max_actions=AFFILIATE_RATE_LIMIT_MAX, clock=None, path=None):
    limiter = RateLimiter(max_actions=max_actions, window_seconds=600, clock=clock)
    return AffiliateService(AllowlistStore(str(path or EXAMPLE)), lookup, limiter)


class _Script:
    def __init__(self, result=None, configured=True):
        self.result = result if result is not None else LookupResult(kind="found", link=PERSONAL)
        self.configured = configured
        self.calls: list[str] = []
        self.warnings = 0

    def warn_if_unconfigured(self) -> bool:
        if self.configured:
            return False
        self.warnings += 1
        return True

    def lookup(self, email: str) -> LookupResult:
        self.calls.append(email)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_posts_json_and_follows_the_apps_script_redirect():
    seen = []

    def opener(request, timeout=30):
        seen.append((request, timeout))
        if request.get_method() == "POST":
            raise _http_error(
                302,
                headers={"Location": "https://script.googleusercontent.com/macros/echo?user_content_key=abc"},
            )
        return _Response(
            200,
            json.dumps(
                {
                    "affiliate_link": PERSONAL,
                    "found": True,
                    "matched_by": "email",
                    "creator_email": "creator.one@example.com",
                }
            ).encode(),
        )

    client = AffiliateLookup(LOOKUP_URL, opener=opener, timeout=12)
    result = client.lookup("creator.one@example.com")
    assert result.kind == "found"
    assert result.link == PERSONAL
    assert len(seen) == 2
    post, post_timeout = seen[0]
    get, get_timeout = seen[1]
    assert post_timeout == 12
    assert get_timeout == 12
    assert post.get_method() == "POST"
    assert post.full_url == LOOKUP_URL
    assert post.get_header("Content-type") == "application/json"
    assert post.get_header("Accept") == "application/json"
    assert json.loads(post.data) == {"email": "creator.one@example.com"}
    assert get.get_method() == "GET"
    assert get.data is None
    assert get.full_url.startswith("https://script.googleusercontent.com/")
    assert "super-secret-key" not in repr(client)
    assert "super-secret-key" not in repr(result)


def test_real_opener_follows_a_302_without_reposting_the_body():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            self.server.posts.append(body)
            self.send_response(302)
            self.send_header("Location", "/echo")
            self.end_headers()

        def do_GET(self):
            self.server.gets.append(self.path)
            payload = json.dumps(
                {"affiliate_link": PERSONAL, "found": True, "matched_by": "email", "creator_email": "creator.one@example.com"}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.posts = []
    server.gets = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        client = AffiliateLookup(f"http://127.0.0.1:{port}/exec?key=super-secret-key", timeout=5)
        result = client.lookup("creator.one@example.com")
    finally:
        server.shutdown()
    assert result.link == PERSONAL
    assert json.loads(server.posts[0]) == {"email": "creator.one@example.com"}
    assert server.gets == ["/echo"]


def test_found_false_discards_the_generic_fallback_link():
    def opener(request, timeout=30):
        return _Response(
            200,
            json.dumps(
                {
                    "affiliate_link": FALLBACK,
                    "found": False,
                    "matched_by": None,
                    "creator_email": None,
                }
            ).encode(),
        )

    result = AffiliateLookup(LOOKUP_URL, opener=opener).lookup("creator.one@example.com")
    assert result.kind == "not_found"
    assert result.link is None
    assert FALLBACK not in repr(result)


@pytest.mark.parametrize(
    "opener_error",
    [
        _http_error(500, b'{"error":"nope"}'),
        _http_error(302, headers={"Location": "file:///tmp/secret"}),
        TimeoutError("timed out calling " + LOOKUP_URL),
        urllib.error.URLError(LOOKUP_URL),
    ],
)
def test_http_errors_and_timeouts_stay_generic(opener_error, caplog):
    def opener(request, timeout=30):
        raise opener_error

    with caplog.at_level(logging.DEBUG, logger="bot.affiliate"):
        result = AffiliateLookup(LOOKUP_URL, opener=opener).lookup("creator.one@example.com")
    assert result.kind == "error"
    assert result.link is None
    assert "super-secret-key" not in caplog.text
    assert LOOKUP_URL not in caplog.text


def test_missing_url_warns_once_and_does_not_call_the_network(caplog):
    def opener(request, timeout=30):
        raise AssertionError("network")

    client = AffiliateLookup(None, opener=opener)
    with caplog.at_level(logging.WARNING, logger="bot.affiliate"):
        first = client.lookup("creator.one@example.com")
        second = client.lookup("creator.two@example.com")
    assert first.kind == "unavailable"
    assert second.kind == "unavailable"
    assert caplog.text.count("AFFILIATE_LOOKUP_URL is unset") == 1
    assert "super-secret-key" not in caplog.text


def test_creator_gets_the_personal_link_for_the_canonical_email():
    script = _Script()
    outcome = _service(script).lookup(discord_user_id="15", email="  Old.One@Example.com ")
    assert outcome.kind == "found"
    assert outcome.link == PERSONAL
    assert outcome.reply.count(PERSONAL) == 1
    assert script.calls == ["creator.one@example.com"]
    assert outcome.tone == "success"


def test_script_not_found_is_not_shown_even_for_a_current_creator():
    script = _Script(LookupResult(kind="not_found", link=FALLBACK))
    outcome = _service(script).lookup(discord_user_id="15", email="creator.one@example.com")
    assert outcome.kind == "not_found"
    assert outcome.link is None
    assert outcome.reply == REPLY_NOT_FOUND
    assert FALLBACK not in outcome.reply
    assert "http" not in outcome.reply
    assert script.calls == ["creator.one@example.com"]


def test_email_outside_the_allowlist_never_calls_the_script():
    script = _Script()
    outcome = _service(script).lookup(discord_user_id="15", email="stranger@example.com")
    assert outcome.kind == "not_found"
    assert outcome.reply == REPLY_NOT_FOUND
    assert script.calls == []


def test_rate_limit_stops_enumeration_before_the_allowlist_or_the_script():
    clock = {"now": 1000.0}
    script = _Script()
    service = _service(script, clock=lambda: clock["now"])
    for index in range(AFFILIATE_RATE_LIMIT_MAX):
        outcome = service.lookup(discord_user_id="15", email=f"stranger{index}@example.com")
        assert outcome.kind == "not_found"
    blocked = service.lookup(discord_user_id="15", email="creator.one@example.com")
    assert blocked.kind == "rate_limited"
    assert "wait a few minutes" in blocked.reply.lower()
    assert script.calls == []
    assert service.lookup(discord_user_id="16", email="creator.one@example.com").kind == "found"
    clock["now"] += 600
    assert service.lookup(discord_user_id="15", email="creator.one@example.com").kind == "found"
    assert script.calls == ["creator.one@example.com", "creator.one@example.com"]


def test_successful_lookups_share_the_same_per_user_limit():
    script = _Script()
    service = _service(script, max_actions=5)
    for _ in range(5):
        assert service.lookup(discord_user_id="15", email="creator.one@example.com").kind == "found"
    blocked = service.lookup(discord_user_id="15", email="creator.two@example.com")
    assert blocked.kind == "rate_limited"
    assert script.calls == ["creator.one@example.com"] * 5


def test_lookup_errors_are_friendly_and_do_not_leak(caplog):
    script = _Script(RuntimeError("boom " + LOOKUP_URL))
    with caplog.at_level(logging.ERROR, logger="bot.affiliate"):
        outcome = _service(script).lookup(discord_user_id="15", email="creator.one@example.com")
    assert outcome.kind == "error"
    assert outcome.reply == REPLY_ERROR
    assert outcome.link is None
    assert "super-secret-key" not in outcome.reply
    assert "super-secret-key" not in caplog.text
    assert "Traceback" not in caplog.text
    assert "try again in a few minutes" in outcome.reply.lower()

    quiet = _Script(LookupResult(kind="error"))
    http_outcome = _service(quiet).lookup(discord_user_id="15", email="creator.one@example.com")
    assert http_outcome.reply == REPLY_ERROR
    assert "500" not in http_outcome.reply


def test_missing_lookup_url_replies_unavailable_without_a_crash(caplog):
    script = _Script(configured=False)
    with caplog.at_level(logging.WARNING, logger="bot.affiliate"):
        outcome = _service(script).lookup(discord_user_id="15", email="creator.one@example.com")
    assert outcome.kind == "unavailable"
    assert outcome.reply == REPLY_UNAVAILABLE
    assert script.calls == []
    assert script.warnings == 1

    client = AffiliateLookup("  ", opener=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network")))
    with caplog.at_level(logging.WARNING, logger="bot.affiliate"):
        assert client.warn_if_unconfigured() is True
        assert client.lookup("creator.one@example.com").kind == "unavailable"


def test_unreadable_allowlist_fails_closed(tmp_path):
    script = _Script()
    missing = tmp_path / "missing.json"
    outcome = _service(script, path=missing).lookup(
        discord_user_id="15", email="creator.one@example.com"
    )
    assert outcome.kind == "setup"
    assert script.calls == []


def test_a_sentence_with_no_single_email_does_not_look_anyone_up():
    script = _Script()
    service = _service(script)
    empty = service.lookup(discord_user_id="15", email="hello there")
    assert empty.kind == "need_email"
    both = service.lookup(
        discord_user_id="15",
        email="creator.one@example.com and creator.two@example.com",
    )
    assert both.kind == "ambiguous"
    assert script.calls == []


def test_channel_gating_keeps_profitbuddy_and_affiliate_apart():
    affiliate_id = "1582419838486188032"
    common = dict(
        configured_channel_id="123",
        affiliate_channel_id=affiliate_id,
    )
    assert is_affiliate_context(
        channel_id=affiliate_id,
        channel_name="profitbuddy-access-issues",
        parent_channel_id=None,
        **common,
    )
    assert is_affiliate_context(
        channel_id=999,
        channel_name=AFFILIATE_CHANNEL_NAME,
        parent_channel_id=None,
        **common,
    )
    assert is_affiliate_context(
        channel_id=55,
        channel_name="general",
        parent_channel_id=None,
        resolved_channel_id="55",
        **common,
    )
    assert not is_affiliate_context(
        channel_id="123",
        channel_name="profitbuddy-access-issues",
        parent_channel_id=None,
        **common,
    )
    assert not is_affiliate_context(
        channel_id="123",
        channel_name=AFFILIATE_CHANNEL_NAME,
        parent_channel_id=None,
        **common,
    )
    assert not is_affiliate_context(
        channel_id=77,
        channel_name="thread",
        parent_channel_id=affiliate_id,
        **common,
    )
    assert not is_affiliate_context(
        channel_id=affiliate_id,
        channel_name=AFFILIATE_CHANNEL_NAME,
        parent_channel_id=None,
        is_dm=True,
        **common,
    )
    assert not is_affiliate_context(
        channel_id=8,
        channel_name="general",
        parent_channel_id=None,
        **common,
    )


def test_name_lookup_prefers_the_configured_guild_then_ica():
    class Guild:
        def __init__(self, gid, channel_id):
            self.id = gid
            self.text_channels = [type("C", (), {"id": channel_id, "name": AFFILIATE_CHANNEL_NAME})()]

    other = Guild(1, 10)
    ica = Guild(int(ICA_CREATORS_GUILD_ID), 99)
    named = Guild(2, 20)
    found = find_named_channel([other, named, ica], AFFILIATE_CHANNEL_NAME, preferred_guild_ids(None))
    assert found.id == 99
    preferred = find_named_channel([ica, other], AFFILIATE_CHANNEL_NAME, preferred_guild_ids("1"))
    assert preferred.id == 10
    assert find_named_channel([other], "profitbuddy-access-issues", preferred_guild_ids(None)) is None
