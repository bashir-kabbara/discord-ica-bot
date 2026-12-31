"""Optional SideChat community branding. Unset values keep the ICA defaults.

Banner values:
- None: use the shipped ICA gold banner
- "": no banner
- a local path: upload that file
- an http(s) URL: show that image without uploading a file
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ICA_CREATORS_GUILD_ID = "1577755767942029432"

SIDECHAT_BOT_NAME = "ICA SideChat Link Helper"
SIDECHAT_AUTHOR = "Inner Circle Academy"
SIDECHAT_FOOTER = "ICA SideChat Link Helper \u2022 Inner Circle Academy"
SIDECHAT_COMMUNITY_NAME = "Inner Circle Academy"
SIDECHAT_GOLD = 0xF2B632
SIDECHAT_BANNER_FILENAME = "sidechat_banner.jpg"
SIDECHAT_BANNER_PATH = Path(__file__).resolve().parent.parent / "assets" / SIDECHAT_BANNER_FILENAME

REPORT_TASK_PREFIX = "[Discord report]"
DEFAULT_REPORT_LIST_ID = "901414426097"

_DISABLE_BANNER = frozenset({"", "none", "off", "false", "0", "disable", "disabled"})


@dataclass(frozen=True)
class BannerAsset:
    """A resolved banner. kind is none, file, or url."""

    kind: str
    filename: str | None = None
    data: bytes | None = None
    url: str | None = None
    content_type: str = ""

    @property
    def image_url(self) -> str | None:
        if self.kind == "url":
            return self.url
        if self.kind == "file" and self.filename:
            return f"attachment://{self.filename}"
        return None


def is_ica_guild(guild_id: str | None) -> bool:
    """Unset guild keeps ICA defaults. Any other id is a separate community."""
    value = (guild_id or "").strip()
    return not value or value == ICA_CREATORS_GUILD_ID


def parse_embed_color(raw: str, *, name: str) -> int:
    value = (raw or "").strip()
    if value.startswith("#"):
        value = value[1:]
    if len(value) != 6 or any(char not in "0123456789abcdefABCDEF" for char in value):
        raise ValueError(f"{name} must be a hex color like F2B632")
    return int(value, 16)


def banner_setting(raw: str | None) -> str | None:
    """None means the env var was unset. Empty string means no banner."""
    if raw is None:
        return None
    value = str(raw).strip()
    if value.lower() in _DISABLE_BANNER:
        return ""
    return value


def _content_type(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }.get(ext, "application/octet-stream")


def load_banner_file(path: Path, filename: str | None = None) -> BannerAsset | None:
    try:
        if not path.is_file():
            return None
        name = filename or path.name
        return BannerAsset(
            kind="file",
            filename=name,
            data=path.read_bytes(),
            content_type=_content_type(name),
        )
    except OSError:
        return None


def resolve_banner(
    setting: str | None,
    *,
    default_path: Path,
    default_filename: str,
) -> BannerAsset | None:
    """Resolve a banner setting. None uses the shipped default file."""
    if setting is None:
        return load_banner_file(default_path, default_filename)
    if setting == "":
        return None
    lowered = setting.lower()
    if lowered.startswith("http://") or lowered.startswith("https://"):
        return BannerAsset(kind="url", url=setting)
    path = Path(setting)
    loaded = load_banner_file(path)
    if loaded is not None:
        return loaded
    if not path.is_absolute():
        repo_path = Path(__file__).resolve().parent.parent / path
        loaded = load_banner_file(repo_path)
        if loaded is not None:
            return loaded
    return None


def sidechat_privacy_text(community_name: str = SIDECHAT_COMMUNITY_NAME) -> str:
    return (
        "Links are never posted in this channel, and they are only available "
        f"to current {community_name} creators."
    )


def contact_manager_hint(channel_id: str | None) -> str:
    channel = (channel_id or "").strip()
    if channel:
        return f"message your manager in <#{channel}>"
    return "message your manager"
