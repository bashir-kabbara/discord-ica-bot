import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", ".venv", "venv", "__pycache__", ".pytest_cache"}
# Split so this file does not itself contain the forbidden spellings.
FORBIDDEN = (
    "profitbuddy_" + "key",
    "/home/" + "box/.secrets",
    "AK" + "IA",
)
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{24}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27}")


def _files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP for part in path.parts):
            continue
        if path.suffix in {".png", ".pyc"}:
            continue
        yield path


def test_repo_has_no_secret_material():
    for path in _files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in FORBIDDEN:
            assert needle not in text, f"{needle} found in {path}"
        assert TOKEN_RE.search(text) is None, f"discord-like token in {path}"
