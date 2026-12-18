"""ICA Broadcast Bot decisions.

Test mode never consults the guild member list. The only ids that can be
DMed are BROADCAST_TEST_RECIPIENT_IDS, checked again at the send site.
"""

from __future__ import annotations

import inspect
import io
import os
from dataclasses import dataclass

import discord

from bot.presentation import AFFILIATE_AMBER, AFFILIATE_GOLD, AFFILIATE_RED

BROADCAST_BOT_NAME = "ICA Broadcast Bot"
BROADCAST_AUTHOR = "Inner Circle Academy"
BROADCAST_FOOTER = "ICA Broadcast Bot \u2022 Inner Circle Academy"
BROADCAST_GOLD = AFFILIATE_GOLD
BROADCAST_AMBER = AFFILIATE_AMBER
BROADCAST_RED = AFFILIATE_RED

# Discord's non-boosted upload cap is 10MB. 25MB covers the higher bot limit
# without trying to push a file the API will reject.
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
FILES_PER_MESSAGE = 10
RATE_LIMIT_ATTEMPTS = 5

MEMBER_LIST_INTENT = (
    "I couldn't read the member list, so nothing was sent. "
    "Enable the Server Members intent for this bot in the Discord developer portal, "
    "then press Send again."
)
MEMBER_LIST_INCOMPLETE = (
    "I couldn't read the full member list, so nothing was sent. "
    "Press Send again once the bot can see every member."
)
SOURCE_MISSING = "The original message is gone, so nothing was sent."
SOURCE_UNAVAILABLE = (
    "I couldn't read the original message, so nothing was sent. Press Send to try again."
)
NOBODY_TO_SEND = "Nobody to send this to, so nothing was sent."
PREVIEW_DM_FAILED = (
    "I couldn't send you a private preview, so nothing was sent. "
    "Allow DMs from server members, then post the breakdown again."
)

NO_MENTIONS = discord.AllowedMentions.none()


