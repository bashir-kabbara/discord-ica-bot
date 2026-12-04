import json

from bot.handler import NOTE_RECREATE, NOTE_REPAIR, SYNC_WARNING
from bot.profitbuddy import ApiResult

from tests.helpers import EXAMPLE, FakeProfitBuddy, make_handler


def _run(text, client=None, **kwargs):
    handler, fake, audit = make_handler(client=client, **kwargs)
    outcome = handler.handle(discord_user_id="42", text=text)
    return outcome, fake, audit


def test_chatter_is_ignored_even_with_an_email_and_a_broken_allowlist(tmp_path):
    outcome, fake, audit = _run("hello everyone", path=tmp_path / "missing.json")
    assert outcome.reply is None
    assert fake.calls == []
    assert audit.events == []
    outcome, fake, _audit = _run("see you at the call, creator.one@example.com")
    assert outcome.reply is None
    assert fake.calls == []


def test_intent_without_email_asks_and_does_not_guess():
    outcome, fake, audit = _run("I can't log in, my discord is creatorone")
    assert outcome.reply is not None
    assert "SideShift" in outcome.reply
    assert "@" not in outcome.reply
    assert fake.calls == []
    assert audit.events == []


def test_resend_uses_canonical_email():
    outcome, fake, audit = _run("please resend creator.one@example.com")
    assert outcome.reply.startswith("I resent the ProfitBuddy invite")
    assert "creator.one@example.com" not in outcome.reply
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert audit.events[0].action == "resend"
    assert audit.events[0].result == "resent"
    assert audit.events[0].canonical_email == "creator.one@example.com"
    assert audit.events[0].discord_user_id == "42"
    assert audit.events[0].http_status == 200


def test_alias_resend_and_repair_invite_use_allowlist_name():
    client = FakeProfitBuddy(resend=ApiResult(404, "not_found", {"result": "not_found"}))
    outcome, fake, audit = _run("didn't get the email old.one@example.com", client=client)
    assert "wasn't an invite to resend" in outcome.reply
    assert fake.calls == [
        ("resend", "creator.one@example.com"),
        ("invite", "creator.one@example.com", "Creator One", NOTE_REPAIR),
    ]
    assert [event.action for event in audit.events] == ["resend", "invite"]
    assert audit.events[1].result == "invited"
    assert "://" not in outcome.reply


