from __future__ import annotations

import logging
import random
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from hypex_bot.models import Post, ProviderError
from hypex_bot.providers import XProvider
from hypex_bot.providers.rss import _parse_feed_items

logger = logging.getLogger(__name__)

_TIER1_MIRRORS: tuple[str, ...] = (
    "https://xcopy.uk",
    "https://nitter.netbub.com",
    "https://nitter.mizuki.st",
    "https://nitter.mie.foundation",
)
_TIER2_MIRRORS: tuple[str, ...] = (
    "https://teapawt.org",
    "https://teapaw.org",
    "https://teapawt.net",
    "https://nitter.cf",
    "https://nitter.gq",
    "https://xitter.gq",
    "https://xitter.cf",
)
DEFAULT_FREE_RSS_MIRRORS: tuple[str, ...] = _TIER1_MIRRORS + _TIER2_MIRRORS
_FXTWITTER_API_BASE = "https://api.fxtwitter.com"
_MIRROR_STATUS_URL = "https://status.d420.net/"
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}
_ORIGIN_RE = re.compile(r"https://[a-zA-Z0-9.-]+")
_EXCLUDED_DISCOVER_HOSTS = frozenset(
    {
        "status.d420.net",
        "d420.net",
        "github.com",
        "x.com",
        "twitter.com",
        "w3.org",
        "schema.org",
    }
)


def _newest_sort_key(post: Post) -> tuple[int, float | int, str]:
    if post.id.isdigit():
        return (1, int(post.id), post.id)
    if post.created_at is not None:
        return (0, post.created_at.timestamp(), post.id)
    return (0, 0, post.id)


def _filter_posts(
    posts: list[Post],
    *,
    include_replies: bool,
    include_retweets: bool,
) -> list[Post]:
    return [
        post
        for post in posts
        if (include_replies or not post.is_reply) and (include_retweets or not post.is_retweet)
    ]


