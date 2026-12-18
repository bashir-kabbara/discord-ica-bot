import asyncio
import io
import json
import urllib.error

import pytest

from bot.allowlist import AllowlistStore
from bot.audit import MemoryAuditLog
from bot.clickup import CreatedTask
from bot.config import ConfigError
from bot.ratelimit import RateLimiter
from base_bot.assistant import BaseAssistant
from base_bot.claims import ClaimStore
from base_bot.config import load_base_settings
from base_bot.discord_app import BaseAccessBot, _is_welcome, wants_reply_without_ai
from base_bot.enroll import (
    ALREADY,
    ENROLLED,
    ERROR,
    QUEUED,
    EnrollResult,
    ManualEnrollProvider,
    WebhookEnrollProvider,
)
from base_bot.handler import (
    NO_B44,
    REPLY_AMBIGUOUS,
    REPLY_ASK_EMAIL,
    REPLY_CLAIMED,
    REPLY_ERROR,
    REPLY_NOT_CREATOR,
    REPLY_OTHER,
    REPLY_RATE,
    REPLY_SETUP,
    BaseHandler,
)
from base_bot.presentation import WELCOME_DESCRIPTION, WELCOME_MARKER
from base_bot.views import BaseView
from tests.helpers import EXAMPLE


class FakeProvider:
    def __init__(self, result=None, name="webhook"):
        self.name = name
        self.result = result or EnrollResult(ENROLLED, 200)
        self.calls = []

    def enroll(self, *, email, name, discord_user_id, discord_name=""):
        self.calls.append((email, name, discord_user_id))
        return self.result


def make(tmp_path, provider=None, allowlist=EXAMPLE, max_actions=3, course_url=None):
    provider = provider or FakeProvider()
    audit = MemoryAuditLog()
    handler = BaseHandler(
        allowlist=AllowlistStore(str(allowlist)),
        claims=ClaimStore(str(tmp_path / "claims.json")),
        provider=provider,
        rate_limiter=RateLimiter(max_actions=max_actions, window_seconds=600, clock=lambda: 0),
        audit=audit,
        course_url=course_url,
    )
    return handler, provider, audit


# ---- handler -----------------------------------------------------------------


def test_current_creator_is_enrolled_with_the_canonical_email_and_name(tmp_path):
    handler, provider, audit = make(tmp_path)
    out = handler.handle(discord_user_id="1", text="hi I want Base! old.one@example.com")
    assert out.code == ENROLLED and out.tone == "success"
    assert provider.calls == [("creator.one@example.com", "Creator One", "1")]
    assert "creator.one@example.com" in out.reply and NO_B44 in out.reply
    assert audit.events[-1].action == "base_enroll" and audit.events[-1].result == ENROLLED


def test_course_link_is_shown_only_when_configured(tmp_path):
    handler, _, _ = make(tmp_path, course_url="https://base.example.com/login")
    assert "https://base.example.com/login" in handler.handle(discord_user_id="1", text="creator.one@example.com").reply
    handler2, _, _ = make(tmp_path / "b")
    assert "http" not in handler2.handle(discord_user_id="1", text="creator.one@example.com").reply


def test_no_email_asks_for_one_and_calls_nothing(tmp_path):
    handler, provider, audit = make(tmp_path)
    out = handler.handle(discord_user_id="1", text="how do I get the base course?")
    assert out.reply == REPLY_ASK_EMAIL
    assert provider.calls == [] and audit.events == []


def test_not_a_creator_is_refused(tmp_path):
    handler, provider, audit = make(tmp_path)
    out = handler.handle(discord_user_id="1", text="stranger@gmail.com")
    assert out.reply == REPLY_NOT_CREATOR
    assert provider.calls == []
    assert audit.events[-1].result == "not_creator"


def test_someone_else_is_refused(tmp_path):
    handler, provider, _ = make(tmp_path)
    out = handler.handle(discord_user_id="1", text="can you add my friend creator.two@example.com")
    assert out.reply == REPLY_OTHER and provider.calls == []


def test_several_creators_is_ambiguous(tmp_path):
    handler, provider, _ = make(tmp_path)
    out = handler.handle(discord_user_id="1", text="creator.one@example.com creator.two@example.com")
    assert out.reply == REPLY_AMBIGUOUS and provider.calls == []


