from __future__ import annotations

import html
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from hypex_bot.models import Post, ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers import XProvider
from hypex_bot.state import StateStore

_BASE_URL = "https://api.x.com/2"


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _compute_retry_after(headers: httpx.Headers, default: float = 60.0) -> float:
    reset_raw = headers.get("x-rate-limit-reset")
    if reset_raw:
        try:
            reset_ts = float(reset_raw.strip())
            delta = reset_ts - time.time()
            return max(5.0, delta)
        except ValueError:
            pass
    retry_raw = headers.get("retry-after")
    if retry_raw:
        try:
            return max(1.0, float(retry_raw.strip()))
        except ValueError:
            pass
    return default


class OfficialXApiProvider(XProvider):
    """Official X API v2 provider using Bearer Token and pay-per-use endpoints."""

    name = "x_api"

    def __init__(
        self,
        *,
        bearer_token: str,
        state: StateStore,
        client: httpx.AsyncClient,
        default_user_id: str | None = None,
        configured_username: str = "HYPEX",
        base_url: str = _BASE_URL,
    ) -> None:
        self.bearer_token = bearer_token
        self.state = state
        self.client = client
        self.default_user_id = default_user_id
        self.configured_username = configured_username.strip().lstrip("@")
        self.base_url = base_url.rstrip("/")

    async def _get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            response = await self.client.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {self.bearer_token}"},
            )
        except httpx.HTTPError as exc:
            detail = str(exc).strip()
            err_text = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
            raise ProviderError(f"X API network error: {err_text}", transient=True) from exc

        if response.status_code == 429:
            retry_after = _compute_retry_after(response.headers)
            raise RateLimitError(
                f"X API v2 rate limit hit (HTTP 429, retry in {retry_after:.0f}s)",
                retry_after=retry_after,
            )
        if response.status_code in {401, 403}:
            raise ProviderAuthError(
                f"X API v2 authentication failed (HTTP {response.status_code})"
            )
        if response.status_code >= 500:
            raise ProviderError(
                f"X API v2 HTTP {response.status_code}: {response.text[:300]}",
                transient=True,
            )
        if response.status_code >= 400:
            raise ProviderError(f"X API v2 HTTP {response.status_code}: {response.text[:300]}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(f"X API v2 returned invalid JSON: {exc}") from exc

        if not isinstance(payload, dict):
            raise ProviderError("X API v2 returned unexpected non-object JSON payload")

        return payload

    async def resolve_user_id(self, username: str) -> str:
        clean = username.strip().lstrip("@")
        if self.default_user_id and clean.lower() == self.configured_username.lower():
            return self.default_user_id

        cached = self.state.get_cached_user_id(clean)
        if cached:
            return cached

        payload = await self._get_json(
            f"/users/by/username/{clean}",
            params={"user.fields": "id,name,username,profile_image_url"},
        )
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("id"):
            errors = payload.get("errors")
            raise ProviderError(f"Could not resolve X user @{clean}: {errors or payload}")

        user_id = str(data["id"])
        self.state.set_cached_user_id(clean, user_id)
        self.state.save()
        return user_id

    async def _fetch_tweets(
        self,
        username: str,
        *,
        max_results: int,
        since_id: str | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        clean = username.strip().lstrip("@")
        user_id = await self.resolve_user_id(clean)

        params: dict[str, str] = {
            "max_results": str(max(5, min(100, max_results))),
            "tweet.fields": (
                "created_at,attachments,entities,referenced_tweets,note_tweet,author_id"
            ),
            "expansions": "attachments.media_keys,author_id",
            "media.fields": "url,preview_image_url,type",
            "user.fields": "name,username,profile_image_url",
        }
        if since_id:
            params["since_id"] = since_id

        excludes: list[str] = []
        if not include_replies:
            excludes.append("replies")
        if not include_retweets:
            excludes.append("retweets")
        if excludes:
            params["exclude"] = ",".join(excludes)

        payload = await self._get_json(f"/users/{user_id}/tweets", params=params)
        data = payload.get("data")
        if not isinstance(data, list) or not data:
            return []

        includes = payload.get("includes") if isinstance(payload.get("includes"), dict) else {}
        users_by_id: dict[str, dict[str, Any]] = {}
        for user in includes.get("users") or []:
            if isinstance(user, dict) and user.get("id"):
                users_by_id[str(user["id"])] = user

        media_by_key: dict[str, dict[str, Any]] = {}
        for media in includes.get("media") or []:
            if isinstance(media, dict) and media.get("media_key"):
                media_by_key[str(media["media_key"])] = media

        posts: list[Post] = []
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            post_id = str(item["id"])
            author = users_by_id.get(str(item.get("author_id") or ""), {})
            handle = str(author.get("username") or clean).strip().lstrip("@")
            name = str(author.get("name") or handle).strip()
            avatar_raw = author.get("profile_image_url")
            avatar = str(avatar_raw) if isinstance(avatar_raw, str) and avatar_raw else None

            note_tweet = item.get("note_tweet")
            if isinstance(note_tweet, dict) and isinstance(note_tweet.get("text"), str):
                raw_text = note_tweet["text"]
                entities = (
                    note_tweet.get("entities")
                    if isinstance(note_tweet.get("entities"), dict)
                    else item.get("entities")
                )
            else:
                raw_text = str(item.get("text") or "")
                entities = item.get("entities")

            if isinstance(entities, dict) and isinstance(entities.get("urls"), list):
                for url_obj in entities["urls"]:
                    if not isinstance(url_obj, dict):
                        continue
                    short_url = url_obj.get("url")
                    expanded_url = url_obj.get("expanded_url")
                    if not isinstance(short_url, str) or not short_url:
                        continue
                    if url_obj.get("media_key"):
                        raw_text = raw_text.replace(short_url, "")
                    elif isinstance(expanded_url, str) and expanded_url:
                        raw_text = raw_text.replace(short_url, expanded_url)

            lines = [line.rstrip() for line in html.unescape(raw_text).splitlines()]
            text = "\n".join(lines).strip()

            ref_tweets = item.get("referenced_tweets")
            refs = ref_tweets if isinstance(ref_tweets, list) else []
            is_retweet = any(isinstance(r, dict) and r.get("type") == "retweeted" for r in refs)
            is_reply = any(isinstance(r, dict) and r.get("type") == "replied_to" for r in refs)
            quote_refs = [r for r in refs if isinstance(r, dict) and r.get("type") == "quoted"]
            is_quote = bool(quote_refs)
            quoted_url = (
                f"https://x.com/i/web/status/{quote_refs[0]['id']}"
                if quote_refs and quote_refs[0].get("id")
                else None
            )

            attachments = item.get("attachments")
            media_keys = (
                attachments.get("media_keys")
                if isinstance(attachments, dict) and isinstance(attachments.get("media_keys"), list)
                else []
            )
            media_urls: list[str] = []
            has_video = False
            for key in media_keys:
                media_obj = media_by_key.get(str(key))
                if not media_obj:
                    continue
                mtype = str(media_obj.get("type") or "").lower()
                if mtype in {"video", "animated_gif"}:
                    has_video = True
                murl = media_obj.get("url") or media_obj.get("preview_image_url")
                if isinstance(murl, str) and murl and murl not in media_urls:
                    media_urls.append(murl)

            posts.append(
                Post(
                    id=post_id,
                    url=f"https://x.com/{handle}/status/{post_id}",
                    author_handle=handle,
                    author_name=name,
                    author_avatar=avatar,
                    text=text,
                    created_at=_parse_iso_datetime(item.get("created_at")),
                    media_urls=tuple(media_urls),
                    has_video=has_video,
                    is_retweet=is_retweet,
                    is_reply=is_reply,
                    is_quote=is_quote,
                    quoted_url=quoted_url,
                )
            )
        return posts

    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        return await self._fetch_tweets(
            username,
            max_results=5,
            since_id=None,
            include_replies=include_replies,
            include_retweets=include_retweets,
        )

    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        return await self._fetch_tweets(
            username,
            max_results=10,
            since_id=since_id,
            include_replies=include_replies,
            include_retweets=include_retweets,
        )
