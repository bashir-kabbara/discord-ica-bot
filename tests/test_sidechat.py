"""Handle normalization, allowlist, SideShift lookup, and rate limits. HTTP is mocked."""

from __future__ import annotations

import json
import logging
import urllib.error
import io

import pytest

from bot.allowlist import AllowlistStore
from bot.ratelimit import RateLimiter
from bot.sidechat import (
    REPLY_CONFIG,
    REPLY_HANDLE_MISSING,
    REPLY_NOT_FOUND,
    REPLY_RETRY,
    SIDECHAT_RATE_LIMIT_MAX,
    SideShiftClient,
    SidechatService,
    normalize_instagram_handle,
    success_reply,
    ConnectionLink,
)
from tests.helpers import EXAMPLE

API_KEY = "sspk_live_test_key_not_real"
BASE = "https://app.sideshift.app/api/oauth/v1"
CREATOR_ID = "user_creator_one"
LINK = "https://sideshift.example/connect/sidechat-one"
HANDLE = "creatorone"


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(status, payload=None, url=BASE):
    body = b"" if payload is None else json.dumps(payload).encode()
    return urllib.error.HTTPError(url, status, "error", hdrs={}, fp=io.BytesIO(body))


def _client(opener, **kwargs):
    return SideShiftClient(API_KEY, base_url=BASE, opener=opener, sleeper=lambda s: None, **kwargs)


def _service(client, *, skip=False, max_actions=SIDECHAT_RATE_LIMIT_MAX, clock=None, path=None, fallback=None):
    limiter = RateLimiter(max_actions=max_actions, window_seconds=600, clock=clock)
    store = AllowlistStore(str(path or EXAMPLE), fallback_json=fallback)
    return SidechatService(store, client, limiter, skip_allowlist=skip)


def _roster_payload(email="creator.one@example.com", creator_id=CREATOR_ID, wrapped=True):
    row = {"id": creator_id, "email": email, "name": "Creator One"}
    return {"data": [row]} if wrapped else [row]


def _link_payload(wrapped=True):
    data = {
        "creatorId": CREATOR_ID,
        "platform": "instagram",
        "handle": HANDLE,
        "displayHandle": HANDLE,
        "purpose": "sidechat",
        "url": LINK,
        "expiresAt": "2027-01-27T00:00:00Z",
        "sideChatReady": False,
        "dmSent": False,
    }
    return {"data": data} if wrapped else data


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("creatorone", "creatorone"),
        ("@creatorone", "creatorone"),
        ("  @Creator.One  ", "Creator.One"),
        ("https://instagram.com/creatorone/", "creatorone"),
        ("https://www.instagram.com/creatorone", "creatorone"),
        ("instagram.com/creatorone", "creatorone"),
        ("https://instagram.com/creatorone/?hl=en", "creatorone"),
        ("http://www.instagram.com/@creatorone/", "creatorone"),
    ],
)
def test_normalize_instagram_handle(raw, expected):
    assert normalize_instagram_handle(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "not a handle", "https://instagram.com/p/abc123/", "https://instagram.com/reel/xyz/", "@"],
)
def test_normalize_instagram_handle_rejects_junk(raw):
    assert normalize_instagram_handle(raw) is None


def test_search_and_mint_send_x_api_key_only_and_the_sidechat_body():
    seen = []

    def opener(request, timeout=30):
        seen.append(request)
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        return _Response(200, _link_payload())

    client = _client(opener)
    search = client.search_creators("creator.one@example.com")
    minted = client.create_connection_link(CREATOR_ID, HANDLE)
    assert search.status == 200
    assert minted.status == 200
    get, post = seen
    assert get.get_method() == "GET"
    assert get.full_url.startswith(BASE + "/creators?")
    assert "search=creator.one%40example.com" in get.full_url
    assert get.get_header("X-api-key") == API_KEY
    assert get.get_header("Authorization") is None
    assert post.get_method() == "POST"
    assert post.full_url == f"{BASE}/creators/{CREATOR_ID}/connection-links"
    assert post.get_header("X-api-key") == API_KEY
    assert post.get_header("Authorization") is None
    assert json.loads(post.data) == {
        "platform": "instagram",
        "handle": HANDLE,
        "purpose": "sidechat",
        "sendDm": False,
    }
    assert API_KEY not in repr(client)