def test_missing_allowlist_fails_closed(tmp_path):
    handler, provider, _ = make(tmp_path, allowlist=tmp_path / "nope.json")
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.reply == REPLY_SETUP and provider.calls == []


def test_one_email_one_discord_account(tmp_path):
    handler, provider, _ = make(tmp_path)
    handler.handle(discord_user_id="1", text="creator.one@example.com")
    out = handler.handle(discord_user_id="2", text="creator.one@example.com")
    assert out.reply == REPLY_CLAIMED
    assert len(provider.calls) == 1


def test_manual_queue_is_not_filed_twice(tmp_path):
    provider = FakeProvider(EnrollResult(QUEUED, 200, "https://app.clickup.com/t/x"), name="manual")
    handler, _, _ = make(tmp_path, provider=provider)
    first = handler.handle(discord_user_id="1", text="creator.one@example.com")
    second = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert first.code == QUEUED and "No need to ask again" in first.reply
    assert "already in" in second.reply
    assert len(provider.calls) == 1
    # Creators never see the internal ClickUp link.
    assert "clickup" not in first.reply.lower()


def test_webhook_can_be_rerun_by_the_same_person(tmp_path):
    handler, provider, _ = make(tmp_path)
    handler.handle(discord_user_id="1", text="creator.one@example.com")
    again = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert again.code == ENROLLED and len(provider.calls) == 2


def test_provider_error_is_friendly_and_not_remembered(tmp_path):
    provider = FakeProvider(EnrollResult(ERROR, 500))
    handler, _, audit = make(tmp_path, provider=provider)
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.reply == REPLY_ERROR and out.tone == "error"
    assert ClaimStore(str(tmp_path / "claims.json")).get("creator.one@example.com") is None
    assert audit.events[-1].http_status == 500


def test_rate_limit(tmp_path):
    handler, provider, _ = make(tmp_path, max_actions=1)
    handler.handle(discord_user_id="1", text="creator.one@example.com")
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.reply == REPLY_RATE and len(provider.calls) == 1


# ---- providers ---------------------------------------------------------------


class _Resp:
    def __init__(self, status, payload=None):
        self.status = status
        self._raw = json.dumps(payload or {}).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_webhook_sends_skip_b44_payload_with_bearer():
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return _Resp(200, {"ok": True})

    provider = WebhookEnrollProvider("https://hooks.example.com/base", token="secret-token-123", opener=opener)
    result = provider.enroll(email="a@example.com", name="Ann Lee Smith", discord_user_id="9")
    assert result.code == ENROLLED
    body = json.loads(seen[0].data)
    assert body["skip_base44"] is True
    assert body["tags"] == ["ica-ugc-creator", "skip-b44"]
    assert (body["first_name"], body["last_name"]) == ("Ann", "Lee Smith")
    assert seen[0].get_header("Authorization") == "Bearer secret-token-123"
    assert "secret-token-123" not in repr(provider)


@pytest.mark.parametrize(
    "status,payload,code",
    [(409, {}, ALREADY), (200, {"result": "already_enrolled"}, ALREADY), (400, {}, ERROR), (201, {}, ENROLLED)],
)
def test_webhook_result_mapping(status, payload, code):
    def opener(request, timeout):
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(json.dumps(payload).encode()))
        return _Resp(status, payload)

    provider = WebhookEnrollProvider("https://hooks.example.com/base", opener=opener, sleeper=lambda s: None)
    assert provider.enroll(email="a@example.com", name="A", discord_user_id="1").code == code


