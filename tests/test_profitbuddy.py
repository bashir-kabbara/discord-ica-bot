import io
import json
import urllib.error
from pathlib import Path

import pytest

from bot.profitbuddy import PROTECTED_EMAILS, ProfitBuddyClient


class _Response:
    def __init__(self, status, payload: bytes):
        self.status = status
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(status, payload: bytes):
    return urllib.error.HTTPError(
        "https://api.profitbuddy.ai/api/v1/webhooks/creators",
        status,
        "error",
        hdrs=None,
        fp=io.BytesIO(payload),
    )


def test_posts_json_with_bearer_auth_and_a_custom_user_agent():
    seen = {}

    def opener(request, timeout=60):
        seen["request"] = request
        seen["timeout"] = timeout
        return _Response(201, b'{"result":"invited"}')

    client = ProfitBuddyClient(api_key="test-api-key", user_agent="ica-discord-profitbuddy-bot/1.0", opener=opener, sleeper=lambda _s: None)
    result = client.invite("creator.one@example.com", "Creator One", note="ICA discord self-service repair")
    request = seen["request"]
    assert request.get_method() == "POST"
    assert request.full_url.endswith("/invite")
    assert request.get_header("Authorization") == "Bearer test-api-key"
    assert request.get_header("User-agent") == "ica-discord-profitbuddy-bot/1.0"
    assert "Python-urllib" not in request.get_header("User-agent")
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Accept") == "application/json"
    assert json.loads(request.data) == {
        "email": "creator.one@example.com",
        "name": "Creator One",
        "note": "ICA discord self-service repair",
    }
    assert result.status == 201
    assert result.code == "invited"
    assert "test-api-key" not in repr(client)
    assert "test-api-key" not in result.code


def test_retries_429_and_5xx_but_not_4xx():
    calls = {"n": 0}

    def opener(request, timeout=60):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _http_error(429, b'{"result":"rate_limited"}')
        return _Response(200, b'{"result":"resent"}')

    sleeps = []
    client = ProfitBuddyClient(
        api_key="k",
        user_agent="ica-discord-profitbuddy-bot/1.0",
        opener=opener,
        sleeper=lambda seconds: sleeps.append(seconds),
    )
    result = client.resend("a@example.com")
    assert result.code == "resent"
    assert calls["n"] == 3
    assert sleeps == [3, 6]

    calls["n"] = 0

    def bad(request, timeout=60):
        calls["n"] += 1
        raise _http_error(400, b'{"result":"invalid_email"}')

    client = ProfitBuddyClient(
        api_key="k",
        user_agent="ica-discord-profitbuddy-bot/1.0",
        opener=bad,
        sleeper=lambda seconds: sleeps.append(seconds),
    )
    result = client.resend("a@example.com")
    assert calls["n"] == 1
    assert result.status == 400
    assert result.code == "invalid_email"


def test_network_errors_retry_without_leaking_the_exception_text():
    calls = {"n": 0}

    def opener(request, timeout=60):
        calls["n"] += 1
        raise TimeoutError("secret-host.example unreachable")

    client = ProfitBuddyClient(
        api_key="k",
        user_agent="ica-discord-profitbuddy-bot/1.0",
        opener=opener,
        sleeper=lambda _s: None,
        retries=3,
    )
    result = client.remove("creator.one@example.com")
    blob = json.dumps(result.body) + result.code + repr(result)
    assert calls["n"] == 3
    assert result.status == 599
    assert "secret-host" not in blob
    assert "Bearer" not in blob


def test_has_paid_plan_conflict_is_not_retried():
    calls = {"n": 0}

    def opener(request, timeout=60):
        calls["n"] += 1
        raise _http_error(409, b'{"result":"has_paid_plan"}')

    client = ProfitBuddyClient(
        api_key="k",
        user_agent="ica-discord-profitbuddy-bot/1.0",
        opener=opener,
        sleeper=lambda _s: (_ for _ in ()).throw(AssertionError("should not sleep")),
    )
    result = client.invite("a@example.com", "A")
    assert calls["n"] == 1
    assert result.status == 409
    assert result.code == "has_paid_plan"


def test_protected_remove_never_calls_http():
    def opener(request, timeout=60):
        raise AssertionError("protected account must not be removed")

    client = ProfitBuddyClient(api_key="k", user_agent="ica-discord-profitbuddy-bot/1.0", opener=opener)
    result = client.remove("  Daryl@ScalingPartner.io ")
    assert result.status == 0
    assert result.code == "skipped_protected"
    assert PROTECTED_EMAILS == frozenset({"daryl@scalingpartner.io"})


def test_client_rejects_a_path_and_the_default_urllib_agent():
    with pytest.raises(ValueError):
        ProfitBuddyClient(api_key="/tmp/not-the-key", user_agent="ica-discord-profitbuddy-bot/1.0")
    with pytest.raises(ValueError):
        ProfitBuddyClient(api_key="real-key", user_agent="Python-urllib/3.12")


def test_source_does_not_read_a_secret_file_or_call_get():
    source = (Path(__file__).resolve().parents[1] / "bot" / "profitbuddy.py").read_text(encoding="utf-8")
    assert "open(" not in source
    assert "/home/" + "box" not in source
    assert "profitbuddy_" + "key" not in source
    assert "def list_creators" not in source
    assert 'method="POST"' in source