def test_http_404_without_a_result_field_still_repair_invites():
    client = FakeProfitBuddy(resend=ApiResult(404, "http_404", {}))
    _outcome, fake, _audit = _run("need an invite creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["resend", "invite"]
    assert fake.calls[1][1] == "creator.one@example.com"


def test_already_joined_does_not_invite_or_invent_a_url():
    client = FakeProfitBuddy(resend=ApiResult(200, "already_joined", {"result": "already_joined"}))
    outcome, fake, _audit = _run("can't log in creator.one@example.com", client=client)
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert "already exists" in outcome.reply
    assert "log in" in outcome.reply.lower() or "logging in" in outcome.reply.lower()
    assert "://" not in outcome.reply
    assert "http" not in outcome.reply.lower()
    assert "www." not in outcome.reply.lower()


def test_has_paid_plan_on_resend_does_not_invite():
    client = FakeProfitBuddy(resend=ApiResult(409, "has_paid_plan", {"result": "has_paid_plan"}))
    outcome, fake, _audit = _run("I don't have access creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["resend"]
    assert "paid plan" in outcome.reply.lower()
    assert "isn't added this way" in outcome.reply


def test_repair_invite_has_paid_plan_does_not_invite_again():
    client = FakeProfitBuddy(
        resend=ApiResult(404, "not_found", {}),
        invite=ApiResult(409, "has_paid_plan", {"result": "has_paid_plan"}),
    )
    outcome, fake, _audit = _run("never got the invite creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["resend", "invite"]
    assert "paid plan" in outcome.reply.lower()
    assert fake.calls[1][2] == "Creator One"


def test_recreate_removes_then_invites_the_same_email():
    outcome, fake, audit = _run("recreate creator.one@example.com")
    assert "sent a new invite" in outcome.reply
    assert fake.calls == [
        ("remove", "creator.one@example.com"),
        ("invite", "creator.one@example.com", "Creator One", NOTE_RECREATE),
    ]
    assert [event.result for event in audit.events] == ["removed", "invited"]


def test_recreate_does_not_invite_when_remove_fails():
    client = FakeProfitBuddy(remove=ApiResult(404, "not_found", {"result": "not_found"}))
    outcome, fake, _audit = _run("my account is broken creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["remove"]
    assert "did not send a new invite" in outcome.reply

    client = FakeProfitBuddy(remove=ApiResult(500, "error", {"result": "error"}))
    outcome, fake, _audit = _run("reset my account creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["remove"]
    assert "did not send a new invite" in outcome.reply


def test_recreate_reports_both_results_when_invite_fails():
    client = FakeProfitBuddy(
        remove=ApiResult(200, "removed", {}),
        invite=ApiResult(500, "error", {}),
    )
    outcome, fake, audit = _run("make a new one creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["remove", "invite"]
    assert "removed the old" in outcome.reply.lower()
    assert "didn't go through" in outcome.reply
    assert [event.action for event in audit.events] == ["remove", "invite"]


def test_delete_removes_only_and_warns_about_the_daily_sync():
    outcome, fake, audit = _run("delete my account creator.one@example.com")
    assert fake.calls == [("remove", "creator.one@example.com")]
    assert "removed" in outcome.reply.lower()
    assert SYNC_WARNING in outcome.reply
    assert "next morning" in outcome.reply
    assert audit.events[0].action == "remove"
    assert audit.events[0].result == "removed"


def test_delete_not_found_still_warns_and_does_not_invite():
    client = FakeProfitBuddy(remove=ApiResult(404, "not_found", {}))
    outcome, fake, _audit = _run("deactivate creator.one@example.com", client=client)
    assert [call[0] for call in fake.calls] == ["remove"]
    assert "nothing was removed" in outcome.reply
    assert "daily sync" in outcome.reply


def test_protected_email_is_never_removed():
    for text in (
        "delete daryl@scalingpartner.io",
        "DELETE Daryl@ScalingPartner.io",
        "recreate daryl@scalingpartner.io",
        "remove my account daryl@scalingpartner.io and creator.one@example.com",
    ):
        outcome, fake, audit = _run(text)
        assert fake.calls == [], text
        assert "protected" in outcome.reply.lower()
        assert audit.events[0].result == "skipped_protected"
        assert audit.events[0].canonical_email == "daryl@scalingpartner.io"


def test_not_a_creator_does_nothing():
    outcome, fake, audit = _run("resend nope@example.com")
    assert fake.calls == []
    assert "isn't on the current creator list" in outcome.reply
    assert "nope@example.com" not in outcome.reply
    assert audit.events[0].result == "not_creator"
    assert audit.events[0].canonical_email == "nope@example.com"


def test_other_person_invite_is_refused_even_for_a_current_creator():
    samples = [
        "invite my friend creator.one@example.com",
        "please onboard creator.two@example.com",
        "add my friend",
        "can you invite creator.two@example.com",
        "I need an invite for my friend creator.one@example.com",
    ]
    for text in samples:
        outcome, fake, audit = _run(text)
        assert fake.calls == [], text
        assert outcome.reply is not None
        assert "can't invite" in outcome.reply
        assert audit.events[0].result == "other_person"


def test_self_invite_wording_still_resends():
    outcome, fake, _audit = _run("<@999> invite me creator.one@example.com")
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert "resent" in outcome.reply.lower()


def test_several_emails_act_only_when_exactly_one_is_current():
    outcome, fake, _audit = _run(
        "resend creator.one@example.com and stranger@example.com"
    )
    assert fake.calls == [("resend", "creator.one@example.com")]
    assert outcome.reply.startswith("I resent")

    outcome, fake, _audit = _run(
        "resend old.one@example.com and creator.one@example.com"
    )
    assert fake.calls == [("resend", "creator.one@example.com")]

    outcome, fake, audit = _run(
        "delete creator.one@example.com and creator.two@example.com"
    )
    assert fake.calls == []
    assert "just your own" in outcome.reply
    assert audit.events[0].result == "ambiguous_email"

    outcome, fake, _audit = _run("resend stranger@example.com and other@example.com")
    assert fake.calls == []
    assert "just your own" in outcome.reply


def test_missing_allowlist_fails_closed(tmp_path):
    outcome, fake, audit = _run(
        "resend creator.one@example.com",
        path=tmp_path / "missing.json",
    )
    assert fake.calls == []
    assert "Setup is incomplete" in outcome.reply
    assert audit.events[0].result == "allowlist_unavailable"


def test_invalid_allowlist_fails_closed(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")
    outcome, fake, _audit = _run("recreate creator.one@example.com", path=path)
    assert fake.calls == []
    assert "Setup is incomplete" in outcome.reply


def test_rate_limit_stops_api_calls():
    clock = {"now": 0.0}
    handler, fake, _audit = make_handler(max_actions=2, window_seconds=600, clock=lambda: clock["now"])
    first = handler.handle(discord_user_id="7", text="resend creator.one@example.com")
    second = handler.handle(discord_user_id="7", text="delete creator.one@example.com")
    third = handler.handle(discord_user_id="7", text="recreate creator.one@example.com")
    assert "resent" in first.reply.lower()
    assert "removed" in second.reply.lower()
    assert "limit" in third.reply.lower()
    assert [call[0] for call in fake.calls] == ["resend", "remove"]
    other = handler.handle(discord_user_id="8", text="resend creator.one@example.com")
    assert "resent" in other.reply.lower()


def test_slash_action_uses_the_typed_email():
    handler, fake, _audit = make_handler()
    outcome = handler.handle(
        discord_user_id="42",
        text="creator.two@example.com",
        forced_action="delete",
    )
    assert fake.calls == [("remove", "creator.two@example.com")]
    assert "daily sync" in outcome.reply


def test_blank_name_is_sent_on_repair(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps({"creators": [{"email": "ada@example.com", "name": ""}]}),
        encoding="utf-8",
    )
    client = FakeProfitBuddy(resend=ApiResult(404, "not_found", {}))
    handler, fake, _audit = make_handler(path=path, client=client)
    handler.handle(discord_user_id="1", text="resend ada@example.com")
    assert fake.calls[1] == ("invite", "ada@example.com", "ada", NOTE_REPAIR)


def test_client_exception_does_not_leak_and_does_not_invite(caplog):
    class Boom:
        def resend(self, email):
            raise RuntimeError("Bearer super-secret-key")

        def invite(self, email, name, note=None):
            raise AssertionError("invite must not run")

        def remove(self, email):
            raise AssertionError("remove must not run")

    handler, _client, audit = make_handler(client=Boom())
    with caplog.at_level("ERROR"):
        outcome = handler.handle(discord_user_id="1", text="resend creator.one@example.com")
    assert "super-secret-key" not in (outcome.reply or "")
    assert "Bearer" not in (outcome.reply or "")
    assert "super-secret-key" not in caplog.text
    assert "try again" in outcome.reply.lower()
    assert audit.events[0].result == "error"
    assert audit.events[0].action == "error"


def test_example_allowlist_only_has_example_emails():
    loaded = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    emails = [row["email"] for row in loaded["creators"]]
    emails.extend(loaded["aliases"].keys())
    emails.extend(loaded["aliases"].values())
    assert emails
    assert all(email.endswith("@example.com") for email in emails)


def test_access_granted_and_already_creator_are_plain():
    client = FakeProfitBuddy(resend=ApiResult(200, "already_creator", {}))
    outcome, fake, _audit = _run("resend creator.one@example.com", client=client)
    assert "already a ProfitBuddy creator" in outcome.reply
    assert fake.calls[0][0] == "resend"

    client = FakeProfitBuddy(
        resend=ApiResult(404, "not_found", {}),
        invite=ApiResult(201, "access_granted", {}),
    )
    outcome, fake, _audit = _run("need an invite creator.one@example.com", client=client)
    assert "granted creator access" in outcome.reply
    assert [call[0] for call in fake.calls] == ["resend", "invite"]