def test_webhook_retries_5xx():
    calls = []

    def opener(request, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(request.full_url, 502, "x", {}, io.BytesIO(b""))
        return _Resp(200)

    provider = WebhookEnrollProvider("https://hooks.example.com/base", opener=opener, sleeper=lambda s: None)
    assert provider.enroll(email="a@example.com", name="A", discord_user_id="1").code == ENROLLED
    assert len(calls) == 3


def test_webhook_must_be_https():
    with pytest.raises(ValueError):
        WebhookEnrollProvider("http://hooks.example.com/base")


def test_manual_provider_files_a_clickup_task():
    class FakeClickUp:
        def __init__(self):
            self.calls = []

        def create_task(self, list_id, *, name, markdown, tags=None):
            self.calls.append((list_id, name, markdown))
            return CreatedTask(True, 200, "t1", "https://app.clickup.com/t/t1")

    clickup = FakeClickUp()
    result = ManualEnrollProvider(clickup, "901414426097").enroll(
        email="a@example.com", name="Ann", discord_user_id="9", discord_name="ann"
    )
    assert result.code == QUEUED and result.reference == "https://app.clickup.com/t/t1"
    list_id, name, markdown = clickup.calls[0]
    assert list_id == "901414426097"
    assert name == "Enroll in Base, skip B44: a@example.com"
    assert "Skip the Base44 sign-up step" in markdown


# ---- config ------------------------------------------------------------------

BASE_ENV = {
    "BASE_DISCORD_BOT_TOKEN": "t",
    "BASE_DISCORD_CHANNEL_ID": "123",
    "CURRENT_CREATORS_PATH": "x.json",
    "CLICKUP_API_TOKEN": "pk_x",
}


def test_config_defaults_to_manual_and_the_tech_request_list():
    settings = load_base_settings(dict(BASE_ENV))
    assert settings.provider == "manual"
    assert settings.manual_list_id == "901414426097"
    assert settings.report_list_id == "901414426097"


def test_config_requires_what_each_provider_needs():
    env = dict(BASE_ENV)
    env.pop("CLICKUP_API_TOKEN")
    with pytest.raises(ConfigError):
        load_base_settings(env)
    with pytest.raises(ConfigError):
        load_base_settings({**BASE_ENV, "BASE_PROVIDER": "webhook"})
    with pytest.raises(ConfigError):
        load_base_settings({**BASE_ENV, "BASE_PROVIDER": "webhook", "BASE_ENROLL_WEBHOOK_URL": "http://x"})
    ok = load_base_settings({**BASE_ENV, "BASE_PROVIDER": "webhook", "BASE_ENROLL_WEBHOOK_URL": "https://x.io/h"})
    assert ok.provider == "webhook"
    with pytest.raises(ConfigError):
        load_base_settings({**BASE_ENV, "BASE_PROVIDER": "magic"})


def test_report_channel_falls_back_to_log_channel():
    settings = load_base_settings({**BASE_ENV, "DISCORD_LOG_CHANNEL_ID": "555"})
    assert settings.report_channel_id == "555"


# ---- discord surface ---------------------------------------------------------


def test_panel_buttons_are_persistent():
    view = BaseView()
    assert view.is_persistent()
    assert [c.custom_id for c in view.children] == ["base:get", "base:report"]
    assert [c.label for c in view.children] == ["Get my Base access", "Report a problem"]
    assert "Base44" in WELCOME_DESCRIPTION and "Report a problem" in WELCOME_DESCRIPTION


def test_commands_and_intents(tmp_path):
    handler, _, _ = make(tmp_path)
    settings = load_base_settings(dict(BASE_ENV))
    bot = BaseAccessBot(settings, handler)
    assert sorted(c.name for c in bot.tree.get_commands()) == ["base", "report"]
    assert bot.intents.message_content is True
    assert bot.bot_display_name == "Base Access Helper"


def test_welcome_detection_and_quiet_mode():
    class Msg:
        content = WELCOME_MARKER
        components = []

    assert _is_welcome(Msg())
    assert wants_reply_without_ai("can't get into the base course")
    assert wants_reply_without_ai("creator.one@example.com")
    assert not wants_reply_without_ai("love this community!")


# ---- assistant ---------------------------------------------------------------


class _Block:
    def __init__(self, type, **kw):
        self.type = type
        for k, v in kw.items():
            setattr(self, k, v)


class _FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return type("R", (), {"content": item})()


class _FakeAnthropic:
    def __init__(self, responses):
        self.messages = _FakeMessages(responses)


def test_assistant_tool_call_runs_the_handler(tmp_path):
    handler, provider, _ = make(tmp_path)
    fake = _FakeAnthropic([[_Block("tool_use", name="get_base_access", input={"email": "creator.one@example.com"})]])
    assistant = BaseAssistant(api_key="k", model="m", handler=handler, client=fake)
    result = asyncio.run(assistant.respond(user_id="1", text="my email is creator.one@example.com"))
    assert result.tone == "success" and provider.calls
    assert fake.messages.calls[0]["tools"][0]["name"] == "get_base_access"


def test_assistant_text_is_cleaned_and_failures_nap(tmp_path):
    handler, _, _ = make(tmp_path)
    fake = _FakeAnthropic([
        [_Block("text", text="Sure! Base is free. Sign up at https://evil.example.com")],
        RuntimeError("boom"),
    ])
    assistant = BaseAssistant(api_key="k", model="m", handler=handler, client=fake)
    first = asyncio.run(assistant.respond(user_id="1", text="is base free?"))
    assert "http" not in first.text and "Base is free" in first.text
    second = asyncio.run(assistant.respond(user_id="1", text="hello again"))
    assert second.napping and second.staff_note


def test_assistant_refuses_friends_without_calling_claude(tmp_path):
    handler, provider, _ = make(tmp_path)
    fake = _FakeAnthropic([])
    assistant = BaseAssistant(api_key="k", model="m", handler=handler, client=fake)
    result = asyncio.run(assistant.respond(user_id="1", text="invite my friend to base"))
    assert result.text == REPLY_OTHER and fake.messages.calls == [] and provider.calls == []


# ---- ICA Hub (Eric's developer's signup-links endpoint) -----------------------

from base_bot.enroll import ICA_HUB_SIGNUP_URL, INVALID, IcaHubProvider  # noqa: E402
from base_bot.handler import LINK_HINT, REPLY_INVALID, link_line  # noqa: E402

FAKE_KEY = "test-ica-hub-key-not-real-0001"
INVITE = "https://student.innercircleacd.com/?invite=abc123"


def _hub(status, payload=None, seen=None):
    def opener(request, timeout):
        if seen is not None:
            seen.append(request)
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(json.dumps(payload or {}).encode()))
        return _Resp(status, payload)

    return IcaHubProvider(FAKE_KEY, opener=opener, sleeper=lambda s: None)


