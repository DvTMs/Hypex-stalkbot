from __future__ import annotations

import asyncio
import html
import random
from datetime import UTC, datetime
from typing import Any

import httpx

from hypex_bot.models import Post, ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers import XProvider

_BASE_URL = "https://api.twitterapi.io"
_RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504})


def _format_http_error(exc: httpx.HTTPError) -> str:
    detail = str(exc).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


def _parse_created_at(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _parse_retry_after_header(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(1.0, float(raw.strip()))
    except ValueError:
        return None


def _parse_retry_after(headers: httpx.Headers, default: float = 60.0) -> float:
    parsed = _parse_retry_after_header(headers)
    return parsed if parsed is not None else default


def _extract_media(raw: dict[str, Any]) -> tuple[tuple[str, ...], bool]:
    ext = raw.get("extendedEntities")
    media_items = ext.get("media") if isinstance(ext, dict) else None
    if not isinstance(media_items, list):
        alt = raw.get("media")
        media_items = alt if isinstance(alt, list) else []

    urls: list[str] = []
    seen: set[str] = set()
    has_video = False

    for item in media_items:
        if not isinstance(item, dict):
            continue
        mtype = str(item.get("type") or "").lower()
        if mtype in {"video", "animated_gif"}:
            has_video = True
        candidate = (
            item.get("media_url_https")
            or item.get("media_url")
            or item.get("preview_image_url")
            or item.get("url")
        )
        if isinstance(candidate, str) and candidate and candidate not in seen:
            seen.add(candidate)
            urls.append(candidate)

    return tuple(urls), has_video


def _clean_tweet_text(raw_text: str, raw: dict[str, Any]) -> str:
    text = raw_text
    entities = raw.get("entities") if isinstance(raw.get("entities"), dict) else {}

    media_short_urls: set[str] = set()
    ext = raw.get("extendedEntities")
    media_sources: list[Any] = []
    if isinstance(ext, dict) and isinstance(ext.get("media"), list):
        media_sources.extend(ext["media"])
    if isinstance(raw.get("media"), list):
        media_sources.extend(raw["media"])
    if isinstance(entities.get("media"), list):
        media_sources.extend(entities["media"])
    for item in media_sources:
        if isinstance(item, dict):
            murl = item.get("url")
            if isinstance(murl, str) and murl:
                media_short_urls.add(murl)

    url_entities = entities.get("urls")
    if isinstance(url_entities, list):
        for url_obj in url_entities:
            if not isinstance(url_obj, dict):
                continue
            short_url = url_obj.get("url")
            expanded_url = url_obj.get("expanded_url")
            if (
                isinstance(short_url, str)
                and short_url
                and short_url not in media_short_urls
                and isinstance(expanded_url, str)
                and expanded_url
            ):
                text = text.replace(short_url, expanded_url)

    for murl in media_short_urls:
        text = text.replace(murl, "")

    text = html.unescape(text)
    lines = [line.rstrip() for line in text.splitlines()]
    cleaned = "\n".join(lines).strip()
    while "\n\n\n" in cleaned:
        cleaned = cleaned.replace("\n\n\n", "\n\n")
    return cleaned


def _parse_tweet(raw: dict[str, Any], fallback_username: str) -> Post | None:
    post_id = str(raw.get("id") or "").strip()
    if not post_id:
        return None

    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    handle = str(author.get("userName") or fallback_username).strip().lstrip("@")
    name = str(author.get("name") or handle).strip()
    avatar_raw = author.get("profilePicture")
    avatar = str(avatar_raw) if isinstance(avatar_raw, str) and avatar_raw else None

    url_raw = raw.get("url")
    url = (
        str(url_raw)
        if isinstance(url_raw, str) and url_raw
        else f"https://x.com/{handle}/status/{post_id}"
    )

    retweeted = (
        raw.get("retweeted_tweet")
        if isinstance(raw.get("retweeted_tweet"), dict)
        else None
    )
    raw_text = str(raw.get("text") or "")
    is_retweet = retweeted is not None or raw_text.startswith("RT @")

    if retweeted is not None:
        rt_text = _clean_tweet_text(str(retweeted.get("text") or raw_text), retweeted)
        rt_author = (
            retweeted.get("author")
            if isinstance(retweeted.get("author"), dict)
            else {}
        )
        rt_handle = str(rt_author.get("userName") or "").strip().lstrip("@")
        text = f"RT @{rt_handle}: {rt_text}" if rt_handle else rt_text
    else:
        text = _clean_tweet_text(raw_text, raw)

    is_reply = bool(raw.get("isReply") or raw.get("inReplyToId"))

    quoted = raw.get("quoted_tweet") if isinstance(raw.get("quoted_tweet"), dict) else None
    is_quote = quoted is not None
    quoted_url: str | None = None
    quoted_text: str | None = None
    if quoted is not None:
        q_url = quoted.get("url")
        if isinstance(q_url, str) and q_url:
            quoted_url = q_url
        else:
            q_id = str(quoted.get("id") or "").strip()
            q_author = quoted.get("author") if isinstance(quoted.get("author"), dict) else {}
            q_handle = str(q_author.get("userName") or "i").strip().lstrip("@")
            if q_id:
                quoted_url = f"https://x.com/{q_handle}/status/{q_id}"
        q_cleaned = _clean_tweet_text(str(quoted.get("text") or ""), quoted)
        if q_cleaned:
            quoted_text = q_cleaned

    media_urls, has_video = _extract_media(raw)
    if not media_urls and not has_video and retweeted is not None:
        media_urls, has_video = _extract_media(retweeted)

    return Post(
        id=post_id,
        url=url,
        author_handle=handle,
        author_name=name,
        author_avatar=avatar,
        text=text,
        created_at=_parse_created_at(raw.get("createdAt")),
        media_urls=media_urls,
        has_video=has_video,
        is_retweet=is_retweet,
        is_reply=is_reply,
        is_quote=is_quote,
        quoted_url=quoted_url,
        quoted_text=quoted_text,
    )


class TwitterApiIoProvider(XProvider):
    """X data provider powered by TwitterAPI.io REST endpoints."""

    name = "twitterapi_io"

    def __init__(
        self,
        *,
        api_key: str,
        client: httpx.AsyncClient,
        base_url: str = _BASE_URL,
        max_retries: int = 3,
        retry_base_delay: float = 2.0,
        rate_limit_retry_delay: float = 6.0,
    ) -> None:
        self.api_key = api_key
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(0, max_retries)
        self.retry_base_delay = max(0.0, retry_base_delay)
        self.rate_limit_retry_delay = max(0.0, rate_limit_retry_delay)

    async def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        response: httpx.Response | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.get(
                    url,
                    params=params,
                    headers={"X-API-Key": self.api_key},
                )
            except httpx.HTTPError as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(self.retry_base_delay * (2**attempt))
                    continue
                raise ProviderError(
                    f"TwitterAPI.io network error: {_format_http_error(exc)}",
                    transient=True,
                ) from exc

            if response.status_code == 429:
                header_wait = _parse_retry_after_header(response.headers)
                if attempt < self.max_retries and (header_wait is None or header_wait <= 30.0):
                    if self.rate_limit_retry_delay == 0.0:
                        sleep_for = 0.0
                    elif header_wait is not None:
                        sleep_for = header_wait
                    else:
                        sleep_for = (
                            self.rate_limit_retry_delay * (attempt + 1)
                            + random.uniform(0.0, 1.5)
                        )
                    await asyncio.sleep(sleep_for)
                    continue
                retry_after = header_wait if header_wait is not None else 60.0
                detail = response.text[:200].strip()
                suffix = f": {detail}" if detail else ""
                raise RateLimitError(
                    (
                        "TwitterAPI.io rate limit hit "
                        f"(HTTP 429, retry in {retry_after:.0f}s){suffix}"
                    ),
                    retry_after=retry_after,
                )
            if response.status_code in {401, 403}:
                raise ProviderAuthError(
                    f"TwitterAPI.io authentication failed (HTTP {response.status_code})"
                )
            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt < self.max_retries:
                    await asyncio.sleep(self.retry_base_delay * (2**attempt))
                    continue
                raise ProviderError(
                    f"TwitterAPI.io HTTP {response.status_code}: {response.text[:300]}",
                    transient=True,
                )
            if response.status_code >= 400:
                raise ProviderError(
                    f"TwitterAPI.io HTTP {response.status_code}: {response.text[:300]}",
                    transient=False,
                )
            break

        assert response is not None

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(f"TwitterAPI.io returned invalid JSON: {exc}") from exc

        if not isinstance(payload, dict):
            raise ProviderError("TwitterAPI.io returned unexpected non-object JSON payload")

        if payload.get("status") == "error":
            msg = payload.get("msg") or payload.get("message") or "Unknown API error"
            raise ProviderError(f"TwitterAPI.io error: {msg}")

        return payload

    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        clean = username.strip().lstrip("@")
        payload = await self._get_json(
            "/twitter/user/last_tweets",
            {
                "userName": clean,
                "includeReplies": "true" if include_replies else "false",
            },
        )
        data = payload.get("data")
        raw_tweets = (
            data.get("tweets")
            if isinstance(data, dict) and isinstance(data.get("tweets"), list)
            else payload.get("tweets")
        )
        if not isinstance(raw_tweets, list):
            return []

        posts: list[Post] = []
        for item in raw_tweets:
            if not isinstance(item, dict):
                continue
            post = _parse_tweet(item, clean)
            if post is None:
                continue
            if not include_retweets and post.is_retweet:
                continue
            if not include_replies and post.is_reply:
                continue
            posts.append(post)
        return posts

    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        if since_unix is None:
            return await self.fetch_latest(
                username,
                include_replies=include_replies,
                include_retweets=include_retweets,
            )

        clean = username.strip().lstrip("@")
        overlap_unix = max(0, since_unix - 600) if since_id is not None else max(0, since_unix)

        query_parts = [f"from:{clean}"]
        if not include_retweets:
            query_parts.append("-filter:retweets")
        if not include_replies:
            query_parts.append("-filter:replies")
        query_parts.append(f"since_time:{overlap_unix}")

        payload = await self._get_json(
            "/twitter/tweet/advanced_search",
            {
                "query": " ".join(query_parts),
                "queryType": "Latest",
            },
        )
        raw_tweets = payload.get("tweets")
        if not isinstance(raw_tweets, list):
            data = payload.get("data")
            raw_tweets = data.get("tweets") if isinstance(data, dict) else None
        if not isinstance(raw_tweets, list):
            return []

        posts: list[Post] = []
        for item in raw_tweets:
            if not isinstance(item, dict):
                continue
            post = _parse_tweet(item, clean)
            if post is not None:
                posts.append(post)
        return posts
