"""Which Discord messages this bot is allowed to hear."""

from __future__ import annotations


def accepts_context(
    *,
    author_is_bot: bool,
    is_dm: bool,
    channel_id: int | str | None,
    configured_channel_id: str,
    parent_channel_id: int | str | None = None,
) -> bool:
    """Only a human message in the one configured channel, or a thread under it, is in scope."""
    if author_is_bot or is_dm or channel_id is None:
        return False
    configured = (configured_channel_id or "").strip()
    if not configured:
        return False
    if str(channel_id) == configured:
        return True
    return parent_channel_id is not None and str(parent_channel_id) == configured


def format_public_reply(mention: str, reply: str) -> str:
    text = f"{mention} {reply}".strip()
    if len(text) > 2000:
        return text[:1997] + "..."
    return text
