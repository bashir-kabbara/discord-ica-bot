from bot.audit import AuditEvent, JsonlAuditLog, format_staff_line


def test_jsonl_redacts_secrets_and_is_one_object_per_line(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = JsonlAuditLog(str(path), secrets=("super-secret-key",))
    event = AuditEvent(
        timestamp="2026-12-04T00:00:00Z",
        discord_user_id="42",
        canonical_email="creator.one@example.com",
        action="resend",
        result="resent",
        http_status=200,
    )
    log.write(event)
    log.write(
        AuditEvent(
            timestamp="2026-12-04T00:00:01Z",
            discord_user_id="super-secret-key",
            canonical_email=None,
            action="refused",
            result="other_person",
        )
    )
    text = path.read_text(encoding="utf-8")
    assert "super-secret-key" not in text
    assert "Bearer" not in text
    lines = [line for line in text.splitlines() if line]
    assert len(lines) == 2
    assert '"action":"resend"' in lines[0]
    assert '"canonical_email":"creator.one@example.com"' in lines[0]
    assert '"http_status":200' in lines[0]
    staff = format_staff_line(event)
    assert "creator.one@example.com" in staff
    assert "result=resent" in staff
    assert "token" not in staff.lower()
