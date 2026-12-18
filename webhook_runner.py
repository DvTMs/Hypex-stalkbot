from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from dotenv import load_dotenv

from hypex_bot.config import WebhookConfig, missing_webhook_secrets
from hypex_bot.models import Post, ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers import create_provider
from hypex_bot.state import StateStore
from hypex_bot.text_utils import normalize_ping_target, resolve_webhook_avatar
from hypex_bot.watcher import PostWatcher
from hypex_bot.webhook import (
    WebhookDeliveryError,
    build_webhook_payload,
    send_webhook_notification,
    validate_webhook_url,
)

logger = logging.getLogger("webhook_runner")


def configure_logging(level_name: str = "INFO") -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Never let httpx/httpcore log full webhook URLs (which contain secret tokens)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _emit_github_annotation(kind: str, message: str, source: Mapping[str, str]) -> None:
    if source.get("GITHUB_ACTIONS") == "true":
        stream = sys.stderr if kind == "error" else sys.stdout
        print(f"::{kind}::{message}", file=stream)


@asynccontextmanager
async def _http_client_ctx(client: httpx.AsyncClient | None):
    if client is not None:
        yield client
        return
    async with httpx.AsyncClient(timeout=30.0) as managed:
        yield managed


def _newest_sort_key(post: Post) -> tuple[int, float | int, str]:
    if post.id.isdigit():
        return (1, int(post.id), post.id)
    if post.created_at is not None:
        return (0, post.created_at.timestamp(), post.id)
    return (0, 0, post.id)


