from __future__ import annotations

import asyncio
from datetime import UTC
from typing import Any
from urllib.parse import urlsplit

import httpx

from hypex_bot.models import Post
from hypex_bot.text_utils import (
    DEFAULT_WEBHOOK_AVATAR_URL,
    ROLE_MENTION_RE,
    USER_MENTION_RE,
    X_BRAND_COLOR,
    format_post_content,
    format_quoted_field,
    normalize_ping_target,
)

_ALLOWED_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "ptb.discord.com",
        "canary.discord.com",
    }
)
_RETRYABLE_WEBHOOK_STATUSES = frozenset({500, 502, 503, 504})


class WebhookDeliveryError(Exception):
    """Raised when delivering a message to a Discord webhook fails."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


def build_webhook_allowed_mentions(ping_target: str) -> dict[str, list[str]]:
    """Build strict Discord webhook allowed_mentions JSON matching the ping target."""
    normalized = normalize_ping_target(ping_target)
    if normalized in {"@everyone", "@here"}:
        return {"parse": ["everyone"]}
    if ROLE_MENTION_RE.fullmatch(normalized):
        return {"parse": [], "roles": [normalized[3:-1]]}
    if USER_MENTION_RE.fullmatch(normalized):
        return {"parse": [], "users": [normalized[2:-1].lstrip("!")]}
    return {"parse": []}


def build_webhook_payload(
    post: Post,
    ping_target: str,
    *,
    use_fxtwitter_for_video: bool = True,
    webhook_username: str | None = "HYPEX Alerts",
    webhook_avatar_url: str | None = DEFAULT_WEBHOOK_AVATAR_URL,
) -> dict[str, Any]:
    """Format an X post as a Discord webhook JSON payload."""
    normalized_ping = normalize_ping_target(ping_target)
    allowed_mentions = build_webhook_allowed_mentions(normalized_ping)
    is_video_unfurl = bool(post.has_video and use_fxtwitter_for_video)

    payload: dict[str, Any] = {
        "content": format_post_content(
            post,
            normalized_ping,
            include_video_url=is_video_unfurl,
        ),
        "allowed_mentions": allowed_mentions,
    }
    if webhook_username and webhook_username.strip():
        payload["username"] = webhook_username.strip()

    custom_avatar = (
        None
        if webhook_avatar_url is None
        or not webhook_avatar_url.strip()
        or webhook_avatar_url.strip().lower() in {"none", "off", "default"}
        else webhook_avatar_url.strip()
    )
    resolved_avatar = custom_avatar or post.author_avatar
    if resolved_avatar:
        payload["avatar_url"] = resolved_avatar

    if is_video_unfurl:
        return payload

    author_display = (
        f"{post.author_name} (@{post.author_handle})"
        if post.author_name and post.author_name.lower() != post.author_handle.lower()
        else f"@{post.author_handle}"
    )
    author_obj: dict[str, Any] = {
        "name": author_display,
        "url": post.url,
    }
    icon_url = post.author_avatar or custom_avatar
    if icon_url:
        author_obj["icon_url"] = icon_url

    embed: dict[str, Any] = {
        "title": "View post on X",
        "url": post.url,
        "color": X_BRAND_COLOR,
        "author": author_obj,
        "footer": {"text": "X (Twitter) • Hypex Stalkbot"},
    }
    if post.created_at is not None:
        dt = (
            post.created_at
            if post.created_at.tzinfo is not None
            else post.created_at.replace(tzinfo=UTC)
        )
        embed["timestamp"] = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if post.media_urls:
        embed["image"] = {"url": post.media_urls[0]}

    quoted_value = format_quoted_field(post.quoted_text, post.quoted_url)
    if quoted_value:
        embed["fields"] = [
            {"name": "Quoted Post", "value": quoted_value, "inline": False},
        ]

    embeds: list[dict[str, Any]] = [embed]
    for extra_image in post.media_urls[1:4]:
        embeds.append({"url": post.url, "image": {"url": extra_image}})

    payload["embeds"] = embeds
    return payload


def validate_webhook_url(url: str) -> str:
    """Validate that url is a Discord HTTPS webhook URL without echoing secret tokens."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("DISCORD_WEBHOOK_URL is required and cannot be empty")

    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _ALLOWED_WEBHOOK_HOSTS:
        raise ValueError(
            "DISCORD_WEBHOOK_URL must be an https:// Discord webhook URL "
            "(e.g. https://discord.com/api/webhooks/...)"
        )
    if "/api/webhooks/" not in parsed.path:
        raise ValueError(
            "DISCORD_WEBHOOK_URL must contain /api/webhooks/<id>/<token>"
        )
    trailing = parsed.path.split("/api/webhooks/", 1)[1].strip("/")
    segments = [seg for seg in trailing.split("/") if seg]
    if len(segments) < 2:
        raise ValueError(
            "DISCORD_WEBHOOK_URL must include both webhook ID and token after /api/webhooks/"
        )
    return cleaned


def _extract_retry_after(response: httpx.Response, default: float = 2.0) -> float:
    try:
        body = response.json()
        if isinstance(body, dict) and body.get("retry_after") is not None:
            return float(body["retry_after"])
    except (ValueError, TypeError):
        pass
    raw_header = response.headers.get("retry-after")
    if raw_header:
        try:
            return float(raw_header.strip())
        except ValueError:
            pass
    return default


async def send_webhook_notification(
    client: httpx.AsyncClient,
    webhook_url: str,
    payload: dict[str, Any],
    *,
    max_retry_wait: float = 10.0,
) -> None:
    """Send a JSON notification to a Discord webhook with 429 retry handling."""
    validated_url = validate_webhook_url(webhook_url)

    for attempt in range(2):
        try:
            response = await client.post(
                validated_url,
                params={"wait": "true"},
                json=payload,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            if attempt == 0:
                await asyncio.sleep(min(2.0, max_retry_wait))
                continue
            raise WebhookDeliveryError(
                f"Discord webhook network error: {type(exc).__name__}",
                transient=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise WebhookDeliveryError(
                f"Discord webhook network error: {type(exc).__name__}",
                transient=True,
            ) from exc

        if 200 <= response.status_code < 300:
            return

        if response.status_code == 429 and attempt == 0:
            retry_after = _extract_retry_after(response)
            wait_seconds = min(max(0.1, retry_after), max_retry_wait)
            await asyncio.sleep(wait_seconds)
            continue

        if response.status_code in _RETRYABLE_WEBHOOK_STATUSES and attempt == 0:
            await asyncio.sleep(min(2.0, max_retry_wait))
            continue

        is_transient = response.status_code == 429 or response.status_code >= 500
        raise WebhookDeliveryError(
            f"Discord webhook delivery failed (HTTP {response.status_code}): {response.text[:200]}",
            transient=is_transient,
        )
