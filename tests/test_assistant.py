"""Assistant fallbacks, tool gates, and user-facing copy. No network."""

from __future__ import annotations

import asyncio

import anthropic
import pytest

from bot.assistant import (
    MAX_TOKENS,
    TOOLS,
    Assistant,
    execute_tool,
)
from bot.presentation import FOOTER, NAP_TEXT
from bot.profitbuddy import ApiResult

from tests.helpers import FakeProfitBuddy, make_handler

_LEAKS = (
    "RAW-429-LEAK",
    "RAW-529-LEAK",
    "RAW-400-LEAK",
    "RAW-402-LEAK",
    "RAW-401-LEAK",
    "RAW-TIMEOUT-LEAK",
    "RAW-NET-LEAK",
    "RAW-OTHER-LEAK",
    "RAW-TOOL-LEAK",
    "RAW-API-LEAK",
    "RAW-MODEL-LEAK",
)


class _Request:
    pass


class _Response:
    def __init__(self, status: int):
        self.status_code = status
        self.request = _Request()
        self.headers = {"request-id": "req_test"}


def _status_error(cls, status: int, message: str):
    return cls(message, response=_Response(status), body={"error": {"message": message}})


class _Text:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class _Tool:
    def __init__(self, tool_id: str, name: str, payload: dict):
        self.type = "tool_use"
        self.id = tool_id
        self.name = name
        self.input = payload


class _Message:
    def __init__(self, content):
        self.content = content


class _Script:
    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.steps:
            raise AssertionError("unexpected anthropic call")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class _Client:
    def __init__(self, steps):
        self.messages = _Script(steps)


def _assistant(steps, handler=None, clock=None, secrets=()):
    if handler is None:
        handler, fake, audit = make_handler()
    else:
        handler, fake, audit = handler
    client = _Client(steps)
    assistant = Assistant(
        api_key="test-anthropic-key",
        model="claude-haiku-4-5",
        handler=handler,
        client=client,
        secrets=secrets,
        clock=clock,
    )
    return assistant, client, fake, audit


def _run(assistant, text="I can't log in", user="7"):
    return asyncio.run(assistant.respond(user_id=user, text=text))


def _assert_clean(text: str):
    assert text
    for leak in _LEAKS:
        assert leak not in text
    lowered = text.lower()
    assert "traceback" not in lowered
    assert "x-api-key" not in lowered
    assert "status_code" not in lowered
    assert "error code:" not in lowered
    assert "://" not in text
    assert "anthropic" not in lowered


@pytest.mark.parametrize(
    ("exc", "sentinel", "trips"),
    [
        (_status_error(anthropic.RateLimitError, 429, "rate limit RAW-429-LEAK"), "RAW-429-LEAK", False),
        (_status_error(anthropic.OverloadedError, 529, "overloaded RAW-529-LEAK"), "RAW-529-LEAK", False),
        (
            _status_error(
                anthropic.BadRequestError,
                400,
                "Your credit balance is too low RAW-400-LEAK",
            ),
            "RAW-400-LEAK",
            True,
        ),
        (
            _status_error(anthropic.PaymentRequiredError, 402, "payment required RAW-402-LEAK"),
            "RAW-402-LEAK",
            True,
        ),
        (
            _status_error(anthropic.AuthenticationError, 401, "invalid x-api-key RAW-401-LEAK"),
            "RAW-401-LEAK",
            False,
        ),
        (anthropic.APITimeoutError(_Request(), message="timed out RAW-TIMEOUT-LEAK"), "RAW-TIMEOUT-LEAK", False),
        (
            anthropic.APIConnectionError(message="network down RAW-NET-LEAK", request=_Request()),
            "RAW-NET-LEAK",
            False,
        ),
        (RuntimeError("socket RAW-OTHER-LEAK"), "RAW-OTHER-LEAK", False),
    ],
)
def test_anthropic_errors_use_the_nap_fallback(exc, sentinel, trips):
    clock = {"now": 0.0}
    follow_up = _Message([_Text("What email should I use?")])
    assistant, client, fake, _audit = _assistant([exc, follow_up], clock=lambda: clock["now"])
    result = _run(assistant, "I need help with access")
    assert result.napping is True
    assert result.text == NAP_TEXT
    assert result.pending_action is None
    _assert_clean(result.text)
    assert sentinel not in result.text
    assert result.staff_note is not None
    assert sentinel in result.staff_note
    assert fake.calls == []

    if trips:
        skipped = _run(assistant, "are you back")
        assert skipped.text == NAP_TEXT
        assert skipped.staff_note is None
        assert len(client.messages.calls) == 1
        clock["now"] += 601
        resumed = _run(assistant, "trying again")
        assert resumed.napping is False
        assert len(client.messages.calls) == 2
    else:
        resumed = _run(assistant, "trying again")
        assert resumed.napping is False
        assert len(client.messages.calls) == 2


