from __future__ import annotations

import re

from hypex_bot.models import Post

X_BRAND_COLOR = 0x1DA1F2
MAX_EMBED_DESCRIPTION = 4000
MAX_DISCORD_CONTENT = 2000
MAX_FIELD_VALUE = 1024
DEFAULT_WEBHOOK_AVATAR_URL = (
    "https://raw.githubusercontent.com/DvTMs/Hypex-stalkbot/main/assets/avatar.jpg"
)
ROLE_MENTION_RE = re.compile(r"<@&\d+>")
USER_MENTION_RE = re.compile(r"<@!?\d+>")
_BODY_MASS_MENTION_RE = re.compile(r"@(everyone|here)\b", re.IGNORECASE)


def resolve_webhook_avatar(raw: str | None) -> str | None:
    """Resolve WEBHOOK_AVATAR_URL env value, defaulting to the repo's avatar."""
    if raw is None:
        return DEFAULT_WEBHOOK_AVATAR_URL
    cleaned = raw.strip()
    if not cleaned:
        return DEFAULT_WEBHOOK_AVATAR_URL
    if cleaned.lower() in {"none", "off", "default"}:
        return None
    return cleaned


def normalize_ping_target(raw: str | None) -> str:
    """Normalize ping target configuration into a valid Discord mention or empty string."""
    if raw is None:
        return ""
    cleaned = raw.strip().strip("`\"'")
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
    if cleaned.startswith("@&") and cleaned[2:].isdigit():
        return f"<@&{cleaned[2:]}>"
    return cleaned


def truncate_text(text: str, limit: int = MAX_EMBED_DESCRIPTION) -> str:
    """Truncate text cleanly to fit Discord message or embed limits."""
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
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


def sanitize_body_mentions(text: str) -> str:
    """Defang @everyone/@here inside untrusted tweet text so only the alert ping notifies."""
    return _BODY_MASS_MENTION_RE.sub(lambda m: f"@\u200b{m.group(1)}", text)


def format_post_content(
    post: Post,
    ping_target: str,
    *,
    include_video_url: bool = False,
) -> str:
    """Format the main Discord message content showing the ping, header, and post body."""
    normalized_ping = normalize_ping_target(ping_target)
    prefix = f"{normalized_ping} " if normalized_ping else ""
    header = f"{prefix}**@{post.author_handle}** {action_label(post)}!"
    body = sanitize_body_mentions(post.text).strip() if post.text else ""
    trailer = f"\n{video_unfurl_url(post)}" if include_video_url else ""

    if not body:
        return truncate_text(f"{header}{trailer}", limit=MAX_DISCORD_CONTENT)

    separator = "\n\n"
    budget = MAX_DISCORD_CONTENT - len(header) - len(separator) - len(trailer)
    if budget <= 4:
        return truncate_text(f"{header}{trailer}", limit=MAX_DISCORD_CONTENT)

    safe_body = truncate_text(body, limit=budget)
    return f"{header}{separator}{safe_body}{trailer}"


def format_quoted_field(quoted_text: str | None, quoted_url: str | None) -> str | None:
    """Format an embed field value for a quoted post within Discord's 1024-char limit."""
    q_text = sanitize_body_mentions(quoted_text).strip() if quoted_text else ""
    q_url = quoted_url.strip() if quoted_url else ""

    if q_text and q_url:
        link_line = f"\n\n[Open quoted post]({q_url})"
        budget = MAX_FIELD_VALUE - len(link_line)
        if budget <= 10:
            return truncate_text(q_url, limit=MAX_FIELD_VALUE)
        return f"{truncate_text(q_text, limit=budget)}{link_line}"
    if q_text:
        return truncate_text(q_text, limit=MAX_FIELD_VALUE)
    if q_url:
        return truncate_text(q_url, limit=MAX_FIELD_VALUE)
    return None
