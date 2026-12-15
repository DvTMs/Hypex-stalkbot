from __future__ import annotations

from dataclasses import dataclass

import discord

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

__all__ = [
    "NotificationPayload",
    "build_allowed_mentions",
    "build_notification",
    "normalize_ping_target",
]


@dataclass(frozen=True)
class NotificationPayload:
    """Discord message payload produced for a single X post."""

    content: str
    embed: discord.Embed | None
    allowed_mentions: discord.AllowedMentions


def build_allowed_mentions(ping_target: str) -> discord.AllowedMentions:
    """Build strict Discord AllowedMentions matching the configured ping target."""
    normalized = normalize_ping_target(ping_target)
    if normalized in {"@everyone", "@here"}:
        return discord.AllowedMentions(everyone=True, users=False, roles=False)
    if ROLE_MENTION_RE.fullmatch(normalized):
        return discord.AllowedMentions(everyone=False, users=False, roles=True)
    if USER_MENTION_RE.fullmatch(normalized):
        return discord.AllowedMentions(everyone=False, users=True, roles=False)
    return discord.AllowedMentions.none()


def build_notification(
    post: Post,
    ping_target: str,
    use_fxtwitter_for_video: bool = True,
) -> NotificationPayload:
    """Format an X post into a Discord message with AllowedMentions and embed/video unfurl."""
    normalized_ping = normalize_ping_target(ping_target)
    allowed_mentions = build_allowed_mentions(normalized_ping)
    prefix = f"{normalized_ping} " if normalized_ping else ""
    action = action_label(post)

    if post.has_video and use_fxtwitter_for_video:
        video_url = video_unfurl_url(post)
        content = f"{prefix}**@{post.author_handle}** {action}!\n{video_url}"
        return NotificationPayload(
            content=content,
            embed=None,
            allowed_mentions=allowed_mentions,
        )

    content = f"{prefix}**@{post.author_handle}** {action}!"
    description = truncate_text(post.text) if post.text else None

    embed = discord.Embed(
        title=f"New post from @{post.author_handle}",
        url=post.url,
        description=description,
        color=X_BRAND_COLOR,
        timestamp=post.created_at,
    )
    author_display = (
        f"{post.author_name} (@{post.author_handle})"
        if post.author_name and post.author_name.lower() != post.author_handle.lower()
        else f"@{post.author_handle}"
    )
    if post.author_avatar:
        embed.set_author(name=author_display, url=post.url, icon_url=post.author_avatar)
    else:
        embed.set_author(name=author_display, url=post.url)

    if post.media_urls:
        embed.set_image(url=post.media_urls[0])

    if post.quoted_url:
        embed.add_field(name="Quoted Post", value=post.quoted_url, inline=False)

    embed.set_footer(text="X (Twitter) • Hypex Stalkbot")

    return NotificationPayload(
        content=content,
        embed=embed,
        allowed_mentions=allowed_mentions,
    )
