"""Plain-language ProfitBuddy help via the Anthropic Messages API.

Tools call the same handler as the slash commands. The model has no invite
tool, and remove/recreate stop at a confirmation the user has to press.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import threading
import time
from dataclasses import dataclass, field

from bot.handler import REPLY_AMBIGUOUS, REPLY_OTHER, Handler
from bot.parse import Intent, classify, extract_emails
from bot.presentation import ASK_EMAIL, NAP_TEXT, tone_for_reply

logger = logging.getLogger(__name__)

MAX_TOKENS = 400
MEMORY_TURNS = 10
MEMORY_TTL_SECONDS = 30 * 60
BREAKER_SECONDS = 10 * 60
MAX_TOOL_CALLS = 3

SYSTEM_PROMPT = """You are ProfitBuddy Access Helper, a friendly, concise support assistant for Inner Circle Academy creators who need help with their own ProfitBuddy access.

You only help with ProfitBuddy access issues and simple questions about it: missing access, an invite that never arrived, a broken account, or removing an account.

Rules:
- If you do not know the email they used for SideShift or ProfitBuddy, ask for it before using a tool.
- Only act on the email the person says is their own. Never invite, add, onboard, or change access for someone else. If they ask you to do that, refuse.
- Use check_and_fix_access for missing access, a resend, or an invite that never arrived. That tool is the only way access is sent, and only for their own current-creator email.
- Use recreate_account or remove_account only when they clearly want that. Those do not run until the user presses Confirm. Never say the account was removed or recreated unless a tool result says it finished.
- Never reveal internal details, other creators, the allowlist, file paths, tokens, or how the checks work.
- Never invent a login link or a URL.
- If their problem is something these tools can't fix (the bot or ProfitBuddy seems broken, or nothing worked), tell them to tap the "Report a problem" button so the tech team gets it.
- Keep replies to a few short sentences.
"""

TOOLS = [
    {
        "name": "check_and_fix_access",
        "description": (
            "Resend or repair ProfitBuddy access for the creator's own SideShift email. "
            "Use when they cannot log in, did not get the invite, or need access restored. "
            "Never use this for someone else."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "email": {
                    "type": "string",
                    "description": "The email on their own SideShift or ProfitBuddy account",
                }
            },
            "required": ["email"],
        },
    },
    {
        "name": "recreate_account",
        "description": (
            "Ask the user to confirm recreating their own ProfitBuddy account. "
            "Does not change anything until they press Confirm. "
            "Use only when their own account is broken and they want it rebuilt."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "email": {
                    "type": "string",
                    "description": "The email on their own SideShift or ProfitBuddy account",
                }
            },
            "required": ["email"],
        },
    },
    {
        "name": "remove_account",
        "description": (
            "Ask the user to confirm removing their own ProfitBuddy account. "
            "Does not change anything until they press Confirm. "
            "Use only when they clearly want their own account removed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "email": {
                    "type": "string",
                    "description": "The email on their own SideShift or ProfitBuddy account",
                }
            },
            "required": ["email"],
        },
    },
]

_ALLOWED_TOOLS = {tool["name"] for tool in TOOLS}
_TOOL_ACTIONS = {
    "recreate_account": "recreate",
    "remove_account": "delete",
}
_CONFIRM_COPY = {
    "recreate": (
        "I can recreate that ProfitBuddy account: remove the old one and send a new invite. "
        "Press Confirm to go ahead, or Cancel to keep it as it is. ✨"
    ),
    "delete": (
        "I can remove that ProfitBuddy account. "
        "Press Confirm to go ahead, or Cancel to keep it. "
        "If you're still a current SideShift creator, the daily sync may send a new invite the next morning."
    ),
}
_URL_RE = re.compile(r"https?://\S+|discord\.gg/\S+", re.IGNORECASE)
_UNSAFE_RE = re.compile(
    r"traceback|anthropic|api[_ ]key|x-api-key|allowlist|current_creators|bearer |"
    r"error code:|status_code|sk-ant-",
    re.IGNORECASE,
)
_BILLING_TYPES = frozenset(
    {
        "PaymentRequiredError",
        "EnforcedSpendLimitReachedError",
        "ContractSpendLimitReachedError",
        "LinkedOrganizationSpendLimitReachedError",
        "LinkedOrganizationBillingUnavailableError",
        "OrganizationOnHoldError",
    }
)
_BILLING_WORDS = ("credit", "billing", "quota", "balance", "payment", "insufficient")


@dataclass
class ToolOutcome:
    user_text: str
    events: list = field(default_factory=list)
    pending_action: str | None = None
    pending_email: str | None = None


@dataclass
class AssistantResult:
    text: str
    tone: str = "info"
    napping: bool = False
    pending_action: str | None = None
    pending_email: str | None = None
    events: list = field(default_factory=list)
    staff_note: str | None = None


class ConversationMemory:
    """Last few turns per Discord user. Dropped after a quiet half hour, and on restart."""

    def __init__(self, max_turns: int = MEMORY_TURNS, ttl_seconds: float = MEMORY_TTL_SECONDS, clock=None):
        self.max_turns = max_turns
        self.ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._items: dict[str, list[tuple[float, str, str]]] = {}

    def messages(self, user_id: str) -> list[dict[str, str]]:
        now = float(self._clock())
        with self._lock:
            kept = self._fresh(user_id, now)
            self._items[user_id] = kept
            return [{"role": role, "content": content} for _, role, content in kept]

    def add(self, user_id: str, role: str, content: str) -> None:
        text = (content or "").strip()
        if not text or role not in {"user", "assistant"}:
            return
        now = float(self._clock())
        with self._lock:
            rows = self._fresh(user_id, now)
            rows.append((now, role, text))
            self._items[user_id] = rows[-(self.max_turns * 2) :]

    def _fresh(self, user_id: str, now: float) -> list[tuple[float, str, str]]:
        rows = [
            row
            for row in self._items.get(user_id, [])
            if now - row[0] < self.ttl_seconds
        ]
        return rows[-(self.max_turns * 2) :]


class CircuitBreaker:
    """After a credit or billing failure, skip the model for a few minutes."""

    def __init__(self, cooldown_seconds: float = BREAKER_SECONDS, clock=None):
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock or time.monotonic
        self._open_until = 0.0
        self._lock = threading.Lock()

    def is_open(self) -> bool:
        with self._lock:
            return float(self._clock()) < self._open_until

    def trip(self) -> None:
        with self._lock:
            self._open_until = float(self._clock()) + self.cooldown_seconds


def classify_anthropic_error(exc: BaseException) -> tuple[str, int | None, bool]:
    """Return kind, HTTP status, and whether the circuit breaker should open.

    The returned strings are for logs only.
    """
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = None
    name = type(exc).__name__
    text = str(exc).lower()
    billing = name in _BILLING_TYPES or status == 402
    if status == 400 and any(word in text for word in _BILLING_WORDS):
        billing = True
    if billing:
        return "billing", status, True
    if name == "RateLimitError" or status == 429:
        return "rate_limit", status, False
    if name == "OverloadedError" or status == 529:
        return "overloaded", status, False
    if name in {"AuthenticationError", "PermissionDeniedError"} or status in {401, 403}:
        return "auth", status, False
    if "Timeout" in name or isinstance(exc, TimeoutError):
        return "timeout", status, False
    if "Connection" in name or isinstance(exc, ConnectionError):
        return "network", status, False
    return "other", status, False


def safe_model_text(text: str) -> str:
    """Drop links and anything that looks like an internal error before a creator sees it."""
    cleaned = _URL_RE.sub("", text or "")
    cleaned = " ".join(cleaned.split())
    if not cleaned or _UNSAFE_RE.search(cleaned):
        return ASK_EMAIL
    return cleaned[:1500]


def execute_tool(handler: Handler, name: str, arguments, user_id: str) -> ToolOutcome:
    """Run one model tool through the handler. Unknown tools never call ProfitBuddy."""
    raw = _email_argument(arguments)
    if name not in _ALLOWED_TOOLS:
        outcome = handler.handle(
            discord_user_id=str(user_id),
            text="invite my friend " + (raw or "someone"),
        )
        return ToolOutcome(user_text=outcome.reply or REPLY_OTHER, events=list(outcome.events))

    if raw and classify(raw) is Intent.OTHER_PERSON:
        outcome = handler.handle(discord_user_id=str(user_id), text=raw)
        return ToolOutcome(user_text=outcome.reply or REPLY_OTHER, events=list(outcome.events))

    if name == "check_and_fix_access":
        outcome = handler.handle(
            discord_user_id=str(user_id),
            text=raw,
            forced_action="resend",
        )
        return ToolOutcome(user_text=outcome.reply or ASK_EMAIL, events=list(outcome.events))

    action = _TOOL_ACTIONS[name]
    screened = handler.screen(
        discord_user_id=str(user_id),
        text=raw,
        forced_action=action,
    )
    if not screened.ready or not screened.email:
        return ToolOutcome(
            user_text=screened.reply or ASK_EMAIL,
            events=list(screened.events),
        )
    return ToolOutcome(
        user_text=_CONFIRM_COPY[action],
        pending_action=action,
        pending_email=screened.email,
    )


def _tool_emails(tool_blocks) -> list[str]:
    found: list[str] = []
    for block in tool_blocks:
        found.extend(extract_emails(_email_argument(_block_input(block))))
    return found


def _targets_several_creators(handler: Handler, tool_blocks) -> bool:
    """One turn may change one current creator, the same rule as a single sentence."""
    found = _tool_emails(tool_blocks)
    if len(set(found)) <= 1:
        return False
    creators = handler.distinct_creators(found)
    return creators is not None and len(creators) > 1


def _email_argument(arguments) -> str:
    if isinstance(arguments, dict):
        value = arguments.get("email", "")
    elif isinstance(arguments, str):
        value = arguments
    else:
        value = ""
    return str(value or "").strip()


def _block_type(block) -> str:
    if isinstance(block, dict):
        return str(block.get("type") or "")
    return str(getattr(block, "type", "") or "")


def _block_text(block) -> str:
    if isinstance(block, dict):
        return str(block.get("text") or "")
    return str(getattr(block, "text", "") or "")


def _block_name(block) -> str:
    if isinstance(block, dict):
        return str(block.get("name") or "")
    return str(getattr(block, "name", "") or "")


def _block_input(block):
    raw = block.get("input") if isinstance(block, dict) else getattr(block, "input", None)
    if isinstance(raw, dict):
        return raw
    if hasattr(raw, "model_dump"):
        dumped = raw.model_dump()
        if isinstance(dumped, dict):
            return dumped
    return {}


class Assistant:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        handler: Handler,
        client=None,
        secrets: tuple[str, ...] | list[str] | None = None,
        clock=None,
        max_tokens: int = MAX_TOKENS,
    ):
        self._model = (model or "").strip() or "claude-haiku-4-5"
        self._handler = handler
        self._max_tokens = max_tokens
        self._secrets = tuple(secret for secret in (secrets or ()) if secret and len(secret) >= 8)
        self._clock = clock or time.monotonic
        self._memory = ConversationMemory(clock=self._clock)
        self._breaker = CircuitBreaker(clock=self._clock)
        if client is not None:
            self._client = client
        else:
            from anthropic import AsyncAnthropic

            self._client = AsyncAnthropic(api_key=api_key, timeout=30.0, max_retries=0)

    async def respond(self, *, user_id: str, text: str) -> AssistantResult:
        cleaned = " ".join((text or "").split())
        if not cleaned:
            return AssistantResult(text=ASK_EMAIL, tone="info")
        if classify(cleaned) is Intent.OTHER_PERSON:
            outcome = await asyncio.to_thread(
                self._handler.handle,
                discord_user_id=str(user_id),
                text=cleaned,
            )
            reply = outcome.reply or REPLY_OTHER
            return AssistantResult(
                text=reply,
                tone=tone_for_reply(reply),
                events=list(outcome.events),
            )
        if self._breaker.is_open():
            logger.info("skipping assistant call; billing circuit is open")
            return self._nap()
        try:
            return await self._converse(str(user_id), cleaned)
        except Exception as exc:
            return self._fail(exc)

    async def _converse(self, user_id: str, text: str) -> AssistantResult:
        history = self._memory.messages(user_id)
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=[*history, {"role": "user", "content": text}],
        )
        blocks = list(getattr(response, "content", None) or [])
        tool_blocks = [block for block in blocks if _block_type(block) == "tool_use"][:MAX_TOOL_CALLS]
        if _targets_several_creators(self._handler, tool_blocks):
            outcome = await asyncio.to_thread(
                self._handler.handle,
                discord_user_id=user_id,
                text=" ".join(_tool_emails(tool_blocks)),
                forced_action="resend",
            )
            reply = outcome.reply or REPLY_AMBIGUOUS
            self._remember(user_id, text, reply)
            return AssistantResult(text=reply, tone="warning", events=list(outcome.events))
        if not tool_blocks:
            visible = safe_model_text(" ".join(_block_text(block) for block in blocks))
            self._remember(user_id, text, visible)
            return AssistantResult(text=visible, tone="info")

        pieces: list[str] = []
        events: list = []
        pending_action = None
        pending_email = None
        for block in tool_blocks:
            outcome = await asyncio.to_thread(
                execute_tool,
                self._handler,
                _block_name(block),
                _block_input(block),
                user_id,
            )
            events.extend(outcome.events)
            if outcome.user_text:
                pieces.append(outcome.user_text)
            if outcome.pending_action and outcome.pending_email:
                pending_action = outcome.pending_action
                pending_email = outcome.pending_email
        visible = "\n\n".join(pieces).strip() or ASK_EMAIL
        self._remember(user_id, text, visible)
        tone = "warning" if pending_action else tone_for_reply(visible)
        return AssistantResult(
            text=visible,
            tone=tone,
            pending_action=pending_action,
            pending_email=pending_email,
            events=events,
        )

    def _remember(self, user_id: str, user_text: str, assistant_text: str) -> None:
        self._memory.add(user_id, "user", user_text)
        self._memory.add(user_id, "assistant", assistant_text)

    def _nap(self) -> AssistantResult:
        return AssistantResult(text=NAP_TEXT, tone="warning", napping=True)

    def _fail(self, exc: BaseException) -> AssistantResult:
        kind, status, trip = classify_anthropic_error(exc)
        if trip:
            self._breaker.trip()
            logger.error(
                "anthropic billing error; skipping assistant calls for %s seconds",
                int(self._breaker.cooldown_seconds),
            )
        status_text = "-" if status is None else str(status)
        detail = self._redact(str(exc)).replace("\n", " ")[:500]
        note = (
            f"assistant error kind={kind} status={status_text} "
            f"type={type(exc).__name__} detail={detail}"
        )
        logger.exception("assistant error kind=%s status=%s", kind, status_text)
        print(note, file=sys.stdout, flush=True)
        return AssistantResult(text=NAP_TEXT, tone="warning", napping=True, staff_note=note)

    def _redact(self, text: str) -> str:
        redacted = text
        for secret in self._secrets:
            redacted = redacted.replace(secret, "***")
        return redacted
