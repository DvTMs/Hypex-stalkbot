from __future__ import annotations

from abc import ABC, abstractmethod

import httpx

from hypex_bot.config import Settings
from hypex_bot.models import Post
from hypex_bot.state import StateStore


class XProvider(ABC):
    """Abstract base class for fetching posts from an X account."""

    name: str

    @abstractmethod
    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        """Fetch recent posts from the user's timeline (used for initial seeding)."""

    @abstractmethod
    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        """Fetch posts created after the given cursor/timestamp."""


def create_provider(
    settings: Settings,
    state: StateStore,
    client: httpx.AsyncClient,
) -> XProvider:
    """Instantiate the configured X data provider."""
    from hypex_bot.providers.free_rss import FreeRssProvider
    from hypex_bot.providers.rss import RssProvider
    from hypex_bot.providers.twitterapi_io import TwitterApiIoProvider
    from hypex_bot.providers.x_api import OfficialXApiProvider

    if settings.x_provider == "free_rss":
        return FreeRssProvider(
            client=client,
            mirrors=settings.x_rss_mirrors,
            custom_rss_url=settings.x_rss_url,
        )
    if settings.x_provider == "twitterapi_io":
        assert settings.twitterapi_io_key is not None
        return TwitterApiIoProvider(api_key=settings.twitterapi_io_key, client=client)
    if settings.x_provider == "x_api":
        assert settings.x_bearer_token is not None
        return OfficialXApiProvider(
            bearer_token=settings.x_bearer_token,
            state=state,
            client=client,
            default_user_id=settings.x_user_id,
            configured_username=settings.x_username,
        )
    if settings.x_provider == "rss":
        assert settings.x_rss_url is not None
        return RssProvider(rss_url=settings.x_rss_url, client=client)
    raise ValueError(f"Unsupported X_PROVIDER: {settings.x_provider!r}")


__all__ = ["XProvider", "create_provider"]
