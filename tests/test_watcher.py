from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from hypex_bot.config import Settings
from hypex_bot.models import Post, ProviderError, RateLimitError
from hypex_bot.providers import XProvider
from hypex_bot.state import StateStore
from hypex_bot.watcher import PostWatcher


def _make_post(
    post_id: str,
    *,
    is_reply: bool = False,
    is_retweet: bool = False,
) -> Post:
    return Post(
        id=post_id,
        url=f"https://x.com/HYPEX/status/{post_id}",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar=None,
        text=f"Post {post_id}",
        created_at=datetime(2026, 12, 15, 7, 0, tzinfo=UTC),
        is_reply=is_reply,
        is_retweet=is_retweet,
    )


class FakeProvider(XProvider):
    name = "fake"

    def __init__(self) -> None:
        self.latest_result: list[Post] = []
        self.since_result: list[Post] = []
        self.error: Exception | None = None
        self.latest_calls = 0
        self.since_calls = 0

    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        self.latest_calls += 1
        if self.error:
            raise self.error
        return list(self.latest_result)

    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        self.since_calls += 1
        if self.error:
            raise self.error
        return list(self.since_result)


def _make_settings(tmp_path: Path, max_posts: int = 5) -> Settings:
    return Settings(
        discord_token="token",
        discord_channel_id=12345,
        x_username="HYPEX",
        x_provider="twitterapi_io",
        twitterapi_io_key="key",
        max_posts_per_poll=max_posts,
        state_file=tmp_path / "state.json",
    )


async def test_first_run_seeding_emits_no_notifications(tmp_path: Path) -> None:
    now = 1765780000.0
    settings = _make_settings(tmp_path)
    state = StateStore(settings.state_file)
    provider = FakeProvider()
    provider.latest_result = [_make_post("1000"), _make_post("995")]
    watcher = PostWatcher(settings, state, provider, clock=lambda: now)

    res = await watcher.poll()
    assert res.seeded is True
    assert res.seeded_count == 2
    assert res.posts_to_send == []
    assert state.initialized is True
    assert state.last_seen_id == "1000"
    assert state.last_poll_unix == 1765780000


async def test_poll_filters_sorts_caps_and_delays_state_advance(tmp_path: Path) -> None:
    now = 1765780000.0
    settings = _make_settings(tmp_path, max_posts=2)
    state = StateStore(settings.state_file)
    state.initialized = True
    state.record_seen(["1000"])
    state.last_poll_unix = 1765779900
    state.save()

    provider = FakeProvider()
    provider.since_result = [
        _make_post("1005"),
        _make_post("1003"),
        _make_post("1004", is_reply=True),
        _make_post("1006", is_retweet=True),
        _make_post("1002"),
        _make_post("1001"),
        _make_post("999"),  # Older than last_seen_id -> ignored
        _make_post("1005"),  # Duplicate in same batch -> deduped
    ]
    watcher = PostWatcher(settings, state, provider, clock=lambda: now)

    res = await watcher.poll()
    # Eligible unseen: 1001, 1002, 1003, 1005 -> capped to newest 2 (1003, 1005)
    assert [p.id for p in res.posts_to_send] == ["1003", "1005"]
    assert [p.id for p in res.skipped_posts] == ["1001", "1002"]

    # State must NOT advance until delivery succeeds!
    assert state.last_seen_id == "1000"

    watcher.mark_delivered(res.posts_to_send[0])
    assert state.last_seen_id == "1003"

    watcher.mark_delivered(res.posts_to_send[1])
    watcher.finish_poll(res)
    assert state.last_seen_id == "1005"
    assert state.is_unseen("1001") is False
    assert state.is_unseen("1002") is False
    assert state.last_poll_unix == 1765780000


async def test_rate_limit_and_exponential_backoff(tmp_path: Path) -> None:
    current_time = 1000.0
    settings = _make_settings(tmp_path)
    state = StateStore(settings.state_file)
    state.initialized = True
    state.record_seen(["1000"])
    state.save()

    provider = FakeProvider()
    watcher = PostWatcher(settings, state, provider, clock=lambda: current_time)

    # 1. RateLimitError respects retry_after=90s
    provider.error = RateLimitError("Too many requests", retry_after=90.0)
    with pytest.raises(RateLimitError):
        await watcher.poll()
    assert watcher.consecutive_errors == 1
    assert watcher.backoff_until == 1090.0
    assert state.last_error == "Too many requests"

    # Poll during backoff skips provider call
    current_time = 1050.0
    skipped = await watcher.poll(force=False)
    assert skipped.backoff_seconds == 40.0
    assert provider.since_calls == 1

    # Forced poll bypasses backoff and hits exponential ProviderError backoff (2nd error -> 60s)
    provider.error = ProviderError("upstream 502")
    with pytest.raises(ProviderError):
        await watcher.poll(force=True)
    assert provider.since_calls == 2
    assert watcher.consecutive_errors == 2
    assert watcher.backoff_until == 1050.0 + 60.0

    # Recovery clears error and resets counter
    current_time = 1200.0
    provider.error = None
    provider.since_result = []
    ok = await watcher.poll()
    assert ok.backoff_seconds is None
    assert watcher.consecutive_errors == 0
    assert state.last_error is None
