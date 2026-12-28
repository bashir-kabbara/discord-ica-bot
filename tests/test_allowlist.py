import json

from bot.allowlist import AllowlistStore

from tests.helpers import EXAMPLE


def test_example_file_resolves_creators_and_aliases():
    store = AllowlistStore(str(EXAMPLE))
    loaded = store.load()
    assert loaded is not None
    assert loaded.updated == "2026-12-04"
    one = loaded.resolve("  Creator.One@Example.com ")
    assert one is not None
    assert one.email == "creator.one@example.com"
    assert one.name == "Creator One"
    alias = loaded.resolve("OLD.ONE@example.com")
    assert alias is not None
    assert alias.email == "creator.one@example.com"
    assert alias.name == "Creator One"
    assert loaded.resolve("nope@example.com") is None


def test_reload_sees_a_replaced_file(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps({"creators": [{"email": "a@example.com", "name": "A"}], "aliases": {}}),
        encoding="utf-8",
    )
    store = AllowlistStore(str(path))
    assert store.load().resolve("a@example.com").name == "A"
    path.write_text(
        json.dumps(
            {
                "creators": [{"email": "b@example.com", "name": "B"}],
                "aliases": {"old.b@example.com": "b@example.com"},
            }
        ),
        encoding="utf-8",
    )
    again = store.load()
    assert again.resolve("a@example.com") is None
    assert again.resolve("old.b@example.com").email == "b@example.com"


def test_missing_file_is_unavailable(tmp_path):
    assert AllowlistStore(str(tmp_path / "missing.json")).load() is None


def test_invalid_json_is_unavailable(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert AllowlistStore(str(path)).load() is None


def test_wrong_shape_is_unavailable(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"creators": {"email": "a@example.com"}}), encoding="utf-8")
    assert AllowlistStore(str(path)).load() is None


def test_rows_without_email_field_fail_closed(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"creators": [{"Email": "a@example.com", "Name": "A"}]}),
        encoding="utf-8",
    )
    assert AllowlistStore(str(path)).load() is None


def test_empty_roster_is_valid(tmp_path):
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({"updated": "2026-12-04", "creators": [], "aliases": {}}), encoding="utf-8")
    loaded = AllowlistStore(str(path)).load()
    assert loaded is not None
    assert loaded.resolve("a@example.com") is None


def test_blank_name_falls_back_to_local_part(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps({"creators": [{"email": "ada@example.com", "name": "  "}]}),
        encoding="utf-8",
    )
    creator = AllowlistStore(str(path)).load().resolve("ada@example.com")
    assert creator.name == "ada"


def test_alias_cycle_is_not_a_creator(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps(
            {
                "creators": [{"email": "real@example.com", "name": "Real"}],
                "aliases": {"a@example.com": "b@example.com", "b@example.com": "a@example.com"},
            }
        ),
        encoding="utf-8",
    )
    loaded = AllowlistStore(str(path)).load()
    assert loaded.resolve("a@example.com") is None
    assert loaded.resolve("real@example.com").name == "Real"


def test_email_aliases_are_honored(tmp_path):
    path = tmp_path / "creators.json"
    path.write_text(
        json.dumps(
            {
                "creators": [{"email": "a@example.com", "name": "A"}],
                "email_aliases": {"old.a@example.com": "a@example.com"},
            }
        ),
        encoding="utf-8",
    )
    loaded = AllowlistStore(str(path)).load()
    assert loaded.resolve("old.a@example.com").email == "a@example.com"


def test_utf8_bom_is_readable(tmp_path):
    path = tmp_path / "creators.json"
    payload = json.dumps({"creators": [{"email": "a@example.com", "name": "A"}]})
    path.write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))
    assert AllowlistStore(str(path)).load().resolve("a@example.com").name == "A"
