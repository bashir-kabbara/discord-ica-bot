import urllib.request

from bot.dry_run import main

from tests.helpers import EXAMPLE


def test_canned_dry_run_makes_no_network_calls(capsys, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("dry run must not open a network connection")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert main(["--allowlist", str(EXAMPLE)]) == 0
    output = capsys.readouterr().out
    assert "No Discord connection" in output
    assert "can't invite" in output
    assert "paid plan" in output
    assert "daily sync" in output
    assert "protected" in output
    assert "api: (none)" in output
    assert "creator.one@example.com" in output  # shown on the api line, not required in every reply


def test_single_message_dry_run(capsys, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    code = main(
        [
            "--allowlist",
            str(EXAMPLE),
            "--message",
            "invite my friend creator.one@example.com",
            "--resend-code",
            "resent",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "can't invite" in output
    assert "api: (none)" in output