def test_list_response_shape_and_flat_mint_payload_are_accepted():
    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, _roster_payload(wrapped=False))
        return _Response(200, _link_payload(wrapped=False))

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="@creatorone",
    )
    assert outcome.kind == "found"
    assert outcome.link == LINK
    assert LINK in outcome.reply
    assert "@creatorone" in outcome.reply
    assert "30-day" in outcome.reply
    assert "```" in outcome.reply


def test_alias_email_is_resolved_before_the_roster_search():
    seen = []

    def opener(request, timeout=30):
        seen.append(request.full_url)
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        return _Response(200, _link_payload())

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="  Old.One@Example.com ",
        handle="https://instagram.com/creatorone/",
    )
    assert outcome.kind == "found"
    assert any("search=creator.one%40example.com" in url for url in seen)


def test_email_aliases_key_is_honored(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps(
            {
                "creators": [{"email": "creator.one@example.com", "name": "Creator One"}],
                "email_aliases": {"old.one@example.com": "creator.one@example.com"},
            }
        ),
        encoding="utf-8",
    )

    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        return _Response(200, _link_payload())

    outcome = _service(_client(opener), path=path).lookup(
        discord_user_id="15",
        email="old.one@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "found"


def test_email_outside_the_allowlist_never_calls_sideshift():
    def opener(request, timeout=30):
        raise AssertionError("network")

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="stranger@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "not_found"
    assert outcome.reply == REPLY_NOT_FOUND
    assert "Report a problem" in outcome.reply


def test_skip_allowlist_still_requires_a_sideshift_roster_match():
    calls = []

    def opener(request, timeout=30):
        calls.append(request.full_url)
        return _Response(200, {"data": []})

    outcome = _service(_client(opener), skip=True).lookup(
        discord_user_id="15",
        email="stranger@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "not_found"
    assert calls


def test_fuzzy_search_hits_are_ignored_without_an_exact_email_match():
    def opener(request, timeout=30):
        if request.get_method() == "GET" and "/creators?" in request.full_url:
            return _Response(
                200,
                {"data": [{"id": "user_other", "email": "other@example.com", "name": "Creator One"}]},
            )
        raise AssertionError("should not mint a link for a fuzzy match")

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "not_found"


def test_roster_rows_without_email_are_checked_with_get_creator():
    seen = []

    def opener(request, timeout=30):
        seen.append((request.get_method(), request.full_url))
        if request.full_url.startswith(BASE + "/creators?"):
            return _Response(200, {"data": [{"id": CREATOR_ID, "name": "Creator One"}]})
        if request.full_url == f"{BASE}/creators/{CREATOR_ID}":
            return _Response(200, {"data": {"id": CREATOR_ID, "email": "creator.one@example.com"}})
        return _Response(200, _link_payload())

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "found"
    assert ("GET", f"{BASE}/creators/{CREATOR_ID}") in seen


def test_unregistered_handle_points_at_report_a_problem():
    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        raise _http_error(404, {"error": {"code": "not_found", "message": "handle not found"}})

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="@NewHandle",
    )
    assert outcome.kind == "handle_missing"
    assert outcome.reply == REPLY_HANDLE_MISSING.format(handle="NewHandle")
    assert "Report a problem" in outcome.reply
    assert "add it to your contract" in outcome.reply


@pytest.mark.parametrize("status", [400, 409])
def test_retired_or_conflict_handle_errors_use_the_same_guidance(status):
    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        raise _http_error(status, {"error": {"code": "conflict", "message": "retired handle"}})

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="oldhandle",
    )
    assert outcome.kind == "handle_missing"
    assert "@oldhandle" in outcome.reply


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_logged_and_hide_the_details(status, caplog):
    def opener(request, timeout=30):
        raise _http_error(status, {"error": {"code": "unauthorized", "message": "bad key " + API_KEY}})

    with caplog.at_level(logging.ERROR, logger="bot.sidechat"):
        outcome = _service(_client(opener)).lookup(
            discord_user_id="15",
            email="creator.one@example.com",
            handle="creatorone",
        )
    assert outcome.kind == "config"
    assert outcome.reply == REPLY_CONFIG
    assert API_KEY not in outcome.reply
    assert "401" not in outcome.reply
    assert "403" not in outcome.reply
    assert "temporary configuration issue" in outcome.reply.lower()
    assert str(status) in caplog.text


