from __future__ import annotations

import re
from dataclasses import dataclass

import discord

from hypex_bot.models import Post

_X_BRAND_COLOR = 0x1DA1F2
_MAX_EMBED_DESCRIPTION = 4000
_ROLE_MENTION_RE = re.compile(r"<@&\d+>")
_USER_MENTION_RE = re.compile(r"<@!?\d+>")


@dataclass(frozen=True)
class NotificationPayload:
    """Discord message payload produced for a single X post."""

    content: str
    embed: discord.Embed | None
    allowed_mentions: discord.AllowedMentions


def normalize_ping_target(raw: str | None) -> str:
    """Normalize ping target configuration into a valid Discord mention or empty string."""
    if raw is None:
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if lowered in {"none", "off", "disable", "disabled"}:
        return ""
    if lowered in {"@everyone", "everyone"}:
        return "@everyone"
    if lowered in {"@here", "here"}:
        return "@here"
    if cleaned.isdigit():
        return f"<@&{cleaned}>"
    return cleaned


def build_allowed_mentions(ping_target: str) -> discord.AllowedMentions:
    """Build strict Discord AllowedMentions matching the configured ping target."""
    normalized = normalize_ping_target(ping_target)
    if normalized in {"@everyone", "@here"}:
        return discord.AllowedMentions(everyone=True, users=False, roles=False)
    if _ROLE_MENTION_RE.fullmatch(normalized):
        return discord.AllowedMentions(everyone=False, users=False, roles=True)
    if _USER_MENTION_RE.fullmatch(normalized):
        return discord.AllowedMentions(everyone=False, users=True, roles=False)
    return discord.AllowedMentions.none()


def _truncate(text: str, limit: int = _MAX_EMBED_DESCRIPTION) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _action_label(post: Post) -> str:
    if post.is_retweet:
        return "reposted on X"
    if post.is_quote:
        return "quoted a post on X"
    if post.is_reply:
        return "replied on X"
    return "just posted on X"


def build_notification(
    post: Post,
    ping_target: str,
    use_fxtwitter_for_video: bool = True,
) -> NotificationPayload:
    """Format an X post into a Discord message with AllowedMentions and embed/video unfurl."""
    normalized_ping = normalize_ping_target(ping_target)
    allowed_mentions = build_allowed_mentions(normalized_ping)
    prefix = f"{normalized_ping} " if normalized_ping else ""
    action = _action_label(post)

    if post.has_video and use_fxtwitter_for_video:
        if post.id.isdigit():
            video_url = f"https://fxtwitter.com/{post.author_handle}/status/{post.id}"
        else:
            video_url = post.url
        content = f"{prefix}**@{post.author_handle}** {action}!\n{video_url}"
        return NotificationPayload(
            content=content,
            embed=None,
            allowed_mentions=allowed_mentions,
        )

    content = f"{prefix}**@{post.author_handle}** {action}!"
    description = _truncate(post.text) if post.text else None

    embed = discord.Embed(
        title=f"New post from @{post.author_handle}",
        url=post.url,
        description=description,
        color=_X_BRAND_COLOR,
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