class FreeRssProvider(XProvider):
    """Keyless multi-mirror X RSS provider with optional FxTwitter post enrichment."""

    name = "free_rss"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        mirrors: tuple[str, ...] = (),
        custom_rss_url: str | None = None,
        enrich_with_fxtwitter: bool = True,
        discover_mirrors: bool = True,
        shuffle_mirrors: bool = True,
        fxtwitter_base_url: str = _FXTWITTER_API_BASE,
        status_url: str = _MIRROR_STATUS_URL,
        per_mirror_timeout: float = 10.0,
        max_enrich: int = 8,
    ) -> None:
        self.client = client
        self.mirrors = tuple(m.strip() for m in mirrors if m.strip())
        self.custom_rss_url = custom_rss_url.strip() if custom_rss_url else None
        self.enrich_with_fxtwitter = enrich_with_fxtwitter
        self.discover_mirrors = discover_mirrors
        self.shuffle_mirrors = shuffle_mirrors
        self.fxtwitter_base_url = fxtwitter_base_url.rstrip("/")
        self.status_url = status_url
        self.per_mirror_timeout = per_mirror_timeout
        self.max_enrich = max(0, max_enrich)

    def _build_feed_urls(self, username: str) -> list[str]:
        candidates: list[str] = []
        if self.custom_rss_url:
            candidates.append(self.custom_rss_url)

        if self.mirrors:
            for entry in self.mirrors:
                parsed = urlsplit(entry)
                if "/rss" in entry.lower() or parsed.path.strip("/"):
                    candidates.append(entry)
                else:
                    candidates.append(f"{entry.rstrip('/')}/{username}/rss")
        else:
            tier1 = list(_TIER1_MIRRORS)
            tier2 = list(_TIER2_MIRRORS)
            if self.shuffle_mirrors:
                random.shuffle(tier1)
                random.shuffle(tier2)
            for base in tier1 + tier2:
                candidates.append(f"{base.rstrip('/')}/{username}/rss")

        deduped: list[str] = []
        seen: set[str] = set()
        for url in candidates:
            key = url.rstrip("/")
            if key and key not in seen:
                seen.add(key)
                deduped.append(url)
        return deduped

    async def _try_fetch_feed(self, url: str, username: str) -> list[Post] | None:
        try:
            response = await self.client.get(
                url,
                headers=_BROWSER_HEADERS,
                follow_redirects=True,
                timeout=self.per_mirror_timeout,
            )
        except httpx.HTTPError as exc:
            logger.debug("Free RSS mirror %s failed: %s", url, type(exc).__name__)
            return None

        if response.status_code != 200:
            logger.debug("Free RSS mirror %s returned HTTP %s", url, response.status_code)
            return None

        head = response.text.lstrip()[:300].lower()
        if not head or head.startswith("<!doctype html") or head.startswith("<html"):
            logger.debug("Free RSS mirror %s returned HTML/empty body", url)
            return None

        try:
            posts = _parse_feed_items(response.text, username)
        except ProviderError as exc:
            logger.debug("Free RSS mirror %s XML parse error: %s", url, exc)
            return None

        return posts if posts else None

    async def _discover_extra_mirrors(self) -> list[str]:
        try:
            response = await self.client.get(
                self.status_url,
                headers=_BROWSER_HEADERS,
                follow_redirects=True,
                timeout=8.0,
            )
            if response.status_code != 200:
                return []
        except httpx.HTTPError:
            return []

        discovered: list[str] = []
        seen: set[str] = set()
        for match in _ORIGIN_RE.findall(response.text):
            origin = match.rstrip(".").lower()
            host = (urlsplit(origin).hostname or "").lower()
            if not host or "." not in host:
                continue
            if host in _EXCLUDED_DISCOVER_HOSTS or host.removeprefix("www.") in (
                _EXCLUDED_DISCOVER_HOSTS
            ):
                continue
            if origin not in seen:
                seen.add(origin)
                discovered.append(origin)
            if len(discovered) >= 6:
                break
        return discovered

    async def _fetch_from_mirrors(self, username: str) -> list[Post]:
        clean = username.strip().lstrip("@")
        tried_urls: set[str] = set()
        tried_count = 0

        for url in self._build_feed_urls(clean):
            key = url.rstrip("/")
            tried_urls.add(key)
            tried_count += 1
            posts = await self._try_fetch_feed(url, clean)
            if posts:
                logger.info("Fetched %d post(s) for @%s from %s", len(posts), clean, url)
                return posts

        if self.discover_mirrors:
            for origin in await self._discover_extra_mirrors():
                url = f"{origin.rstrip('/')}/{clean}/rss"
                key = url.rstrip("/")
                if key in tried_urls:
                    continue
                tried_urls.add(key)
                tried_count += 1
                posts = await self._try_fetch_feed(url, clean)
                if posts:
                    logger.info(
                        "Fetched %d post(s) for @%s from discovered mirror %s",
                        len(posts),
                        clean,
                        url,
                    )
                    return posts

        raise ProviderError(
            f"All free RSS mirrors failed for @{clean} ({tried_count} tried)",
            transient=True,
        )

    async def _enrich_post(self, post: Post) -> Post:
        if not self.enrich_with_fxtwitter or not post.id.isdigit():
            return post

        try:
            url = f"{self.fxtwitter_base_url}/{post.author_handle}/status/{post.id}"
            response = await self.client.get(
                url,
                headers={"User-Agent": "HypexStalkbot/1.0"},
                timeout=8.0,
            )
            if response.status_code != 200:
                return post
            payload = response.json()
            if not isinstance(payload, dict):
                return post
            tweet = payload.get("tweet")
            if not isinstance(tweet, dict):
                return post

            raw_text = tweet.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() else post.text

            author = tweet.get("author") if isinstance(tweet.get("author"), dict) else {}
            handle = str(author.get("screen_name") or post.author_handle).strip().lstrip("@")
            name = str(author.get("name") or post.author_name).strip()
            avatar_raw = author.get("avatar_url")
            avatar = (
                str(avatar_raw)
                if isinstance(avatar_raw, str) and avatar_raw
                else post.author_avatar
            )
            post_url = str(tweet.get("url") or post.url)

            created_at = post.created_at
            raw_ts = tweet.get("created_timestamp")
            if isinstance(raw_ts, int | float) and not isinstance(raw_ts, bool):
                created_at = datetime.fromtimestamp(int(raw_ts), tz=UTC)

            media = tweet.get("media") if isinstance(tweet.get("media"), dict) else {}
            photos_raw = media.get("photos") if isinstance(media.get("photos"), list) else []
            all_raw = media.get("all") if isinstance(media.get("all"), list) else []
            source_items = photos_raw or all_raw

            media_urls: list[str] = []
            seen_media: set[str] = set()
            for item in source_items:
                if not isinstance(item, dict):
                    continue
                if str(item.get("type") or "").lower() != "photo":
                    continue
                murl = item.get("url")
                if isinstance(murl, str) and murl and murl not in seen_media:
                    seen_media.add(murl)
                    media_urls.append(murl)

            resolved_media = tuple(media_urls) if media_urls else post.media_urls
            videos_raw = media.get("videos") if isinstance(media.get("videos"), list) else []
            has_video = (
                bool(videos_raw)
                or any(
                    isinstance(item, dict)
                    and str(item.get("type") or "").lower() in {"video", "gif", "animated_gif"}
                    for item in all_raw
                )
                or post.has_video
            )

            quote = tweet.get("quote") if isinstance(tweet.get("quote"), dict) else None
            is_quote = quote is not None or post.is_quote
            quoted_url = post.quoted_url
            quoted_text = post.quoted_text
            if quote is not None:
                q_url = str(quote.get("url") or "").strip()
                if not q_url:
                    q_id = str(quote.get("id") or "").strip()
                    q_author = quote.get("author") if isinstance(quote.get("author"), dict) else {}
                    q_handle = str(q_author.get("screen_name") or "i").strip().lstrip("@")
                    if q_id:
                        q_url = f"https://x.com/{q_handle}/status/{q_id}"
                quoted_url = q_url or post.quoted_url
                q_text_raw = quote.get("text")
                q_text = q_text_raw.strip() if isinstance(q_text_raw, str) else ""
                quoted_text = q_text or post.quoted_text

            is_reply = (
                bool(tweet.get("replying_to_status"))
                if "replying_to_status" in tweet
                else post.is_reply
            )
            is_retweet = bool(tweet.get("reposted_by")) or post.is_retweet

            return Post(
                id=post.id,
                url=post_url,
                author_handle=handle,
                author_name=name,
                author_avatar=avatar,
                text=text,
                created_at=created_at,
                media_urls=resolved_media,
                has_video=has_video,
                is_retweet=is_retweet,
                is_reply=is_reply,
                is_quote=is_quote,
                quoted_url=quoted_url,
                quoted_text=quoted_text,
            )
        except Exception:
            return post

    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        posts = await self._fetch_from_mirrors(username)
        filtered = _filter_posts(
            posts,
            include_replies=include_replies,
            include_retweets=include_retweets,
        )
        if filtered and self.enrich_with_fxtwitter:
            newest_idx = max(range(len(filtered)), key=lambda i: _newest_sort_key(filtered[i]))
            filtered[newest_idx] = await self._enrich_post(filtered[newest_idx])
        return filtered

    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        posts = await self._fetch_from_mirrors(username)
        filtered = _filter_posts(
            posts,
            include_replies=include_replies,
            include_retweets=include_retweets,
        )
        if (
            self.enrich_with_fxtwitter
            and self.max_enrich > 0
            and since_id is not None
            and since_id.isdigit()
        ):
            since_int = int(since_id)
            candidate_indices = [
                idx
                for idx, post in enumerate(filtered)
                if post.id.isdigit() and int(post.id) > since_int
            ]
            candidate_indices.sort(key=lambda i: int(filtered[i].id), reverse=True)
            for idx in candidate_indices[: self.max_enrich]:
                filtered[idx] = await self._enrich_post(filtered[idx])
        return filtered