SUCCESS = {
    "success": True,
    "data": {
        "email": "creator.one@example.com",
        "program": "base_program",
        "link": INVITE,
        "expiresAt": "2026-12-25T18:49:00.000Z",
        "emailSent": True,
    },
}


def test_ica_hub_posts_only_the_email_with_bearer_key():
    seen = []
    result = _hub(201, SUCCESS, seen).enroll(email="creator.one@example.com", name="Creator One", discord_user_id="1")
    assert seen[0].full_url == ICA_HUB_SIGNUP_URL
    assert seen[0].get_header("Authorization") == f"Bearer {FAKE_KEY}"
    assert json.loads(seen[0].data) == {"email": "creator.one@example.com"}
    assert result.code == ENROLLED and result.link == INVITE and result.email_sent is True
    assert result.expires_at.startswith("2026-12-25")
    assert FAKE_KEY not in repr(_hub(201, SUCCESS))


@pytest.mark.parametrize("status,code", [(409, ALREADY), (400, INVALID), (401, ERROR), (500, ERROR)])
def test_ica_hub_error_mapping(status, code):
    assert _hub(status).enroll(email="a@example.com", name="A", discord_user_id="1").code == code


def test_ica_hub_ignores_a_non_https_link():
    bad = {"success": True, "data": {"link": "javascript:alert(1)", "emailSent": True}}
    assert _hub(201, bad).enroll(email="a@example.com", name="A", discord_user_id="1").link is None


def test_ica_hub_invite_reply_and_private_link(tmp_path):
    handler, _, audit = make(tmp_path, provider=_hub(201, SUCCESS), course_url="https://student.innercircleacd.com")
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.code == ENROLLED and out.private_link == INVITE
    assert "emailed your Base sign-up link" in out.reply and "Dec 25" in out.reply and NO_B44 in out.reply
    # The personal link is never in the reply text or the audit trail.
    assert INVITE not in out.reply
    assert all(INVITE not in str(e) for e in audit.events)
    assert link_line(INVITE).endswith(INVITE) and "Get my Base access" in LINK_HINT


