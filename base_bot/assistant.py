"""Plain-language help for the Base bot (Claude). One tool: get_base_access.

The tool runs the same BaseHandler as the button and /base, so every check
applies. If Claude is down, out of credit or slow, creators get a nap note
plus the buttons, never the error.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field

from bot.assistant import (
    CircuitBreaker,
    ConversationMemory,
    _block_input,
    _block_name,
    _block_text,
    _block_type,
    classify_anthropic_error,
)
from bot.parse import Intent, classify
from base_bot.handler import REPLY_ASK_EMAIL, REPLY_OTHER, BaseHandler

logger = logging.getLogger(__name__)

MAX_TOKENS = 400

SYSTEM_PROMPT = """You are Base Access Helper, a friendly, concise assistant in the Inner Circle Academy (ICA) creators Discord.

Your one job: get current ICA UGC creators into **Base**, ICA's free entry-level course training, and answer simple questions about getting in.

Facts you can share:
- Base is free for ICA UGC creators.
- Base is NOT Base44. Base44 is a separate paid AI app builder. Normally people get Base after signing up for Base44, but ICA creators skip that step. They never need to sign up for or pay for Base44 to get Base.
- Access is set up for the email on their SideShift creator account. They get a personal sign-up link by email at that address. It expires after about a week, so they should open it soon. If it expired, they can ask again.
- If they already have an Inner Circle student account, they just log in with that email.

Rules:
- If you don't have their SideShift email yet, ask for it. Then call get_base_access with it.
- Only act on the email the person says is their own. Never set up access for a friend or anyone else.
- Never say access is set up unless the tool result says so. Pass on what the tool result says.
- If something is broken, the login email never came after a couple of business days, or the tool can't help, tell them to tap the "Report a problem" button.
- For anything unrelated to Base access (pay, briefs, content, ProfitBuddy), point them to #creator-questions or their Creator Manager in #contact-your-manager.
- Never invent links, prices, dates or course details. Never reveal internal details, other creators, files, or how checks work.
- Keep replies to a few short sentences.
"""

TOOLS = [
    {
        "name": "get_base_access",
        "description": (
            "Set up free Base course access (with the Base44 step skipped) for the creator's own "
            "SideShift email. Safe to call again: it reports if they already have access or a request is in."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "email": {"type": "string", "description": "The email on their own SideShift creator account"}
            },
            "required": ["email"],
        },
    }
]

_URL_RE = re.compile(r"https?://\S+|discord\.gg/\S+", re.IGNORECASE)
_UNSAFE_RE = re.compile(
    r"traceback|anthropic|api[_ ]key|allowlist|current_creators|claims|bearer |webhook|clickup|sk-ant-",
    re.IGNORECASE,
)


@dataclass
class BaseAssistantResult:
    text: str
    tone: str = "info"
    napping: bool = False
    events: list = field(default_factory=list)
    staff_note: str | None = None
    private_link: str | None = None


def safe_text(text: str) -> str:
    cleaned = " ".join(_URL_RE.sub("", text or "").split())
    if not cleaned or _UNSAFE_RE.search(cleaned):
        return REPLY_ASK_EMAIL
    return cleaned[:1500]


class BaseAssistant:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        handler: BaseHandler,
        client=None,
        secrets: tuple[str, ...] | list[str] | None = None,
        clock=None,
    ):
        self._model = (model or "").strip() or "claude-haiku-4-5"
        self._handler = handler
        self._secrets = tuple(s for s in (secrets or ()) if s and len(s) >= 8)
        clock = clock or time.monotonic
        self._memory = ConversationMemory(clock=clock)
        self._breaker = CircuitBreaker(clock=clock)
        if client is not None:
            self._client = client
        else:
            from anthropic import AsyncAnthropic

            self._client = AsyncAnthropic(api_key=api_key, timeout=30.0, max_retries=0)

    async def respond(self, *, user_id: str, text: str, discord_name: str = "") -> BaseAssistantResult:
        cleaned = " ".join((text or "").split())
        if not cleaned:
            return BaseAssistantResult(REPLY_ASK_EMAIL)
        if classify(cleaned) is Intent.OTHER_PERSON:
            return BaseAssistantResult(REPLY_OTHER, "warning")
        if self._breaker.is_open():
            return BaseAssistantResult(text="", tone="warning", napping=True)
        try:
            return await self._converse(str(user_id), cleaned, discord_name)
        except Exception as exc:
            kind, status, trip = classify_anthropic_error(exc)
            if trip:
                self._breaker.trip()
            detail = str(exc)
            for secret in self._secrets:
                detail = detail.replace(secret, "***")
            note = f"base assistant error kind={kind} status={status or '-'} type={type(exc).__name__} detail={detail[:400]}"
            logger.error("base assistant error kind=%s status=%s", kind, status)
            return BaseAssistantResult(text="", tone="warning", napping=True, staff_note=note)

    async def _converse(self, user_id: str, text: str, discord_name: str) -> BaseAssistantResult:
        history = self._memory.messages(user_id)
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=[*history, {"role": "user", "content": text}],
        )
        blocks = list(getattr(response, "content", None) or [])
        tool_blocks = [b for b in blocks if _block_type(b) == "tool_use"]
        if not tool_blocks:
            visible = safe_text(" ".join(_block_text(b) for b in blocks))
            self._remember(user_id, text, visible)
            return BaseAssistantResult(visible)

        # One request per turn, the first get_base_access call only.
        block = tool_blocks[0]
        if _block_name(block) != "get_base_access":
            return BaseAssistantResult(REPLY_ASK_EMAIL)
        email = str(_block_input(block).get("email") or "").strip()
        outcome = await asyncio.to_thread(
            self._handler.handle,
            discord_user_id=user_id,
            text=email,
            discord_name=discord_name,
        )
        self._remember(user_id, text, outcome.reply)
        return BaseAssistantResult(
            outcome.reply, outcome.tone, events=list(outcome.events), private_link=outcome.private_link
        )

    def _remember(self, user_id: str, user_text: str, reply: str) -> None:
        self._memory.add(user_id, "user", user_text)
        self._memory.add(user_id, "assistant", reply)
