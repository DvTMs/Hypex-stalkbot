from __future__ import annotations

from dataclasses import dataclass

import discord

from hypex_bot.models import Post
from hypex_bot.text_utils import (
    ROLE_MENTION_RE,
    USER_MENTION_RE,
    X_BRAND_COLOR,
    format_post_content,
    format_quoted_field,
    normalize_ping_target,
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
    embeds: tuple[discord.Embed, ...] = ()


def build_allowed_mentions(ping_target: str) -> discord.AllowedMentions:
    """Build strict Discord AllowedMentions matching the configured ping target."""
    normalized = normalize_ping_target(ping_target)
    if normalized in {"@everyone", "@here"}:
        return discord.AllowedMentions(everyone=True, users=False, roles=False)
    if ROLE_MENTION_RE.fullmatch(normalized):
        role_id = int(normalized[3:-1])
        return discord.AllowedMentions(
            everyone=False, users=False, roles=[discord.Object(id=role_id)]
        )
    if USER_MENTION_RE.fullmatch(normalized):
        user_id = int(normalized[2:-1].lstrip("!"))
        return discord.AllowedMentions(
            everyone=False, users=[discord.Object(id=user_id)], roles=False
        )
    return discord.AllowedMentions.none()


def build_notification(
    post: Post,
    ping_target: str,
    use_fxtwitter_for_video: bool = True,
) -> NotificationPayload:
    """Format an X post into a Discord message with AllowedMentions and embed/video unfurl."""
    normalized_ping = normalize_ping_target(ping_target)
    allowed_mentions = build_allowed_mentions(normalized_ping)
    is_video_unfurl = bool(post.has_video and use_fxtwitter_for_video)
    content = format_post_content(
        post,
        normalized_ping,
        include_video_url=is_video_unfurl,
    )

    if is_video_unfurl:
        return NotificationPayload(
            content=content,
            embed=None,
            allowed_mentions=allowed_mentions,
            embeds=(),
        )

    embed = discord.Embed(
        title="View post on X",
        url=post.url,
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

    quoted_value = format_quoted_field(post.quoted_text, post.quoted_url)
    if quoted_value:
        embed.add_field(name="Quoted Post", value=quoted_value, inline=False)

    embed.set_footer(text="X (Twitter) • Hypex Stalkbot")

    embeds_list = [embed]
    for extra_image in post.media_urls[1:4]:
        extra_embed = discord.Embed(url=post.url)
        extra_embed.set_image(url=extra_image)
        embeds_list.append(extra_embed)

    return NotificationPayload(
        content=content,
        embed=embed,
        allowed_mentions=allowed_mentions,
        embeds=tuple(embeds_list),
    )
