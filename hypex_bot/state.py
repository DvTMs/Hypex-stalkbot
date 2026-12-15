from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class StateData:
    """Serializable bot state persisted between restarts."""

    initialized: bool = False
    last_seen_id: str | None = None
    seen_ids: list[str] = field(default_factory=list)
    last_poll_unix: int | None = None
    cached_user_ids: dict[str, str] = field(default_factory=dict)
    channel_id: int | None = None
    paused: bool = False
    include_replies: bool | None = None
    include_retweets: bool | None = None
    ping_target: str | None = None
    last_error: str | None = None


class StateStore:
    """Atomic JSON-backed state store for deduplication and runtime settings."""

    def __init__(self, path: Path | str, max_seen_ids: int = 500) -> None:
        self.path = Path(path)
        self.max_seen_ids = max(1, max_seen_ids)
        self.data = StateData()
        self.load()

    @property
    def initialized(self) -> bool:
        return self.data.initialized

    @initialized.setter
    def initialized(self, value: bool) -> None:
        self.data.initialized = value

    @property
    def last_seen_id(self) -> str | None:
        return self.data.last_seen_id

    @last_seen_id.setter
    def last_seen_id(self, value: str | None) -> None:
        self.data.last_seen_id = value

    @property
    def seen_ids(self) -> list[str]:
        return self.data.seen_ids

    @property
    def last_poll_unix(self) -> int | None:
        return self.data.last_poll_unix

    @last_poll_unix.setter
    def last_poll_unix(self, value: int | None) -> None:
        self.data.last_poll_unix = value

    @property
    def cached_user_ids(self) -> dict[str, str]:
        return self.data.cached_user_ids

    @property
    def channel_id(self) -> int | None:
        return self.data.channel_id

    @channel_id.setter
    def channel_id(self, value: int | None) -> None:
        self.data.channel_id = value

    @property
    def paused(self) -> bool:
        return self.data.paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self.data.paused = value

    @property
    def include_replies(self) -> bool | None:
        return self.data.include_replies

    @include_replies.setter
    def include_replies(self, value: bool | None) -> None:
        self.data.include_replies = value

    @property
    def include_retweets(self) -> bool | None:
        return self.data.include_retweets

    @include_retweets.setter
    def include_retweets(self, value: bool | None) -> None:
        self.data.include_retweets = value

    @property
    def ping_target(self) -> str | None:
        return self.data.ping_target

    @ping_target.setter
    def ping_target(self, value: str | None) -> None:
        self.data.ping_target = value

    @property
    def last_error(self) -> str | None:
        return self.data.last_error

    @last_error.setter
    def last_error(self, value: str | None) -> None:
        self.data.last_error = value

    def load(self) -> None:
        """Load state from disk, recovering gracefully if missing or corrupt."""
        if not self.path.exists():
            self.data = StateData()
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load state file %s (%s); starting fresh", self.path, exc)
            self.data = StateData()
            return

        if not isinstance(raw, dict):
            logger.warning(
                "State file %s does not contain a JSON object; starting fresh",
                self.path,
            )
            self.data = StateData()
            return

        seen_raw = raw.get("seen_ids")
        seen_ids = [str(item) for item in seen_raw] if isinstance(seen_raw, list) else []
        if len(seen_ids) > self.max_seen_ids:
            seen_ids = seen_ids[-self.max_seen_ids :]

        cached_raw = raw.get("cached_user_ids")
        cached_user_ids: dict[str, str] = {}
        if isinstance(cached_raw, dict):
            cached_user_ids = {str(k).lower(): str(v) for k, v in cached_raw.items() if v}

        self.data = StateData(
            initialized=bool(raw.get("initialized", False)),
            last_seen_id=_as_optional_str(raw.get("last_seen_id")),
            seen_ids=seen_ids,
            last_poll_unix=_as_optional_int(raw.get("last_poll_unix")),
            cached_user_ids=cached_user_ids,
            channel_id=_as_optional_int(raw.get("channel_id")),
            paused=bool(raw.get("paused", False)),
            include_replies=_as_optional_bool(raw.get("include_replies")),
            include_retweets=_as_optional_bool(raw.get("include_retweets")),
            ping_target=_as_optional_str(raw.get("ping_target")),
            last_error=_as_optional_str(raw.get("last_error")),
        )

    def save(self) -> None:
        """Atomically persist state to disk."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "initialized": self.data.initialized,
            "last_seen_id": self.data.last_seen_id,
            "seen_ids": self.data.seen_ids[-self.max_seen_ids :],
            "last_poll_unix": self.data.last_poll_unix,
            "cached_user_ids": self.data.cached_user_ids,
            "channel_id": self.data.channel_id,
            "paused": self.data.paused,
            "include_replies": self.data.include_replies,
            "include_retweets": self.data.include_retweets,
            "ping_target": self.data.ping_target,
            "last_error": self.data.last_error,
        }

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                json.dump(payload, tmp, indent=2)
                tmp.write("\n")
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise

    def is_unseen(self, post_id: str) -> bool:
        """Return True if post_id has not been seen and is newer than numeric last_seen_id."""
        if not post_id:
            return False
        if post_id in self.data.seen_ids:
            return False
        last = self.data.last_seen_id
        if last is not None and post_id.isdigit() and last.isdigit():
            return int(post_id) > int(last)
        return True

    def record_seen(self, post_ids: Iterable[str]) -> None:
        """Record post IDs as seen and advance numeric last_seen_id monotonically."""
        existing = set(self.data.seen_ids)
        new_ids: list[str] = []
        for raw_id in post_ids:
            pid = str(raw_id).strip()
            if not pid or pid in existing:
                continue
            existing.add(pid)
            self.data.seen_ids.append(pid)
            new_ids.append(pid)

        if len(self.data.seen_ids) > self.max_seen_ids:
            self.data.seen_ids = self.data.seen_ids[-self.max_seen_ids :]

        numeric_candidates: list[int] = []
        if self.data.last_seen_id and self.data.last_seen_id.isdigit():
            numeric_candidates.append(int(self.data.last_seen_id))
        for pid in new_ids:
            if pid.isdigit():
                numeric_candidates.append(int(pid))

        if numeric_candidates:
            self.data.last_seen_id = str(max(numeric_candidates))
        elif new_ids and self.data.last_seen_id is None:
            self.data.last_seen_id = new_ids[-1]

    def get_cached_user_id(self, username: str) -> str | None:
        return self.data.cached_user_ids.get(username.strip().lstrip("@").lower())

    def set_cached_user_id(self, username: str, user_id: str) -> None:
        self.data.cached_user_ids[username.strip().lstrip("@").lower()] = str(user_id)

    def effective_channel_id(self, default: int | None) -> int | None:
        return self.data.channel_id if self.data.channel_id is not None else default

    def effective_include_replies(self, default: bool) -> bool:
        return self.data.include_replies if self.data.include_replies is not None else default

    def effective_include_retweets(self, default: bool) -> bool:
        return self.data.include_retweets if self.data.include_retweets is not None else default

    def effective_ping_target(self, default: str) -> str:
        return self.data.ping_target if self.data.ping_target is not None else default


def _as_optional_str(val: Any) -> str | None:
    if val is None:
        return None
    return str(val)


def _as_optional_int(val: Any) -> int | None:
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _as_optional_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    return None
