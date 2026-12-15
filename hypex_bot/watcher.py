from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from hypex_bot.config import Settings
from hypex_bot.models import Post, ProviderError, RateLimitError
from hypex_bot.providers import XProvider
from hypex_bot.state import StateStore


@dataclass
class PollResult:
    """Outcome of a single watcher poll cycle."""

    posts_to_send: list[Post]
    skipped_posts: list[Post]
    poll_start: int
    seeded: bool = False
    seeded_count: int = 0
    backoff_seconds: float | None = None


def _sort_key(post: Post) -> tuple[int, float | int, str]:
    if post.id.isdigit():
        return (0, int(post.id), post.id)
    if post.created_at is not None:
        return (1, post.created_at.timestamp(), post.id)
    return (2, 0, post.id)


class PostWatcher:
    """Coordinates polling, seeding, deduplication, ordering, and error backoff."""

    def __init__(
        self,
        settings: Settings,
        state: StateStore,
        provider: XProvider,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings
        self.state = state
        self.provider = provider
        self._clock = clock or time.time
        self.consecutive_errors = 0
        self.backoff_until = 0.0

    async def poll(self, *, force: bool = False) -> PollResult:
        """Poll the configured X provider for unseen posts."""
        now = self._clock()
        poll_start = int(now)

        if not force and now < self.backoff_until:
            remaining = max(0.0, self.backoff_until - now)
            return PollResult(
                posts_to_send=[],
                skipped_posts=[],
                poll_start=poll_start,
                backoff_seconds=remaining,
            )

        try:
            if not self.state.initialized:
                posts = await self.provider.fetch_latest(
                    self.settings.x_username,
                    include_replies=True,
                    include_retweets=True,
                )
                self.state.record_seen([post.id for post in posts])
                self.state.initialized = True
                self.state.last_poll_unix = poll_start
                self.state.last_error = None
                self.state.save()
                self.consecutive_errors = 0
                self.backoff_until = 0.0
                return PollResult(
                    posts_to_send=[],
                    skipped_posts=[],
                    poll_start=poll_start,
                    seeded=True,
                    seeded_count=len(posts),
                )

            include_replies = self.state.effective_include_replies(
                self.settings.include_replies
            )
            include_retweets = self.state.effective_include_retweets(
                self.settings.include_retweets
            )
            raw_posts = await self.provider.fetch_since(
                self.settings.x_username,
                since_id=self.state.last_seen_id,
                since_unix=self.state.last_poll_unix,
                include_replies=include_replies,
                include_retweets=include_retweets,
            )

            seen_in_batch: set[str] = set()
            unseen: list[Post] = []
            for post in raw_posts:
                if post.id in seen_in_batch:
                    continue
                seen_in_batch.add(post.id)
                if not self.state.is_unseen(post.id):
                    continue
                if not include_replies and post.is_reply:
                    continue
                if not include_retweets and post.is_retweet:
                    continue
                unseen.append(post)

            unseen.sort(key=_sort_key)

            max_posts = self.settings.max_posts_per_poll
            if len(unseen) > max_posts:
                skipped_posts = unseen[:-max_posts]
                posts_to_send = unseen[-max_posts:]
            else:
                skipped_posts = []
                posts_to_send = unseen

            self.consecutive_errors = 0
            self.backoff_until = 0.0

            if not posts_to_send and not skipped_posts:
                self.state.last_poll_unix = poll_start
                self.state.last_error = None
                self.state.save()
            elif self.state.last_error is not None:
                self.state.last_error = None

            return PollResult(
                posts_to_send=posts_to_send,
                skipped_posts=skipped_posts,
                poll_start=poll_start,
            )

        except RateLimitError as exc:
            wait_seconds = max(exc.retry_after, 60.0)
            self.consecutive_errors += 1
            self.backoff_until = now + wait_seconds
            self.state.last_error = str(exc)
            self.state.save()
            raise
        except ProviderError as exc:
            wait_seconds = min(900.0, 30.0 * (2 ** min(self.consecutive_errors, 5)))
            self.consecutive_errors += 1
            self.backoff_until = now + wait_seconds
            self.state.last_error = str(exc)
            self.state.save()
            raise

    def mark_delivered(self, post: Post) -> None:
        """Persist a single delivered post immediately so it is never duplicated."""
        self.state.record_seen([post.id])
        self.state.save()

    def finish_poll(self, result: PollResult) -> None:
        """Finalize a poll cycle after all pending posts have been delivered."""
        if result.skipped_posts:
            self.state.record_seen([post.id for post in result.skipped_posts])
        self.state.last_poll_unix = result.poll_start
        self.state.last_error = None
        self.state.save()