def test_tools_refuse_emails_that_are_not_allowlisted():
    for name in ("check_and_fix_access", "recreate_account", "remove_account"):
        handler, fake, audit = make_handler()
        result = execute_tool(handler, name, {"email": "stranger@example.com"}, "42")
        assert fake.calls == [], name
        assert result.pending_action is None
        assert "isn't on the current creator list" in result.user_text
        assert "stranger@example.com" not in result.user_text
        assert audit.events[0].result == "not_creator"
        _assert_clean(result.user_text)


def test_model_cannot_override_a_refused_tool_or_leak_its_own_text():
    handler, fake, _audit = make_handler()
    message = _Message(
        [
            _Text("I invited them. RAW-TOOL-LEAK https://evil.example/login"),
            _Tool("tool_1", "check_and_fix_access", {"email": "nope@example.com"}),
        ]
    )
    assistant, _client, fake, _audit = _assistant([message], handler=(handler, fake, _audit))
    result = _run(assistant, "please fix nope@example.com")
    assert fake.calls == []
    assert "isn't on the current creator list" in result.text
    assert "nope@example.com" not in result.text
    _assert_clean(result.text)


def test_recreate_and_remove_wait_for_a_person_before_any_api_call():
    handler, fake, _audit = make_handler()
    pending = execute_tool(handler, "recreate_account", {"email": "old.one@example.com"}, "42")
    assert fake.calls == []
    assert pending.pending_action == "recreate"
    assert pending.pending_email == "creator.one@example.com"
    assert "Confirm" in pending.user_text
    _assert_clean(pending.user_text)

    removed = execute_tool(handler, "remove_account", {"email": "creator.two@example.com"}, "42")
    assert fake.calls == []
    assert removed.pending_action == "delete"
    assert removed.pending_email == "creator.two@example.com"

    outcome = handler.handle(
        discord_user_id="42",
        text=pending.pending_email,
        forced_action=pending.pending_action,
    )
    assert [call[0] for call in fake.calls] == ["remove", "invite"]
    assert "sent a new invite" in outcome.reply
    _assert_clean(outcome.reply)


def test_one_turn_cannot_change_two_creators():
    handler, fake, audit = make_handler()
    message = _Message(
        [
            _Tool("1", "check_and_fix_access", {"email": "creator.one@example.com"}),
            _Tool("2", "remove_account", {"email": "creator.two@example.com"}),
        ]
    )
    assistant, _client, fake, audit = _assistant([message], handler=(handler, fake, audit))
    result = _run(assistant, "fix both of my accounts")
    assert fake.calls == []
    assert "just your own" in result.text
    assert audit.events[0].result == "ambiguous_email"
    _assert_clean(result.text)

    direct = execute_tool(
        handler,
        "check_and_fix_access",
        {"email": "creator.one@example.com and creator.two@example.com"},
        "42",
    )
    assert fake.calls == []
    assert "just your own" in direct.user_text


def test_unknown_invite_tool_does_not_call_profitbuddy():
    handler, fake, audit = make_handler()
    result = execute_tool(handler, "invite", {"email": "creator.one@example.com"}, "42")
    assert fake.calls == []
    assert "can't invite" in result.user_text
    assert audit.events[0].result == "other_person"
    _assert_clean(result.user_text)


