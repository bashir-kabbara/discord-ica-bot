"""Pending broadcast previews and the JSONL broadcast log.

A preview is claimed on disk before any DM goes out. A second Send sees
status "sending" or "sent" and does not deliver again. A restart turns an
in-flight send into "interrupted" instead of resuming it.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading

from bot.audit import utc_now
from bot.broadcast import record_blocks

logger = logging.getLogger(__name__)


def atomic_write(path: str, text: str) -> None:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    folder = directory or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp-broadcast-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class BroadcastLog:
    def __init__(self, path: str, secrets: tuple[str, ...] | list[str] | None = None):
        self.path = path
        self._secrets = tuple(secret for secret in (secrets or ()) if secret and len(secret) >= 8)
        self._lock = threading.Lock()
        self._blocked: set[str] = set()
        self._load_blocked()

    def blocks(self, message_id) -> bool:
        with self._lock:
            return str(message_id) in self._blocked

    def write(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        for secret in self._secrets:
            line = line.replace(secret, "***")
        directory = os.path.dirname(self.path)
        with self._lock:
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            if record_blocks(record):
                message_id = str(record.get("message_id") or "")
                if message_id:
                    self._blocked.add(message_id)

    def _load_blocked(self) -> None:
        try:
            handle = open(self.path, encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError:
            logger.error("broadcast log at %s is unreadable", self.path)
            return
        with handle:
            for raw in handle:
                line = raw.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict) and record_blocks(record):
                    message_id = str(record.get("message_id") or "")
                    if message_id:
                        self._blocked.add(message_id)


class PendingBroadcasts:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._load()

    def get(self, message_id) -> dict | None:
        with self._lock:
            item = self._items.get(str(message_id))
            return dict(item) if item is not None else None

    def blocks(self, message_id) -> bool:
        return self.get(message_id) is not None

    def create(self, *, message_id: str, channel_id: str, guild_id: str, poster_id: str) -> bool:
        key = str(message_id)
        with self._lock:
            if key in self._items:
                return False
            self._items[key] = {
                "message_id": key,
                "channel_id": str(channel_id),
                "guild_id": str(guild_id),
                "poster_id": str(poster_id),
                "status": "pending",
                "created_at": utc_now(),
                "preview_message_id": None,
                "preview_channel_id": None,
                "show_recipients": False,
            }
            self._flush_locked()
            return True

    def set_show_recipients(self, message_id: str, visible: bool) -> bool:
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None or item.get("status") != "pending":
                return False
            item["show_recipients"] = bool(visible)
            self._flush_locked()
            return True

    def attach_preview(self, message_id: str, *, preview_message_id: str, preview_channel_id: str) -> None:
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None or item.get("status") != "pending":
                return
            item["preview_message_id"] = str(preview_message_id) if preview_message_id else None
            item["preview_channel_id"] = str(preview_channel_id) if preview_channel_id else None
            self._flush_locked()

    def claim_send(self, message_id: str, poster_id: str) -> str:
        """Move pending -> sending on disk. Only one caller gets 'ok'."""
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None:
                return "missing"
            if str(item.get("poster_id")) != str(poster_id):
                return "wrong_user"
            status = item.get("status")
            if status == "cancelled":
                return "cancelled"
            if status != "pending":
                return "already"
            item["status"] = "sending"
            self._flush_locked()
            return "ok"

    def cancel(self, message_id: str, poster_id: str) -> str:
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None:
                return "missing"
            if str(item.get("poster_id")) != str(poster_id):
                return "wrong_user"
            status = item.get("status")
            if status == "cancelled":
                return "cancelled"
            if status != "pending":
                return "already"
            item["status"] = "cancelled"
            self._flush_locked()
            return "ok"

    def mark(self, message_id: str, status: str) -> None:
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None:
                return
            item["status"] = status
            self._flush_locked()

    def revert_to_pending(self, message_id: str) -> None:
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None or item.get("status") != "sending":
                return
            item["status"] = "pending"
            self._flush_locked()

    def seal(self, message_id: str) -> None:
        """A log entry already blocks this message. Close a leftover pending row."""
        with self._lock:
            item = self._items.get(str(message_id))
            if item is None or item.get("status") not in {"pending", "sending"}:
                return
            item["status"] = "sent"
            self._flush_locked()

    def recover_on_startup(self) -> list[dict]:
        """Do not resume a send that was in flight. Drop previews that never went out."""
        changed: list[dict] = []
        with self._lock:
            for item in self._items.values():
                status = item.get("status")
                if status == "sending":
                    item["status"] = "interrupted"
                    item["reason"] = "restarted while sending; not resumed"
                    changed.append(dict(item))
                elif status == "pending" and not item.get("preview_message_id"):
                    item["status"] = "cancelled"
                    item["reason"] = "preview was not delivered before restart"
                    changed.append(dict(item))
            if changed:
                self._flush_locked()
        return changed

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            self._items = {}
            return
        except (OSError, json.JSONDecodeError):
            logger.error("broadcast pending store at %s is unreadable; not resuming previews", self.path)
            self._items = {}
            return
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, dict):
            logger.error("broadcast pending store at %s has no items; not resuming previews", self.path)
            self._items = {}
            return
        cleaned: dict[str, dict] = {}
        for item in items.values():
            if not isinstance(item, dict) or not item.get("message_id"):
                continue
            cleaned[str(item["message_id"])] = dict(item)
        self._items = cleaned

    def _flush_locked(self) -> None:
        payload = {"version": 1, "items": self._items}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        atomic_write(self.path, text)
