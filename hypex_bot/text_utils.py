from __future__ import annotations

import re

from hypex_bot.models import Post

X_BRAND_COLOR = 0x1DA1F2
MAX_EMBED_DESCRIPTION = 4000
ROLE_MENTION_RE = re.compile(r"<@&\d+>")
USER_MENTION_RE = re.compile(r"<@!?\d+>")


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


def truncate_text(text: str, limit: int = MAX_EMBED_DESCRIPTION) -> str:
    """Truncate text cleanly to fit Discord embed description limits."""
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def action_label(post: Post) -> str:
    """Return a concise human-readable label describing the post type."""
    if post.is_retweet:
        return "reposted on X"
    if post.is_quote:
        return "quoted a post on X"
    if post.is_reply:
        return "replied on X"
    return "just posted on X"


def video_unfurl_url(post: Post) -> str:
    """Return an fxtwitter URL for numeric post IDs so Discord plays videos inline."""
    if post.id.isdigit():
        return f"https://fxtwitter.com/{post.author_handle}/status/{post.id}"
    return post.url