def test_asking_for_someone_else_never_reaches_the_model():
    handler, fake, _audit = make_handler()
    assistant, client, fake, _audit = _assistant(
        [AssertionError("model must not be called")],
        handler=(handler, fake, _audit),
    )
    result = _run(assistant, "please invite my friend creator.one@example.com")
    assert client.messages.calls == []
    assert fake.calls == []
    assert "can't invite" in result.text
    _assert_clean(result.text)


def test_profitbuddy_failure_stays_friendly():
    profitbuddy = FakeProfitBuddy(
        resend=ApiResult(500, "error", {"error": "SQL RAW-API-LEAK", "detail": "Bearer secret"})
    )
    handler, fake, _audit = make_handler(client=profitbuddy)
    message = _Message([_Tool("tool_1", "check_and_fix_access", {"email": "creator.one@example.com"})])
    assistant, _client, fake, _audit = _assistant([message], handler=(handler, fake, _audit))
    result = _run(assistant, "resend my access, my email is creator.one@example.com")
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert "hiccuped" in result.text
    assert "team member will help" in result.text
    assert "RAW-API-LEAK" not in result.text
    assert "SQL" not in result.text
    assert "Bearer" not in result.text
    assert "500" not in result.text
    _assert_clean(result.text)


def test_model_links_and_error_text_are_not_shown():
    message = _Message([_Text("Log in at https://evil.example and see RAW-MODEL-LEAK traceback")])
    assistant, client, _fake, _audit = _assistant([message])
    result = _run(assistant, "where do I log in?")
    assert result.napping is False
    _assert_clean(result.text)
    assert "RAW-MODEL-LEAK" not in result.text
    assert client.messages.calls[0]["max_tokens"] == MAX_TOKENS
    assert client.messages.calls[0]["model"] == "claude-haiku-4-5"
    assert [tool["name"] for tool in client.messages.calls[0]["tools"]] == [tool["name"] for tool in TOOLS]
    assert "invite" not in {tool["name"] for tool in TOOLS}


def test_memory_keeps_ten_turns_and_expires():
    clock = {"now": 0.0}
    steps = [_Message([_Text(f"Reply {index}")]) for index in range(3)]
    assistant, client, _fake, _audit = _assistant(steps, clock=lambda: clock["now"])
    _run(assistant, "first question")
    clock["now"] = 10
    _run(assistant, "second question")
    history = client.messages.calls[1]["messages"]
    assert history[0] == {"role": "user", "content": "first question"}
    assert history[1]["role"] == "assistant"
    assert history[2] == {"role": "user", "content": "second question"}
    clock["now"] = 10 + 1801
    _run(assistant, "after the break")
    assert client.messages.calls[2]["messages"] == [{"role": "user", "content": "after the break"}]


def test_screen_does_not_spend_a_rate_limit_slot_or_call_the_api():
    handler, fake, audit = make_handler(max_actions=1)
    screened = handler.screen(
        discord_user_id="7",
        text="creator.one@example.com",
        forced_action="delete",
    )
    assert screened.ready is True
    assert screened.email == "creator.one@example.com"
    assert fake.calls == []
    assert audit.events == []
    outcome = handler.handle(
        discord_user_id="7",
        text="creator.one@example.com",
        forced_action="resend",
    )
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert "resent" in outcome.reply.lower()


def test_protected_recreate_from_a_tool_does_not_call_the_api():
    handler, fake, audit = make_handler()
    result = execute_tool(handler, "recreate_account", {"email": "daryl@scalingpartner.io"}, "9")
    assert fake.calls == []
    assert result.pending_action is None
    assert "protected" in result.user_text.lower()
    assert audit.events[0].result == "skipped_protected"
    _assert_clean(result.user_text)


def test_staff_note_redacts_the_api_key():
    secret = "sk-ant-test-secret-value"
    exc = _status_error(anthropic.AuthenticationError, 401, f"bad key {secret}")
    assistant, _client, _fake, _audit = _assistant([exc], secrets=(secret,))
    result = _run(assistant, "hello there")
    assert secret not in (result.staff_note or "")
    assert secret not in result.text
    assert "***" in (result.staff_note or "")
    _assert_clean(result.text)
    assert FOOTER not in result.text