class MemberListUnavailable(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class SourceMissing(Exception):
    """The source message was deleted. Do not retry."""


class SourceUnavailable(Exception):
    """The source message could not be read right now. Safe to retry."""


class PreviewDeliveryError(Exception):
    """The poster could not be shown a private preview."""


@dataclass(frozen=True)
class Recipient:
    user_id: str
    display_name: str
    username: str = ""


@dataclass(frozen=True)
class MemberRecord:
    user_id: str
    display_name: str
    username: str
    is_bot: bool
    role_ids: frozenset[str]
    has_bot_managed_role: bool = False


@dataclass(frozen=True)
class RecipientPlan:
    mode: str
    recipients: tuple[Recipient, ...]


@dataclass(frozen=True)
class DeliveryFailure:
    user_id: str
    name: str
    username: str
    reason: str

    def as_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "name": self.name,
            "username": self.username,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class FilePayload:
    filename: str
    data: bytes


def is_allowed_poster(author_id: str, poster_ids, *, is_bot: bool) -> bool:
    if is_bot:
        return False
    return str(author_id) in {str(item) for item in poster_ids}


def should_preview(
    *,
    is_bot: bool,
    author_id: str,
    channel_id: str,
    configured_channel_id: str,
    poster_ids,
    is_regular_message: bool,
    has_body: bool,
    already_handled: bool,
    is_dm: bool,
) -> bool:
    if is_dm or not is_regular_message or not has_body or already_handled:
        return False
    if str(channel_id) != str(configured_channel_id):
        return False
    return is_allowed_poster(author_id, poster_ids, is_bot=is_bot)


def exclusion_reason(
    member: MemberRecord,
    excluded_role_ids,
    *,
    bot_user_id: str | None = None,
) -> str | None:
    """Why this member is left out of a live send, or None when they should receive it."""
    if member.is_bot:
        return "bot"
    if bot_user_id and member.user_id == str(bot_user_id):
        return "bot"
    if member.has_bot_managed_role:
        return "bot_role"
    excluded = {str(role_id) for role_id in excluded_role_ids}
    if member.role_ids & excluded:
        return "managing_role"
    return None


def plan_recipients(
    *,
    test_mode: bool,
    test_recipient_ids,
    members: list[MemberRecord] | None,
    excluded_role_ids,
    bot_user_id: str | None = None,
) -> RecipientPlan:
    """Who will be DMed.

    In test mode the member list is ignored. Passing members does not add anyone.
    """
    if test_mode:
        recipients = []
        seen: set[str] = set()
        for raw in test_recipient_ids:
            user_id = str(raw)
            if not user_id or user_id in seen:
                continue
            seen.add(user_id)
            recipients.append(Recipient(user_id, user_id, ""))
        return RecipientPlan("test", tuple(recipients))

    kept: list[Recipient] = []
    seen: set[str] = set()
    for member in members or ():
        if exclusion_reason(member, excluded_role_ids, bot_user_id=bot_user_id):
            continue
        if member.user_id in seen:
            continue
        seen.add(member.user_id)
        kept.append(Recipient(member.user_id, member.display_name, member.username))
    kept.sort(key=lambda recipient: recipient.user_id)
    return RecipientPlan("live", tuple(kept))


def enforce_test_recipients(plan: RecipientPlan, *, test_mode: bool, test_recipient_ids) -> RecipientPlan:
    """Last gate before any DM. Test mode drops every id that is not configured."""
    if not test_mode:
        return plan
    allowed = {str(item) for item in test_recipient_ids}
    kept = tuple(recipient for recipient in plan.recipients if recipient.user_id in allowed)
    return RecipientPlan("test", kept)


def allowed_to_dm(user_id: str, *, test_mode: bool, test_recipient_ids) -> bool:
    if not test_mode:
        return True
    return str(user_id) in {str(item) for item in test_recipient_ids}


def member_list_is_complete(fetched_count: int, expected_count: int | None) -> bool:
    if expected_count is None:
        return fetched_count > 0
    if expected_count < 0:
        return False
    return fetched_count >= expected_count


def message_jump_url(guild_id, channel_id, message_id) -> str:
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


def safe_filename(name: str, index: int) -> str:
    base = os.path.basename((name or "").replace("\x00", "")).strip()
    if not base or base in {".", ".."}:
        base = f"attachment-{index}"
    return base[:200]


def mode_name(test_mode: bool) -> str:
    return "test" if test_mode else "live"


def build_log_record(
    *,
    poster_id: str,
    message_id: str,
    channel_id: str,
    guild_id: str,
    mode: str,
    status: str,
    recipient_count: int,
    delivered: int,
    failed,
    cancelled: bool,
    reason: str | None = None,
    timestamp: str | None = None,
) -> dict:
    from bot.audit import utc_now

    rows = []
    for item in failed:
        if isinstance(item, DeliveryFailure):
            rows.append(item.as_dict())
        else:
            rows.append(
                {
                    "user_id": str(item.get("user_id", "")),
                    "name": str(item.get("name", "")),
                    "username": str(item.get("username", "")),
                    "reason": str(item.get("reason", "")),
                }
            )
    record = {
        "timestamp": timestamp or utc_now(),
        "poster_id": str(poster_id),
        "message_id": str(message_id),
        "channel_id": str(channel_id),
        "guild_id": str(guild_id),
        "mode": mode,
        "status": status,
        "recipient_count": int(recipient_count),
        "delivered": int(delivered),
        "failed": rows,
        "cancelled": bool(cancelled),
    }
    if reason:
        record["reason"] = reason
    return record


def record_blocks(record: dict) -> bool:
    if not record.get("message_id"):
        return False
    if record.get("cancelled") is True:
        return True
    return record.get("status") in {"sent", "cancelled", "interrupted"}


def format_log_line(record: dict) -> str:
    failed = record.get("failed") or []
    lines = [
        (
            f"{record.get('timestamp')} mode={record.get('mode')} status={record.get('status')} "
            f"poster={record.get('poster_id')} message={record.get('message_id')} "
            f"recipients={record.get('recipient_count')} delivered={record.get('delivered')} "
            f"failed={len(failed)} cancelled={str(bool(record.get('cancelled'))).lower()}"
        )
    ]
    reason = record.get("reason")
    if reason:
        lines.append(f"reason={reason}")
    for item in failed:
        name = item.get("name") or item.get("user_id")
        username = item.get("username") or ""
        who = f"{name} (@{username})" if username else str(name)
        lines.append(f"failed {who}: {item.get('reason')}")
    return "\n".join(lines)


def failure_reason(exc: BaseException) -> str:
    if isinstance(exc, discord.NotFound):
        return "user not found"
    status = getattr(exc, "status", None)
    if isinstance(exc, discord.RateLimited) or status == 429:
        return "rate limited (429)"
    code = getattr(exc, "code", None)
    if code == 50007:
        return "DMs closed (error 50007)"
    if isinstance(exc, discord.Forbidden) or status == 403:
        shown = code or 403
        return f"DMs closed (error {shown})"
    if code:
        return f"error {code}"
    if status:
        return f"error {status}"
    return "error"


def rate_limit_wait(exc: BaseException) -> float | None:
    if isinstance(exc, discord.RateLimited):
        try:
            return max(0.0, float(exc.retry_after))
        except (TypeError, ValueError):
            return 1.0
    if getattr(exc, "status", None) != 429:
        return None
    headers = getattr(getattr(exc, "response", None), "headers", None)
    raw = None
    getter = getattr(headers, "get", None)
    if callable(getter):
        raw = getter("Retry-After")
        if raw is None:
            raw = getter("retry-after")
        if raw is None:
            raw = getter("X-RateLimit-Reset-After")
    if raw is None:
        return 1.0
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 1.0


async def send_with_retries(send, *, sleep, max_attempts: int = RATE_LIMIT_ATTEMPTS):
    """Call send, waiting out Discord 429s. Other errors propagate immediately."""
    last = None
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
        try:
            return await send()
        except Exception as exc:
            last = exc
            wait = rate_limit_wait(exc)
            if wait is None or attempt >= attempts:
                raise
            await sleep(wait)
    if last is not None:
        raise last
    return None


def explicit_parameter(func, name: str) -> bool:
    """True when func declares name. A bare **kwargs catch-all does not count."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    parameter = signature.parameters.get(name)
    if parameter is None:
        return False
    return parameter.kind in {
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    }


def clip_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "\u2026"


def _brand(embed: discord.Embed, avatar_url: str | None) -> discord.Embed:
    embed.set_footer(text=BROADCAST_FOOTER)
    if avatar_url:
        embed.set_author(name=BROADCAST_AUTHOR, icon_url=avatar_url)
        embed.set_thumbnail(url=avatar_url)
    else:
        embed.set_author(name=BROADCAST_AUTHOR)
    return embed


def recipient_line(recipient: Recipient) -> str:
    if recipient.username and recipient.username not in {recipient.user_id, recipient.display_name}:
        return f"{recipient.display_name} (@{recipient.username}) \u2014 {recipient.user_id}"
    if recipient.display_name and recipient.display_name != recipient.user_id:
        return f"{recipient.display_name} \u2014 {recipient.user_id}"
    return recipient.user_id


def failure_line(failure: DeliveryFailure) -> str:
    if failure.username and failure.username not in {failure.user_id, failure.name}:
        who = f"{failure.name} (@{failure.username})"
    else:
        who = failure.name or failure.user_id
    return f"{who}: {failure.reason}"


def compose_preview_embed(
    *,
    test_mode: bool,
    recipients: tuple[Recipient, ...] | list[Recipient],
    avatar_url: str | None = None,
) -> discord.Embed:
    if test_mode:
        lines = [recipient_line(recipient) for recipient in recipients] or ["(no recipients configured)"]
        body = "\n".join(f"\u2022 {line}" for line in lines)
        description = (
            "**TEST MODE**\n"
            "Nothing is delivered until you press **Send**. Cancel discards this preview.\n\n"
            "Only these people will receive it:\n"
            f"{body}"
        )
        color = BROADCAST_AMBER
    else:
        description = (
            "Nothing is delivered until you press **Send**. Cancel discards this preview.\n\n"
            "Send delivers it to every human member of this server except bots "
            "and members with a managing role."
        )
        color = BROADCAST_GOLD
    embed = discord.Embed(
        title="Broadcast preview",
        description=clip_text(description, 4096),
        color=color,
    )
    return _brand(embed, avatar_url)


def compose_broadcast_embed(
    *,
    text: str,
    jump_url: str,
    attachment_lines: list[str] | None = None,
    avatar_url: str | None = None,
) -> discord.Embed:
    body = (text or "").strip()
    if not body:
        body = "A new content breakdown was posted."
    embed = discord.Embed(
        title="Content breakdown",
        description=clip_text(body, 4096),
        color=BROADCAST_GOLD,
        url=jump_url,
    )
    embed.add_field(
        name="Original post",
        value=clip_text(f"[Open the original post]({jump_url})", 1024),
        inline=False,
    )
    if attachment_lines:
        embed.add_field(
            name="Attachments",
            value=clip_text("\n".join(attachment_lines), 1024),
            inline=False,
        )
    return _brand(embed, avatar_url)


def compose_report_embed(
    *,
    test_mode: bool,
    delivered: int,
    recipient_count: int,
    failed: list[DeliveryFailure],
    avatar_url: str | None = None,
    finished: bool = True,
) -> discord.Embed:
    people = "person" if delivered == 1 else "people"
    summary = f"Delivered to {delivered} {people} of {recipient_count}."
    if test_mode:
        description = f"**TEST MODE**\n{summary}"
    else:
        description = summary
    if not failed and delivered:
        description += "\nEveryone on the list received it."
    if finished:
        description += "\nThis post will not be broadcast again."
    color = BROADCAST_AMBER if failed or test_mode else BROADCAST_GOLD
    if failed and not delivered:
        color = BROADCAST_RED
    embed = discord.Embed(
        title="Broadcast report",
        description=clip_text(description, 4096),
        color=color,
    )
    chunks = _field_chunks([failure_line(item) for item in failed])
    for index, chunk in enumerate(chunks, start=1):
        name = "Didn't receive it" if len(chunks) == 1 else f"Didn't receive it ({index})"
        embed.add_field(name=name, value=chunk, inline=False)
    return _brand(embed, avatar_url)


def notice_embed(title: str, description: str, *, tone: str = "info", avatar_url: str | None = None) -> discord.Embed:
    colors = {
        "info": BROADCAST_GOLD,
        "warning": BROADCAST_AMBER,
        "error": BROADCAST_RED,
        "success": BROADCAST_GOLD,
    }
    embed = discord.Embed(
        title=clip_text(title or "Broadcast", 256),
        description=clip_text(description or "", 4096),
        color=colors.get(tone, BROADCAST_GOLD),
    )
    return _brand(embed, avatar_url)


def _field_chunks(lines: list[str], limit: int = 1000) -> list[str]:
    chunks: list[str] = []
    current = ""
    hidden = 0
    for line in lines:
        piece = clip_text(line, limit)
        addition = piece if not current else f"{current}\n{piece}"
        if current and len(addition) > limit:
            if len(chunks) >= 9:
                hidden += 1
                continue
            chunks.append(current)
            current = piece
        else:
            current = addition
    if current and len(chunks) < 10:
        chunks.append(current)
    elif current:
        hidden += 1
    if hidden and chunks:
        note = f"\n\u2026 and {hidden} more in the broadcast log"
        if len(chunks[-1]) + len(note) <= 1024:
            chunks[-1] = chunks[-1] + note
    return chunks


def file_batches(payloads: list[FilePayload], size: int = FILES_PER_MESSAGE) -> list[list[FilePayload]]:
    if not payloads:
        return [[]]
    return [payloads[start : start + size] for start in range(0, len(payloads), size)]


def files_from_payloads(payloads: list[FilePayload]) -> list[discord.File]:
    files = []
    for payload in payloads:
        buffer = io.BytesIO(payload.data)
        buffer.seek(0)
        files.append(discord.File(buffer, filename=payload.filename))
    return files


def _role_id(role) -> str:
    if isinstance(role, (int, str)):
        return str(role)
    return str(getattr(role, "id", ""))


def _role_is_bot_managed(role) -> bool:
    if isinstance(role, (int, str)):
        return False
    flag = getattr(role, "is_bot_managed", None)
    if callable(flag):
        try:
            return bool(flag())
        except Exception:
            return False
    return bool(flag)


def member_record(member, *, bot_user_id: str | None = None) -> MemberRecord:
    user = getattr(member, "user", None)
    is_bot = bool(getattr(member, "bot", False) or getattr(user, "bot", False))
    user_id = str(getattr(member, "id", "") or getattr(user, "id", ""))
    if bot_user_id and user_id == str(bot_user_id):
        is_bot = True
    username = str(
        getattr(member, "name", None)
        or getattr(user, "name", None)
        or ""
    )
    display = str(
        getattr(member, "display_name", None)
        or getattr(member, "global_name", None)
        or username
        or user_id
    )
    roles = list(getattr(member, "roles", ()) or ())
    return MemberRecord(
        user_id=user_id,
        display_name=display,
        username=username,
        is_bot=is_bot,
        role_ids=frozenset(role_id for role_id in (_role_id(role) for role in roles) if role_id),
        has_bot_managed_role=any(_role_is_bot_managed(role) for role in roles),
    )


async def read_attachments(attachments) -> tuple[list[FilePayload], list[str]]:
    payloads: list[FilePayload] = []
    lines: list[str] = []
    for index, attachment in enumerate(attachments or (), start=1):
        filename = safe_filename(str(getattr(attachment, "filename", "") or ""), index)
        size = getattr(attachment, "size", None)
        try:
            size_value = int(size) if size is not None else 0
        except (TypeError, ValueError):
            size_value = 0
        if size_value > MAX_ATTACHMENT_BYTES:
            lines.append(f"{filename} was too large to re-upload")
            continue
        read = getattr(attachment, "read", None)
        if not callable(read):
            lines.append(f"{filename} could not be copied")
            continue
        try:
            data = await read()
        except Exception:
            lines.append(f"{filename} could not be copied")
            continue
        if isinstance(data, str):
            data = data.encode()
        data = bytes(data)
        if len(data) > MAX_ATTACHMENT_BYTES:
            lines.append(f"{filename} was too large to re-upload")
            continue
        payloads.append(FilePayload(filename, data))
        lines.append(filename)
    return payloads, lines


async def deliver_private_preview(message, **payload):
    """Prefer a private channel reply. A normal reply cannot be private, so DM instead."""
    reply = getattr(message, "reply", None)
    if callable(reply) and explicit_parameter(reply, "ephemeral"):
        try:
            return await reply(ephemeral=True, **payload)
        except TypeError:
            pass
        except discord.HTTPException:
            pass
    author = getattr(message, "author", None)
    send = getattr(author, "send", None)
    if not callable(send):
        raise PreviewDeliveryError(PREVIEW_DM_FAILED)
    try:
        return await send(**payload)
    except discord.HTTPException as exc:
        raise PreviewDeliveryError(failure_reason(exc)) from exc
