import pytest

from bot.parse import Intent, classify, extract_emails


@pytest.mark.parametrize(
    "text",
    [
        "I can't log in",
        "I cannot log in",
        "cant sign in",
        "don't have access",
        "do not have access",
        "no access",
        "need an invite",
        "I need the invite",
        "didn't get the email",
        "never got the invite",
        "resend",
        "please resend the invite",
        "send invite again",
        "send the invite again",
        "invite me",
        "invite me again",
        "add me",
        "the invite link is broken",
    ],
)
def test_self_access_phrases(text):
    assert classify(text) is Intent.RESEND


@pytest.mark.parametrize(
    "text",
    [
        "recreate",
        "please recreate my account",
        "reset my account",
        "make a new one",
        "make me a new account",
        "account is broken",
        "my account is broken",
        "broken account",
    ],
)
def test_recreate_phrases(text):
    assert classify(text) is Intent.RECREATE


@pytest.mark.parametrize(
    "text",
    [
        "delete",
        "delete my account",
        "please deactivate",
        "deactivate my access",
        "remove my account",
        "remove me",
        "remove creator.one@example.com",
    ],
)
def test_delete_phrases(text):
    assert classify(text) is Intent.DELETE


@pytest.mark.parametrize(
    "text",
    [
        "invite my friend",
        "please add my friend",
        "onboard jane",
        "onboarding a new creator",
        "invite someone else",
        "can you invite someone",
        "invite him",
        "add a new creator",
        "invite creator.two@example.com",
        "can you add new.person@example.com",
        "please invite jane@example.com",
        "I need an invite for my friend",
        "give access to my friend",
    ],
)
def test_other_person_phrases(text):
    assert classify(text) is Intent.OTHER_PERSON


@pytest.mark.parametrize(
    "text",
    [
        "hello everyone",
        "thanks!",
        "the call is at 5",
        "lol",
        "",
    ],
)
def test_chatter_has_no_intent(text):
    assert classify(text) is Intent.NONE


def test_explicit_delete_beats_broken_account():
    assert classify("my account is broken, please delete it") is Intent.DELETE


def test_make_a_new_one_beats_delete():
    assert classify("delete my account and make a new one") is Intent.RECREATE


def test_self_invite_request_is_not_other_person():
    assert classify("I need an invite. creator.one@example.com") is Intent.RESEND
    assert classify("invite me creator.one@example.com") is Intent.RESEND
    assert classify("<@123> didn't get the email") is Intent.RESEND


def test_extract_emails_normalizes_and_uniques():
    emails = extract_emails(
        "Use Creator.One@Example.com, or creator.one@example.com and old.one@example.com."
    )
    assert emails == ["creator.one@example.com", "old.one@example.com"]


def test_extract_does_not_invent_an_email_from_a_username():
    assert extract_emails("hey @creatorone can you help") == []
