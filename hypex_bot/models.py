from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Post:
    """Normalized representation of an X (Twitter) post."""

    id: str
    url: str
    author_handle: str
    author_name: str
    author_avatar: str | None
    text: str
    created_at: datetime | None
    media_urls: tuple[str, ...] = ()
    has_video: bool = False
    is_retweet: bool = False
    is_reply: bool = False
    is_quote: bool = False
    quoted_url: str | None = None
    quoted_text: str | None = None


class ProviderError(Exception):
    """Base error raised when an X data provider fails."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class ProviderAuthError(ProviderError):
    """Raised when provider authentication fails or credentials are invalid."""


class RateLimitError(ProviderError):
    """Raised when an X data provider rate-limits requests."""

    def __init__(self, message: str, *, retry_after: float = 60.0) -> None:
        super().__init__(message, transient=True)
        self.retry_after = max(1.0, float(retry_after))