def test_ica_hub_email_not_sent_still_gives_link(tmp_path):
    payload = {"success": True, "data": {"link": INVITE, "emailSent": False}}
    handler, _, _ = make(tmp_path, provider=_hub(201, payload))
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert "link for **creator.one@example.com** is ready" in out.reply and out.private_link == INVITE


def test_ica_hub_existing_student_is_told_to_log_in(tmp_path):
    handler, _, _ = make(tmp_path, provider=_hub(409), course_url="https://student.innercircleacd.com")
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.code == ALREADY and "student account" in out.reply
    assert "https://student.innercircleacd.com" in out.reply


def test_ica_hub_invalid_email_is_not_remembered(tmp_path):
    handler, _, _ = make(tmp_path, provider=_hub(400))
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.reply == REPLY_INVALID
    assert ClaimStore(str(tmp_path / "claims.json")).get("creator.one@example.com") is None


def test_config_picks_ica_hub_when_the_key_is_set():
    env = {k: v for k, v in BASE_ENV.items() if k != "CLICKUP_API_TOKEN"}
    settings = load_base_settings({**env, "ICA_HUB_API_KEY": FAKE_KEY})
    assert settings.provider == "ica_hub"
    assert settings.course_url == "https://student.innercircleacd.com"
    assert FAKE_KEY in settings.secrets
    with pytest.raises(ConfigError):
        load_base_settings({**BASE_ENV, "BASE_PROVIDER": "ica_hub"})


def test_assistant_never_sends_the_link_to_claude(tmp_path):
    handler, _, _ = make(tmp_path, provider=_hub(201, SUCCESS))
    fake = _FakeAnthropic([
        [_Block("tool_use", name="get_base_access", input={"email": "creator.one@example.com"})],
        [_Block("text", text="Anything else?")],
    ])
    assistant = BaseAssistant(api_key="k", model="m", handler=handler, client=fake)
    result = asyncio.run(assistant.respond(user_id="1", text="creator.one@example.com"))
    assert result.private_link == INVITE and INVITE not in result.text
    asyncio.run(assistant.respond(user_id="1", text="thanks"))
    assert INVITE not in json.dumps(fake.messages.calls[1]["messages"])


# ---- creator list fallback (CURRENT_CREATORS_JSON) ------------------------------

LIST_JSON = json.dumps(
    {"updated": "2026-12-18", "creators": [{"email": "creator.one@example.com", "name": "Creator One"}]}
)


def test_missing_file_uses_the_json_variable(tmp_path):
    store = AllowlistStore(str(tmp_path / "missing.json"), fallback_json=LIST_JSON)
    allowlist = store.load()
    assert allowlist is not None and allowlist.resolve("Creator.One@example.com").name == "Creator One"


def test_file_wins_over_the_variable(tmp_path):
    path = tmp_path / "list.json"
    path.write_text(json.dumps({"creators": [{"email": "creator.two@example.com", "name": "Two"}]}))
    allowlist = AllowlistStore(str(path), fallback_json=LIST_JSON).load()
    assert allowlist.resolve("creator.two@example.com") and not allowlist.resolve("creator.one@example.com")


def test_broken_file_or_variable_still_fails_closed(tmp_path):
    path = tmp_path / "list.json"
    path.write_text("{not json")
    assert AllowlistStore(str(path), fallback_json=LIST_JSON).load() is None
    assert AllowlistStore(str(tmp_path / "missing.json"), fallback_json="{not json").load() is None
    assert AllowlistStore(str(tmp_path / "missing.json"), fallback_json="  ").load() is None
    assert AllowlistStore(str(tmp_path / "missing.json")).load() is None


def test_base_handler_works_from_the_variable_alone(tmp_path):
    handler, provider, _ = make(tmp_path)
    handler.allowlist = AllowlistStore(str(tmp_path / "missing.json"), fallback_json=LIST_JSON)
    out = handler.handle(discord_user_id="1", text="creator.one@example.com")
    assert out.code == ENROLLED and provider.calls
