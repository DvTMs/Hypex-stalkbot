from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

VALID_PROVIDERS = frozenset({"free_rss", "twitterapi_io", "x_api", "rss"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _parse_bool(raw: str | None, *, default: bool, name: str) -> bool:
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean (true/false), got {raw!r}")


def _parse_optional_int(raw: str | None, *, name: str) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a valid integer, got {raw!r}") from exc


def _parse_int(raw: str | None, *, default: int, name: str) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _optional_str(raw: str | None) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped if stripped else None


def _parse_mirrors(raw: str | None) -> tuple[str, ...]:
    if raw is None or not raw.strip():
        return ()
    parts: list[str] = []
    for line in raw.splitlines():
        for item in line.split(","):
            cleaned = item.strip()
            if cleaned:
                parts.append(cleaned)
    return tuple(parts)


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    discord_token: str
    discord_channel_id: int | None = None
    discord_guild_id: int | None = None
    x_username: str = "HYPEX"
    x_user_id: str | None = None
    x_provider: str = "free_rss"
    twitterapi_io_key: str | None = None
    x_bearer_token: str | None = None
    x_rss_url: str | None = None
    x_rss_mirrors: tuple[str, ...] = ()
    poll_interval_seconds: int = 60
    ping_target: str = "@everyone"
    include_replies: bool = False
    include_retweets: bool = False
    use_fxtwitter_for_video: bool = True
    max_posts_per_poll: int = 5
    state_file: Path = Path("data/state.json")
    log_level: str = "INFO"

    def validate(self, *, require_discord_token: bool = True) -> None:
        """Validate all required credentials, ranges, and provider options."""
        if require_discord_token and (not self.discord_token or not self.discord_token.strip()):
            raise ValueError("DISCORD_TOKEN is required and cannot be empty")
        if not self.x_username or not self.x_username.strip():
            raise ValueError("X_USERNAME is required and cannot be empty")
        if self.x_provider not in VALID_PROVIDERS:
            allowed = ", ".join(sorted(VALID_PROVIDERS))
            raise ValueError(f"X_PROVIDER must be one of ({allowed}), got {self.x_provider!r}")

        if self.x_provider == "twitterapi_io" and not self.twitterapi_io_key:
            raise ValueError("TWITTERAPI_IO_KEY is required when X_PROVIDER=twitterapi_io")
        if self.x_provider == "x_api" and not self.x_bearer_token:
            raise ValueError("X_BEARER_TOKEN is required when X_PROVIDER=x_api")
        if self.x_provider == "rss" and not self.x_rss_url:
            raise ValueError("X_RSS_URL is required when X_PROVIDER=rss")

        if self.poll_interval_seconds < 15:
            raise ValueError(
                "POLL_INTERVAL_SECONDS must be at least 15 seconds, "
                f"got {self.poll_interval_seconds}"
            )
        if self.max_posts_per_poll < 1:
            raise ValueError(
                f"MAX_POSTS_PER_POLL must be at least 1, got {self.max_posts_per_poll}"
            )

    @classmethod
    def _build_from_env(
        cls,
        source: Mapping[str, str],
        *,
        discord_token: str,
        x_provider: str,
    ) -> Settings:
        discord_channel_id = _parse_optional_int(
            source.get("DISCORD_CHANNEL_ID"), name="DISCORD_CHANNEL_ID"
        )
        discord_guild_id = _parse_optional_int(
            source.get("DISCORD_GUILD_ID"), name="DISCORD_GUILD_ID"
        )

        raw_username = source.get("X_USERNAME")
        if raw_username is None or not raw_username.strip():
            x_username = "HYPEX"
        else:
            x_username = raw_username.strip().lstrip("@")

        x_user_id = _optional_str(source.get("X_USER_ID"))
        twitterapi_io_key = _optional_str(source.get("TWITTERAPI_IO_KEY"))
        x_bearer_token = _optional_str(source.get("X_BEARER_TOKEN"))
        x_rss_url = _optional_str(source.get("X_RSS_URL"))
        x_rss_mirrors = _parse_mirrors(source.get("X_RSS_MIRRORS"))

        poll_interval_seconds = _parse_int(
            source.get("POLL_INTERVAL_SECONDS"), default=60, name="POLL_INTERVAL_SECONDS"
        )

        raw_ping = source.get("PING_TARGET")
        ping_target = "@everyone" if raw_ping is None or not raw_ping.strip() else raw_ping.strip()

        include_replies = _parse_bool(
            source.get("INCLUDE_REPLIES"), default=False, name="INCLUDE_REPLIES"
        )
        include_retweets = _parse_bool(
            source.get("INCLUDE_RETWEETS"), default=False, name="INCLUDE_RETWEETS"
        )
        use_fxtwitter_for_video = _parse_bool(
            source.get("USE_FXTWITTER_FOR_VIDEO"),
            default=True,
            name="USE_FXTWITTER_FOR_VIDEO",
        )
        max_posts_per_poll = _parse_int(
            source.get("MAX_POSTS_PER_POLL"), default=5, name="MAX_POSTS_PER_POLL"
        )

        raw_state_file = _optional_str(source.get("STATE_FILE")) or "data/state.json"
        log_level = (_optional_str(source.get("LOG_LEVEL")) or "INFO").upper()

        return cls(
            discord_token=discord_token,
            discord_channel_id=discord_channel_id,
            discord_guild_id=discord_guild_id,
            x_username=x_username,
            x_user_id=x_user_id,
            x_provider=x_provider,
            twitterapi_io_key=twitterapi_io_key,
            x_bearer_token=x_bearer_token,
            x_rss_url=x_rss_url,
            x_rss_mirrors=x_rss_mirrors,
            poll_interval_seconds=poll_interval_seconds,
            ping_target=ping_target,
            include_replies=include_replies,
            include_retweets=include_retweets,
            use_fxtwitter_for_video=use_fxtwitter_for_video,
            max_posts_per_poll=max_posts_per_poll,
            state_file=Path(raw_state_file),
            log_level=log_level,
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Load and validate Settings from an environment mapping."""
        source = os.environ if env is None else env
        discord_token = (source.get("DISCORD_TOKEN") or "").strip()
        x_provider = (_optional_str(source.get("X_PROVIDER")) or "free_rss").lower()
        settings = cls._build_from_env(
            source,
            discord_token=discord_token,
            x_provider=x_provider,
        )
        settings.validate(require_discord_token=True)
        return settings


def detect_provider_from_env(env: Mapping[str, str]) -> str | None:
    """Return explicit X_PROVIDER or pick an active provider (defaulting to keyless free_rss)."""
    explicit = _optional_str(env.get("X_PROVIDER"))
    if explicit is not None:
        return explicit.lower()
    if _optional_str(env.get("X_BEARER_TOKEN")):
        return "x_api"
    if _optional_str(env.get("X_RSS_URL")):
        return "rss"
    return "free_rss"


def missing_webhook_secrets(env: Mapping[str, str]) -> list[str]:
    """Return human-readable names of required webhook-mode secrets missing from env."""
    missing: list[str] = []
    if not _optional_str(env.get("DISCORD_WEBHOOK_URL")):
        missing.append("DISCORD_WEBHOOK_URL")

    provider = detect_provider_from_env(env)
    if provider == "twitterapi_io" and not _optional_str(env.get("TWITTERAPI_IO_KEY")):
        missing.append("TWITTERAPI_IO_KEY")
    elif provider == "x_api" and not _optional_str(env.get("X_BEARER_TOKEN")):
        missing.append("X_BEARER_TOKEN")
    elif provider == "rss" and not _optional_str(env.get("X_RSS_URL")):
        missing.append("X_RSS_URL")

    return missing


@dataclass(frozen=True)
class WebhookConfig:
    """Configuration for one-shot Discord webhook execution (GitHub Actions / cron)."""

    webhook_url: str
    webhook_username: str
    settings: Settings
    webhook_avatar_url: str | None = (
        "https://raw.githubusercontent.com/DvTMs/Hypex-stalkbot/main/assets/avatar.jpg"
    )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WebhookConfig:
        """Load and validate WebhookConfig from an environment mapping."""
        from hypex_bot.text_utils import resolve_webhook_avatar
        from hypex_bot.webhook import validate_webhook_url

        source = os.environ if env is None else env
        webhook_url = validate_webhook_url(_optional_str(source.get("DISCORD_WEBHOOK_URL")) or "")
        provider = detect_provider_from_env(source)
        if provider is None:
            raise ValueError(
                "No X data provider configured. Set TWITTERAPI_IO_KEY, "
                "X_BEARER_TOKEN, or X_RSS_URL."
            )

        settings = Settings._build_from_env(
            source,
            discord_token="",
            x_provider=provider,
        )
        settings.validate(require_discord_token=False)
        webhook_username = _optional_str(source.get("WEBHOOK_USERNAME")) or "HYPEX Alerts"
        webhook_avatar_url = resolve_webhook_avatar(source.get("WEBHOOK_AVATAR_URL"))
        return cls(
            webhook_url=webhook_url,
            webhook_username=webhook_username,
            settings=settings,
            webhook_avatar_url=webhook_avatar_url,
        )