async def run_once(
    env: Mapping[str, str] | None = None,
    *,
    test_mode: bool = False,
    latest_mode: bool = False,
    ping_enabled: bool = True,
    test_ping: bool | None = None,
    client: httpx.AsyncClient | None = None,
) -> int:
    """Execute one poll-and-notify cycle, send the latest post, or send a test alert."""
    source = os.environ if env is None else env

    if test_ping is not None:
        ping_enabled = test_ping
        if test_ping and not test_mode and not latest_mode:
            test_mode = True

    if test_mode:
        raw_webhook = (source.get("DISCORD_WEBHOOK_URL") or "").strip()
        if not raw_webhook:
            msg = (
                "Missing DISCORD_WEBHOOK_URL. Add it in GitHub Repo -> Settings -> "
                "Secrets and variables -> Actions."
            )
            if source.get("GITHUB_EVENT_NAME") == "schedule":
                _emit_github_annotation("warning", msg, source)
                logger.warning(msg)
                return 0
            _emit_github_annotation("error", msg, source)
            logger.error(msg)
            return 1

        try:
            webhook_url = validate_webhook_url(raw_webhook)
        except ValueError as exc:
            _emit_github_annotation("error", str(exc), source)
            logger.error("%s", exc)
            return 1

        username = (source.get("X_USERNAME") or "HYPEX").strip().lstrip("@") or "HYPEX"
        webhook_username = (source.get("WEBHOOK_USERNAME") or "HYPEX Alerts").strip() or (
            "HYPEX Alerts"
        )
        webhook_avatar_url = resolve_webhook_avatar(source.get("WEBHOOK_AVATAR_URL"))
        raw_ping = (source.get("PING_TARGET") or "@everyone").strip() or "@everyone"
        ping_target = raw_ping if ping_enabled else ""
        use_fx = (source.get("USE_FXTWITTER_FOR_VIDEO") or "true").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        sample_post = Post(
            id="1800000000000000000",
            url=f"https://x.com/{username}",
            author_handle=username,
            author_name=username,
            author_avatar=None,
            text=(
                f"Test alert from Hypex Stalkbot! Notifications for @{username} "
                "are connected via GitHub Actions."
            ),
            created_at=datetime.now(UTC),
        )
        payload = build_webhook_payload(
            sample_post,
            ping_target,
            use_fxtwitter_for_video=use_fx,
            webhook_username=webhook_username,
            webhook_avatar_url=webhook_avatar_url,
        )
        try:
            async with _http_client_ctx(client) as http_client:
                await send_webhook_notification(http_client, webhook_url, payload)
        except WebhookDeliveryError as exc:
            _emit_github_annotation("error", str(exc), source)
            logger.error("%s", exc)
            return 1

        ping_label = normalize_ping_target(ping_target) or "none"
        logger.info("Sent test webhook alert (ping=%r).", ping_label)
        return 0

    missing = missing_webhook_secrets(source)
    if missing:
        msg = (
            "Missing required secret(s): "
            f"{', '.join(missing)}. Add them under GitHub Repo -> Settings -> "
            "Secrets and variables -> Actions."
        )
        if source.get("GITHUB_EVENT_NAME") == "schedule":
            _emit_github_annotation("warning", msg, source)
            logger.warning(msg)
            return 0
        _emit_github_annotation("error", msg, source)
        logger.error(msg)
        return 1

    try:
        config = WebhookConfig.from_env(source)
    except ValueError as exc:
        _emit_github_annotation("error", str(exc), source)
        logger.error("Configuration error: %s", exc)
        return 1

    settings = config.settings
    state = StateStore(settings.state_file)

    try:
        async with _http_client_ctx(client) as http_client:
            provider = create_provider(settings, state, http_client)

            if latest_mode:
                posts = await provider.fetch_latest(
                    settings.x_username,
                    include_replies=settings.include_replies,
                    include_retweets=settings.include_retweets,
                )
                if not posts and (not settings.include_replies or not settings.include_retweets):
                    posts = await provider.fetch_latest(
                        settings.x_username,
                        include_replies=True,
                        include_retweets=True,
                    )
                if not posts:
                    msg = f"No posts returned for @{settings.x_username}."
                    _emit_github_annotation("warning", msg, source)
                    logger.warning(msg)
                    return 1

                latest_post = max(posts, key=_newest_sort_key)
                effective_ping = settings.ping_target if ping_enabled else ""
                payload = build_webhook_payload(
                    latest_post,
                    effective_ping,
                    use_fxtwitter_for_video=settings.use_fxtwitter_for_video,
                    webhook_username=config.webhook_username,
                    webhook_avatar_url=config.webhook_avatar_url,
                )
                await send_webhook_notification(http_client, config.webhook_url, payload)
                ping_label = normalize_ping_target(effective_ping) or "none"
                logger.info(
                    "Sent latest @%s post %s to Discord (ping=%r).",
                    latest_post.author_handle,
                    latest_post.id,
                    ping_label,
                )
                return 0

            watcher = PostWatcher(settings, state, provider)
            result = await watcher.poll(force=True)

            if result.seeded:
                logger.info(
                    "Seeded @%s baseline with %d recent post(s) (last_seen_id=%s). "
                    "New posts from now on will ping %s.",
                    settings.x_username,
                    result.seeded_count,
                    state.last_seen_id,
                    settings.ping_target,
                )
                return 0

            ping_label = normalize_ping_target(settings.ping_target) or "none"
            for idx, post in enumerate(result.posts_to_send):
                payload = build_webhook_payload(
                    post,
                    settings.ping_target,
                    use_fxtwitter_for_video=settings.use_fxtwitter_for_video,
                    webhook_username=config.webhook_username,
                    webhook_avatar_url=config.webhook_avatar_url,
                )
                await send_webhook_notification(http_client, config.webhook_url, payload)
                watcher.mark_delivered(post)
                logger.info(
                    "Sent webhook alert for @%s post %s (ping=%r).",
                    post.author_handle,
                    post.id,
                    ping_label,
                )
                if idx < len(result.posts_to_send) - 1:
                    await asyncio.sleep(1.5)

            watcher.finish_poll(result)
            if result.skipped_posts:
                logger.warning(
                    "Skipped %d backlog post(s) due to MAX_POSTS_PER_POLL=%d",
                    len(result.skipped_posts),
                    settings.max_posts_per_poll,
                )
            if not result.posts_to_send:
                logger.info("No new posts for @%s.", settings.x_username)
            return 0
    except (ProviderAuthError, WebhookDeliveryError) as exc:
        _emit_github_annotation("error", str(exc), source)
        logger.error("%s", exc)
        return 1
    except (RateLimitError, ProviderError) as exc:
        is_routine_gha_poll = (
            not test_mode
            and not latest_mode
            and source.get("GITHUB_ACTIONS") == "true"
        )
        if is_routine_gha_poll and exc.transient:
            msg = f"{exc} (transient upstream error; will retry on next poll)"
            _emit_github_annotation("warning", msg, source)
            logger.warning("%s", msg)
            return 0
        _emit_github_annotation("error", str(exc), source)
        logger.error("%s", exc)
        return 1


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a single X -> Discord webhook poll cycle (for GitHub Actions or cron)."
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Send a sample alert to DISCORD_WEBHOOK_URL without touching state.json.",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Fetch @HYPEX's latest post and send it to Discord right now without resetting state.",
    )
    parser.add_argument(
        "--no-ping",
        action="store_true",
        help="Suppress PING_TARGET (@everyone) when running --test or --latest.",
    )
    parser.add_argument(
        "--test-ping",
        action="store_true",
        help="Backwards-compatible alias that forces --test with live PING_TARGET enabled.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv)
    configure_logging(os.environ.get("LOG_LEVEL", "INFO"))

    test_mode = bool(args.test or args.test_ping)
    latest_mode = bool(args.latest and not test_mode)
    ping_enabled = True if args.test_ping and not args.no_ping else not args.no_ping

    return asyncio.run(
        run_once(
            test_mode=test_mode,
            latest_mode=latest_mode,
            ping_enabled=ping_enabled,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
