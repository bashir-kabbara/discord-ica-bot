import asyncio
import io
import json
import urllib.error

from bot.audit import MemoryAuditLog
from bot.clickup import ClickUpClient, CreatedTask
from bot.ratelimit import RateLimiter
from bot.report import (
    DEFAULT_REPORT_LIST_ID,
    REPLY_REPORT_FAILED,
    REPLY_REPORT_LIMITED,
    REPLY_REPORT_SENT,
    ReportService,
    TechReport,
    build_report_service,
    report_markdown,
    report_task_name,
    submit_report,
)


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _report(**kw):
    base = dict(
        bot_name="ProfitBuddy Access Helper",
        discord_user_id="42",
        discord_username="colt",
        display_name="Colt",
        message="I tapped Fix my access and nothing happened",
        email="creator.one@example.com",
        where="#profitbuddy-access-issues https://discord.com/channels/1/2",
        created_at="2026-12-11T20:00:00Z",
    )
    base.update(kw)
    return TechReport(**base)


def test_clickup_create_task_posts_to_the_list_with_the_token():
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return _Response(200, {"id": "abc", "url": "https://app.clickup.com/t/abc"})

    client = ClickUpClient("pk_test_token", opener=opener, sleeper=lambda s: None)
    created = client.create_task("901414426097", name="hello", markdown="**body**")
    assert created == CreatedTask(ok=True, status=200, task_id="abc", url="https://app.clickup.com/t/abc")
    request = seen[0]
    assert request.full_url == "https://api.clickup.com/api/v2/list/901414426097/task"
    assert request.get_header("Authorization") == "pk_test_token"
    body = json.loads(request.data)
    assert body == {"name": "hello", "markdown_content": "**body**"}
    assert "pk_test_token" not in repr(client)


def test_clickup_retries_server_errors_then_gives_up_quietly():
    calls = []

    def opener(request, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, io.BytesIO(b"{}"))

    client = ClickUpClient("pk_test_token", opener=opener, sleeper=lambda s: None, retries=3)
    created = client.create_task("901414426097", name="x", markdown="y")
    assert len(calls) == 3
    assert created.ok is False and created.status == 503


def test_clickup_refuses_a_non_numeric_list_without_calling():
    client = ClickUpClient("pk_test_token", opener=lambda *a, **k: 1 / 0)
    assert client.create_task("../../x", name="x", markdown="y").ok is False


def test_report_text_has_everything_the_team_needs():
    report = _report()
    name = report_task_name(report)
    assert name.startswith("[Discord report] ProfitBuddy Access Helper: I tapped Fix my access")
    body = report_markdown(report)
    for needle in ("Colt", "@colt", "id 42", "creator.one@example.com", "profitbuddy-access-issues", "nothing happened"):
        assert needle in body
    long = report_task_name(_report(message="x" * 300))
    assert len(long) < 130 and long.endswith("...")


def test_default_report_list_is_the_ica_tech_request_list():
    service = build_report_service(token=None, list_id=None)
    assert DEFAULT_REPORT_LIST_ID == "901414426097"
    assert service.clickup_enabled is False
    assert build_report_service(token="pk_x", list_id=None).clickup_enabled is True
    custom = build_report_service(
        token="pk_x",
        list_id="123",
        enabled=True,
        task_prefix="[RBC report]",
    )
    assert custom.clickup_enabled is True
    disabled = build_report_service(token="pk_x", list_id="123", enabled=False)
    assert disabled.clickup_enabled is False
    assert report_task_name(_report(), "[RBC report]").startswith("[RBC report] ProfitBuddy")


class _FakeClickUp:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def create_task(self, list_id, *, name, markdown, tags=None):
        self.calls.append((list_id, name, markdown))
        return CreatedTask(ok=self.ok, status=200 if self.ok else 500, task_id="t1", url="https://app.clickup.com/t/t1")


class _FakeBot:
    def __init__(self, service, channel=None):
        self.reports = service
        self.report_channel_id = "99" if channel is not None else None
        self._channel = channel

    def get_channel(self, _id):
        return self._channel


class _Channel:
    def __init__(self):
        self.sent = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)


def test_submit_report_files_in_clickup_and_posts_to_staff():
    clickup = _FakeClickUp()
    audit = MemoryAuditLog()
    service = ReportService(clickup=clickup, list_id="901414426097", audit=audit)
    channel = _Channel()
    text, tone = asyncio.run(submit_report(_FakeBot(service, channel), _report()))
    assert (text, tone) == (REPLY_REPORT_SENT, "success")
    assert clickup.calls[0][0] == "901414426097"
    embed = channel.sent[0]["embed"]
    assert "ProfitBuddy Access Helper" in embed.title
    assert any(field.value == "https://app.clickup.com/t/t1" for field in embed.fields)
    assert audit.events[-1].action == "report" and audit.events[-1].result == "filed"
    # The creator never sees the ClickUp link.
    assert "clickup" not in text.lower()


def test_staff_channel_alone_is_enough():
    service = ReportService(clickup=None, list_id=None, audit=MemoryAuditLog())
    channel = _Channel()
    text, _ = asyncio.run(submit_report(_FakeBot(service, channel), _report()))
    assert text == REPLY_REPORT_SENT
    assert len(channel.sent) == 1


def test_nothing_configured_or_everything_failing_says_so():
    service = ReportService(clickup=_FakeClickUp(ok=False), list_id="1", audit=MemoryAuditLog())
    text, tone = asyncio.run(submit_report(_FakeBot(service), _report()))
    assert (text, tone) == (REPLY_REPORT_FAILED, "error")


def test_reports_are_rate_limited_per_person():
    service = ReportService(
        clickup=_FakeClickUp(),
        list_id="1",
        audit=MemoryAuditLog(),
        limiter=RateLimiter(max_actions=2, window_seconds=3600, clock=lambda: 0),
    )
    bot = _FakeBot(service)
    results = [asyncio.run(submit_report(bot, _report()))[0] for _ in range(3)]
    assert results == [REPLY_REPORT_SENT, REPLY_REPORT_SENT, REPLY_REPORT_LIMITED]
    other = asyncio.run(submit_report(bot, _report(discord_user_id="7")))[0]
    assert other == REPLY_REPORT_SENT