@pytest.mark.parametrize("status", [429, 500, 503])
def test_rate_limit_and_server_errors_ask_the_creator_to_retry(status):
    def opener(request, timeout=30):
        raise _http_error(status, {"error": {"code": "rate_limited", "message": "slow down"}})

    outcome = _service(_client(opener)).lookup(
        discord_user_id="15",
        email="creator.one@example.com",
        handle="creatorone",
    )
    assert outcome.kind == "error"
    assert outcome.reply == REPLY_RETRY
    assert str(status) not in outcome.reply


def test_timeouts_are_friendly(caplog):
    def opener(request, timeout=30):
        raise TimeoutError("timed out calling " + API_KEY)

    with caplog.at_level(logging.DEBUG, logger="bot.sidechat"):
        outcome = _service(_client(opener)).lookup(
            discord_user_id="15",
            email="creator.one@example.com",
            handle="creatorone",
        )
    assert outcome.reply == REPLY_RETRY
    assert API_KEY not in outcome.reply
    assert API_KEY not in caplog.text


def test_per_user_rate_limit_matches_affiliate_mode():
    clock = {"now": 1000.0}
    calls = []

    def opener(request, timeout=30):
        calls.append(request.get_method())
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        return _Response(200, _link_payload())

    service = _service(_client(opener), clock=lambda: clock["now"])
    for _ in range(SIDECHAT_RATE_LIMIT_MAX):
        assert service.lookup(
            discord_user_id="15", email="creator.one@example.com", handle="creatorone"
        ).kind == "found"
    blocked = service.lookup(discord_user_id="15", email="creator.one@example.com", handle="creatorone")
    assert blocked.kind == "rate_limited"
    assert "wait a few minutes" in blocked.reply.lower()
    assert service.lookup(
        discord_user_id="16", email="creator.one@example.com", handle="creatorone"
    ).kind == "found"
    clock["now"] += 600
    assert service.lookup(
        discord_user_id="15", email="creator.one@example.com", handle="creatorone"
    ).kind == "found"


def test_failed_allowlist_attempts_still_count_toward_the_limit():
    def opener(request, timeout=30):
        raise AssertionError("network")

    service = _service(_client(opener), max_actions=5)
    for index in range(5):
        outcome = service.lookup(
            discord_user_id="15",
            email=f"stranger{index}@example.com",
            handle="creatorone",
        )
        assert outcome.kind == "not_found"
    blocked = service.lookup(
        discord_user_id="15", email="creator.one@example.com", handle="creatorone"
    )
    assert blocked.kind == "rate_limited"


def test_unreadable_allowlist_fails_closed(tmp_path):
    def opener(request, timeout=30):
        raise AssertionError("network")

    missing = tmp_path / "missing.json"
    outcome = _service(_client(opener), path=missing).lookup(
        discord_user_id="15", email="creator.one@example.com", handle="creatorone"
    )
    assert outcome.kind == "setup"


def test_missing_file_uses_current_creators_json(tmp_path):
    payload = json.dumps(
        {"creators": [{"email": "creator.one@example.com", "name": "Creator One"}]}
    )

    def opener(request, timeout=30):
        if request.get_method() == "GET":
            return _Response(200, _roster_payload())
        return _Response(200, _link_payload())

    outcome = _service(
        _client(opener),
        path=tmp_path / "missing.json",
        fallback=payload,
    ).lookup(discord_user_id="15", email="creator.one@example.com", handle="creatorone")
    assert outcome.kind == "found"


def test_success_reply_includes_copyable_url_and_login_note():
    text = success_reply(
        ConnectionLink(url=LINK, handle=HANDLE, display_handle=HANDLE, expires_at="2027-01-27T00:00:00Z")
    )
    assert LINK in text
    assert f"```\n{LINK}\n```" in text
    assert "logged into that Instagram account" in text
    assert "27 January 2027" in text
