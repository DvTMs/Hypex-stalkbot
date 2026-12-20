from __future__ import annotations

from pathlib import Path

import pytest

from hypex_bot.config import Settings


def test_from_env_free_rss_defaults_and_mirrors() -> None:
    settings = Settings.from_env(
        {
            "DISCORD_TOKEN": "discord-secret",
            "X_USERNAME": "@HYPEX",
            "X_RSS_MIRRORS": "https://mirror1.example.com, https://mirror2.example.com\n",
        }
    )
    assert settings.discord_token == "discord-secret"
    assert settings.x_username == "HYPEX"
    assert settings.x_provider == "free_rss"
    assert settings.x_rss_mirrors == (
        "https://mirror1.example.com",
        "https://mirror2.example.com",
    )
    assert settings.poll_interval_seconds == 60
    assert settings.ping_target == "@everyone"
    assert settings.include_replies is False
    assert settings.include_retweets is False
    assert settings.use_fxtwitter_for_video is True
    assert settings.max_posts_per_poll == 5
    assert settings.state_file == Path("data/state.json")


def test_from_env_twitterapi_io_explicit() -> None:
    settings = Settings.from_env(
        {
            "DISCORD_TOKEN": "discord-secret",
            "X_PROVIDER": "twitterapi_io",
            "TWITTERAPI_IO_KEY": "tapio-secret",
            "X_USERNAME": "@HYPEX",
        }
    )
    assert settings.discord_token == "discord-secret"
    assert settings.x_username == "HYPEX"
    assert settings.x_provider == "twitterapi_io"
    assert settings.twitterapi_io_key == "tapio-secret"
    assert settings.poll_interval_seconds == 60
    assert settings.ping_target == "@everyone"
    assert settings.include_replies is False
    assert settings.include_retweets is False
    assert settings.use_fxtwitter_for_video is True
    assert settings.max_posts_per_poll == 5
    assert settings.state_file == Path("data/state.json")


def test_from_env_x_api_and_optional_ids() -> None:
    settings = Settings.from_env(
        {
            "DISCORD_TOKEN": "discord-secret",
            "DISCORD_CHANNEL_ID": "111222333",
            "DISCORD_GUILD_ID": "444555666",
            "X_PROVIDER": "x_api",
            "X_BEARER_TOKEN": "bearer-secret",
            "X_USER_ID": "999888777",
            "POLL_INTERVAL_SECONDS": "120",
            "INCLUDE_REPLIES": "true",
            "INCLUDE_RETWEETS": "yes",
            "USE_FXTWITTER_FOR_VIDEO": "0",
            "MAX_POSTS_PER_POLL": "3",
        }
    )
    assert settings.discord_channel_id == 111222333
    assert settings.discord_guild_id == 444555666
    assert settings.x_provider == "x_api"
    assert settings.x_bearer_token == "bearer-secret"
    assert settings.x_user_id == "999888777"
    assert settings.poll_interval_seconds == 120
    assert settings.include_replies is True
    assert settings.include_retweets is True
    assert settings.use_fxtwitter_for_video is False
    assert settings.max_posts_per_poll == 3


def test_from_env_rss_provider() -> None:
    settings = Settings.from_env(
        {
            "DISCORD_TOKEN": "discord-secret",
            "X_PROVIDER": "rss",
            "X_RSS_URL": "https://rss.example.com/twitter/user/HYPEX",
        }
    )
    assert settings.x_provider == "rss"
    assert settings.x_rss_url == "https://rss.example.com/twitter/user/HYPEX"


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({"TWITTERAPI_IO_KEY": "k"}, "DISCORD_TOKEN"),
        ({"DISCORD_TOKEN": "t", "X_PROVIDER": "unknown"}, "X_PROVIDER"),
        ({"DISCORD_TOKEN": "t", "X_PROVIDER": "twitterapi_io"}, "TWITTERAPI_IO_KEY"),
        ({"DISCORD_TOKEN": "t", "X_PROVIDER": "x_api"}, "X_BEARER_TOKEN"),
        ({"DISCORD_TOKEN": "t", "X_PROVIDER": "rss"}, "X_RSS_URL"),
        (
            {
                "DISCORD_TOKEN": "t",
                "TWITTERAPI_IO_KEY": "k",
                "POLL_INTERVAL_SECONDS": "10",
            },
            "POLL_INTERVAL_SECONDS",
        ),
        (
            {
                "DISCORD_TOKEN": "t",
                "TWITTERAPI_IO_KEY": "k",
                "MAX_POSTS_PER_POLL": "0",
            },
            "MAX_POSTS_PER_POLL",
        ),
        (
            {
                "DISCORD_TOKEN": "t",
                "TWITTERAPI_IO_KEY": "k",
                "INCLUDE_REPLIES": "maybe",
            },
            "INCLUDE_REPLIES",
        ),
    ],
)
def test_from_env_validation_errors(env: dict[str, str], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        Settings.from_env(env)
