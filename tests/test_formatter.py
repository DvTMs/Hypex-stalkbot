from __future__ import annotations

from datetime import UTC, datetime

import discord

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
    assert normalize_ping_target("@&1234567890123") == "<@&1234567890123>"
    assert normalize_ping_target("`1234567890123`") == "<@&1234567890123>"
    assert normalize_ping_target("none") == ""
    assert normalize_ping_target("") == ""

    everyone_mentions = build_allowed_mentions("@everyone")
    assert everyone_mentions.everyone is True
    assert everyone_mentions.roles is False
    assert everyone_mentions.users is False

    role_mentions = build_allowed_mentions("1234567890123")
    assert role_mentions.everyone is False
    assert role_mentions.users is False
    assert role_mentions.roles == [discord.Object(id=1234567890123)]

    no_mentions = build_allowed_mentions("none")
    assert no_mentions.everyone is False
    assert no_mentions.roles is False
    assert no_mentions.users is False


def test_build_notification_includes_post_text_gallery_and_quoted_text() -> None:
    long_text = "Hey @everyone check @here! " + ("A" * 2500)
    post = Post(
        id="1899999999999999999",
        url="https://x.com/HYPEX/status/1899999999999999999",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar="https://pbs.twimg.com/avatar.png",
        text=long_text,
        created_at=datetime(2026, 12, 15, 7, 45, tzinfo=UTC),
        media_urls=(
            "https://pbs.twimg.com/img1.png",
            "https://pbs.twimg.com/img2.png",
        ),
        is_quote=True,
        quoted_url="https://x.com/Fortnite/status/1899000000000000000",
        quoted_text="Original Fortnite post!",
    )

    payload = build_notification(post, "@everyone", use_fxtwitter_for_video=True)
    assert payload.content.startswith("@everyone **@HYPEX** quoted a post on X!\n\n")
    assert "@\u200beveryone" in payload.content
    assert "@\u200bhere" in payload.content
    assert len(payload.content) == 2000
    assert payload.content.endswith("...")
    assert payload.allowed_mentions.everyone is True

    assert payload.embed is not None
    assert payload.embed.title == "View post on X"
    assert payload.embed.url == post.url
    assert payload.embed.image.url == "https://pbs.twimg.com/img1.png"
    assert len(payload.embed.fields) == 1
    assert payload.embed.fields[0].name == "Quoted Post"
    assert "Original Fortnite post!" in payload.embed.fields[0].value
    assert len(payload.embeds) == 2
    assert payload.embeds[1].url == post.url
    assert payload.embeds[1].image.url == "https://pbs.twimg.com/img2.png"


def test_build_notification_video_uses_fxtwitter_with_post_text() -> None:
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
    assert fx_payload.embeds == ()
    assert fx_payload.content.startswith("@everyone **@HYPEX** just posted on X!\n\nTrailer leak!")
    assert "https://fxtwitter.com/HYPEX/status/1900000000000000001" in fx_payload.content
    assert fx_payload.allowed_mentions.everyone is True

    embed_payload = build_notification(post, "none", use_fxtwitter_for_video=False)
    assert embed_payload.embed is not None
    assert embed_payload.content == "**@HYPEX** just posted on X!\n\nTrailer leak!"
    assert embed_payload.allowed_mentions.everyone is False
