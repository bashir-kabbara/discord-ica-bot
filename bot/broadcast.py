"""ICA Broadcast Bot decisions.

Test mode never consults the guild member list. The only ids that can be
DMed are BROADCAST_TEST_RECIPIENT_IDS, checked again at the send site.
Live mode DMs only members who opted in, and never the poster.
"""

from __future__ import annotations

import inspect
import io
import os
from dataclasses import dataclass

import discord

from bot.branding import (
    AFFILIATE_AMBER,
    AFFILIATE_GOLD,
    AFFILIATE_RED,
    BROADCAST_AUTHOR,
    BROADCAST_BANNER_FILENAME,
    BROADCAST_BANNER_PATH,
    BROADCAST_BOT_NAME,
    BROADCAST_FOOTER,
    broadcast_dm_footer,
    broadcast_optin_confirmation,
    resolve_banner,
)

BROADCAST_OPT_OUT_NOTE = "Opt out anytime with the DM Alerts button in the server."
BROADCAST_DM_FOOTER = broadcast_dm_footer()
OPTIN_BUTTON_ID = "bc:optin"
OPTOUT_BUTTON_ID = "bc:optout"
OPTIN_PANEL_TITLE = "DM alerts"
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
NOBODY_OPTED_IN = (
    "Nobody is opted in to DM alerts, so nothing was sent. "
    "Creators can opt in with the DM Alerts button."
)
OPTIN_DM_CLOSED = (
    "Your DMs are closed. Enable direct messages from server members in Privacy Settings, "
    "then press Opt in to DM Alerts again."
)
OPTIN_CONFIRMATION = broadcast_optin_confirmation()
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
    content_type: str = ""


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
    opted_in_ids=None,
    exclude_user_ids=(),
) -> RecipientPlan:
    """Who will be DMed.

    In test mode the member list is ignored. Passing members does not add anyone.
    Live mode keeps a member only when they are in opted_in_ids.
    A missing opt-in list sends to nobody.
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

    opted = {str(item) for item in (opted_in_ids or ())}
    blocked = {str(item) for item in exclude_user_ids if str(item)}
    kept: list[Recipient] = []
    seen: set[str] = set()
    for member in members or ():
        if exclusion_reason(member, excluded_role_ids, bot_user_id=bot_user_id):
            continue
        if member.user_id in blocked or member.user_id in seen:
            continue
        if member.user_id not in opted:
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


def allowed_to_dm(
    user_id: str,
    *,
    test_mode: bool,
    test_recipient_ids,
    opted_in_ids=None,
    poster_id: str | None = None,
) -> bool:
    """Last gate before a DM. Live mode refuses anyone who has not opted in."""
    if test_mode:
        return str(user_id) in {str(item) for item in test_recipient_ids}
    if poster_id and str(user_id) == str(poster_id):
        return False
    if opted_in_ids is None:
        return False
    return str(user_id) in {str(item) for item in opted_in_ids}


def can_manage_broadcast(*, user_id: str, poster_ids, manage_guild: bool) -> bool:
    if str(user_id) in {str(item) for item in poster_ids}:
        return True
    return bool(manage_guild)


def message_mentions_everyone(message) -> bool:
    if bool(getattr(message, "mention_everyone", False)):
        return True
    content = str(getattr(message, "content", "") or "")
    return "@everyone" in content or "@here" in content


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


ANTISPAM_CODES = {20026, 340002}


def discord_error_code(exc: BaseException) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, int) and code > 0:
        return code
    return None


def failure_reason(exc: BaseException) -> str:
    if isinstance(exc, discord.NotFound):
        return "user not found"
    status = getattr(exc, "status", None)
    if isinstance(exc, discord.RateLimited) or status == 429:
        return "rate limited (429)"
    code = discord_error_code(exc)
    if code == 50007:
        return "DMs closed (error 50007)"
    if code == 20026:
        return "Bot quarantined by Discord anti-spam (error 20026)"
    if code == 340002:
        return "Bot DM access limited by Discord (error 340002)"
    if isinstance(exc, discord.Forbidden) or status == 403:
        return f"Forbidden (error {code or 403})"
    if code:
        return f"error {code}"
    if status:
        return f"error {status}"
    return "error"


def is_antispam_reason(reason: str) -> bool:
    return "error 20026" in reason or "error 340002" in reason


def greeting_line(display_name: str) -> str:
    """A short unique opening so each DM is not byte-for-byte identical."""
    cleaned = " ".join((display_name or "").replace("\n", " ").split())
    for mark in ("@", "<", ">", "`"):
        cleaned = cleaned.replace(mark, "")
    cleaned = cleaned.strip()
    if not cleaned or cleaned.isdigit():
        return "Hey there,"
    first = cleaned.split(" ")[0].strip(".,!")
    if not first or first.isdigit():
        return "Hey there,"
    return f"Hey {first},"


def estimate_send_seconds(
    count: int,
    *,
    delay: float,
    jitter: float,
    batch_size: int,
    batch_pause: float,
    batch_jitter: float,
) -> float:
    """Average time for `count` DMs, using the midpoint of each random range."""
    if count <= 1:
        return 0.0
    gaps = count - 1
    total = gaps * (max(0.0, delay) + max(0.0, jitter) / 2.0)
    if batch_size > 0:
        pauses = gaps // batch_size
        total += pauses * (max(0.0, batch_pause) + max(0.0, batch_jitter) / 2.0)
    return total


def format_eta(seconds: float) -> str:
    if seconds < 45:
        return "less than a minute"
    minutes = int(round(seconds / 60.0))
    if minutes <= 1:
        return "about a minute"
    return f"about {minutes} minutes"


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


def _brand(
    embed: discord.Embed,
    avatar_url: str | None,
    *,
    thumbnail: bool = True,
    footer: bool = True,
    footer_text: str | None = None,
    author: str = BROADCAST_AUTHOR,
    default_footer: str = BROADCAST_FOOTER,
) -> discord.Embed:
    """Author icon plus avatar thumbnail, matching the affiliate replies."""
    if footer:
        embed.set_footer(text=footer_text or default_footer)
    if avatar_url:
        embed.set_author(name=author, icon_url=avatar_url)
        if thumbnail:
            embed.set_thumbnail(url=avatar_url)
    else:
        embed.set_author(name=author)
    return embed


def broadcast_banner_asset(setting: str | None = None) -> BannerAsset | None:
    """Resolve the broadcast banner. None keeps the shipped ICA gold file."""
    return resolve_banner(
        setting,
        default_path=BROADCAST_BANNER_PATH,
        default_filename=BROADCAST_BANNER_FILENAME,
    )


def broadcast_banner_payload(setting: str | None = None) -> FilePayload | None:
    """The gold banner shipped with the bot, or None when the file is missing."""
    if setting is None:
        cached = getattr(broadcast_banner_payload, "_cached", None)
        if cached is not None:
            return cached[0]
    asset = broadcast_banner_asset(setting)
    payload = None
    if asset is not None and asset.kind == "file" and asset.filename and asset.data is not None:
        payload = FilePayload(asset.filename, asset.data, asset.content_type or "image/jpeg")
    if setting is None:
        broadcast_banner_payload._cached = (payload,)
    return payload


_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
PREVIEW_LIST_INTENT = (
    "I couldn't read the member list, so I can't say how many people would receive this. "
    "Enable the Server Members intent for this bot in the Discord developer portal."
)
PREVIEW_LIST_INCOMPLETE = (
    "I couldn't read the full member list, so I can't say how many people would receive this."
)


def is_image_payload(payload: FilePayload) -> bool:
    content_type = (payload.content_type or "").split(";", 1)[0].strip().lower()
    if content_type.startswith("image/"):
        return True
    return os.path.splitext(payload.filename)[1].lower() in _IMAGE_EXTENSIONS


def attachment_url(filename: str) -> str:
    return f"attachment://{filename}"


def audience_sentence(count: int, *, opted_in: bool = False) -> str:
    noun = "creator" if count == 1 else "creators"
    if opted_in:
        if count == 0:
            return "Will be sent to 0 opted-in creators. Nobody has opted in to DM alerts."
        return f"Will be sent to {count} opted-in {noun}."
    return f"Will be sent to {count} {noun}."


def preview_list_message(exc: MemberListUnavailable) -> str:
    if "Server Members intent" in exc.user_message:
        return PREVIEW_LIST_INTENT
    return PREVIEW_LIST_INCOMPLETE


def recipient_line(recipient: Recipient) -> str:
    """Display name and @username. Numeric Discord ids stay off the preview."""
    username = (recipient.username or "").strip()
    display = (recipient.display_name or "").strip()
    if username == recipient.user_id:
        username = ""
    if display == recipient.user_id:
        display = ""
    if display and username:
        return f"{display} (@{username})"
    if username:
        return f"@{username}"
    if display:
        return display
    return "Unknown user"


def failure_line(failure: DeliveryFailure) -> str:
    if failure.username and failure.username not in {failure.user_id, failure.name}:
        who = f"{failure.name} (@{failure.username})"
    else:
        who = failure.name or failure.user_id
    return f"{who}: {failure.reason}"


def _preview_chunks(header: str, lines: list[str], limit: int) -> list[str]:
    limit = max(1, limit)
    header = clip_text(header, limit)
    if not lines:
        return [header]
    room = limit - len(header) - 2
    first: list[str] = []
    rest: list[str] = []
    used = 0
    for line in lines:
        bullet = clip_text(f"\u2022 {line}", limit)
        extra = len(bullet) if not first else len(bullet) + 1
        if room > 0 and used + extra <= room:
            first.append(bullet)
            used += extra
        else:
            rest.append(bullet)
    chunks = [header if not first else f"{header}\n\n" + "\n".join(first)]
    current: list[str] = []
    current_len = 0
    for bullet in rest:
        extra = len(bullet) if not current else len(bullet) + 1
        if current and current_len + extra > limit:
            chunks.append("\n".join(current))
            current = [bullet]
            current_len = len(bullet)
        else:
            current.append(bullet)
            current_len += extra
    if current:
        chunks.append("\n".join(current))
    return chunks


def compose_preview_embeds(
    *,
    test_mode: bool,
    recipients,
    expanded: bool = False,
    list_error: str | None = None,
    avatar_url: str | None = None,
    description_limit: int = 4096,
    banner_filename: str | None = None,
    author: str = BROADCAST_AUTHOR,
    footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
) -> list[discord.Embed]:
    """Count by default. Names appear only when the poster expands the list."""
    people = tuple(recipients)
    if list_error:
        count_line = list_error
        lines: list[str] = []
    else:
        count_line = audience_sentence(len(people), opted_in=not test_mode)
        lines = [recipient_line(recipient) for recipient in people] if expanded else []
    header = (
        "Nothing is delivered until you press **Send**. Cancel discards this preview.\n\n"
        f"{count_line}"
    )
    if test_mode:
        header = f"**TEST MODE**\n{header}"
    embeds = []
    for index, description in enumerate(_preview_chunks(header, lines, description_limit)):
        embed = discord.Embed(
            title="Broadcast preview" if index == 0 else "Recipients",
            description=description,
            color=color,
        )
        if index == 0:
            _brand(embed, avatar_url, author=author, default_footer=footer)
            if banner_filename:
                embed.set_image(url=attachment_url(banner_filename))
        embeds.append(embed)
    return embeds


def compose_broadcast_embeds(
    *,
    text: str,
    jump_url: str,
    payloads: list[FilePayload] | None = None,
    problems: list[str] | None = None,
    avatar_url: str | None = None,
    include_body: bool = True,
    banner_filename: str | None = None,
    thumbnail: bool = True,
    footer: bool = True,
    footer_text: str | None = None,
    author: str = BROADCAST_AUTHOR,
    brand_footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
    banner_url: str | None = None,
) -> list[discord.Embed]:
    """Content embed plus one extra embed per additional image.

    Successful files are attached, not listed. A filename is mentioned only when
    that file could not be copied or was too large.
    """
    payloads = list(payloads or [])
    problems = [problem for problem in (problems or []) if problem]
    images = [payload for payload in payloads if is_image_payload(payload)]
    embeds: list[discord.Embed] = []
    if include_body:
        body = (text or "").strip() or "A new content breakdown was posted."
        embed = discord.Embed(
            title="Content breakdown",
            description=clip_text(body, 4096),
            color=color,
            url=jump_url or None,
        )
        if jump_url:
            embed.add_field(
                name="Original post",
                value=clip_text(f"[Open the original post]({jump_url})", 1024),
                inline=False,
            )
        if problems:
            embed.add_field(
                name="Attachments",
                value=clip_text("\n".join(problems), 1024),
                inline=False,
            )
        if images:
            embed.set_image(url=attachment_url(images[0].filename))
        elif banner_filename:
            embed.set_image(url=attachment_url(banner_filename))
        elif banner_url:
            embed.set_image(url=banner_url)
        embeds.append(
            _brand(
                embed,
                avatar_url,
                thumbnail=thumbnail,
                footer=footer,
                footer_text=footer_text,
                author=author,
                default_footer=brand_footer,
            )
        )
        extra_images = images[1:]
    else:
        extra_images = images
    for image in extra_images:
        extra = discord.Embed(color=color)
        extra.set_image(url=attachment_url(image.filename))
        embeds.append(extra)
    return embeds


def fit_embeds(preview_embeds, content_embeds, limit: int = 10) -> list[discord.Embed]:
    preview_embeds = list(preview_embeds)
    content_embeds = list(content_embeds)
    if not preview_embeds:
        return content_embeds[:limit]
    if not content_embeds:
        return preview_embeds[:limit]
    chosen = [preview_embeds[0], content_embeds[0]]
    for embed in preview_embeds[1:] + content_embeds[1:]:
        if len(chosen) >= limit:
            break
        chosen.append(embed)
    return chosen[:limit]


@dataclass(frozen=True)
class OutboundBatch:
    embeds: tuple
    payloads: tuple[FilePayload, ...]


def _payloads_with_unique_names(payloads, reserved: set[str]) -> list[FilePayload]:
    used = set(reserved)
    renamed = []
    for payload in payloads:
        filename = _unique_filename(payload.filename, used)
        if filename == payload.filename:
            renamed.append(payload)
        else:
            renamed.append(FilePayload(filename, payload.data, payload.content_type))
    return renamed


def plan_outbound_messages(
    *,
    prefix_embeds,
    text: str,
    jump_url: str,
    payloads,
    problems=None,
    avatar_url: str | None = None,
    banner: FilePayload | None = None,
    banner_place: str = "none",
    recipient_dm: bool = False,
    author: str = BROADCAST_AUTHOR,
    footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
    banner_url: str | None = None,
) -> list[OutboundBatch]:
    """Split files into Discord's 10-per-message limit. Image URLs stay with their files.

    banner_place "prefix" draws the banner on the first preview embed.
    banner_place "content" draws it on the breakdown only when the post has no image.
    """
    notes = list(problems or [])
    items = list(payloads)
    has_image = any(is_image_payload(item) for item in items)
    use_banner = banner is not None and banner_place in {"prefix", "content"}
    if banner_place == "content" and has_image:
        use_banner = False
    prefix = [embed for embed in prefix_embeds]
    if use_banner and banner_place == "prefix" and prefix:
        prefix[0].set_image(url=attachment_url(banner.filename))
    elif banner_url and banner_place == "prefix" and prefix:
        prefix[0].set_image(url=banner_url)
    if use_banner:
        items = _payloads_with_unique_names(items, {banner.filename})
    content_banner = banner.filename if use_banner and banner_place == "content" else None
    content_banner_url = banner_url if banner_url and banner_place == "content" and not has_image else None
    # The preview embed already carries the avatar thumbnail and footer.
    light = bool(prefix)
    first_room = FILES_PER_MESSAGE - (1 if use_banner else 0)
    if not items:
        groups: list[list[FilePayload]] = [[]]
    else:
        groups = [items[:first_room]]
        rest = items[first_room:]
        if rest:
            groups.extend(file_batches(rest))
    batches: list[OutboundBatch] = []
    for index, group in enumerate(groups):
        content = compose_broadcast_embeds(
            text=text,
            jump_url=jump_url,
            payloads=list(group),
            problems=notes if index == 0 else [],
            avatar_url=avatar_url,
            include_body=index == 0,
            banner_filename=content_banner if index == 0 else None,
            thumbnail=not light,
            footer=not light,
            footer_text=broadcast_dm_footer(footer) if recipient_dm and not light else None,
            author=author,
            brand_footer=footer,
            color=color,
            banner_url=content_banner_url if index == 0 else None,
        )
        if index == 0:
            embeds = fit_embeds(prefix, content)
            files = ((banner,) if use_banner else ()) + tuple(group)
        else:
            embeds = content[:10]
            files = tuple(group)
        batches.append(OutboundBatch(tuple(embeds), files))
    return batches


def compose_report_embed(
    *,
    test_mode: bool,
    delivered: int,
    recipient_count: int,
    failed: list[DeliveryFailure],
    avatar_url: str | None = None,
    finished: bool = True,
    skipped: int = 0,
    stop_code: int | None = None,
    author: str = BROADCAST_AUTHOR,
    footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
) -> discord.Embed:
    people = "person" if delivered == 1 else "people"
    summary = f"Delivered to {delivered} {people} of {recipient_count}."
    if test_mode:
        description = f"**TEST MODE**\n{summary}"
    else:
        description = summary
    if stop_code:
        skipped_people = "person was" if skipped == 1 else "people were"
        description += (
            f"\nSending stopped early because Discord's anti-spam system blocked this bot "
            f"(error {stop_code}). {skipped} {skipped_people} not tried."
        )
    elif not failed and delivered:
        description += "\nEveryone on the list received it."
    if finished:
        description += "\nThis post will not be broadcast again."
    if failed and not delivered:
        report_color = BROADCAST_RED
    elif failed:
        report_color = BROADCAST_AMBER
    else:
        report_color = color
    embed = discord.Embed(
        title="Broadcast report",
        description=clip_text(description, 4096),
        color=report_color,
    )
    chunks = _field_chunks([failure_line(item) for item in failed])
    for index, chunk in enumerate(chunks, start=1):
        name = "Didn't receive it" if len(chunks) == 1 else f"Didn't receive it ({index})"
        embed.add_field(name=name, value=chunk, inline=False)
    return _brand(embed, avatar_url, author=author, default_footer=footer)


def optin_panel_embed(
    *,
    avatar_url: str | None = None,
    banner_filename: str | None = None,
    banner_url: str | None = None,
    author: str = BROADCAST_AUTHOR,
    footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
) -> discord.Embed:
    embed = discord.Embed(
        title=OPTIN_PANEL_TITLE,
        description=(
            "Press **Opt in to DM Alerts** to get a DM when a new content breakdown is sent. "
            "The confirmation DM opens the chat with this bot.\n\n"
            "Press **Opt out** anytime to stop these DMs. "
            "People who do not opt in still see the post in the channel."
        ),
        color=color,
    )
    if banner_filename:
        embed.set_image(url=attachment_url(banner_filename))
    elif banner_url:
        embed.set_image(url=banner_url)
    return _brand(embed, avatar_url, author=author, default_footer=footer)


def optin_summary_lines(records, names: dict[str, str] | None = None, *, limit: int = 25) -> str:
    names = names or {}
    rows = list(records)
    if not rows:
        return "Nobody is opted in to DM alerts."
    shown = []
    for item in rows[:limit]:
        user_id = str(item.get("user_id") or "")
        label = names.get(user_id) or user_id
        shown.append(f"• {label}")
    extra = len(rows) - len(shown)
    text = "\n".join(shown)
    if extra > 0:
        text += f"\n… and {extra} more"
    return text


def notice_embed(
    title: str,
    description: str,
    *,
    tone: str = "info",
    avatar_url: str | None = None,
    author: str = BROADCAST_AUTHOR,
    footer: str = BROADCAST_FOOTER,
    color: int = BROADCAST_GOLD,
) -> discord.Embed:
    colors = {
        "info": color,
        "warning": BROADCAST_AMBER,
        "error": BROADCAST_RED,
        "success": color,
    }
    embed = discord.Embed(
        title=clip_text(title or "Broadcast", 256),
        description=clip_text(description or "", 4096),
        color=colors.get(tone, color),
    )
    return _brand(embed, avatar_url, author=author, default_footer=footer)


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


def _unique_filename(filename: str, used: set[str]) -> str:
    if filename not in used:
        used.add(filename)
        return filename
    stem, ext = os.path.splitext(filename)
    number = 2
    while True:
        candidate = f"{stem}-{number}{ext}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        number += 1


async def read_attachments(attachments) -> tuple[list[FilePayload], list[str]]:
    """Return file bytes and notes for files that could not be copied.

    A file that was copied is not mentioned by name. The bytes are re-uploaded.
    """
    payloads: list[FilePayload] = []
    lines: list[str] = []
    used: set[str] = set()
    for index, attachment in enumerate(attachments or (), start=1):
        filename = _unique_filename(safe_filename(str(getattr(attachment, "filename", "") or ""), index), used)
        content_type = str(getattr(attachment, "content_type", "") or "")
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
        payloads.append(FilePayload(filename, data, content_type))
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
