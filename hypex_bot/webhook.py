from __future__ import annotations

import asyncio
from datetime import UTC
from typing import Any
from urllib.parse import urlsplit

import httpx

from hypex_bot.models import Post
from hypex_bot.text_utils import (
    ROLE_MENTION_RE,
    USER_MENTION_RE,
    X_BRAND_COLOR,
    action_label,
    normalize_ping_target,
    truncate_text,
    video_unfurl_url,
)

_ALLOWED_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "ptb.discord.com",
        "canary.discord.com",
    }
)


class WebhookDeliveryError(Exception):
    """Raised when delivering a message to a Discord webhook fails."""


def build_webhook_allowed_mentions(ping_target: str) -> dict[str, list[str]]:
    """Build strict Discord webhook allowed_mentions JSON matching the ping target."""
    normalized = normalize_ping_target(ping_target)
    if normalized in {"@everyone", "@here"}:
        return {"parse": ["everyone"]}
    if ROLE_MENTION_RE.fullmatch(normalized):
        return {"parse": ["roles"]}
    if USER_MENTION_RE.fullmatch(normalized):
        return {"parse": ["users"]}
    return {"parse": []}


def build_webhook_payload(
    post: Post,
    ping_target: str,
    *,
    use_fxtwitter_for_video: bool = True,
    webhook_username: str | None = "HYPEX Alerts",
) -> dict[str, Any]:
    """Format an X post as a Discord webhook JSON payload."""
    normalized_ping = normalize_ping_target(ping_target)
    allowed_mentions = build_webhook_allowed_mentions(normalized_ping)
    prefix = f"{normalized_ping} " if normalized_ping else ""
    action = action_label(post)

    payload: dict[str, Any] = {
        "allowed_mentions": allowed_mentions,
    }
    if webhook_username and webhook_username.strip():
        payload["username"] = webhook_username.strip()
    if post.author_avatar:
        payload["avatar_url"] = post.author_avatar

    if post.has_video and use_fxtwitter_for_video:
        video_url = video_unfurl_url(post)
        payload["content"] = f"{prefix}**@{post.author_handle}** {action}!\n{video_url}"
        return payload

    payload["content"] = f"{prefix}**@{post.author_handle}** {action}!"

    author_display = (
        f"{post.author_name} (@{post.author_handle})"
        if post.author_name and post.author_name.lower() != post.author_handle.lower()
        else f"@{post.author_handle}"
    )
    author_obj: dict[str, Any] = {
        "name": author_display,
        "url": post.url,
    }
    if post.author_avatar:
        author_obj["icon_url"] = post.author_avatar

    embed: dict[str, Any] = {
        "title": f"New post from @{post.author_handle}",
        "url": post.url,
        "color": X_BRAND_COLOR,
        "author": author_obj,
        "footer": {"text": "X (Twitter) • Hypex Stalkbot"},
    }
    if post.text:
        embed["description"] = truncate_text(post.text)
    if post.created_at is not None:
        dt = post.created_at if post.created_at.tzinfo is not None else post.created_at.replace(
            tzinfo=UTC
        )
        embed["timestamp"] = dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if post.media_urls:
        embed["image"] = {"url": post.media_urls[0]}
    if post.quoted_url:
        embed["fields"] = [
            {"name": "Quoted Post", "value": post.quoted_url, "inline": False},
        ]

    payload["embeds"] = [embed]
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
        except httpx.HTTPError as exc:
            raise WebhookDeliveryError(
                f"Discord webhook network error: {type(exc).__name__}"
            ) from exc

        if 200 <= response.status_code < 300:
            return

        if response.status_code == 429 and attempt == 0:
            retry_after = _extract_retry_after(response)
            wait_seconds = min(max(0.1, retry_after), max_retry_wait)
            await asyncio.sleep(wait_seconds)
            continue

        raise WebhookDeliveryError(
            f"Discord webhook delivery failed (HTTP {response.status_code}): {response.text[:200]}"
        )
