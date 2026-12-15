from __future__ import annotations

from datetime import UTC, datetime

from hypex_bot.formatter import (
    build_allowed_mentions,
    build_notification,
    normalize_ping_target,
)
from hypex_bot.models import Post


def test_ping_normalization_and_allowed_mentions() -> None:
    assert normalize_ping_target("@everyone") == "@everyone"
    assert normalize_ping_target("everyone") == "@everyone"
    assert normalize_ping_target("@here") == "@here"
    assert normalize_ping_target("1234567890123") == "<@&1234567890123>"
    assert normalize_ping_target("<@&1234567890123>") == "<@&1234567890123>"
    assert normalize_ping_target("none") == ""
    assert normalize_ping_target("") == ""

    everyone_mentions = build_allowed_mentions("@everyone")
    assert everyone_mentions.everyone is True
    assert everyone_mentions.roles is False
    assert everyone_mentions.users is False

    role_mentions = build_allowed_mentions("1234567890123")
    assert role_mentions.everyone is False
    assert role_mentions.roles is True

    no_mentions = build_allowed_mentions("none")
    assert no_mentions.everyone is False
    assert no_mentions.roles is False
    assert no_mentions.users is False


def test_build_notification_standard_post_and_truncation() -> None:
    long_text = "A" * 4500
    post = Post(
        id="1899999999999999999",
        url="https://x.com/HYPEX/status/1899999999999999999",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar="https://pbs.twimg.com/avatar.png",
        text=long_text,
        created_at=datetime(2026, 12, 15, 7, 45, tzinfo=UTC),
        media_urls=("https://pbs.twimg.com/img.png",),
        is_quote=True,
        quoted_url="https://x.com/Fortnite/status/1899000000000000000",
    )

    payload = build_notification(post, "@everyone", use_fxtwitter_for_video=True)
    assert payload.content == "@everyone **@HYPEX** quoted a post on X!"
    assert payload.allowed_mentions.everyone is True
    assert payload.embed is not None
    assert payload.embed.title == "New post from @HYPEX"
    assert payload.embed.url == post.url
    assert payload.embed.description is not None
    assert len(payload.embed.description) == 4000
    assert payload.embed.description.endswith("...")
    assert payload.embed.image.url == "https://pbs.twimg.com/img.png"
    assert len(payload.embed.fields) == 1
    assert payload.embed.fields[0].name == "Quoted Post"


def test_build_notification_video_uses_fxtwitter_without_embed() -> None:
    post = Post(
        id="1900000000000000001",
        url="https://x.com/HYPEX/status/1900000000000000001",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar=None,
        text="Trailer leak!",
        created_at=None,
        has_video=True,
    )

    fx_payload = build_notification(post, "@everyone", use_fxtwitter_for_video=True)
    assert fx_payload.embed is None
    assert fx_payload.content.startswith("@everyone **@HYPEX** just posted on X!")
    assert "https://fxtwitter.com/HYPEX/status/1900000000000000001" in fx_payload.content
    assert fx_payload.allowed_mentions.everyone is True

    embed_payload = build_notification(post, "none", use_fxtwitter_for_video=False)
    assert embed_payload.embed is not None
    assert embed_payload.content == "**@HYPEX** just posted on X!"
    assert embed_payload.allowed_mentions.everyone is False
