from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from hypex_bot.config import WebhookConfig, detect_provider_from_env, missing_webhook_secrets
from hypex_bot.models import Post
from hypex_bot.text_utils import DEFAULT_WEBHOOK_AVATAR_URL
from hypex_bot.webhook import (
    WebhookDeliveryError,
    build_webhook_payload,
    send_webhook_notification,
    validate_webhook_url,
)
from webhook_runner import run_once

_FAKE_WEBHOOK = "https://discord.com/api/webhooks/1234567890/super-secret-webhook-token"


def test_build_webhook_payload_mentions_content_gallery_and_quoted_text() -> None:
    post = Post(
        id="1900000000000000001",
        url="https://x.com/HYPEX/status/1900000000000000001",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar="https://pbs.twimg.com/avatar.png",
        text="Ping @everyone in body? " + ("X" * 2500),
        created_at=datetime(2026, 12, 15, 8, 0, tzinfo=UTC),
        media_urls=(
            "https://pbs.twimg.com/img1.png",
            "https://pbs.twimg.com/img2.png",
            "https://pbs.twimg.com/img3.png",
            "https://pbs.twimg.com/img4.png",
            "https://pbs.twimg.com/img5.png",
        ),
        is_quote=True,
        quoted_url="https://x.com/Fortnite/status/1899999999999999999",
        quoted_text="Official teaser text!",
    )

    payload = build_webhook_payload(post, "@everyone")
    assert payload["content"].startswith("@everyone **@HYPEX** quoted a post on X!\n\n")
    assert "@\u200beveryone in body?" in payload["content"]
    assert len(payload["content"]) == 2000
    assert payload["content"].endswith("...")
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}
    assert payload["username"] == "HYPEX Alerts"
    assert payload["avatar_url"] == DEFAULT_WEBHOOK_AVATAR_URL

    custom_payload = build_webhook_payload(
        post, "@everyone", webhook_avatar_url="https://cdn.example.com/bot.png"
    )
    assert custom_payload["avatar_url"] == "https://cdn.example.com/bot.png"

    fallback_none_payload = build_webhook_payload(post, "@everyone", webhook_avatar_url=None)
    assert fallback_none_payload["avatar_url"] == "https://pbs.twimg.com/avatar.png"

    fallback_str_payload = build_webhook_payload(post, "@everyone", webhook_avatar_url="none")
    assert fallback_str_payload["avatar_url"] == "https://pbs.twimg.com/avatar.png"

    assert len(payload["embeds"]) == 4
    embed = payload["embeds"][0]
    assert embed["title"] == "View post on X"
    assert embed["timestamp"] == "2026-12-15T08:00:00Z"
    assert embed["image"] == {"url": "https://pbs.twimg.com/img1.png"}
    assert embed["fields"] == [
        {
            "name": "Quoted Post",
            "value": (
                "Official teaser text!\n\n"
                "[Open quoted post](https://x.com/Fortnite/status/1899999999999999999)"
            ),
            "inline": False,
        }
    ]
    assert payload["embeds"][1] == {
        "url": post.url,
        "image": {"url": "https://pbs.twimg.com/img2.png"},
    }
    assert payload["embeds"][3] == {
        "url": post.url,
        "image": {"url": "https://pbs.twimg.com/img4.png"},
    }

    role_payload = build_webhook_payload(post, "987654321")
    assert role_payload["content"].startswith("<@&987654321> **@HYPEX**")
    assert role_payload["allowed_mentions"] == {"parse": [], "roles": ["987654321"]}

    silent_payload = build_webhook_payload(post, "none")
    assert silent_payload["content"].startswith("**@HYPEX**")
    assert silent_payload["allowed_mentions"] == {"parse": []}


def test_build_webhook_payload_video_uses_fxtwitter_with_post_text() -> None:
    post = Post(
        id="1900000000000000002",
        url="https://x.com/HYPEX/status/1900000000000000002",
        author_handle="HYPEX",
        author_name="HYPEX",
        author_avatar=None,
        text="New gameplay clip!",
        created_at=None,
        has_video=True,
    )

    payload = build_webhook_payload(post, "@everyone", use_fxtwitter_for_video=True)
    assert "embeds" not in payload
    assert payload["avatar_url"] == DEFAULT_WEBHOOK_AVATAR_URL
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}
    assert payload["content"] == (
        "@everyone **@HYPEX** just posted on X!\n\n"
        "New gameplay clip!\n"
        "https://fxtwitter.com/HYPEX/status/1900000000000000002"
    )


def test_validate_webhook_url_accepts_discord_and_rejects_others() -> None:
    assert validate_webhook_url(f"  {_FAKE_WEBHOOK}  ") == _FAKE_WEBHOOK
    assert (
        validate_webhook_url("https://canary.discord.com/api/webhooks/111/tok")
        == "https://canary.discord.com/api/webhooks/111/tok"
    )

    secret_token = "never-leak-this-token"
    bad_urls = [
        "",
        f"http://discord.com/api/webhooks/123/{secret_token}",
        f"https://evil.example.com/api/webhooks/123/{secret_token}",
        "https://discord.com/channels/123/456",
        "https://discord.com/api/webhooks/123",
    ]
    for bad in bad_urls:
        with pytest.raises(ValueError) as exc_info:
            validate_webhook_url(bad)
        assert secret_token not in str(exc_info.value)


async def test_send_webhook_notification_success_429_retry_and_error() -> None:
    attempts = 0

    def retry_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"retry_after": 0.01})
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as client:
        await send_webhook_notification(
            client,
            _FAKE_WEBHOOK,
            {"content": "hello"},
            max_retry_wait=0.05,
        )
    assert attempts == 2

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Unknown Webhook")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        with pytest.raises(WebhookDeliveryError) as exc_info:
            await send_webhook_notification(client, _FAKE_WEBHOOK, {"content": "hello"})
        assert "404" in str(exc_info.value)
        assert "super-secret-webhook-token" not in str(exc_info.value)


def test_webhook_config_autodetect_and_missing_secrets() -> None:
    assert detect_provider_from_env({}) == "free_rss"
    assert detect_provider_from_env({"TWITTERAPI_IO_KEY": "k"}) == "free_rss"
    assert (
        detect_provider_from_env({"X_PROVIDER": "twitterapi_io", "TWITTERAPI_IO_KEY": "k"})
        == "twitterapi_io"
    )
    assert detect_provider_from_env({"X_BEARER_TOKEN": "b"}) == "x_api"
    assert detect_provider_from_env({"X_RSS_URL": "https://rss.example/feed"}) == "rss"

    assert missing_webhook_secrets({}) == ["DISCORD_WEBHOOK_URL"]
    assert missing_webhook_secrets({"DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK}) == []
    assert missing_webhook_secrets(
        {"DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK, "X_PROVIDER": "twitterapi_io"}
    ) == ["TWITTERAPI_IO_KEY"]
    assert (
        missing_webhook_secrets(
            {
                "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
                "X_PROVIDER": "twitterapi_io",
                "TWITTERAPI_IO_KEY": "k",
            }
        )
        == []
    )

    cfg_default = WebhookConfig.from_env({"DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK})
    assert cfg_default.settings.x_provider == "free_rss"
    assert cfg_default.settings.discord_token == ""
    assert cfg_default.webhook_username == "HYPEX Alerts"
    assert cfg_default.webhook_avatar_url == DEFAULT_WEBHOOK_AVATAR_URL

    cfg = WebhookConfig.from_env(
        {
            "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
            "X_BEARER_TOKEN": "bearer-secret",
        }
    )
    assert cfg.settings.x_provider == "x_api"
    assert cfg.settings.discord_token == ""
    assert cfg.webhook_username == "HYPEX Alerts"
    assert cfg.webhook_avatar_url == DEFAULT_WEBHOOK_AVATAR_URL

    cfg_none = WebhookConfig.from_env(
        {
            "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
            "WEBHOOK_AVATAR_URL": "none",
        }
    )
    assert cfg_none.webhook_avatar_url is None

    cfg_custom = WebhookConfig.from_env(
        {
            "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
            "WEBHOOK_AVATAR_URL": "https://cdn.example.com/custom.jpg",
        }
    )
    assert cfg_custom.webhook_avatar_url == "https://cdn.example.com/custom.jpg"


async def test_webhook_runner_missing_secrets_and_test_mode(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"

    # Schedule run with missing secrets exits 0 (warning only) to avoid email spam
    rc_schedule = await run_once(
        {"GITHUB_EVENT_NAME": "schedule", "STATE_FILE": str(state_path)}
    )
    assert rc_schedule == 0

    # Manual run with missing secrets exits 1 so user sees clear error
    rc_manual = await run_once(
        {"GITHUB_EVENT_NAME": "workflow_dispatch", "STATE_FILE": str(state_path)}
    )
    assert rc_manual == 1

    # Test mode sends test alert without requiring X key and without touching state.json
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rc_silent = await run_once(
            {
                "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
                "STATE_FILE": str(state_path),
            },
            test_mode=True,
            test_ping=False,
            client=client,
        )
        rc_ping = await run_once(
            {
                "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
                "STATE_FILE": str(state_path),
            },
            test_mode=True,
            test_ping=True,
            client=client,
        )
        rc_standalone_test_ping = await run_once(
            {
                "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
                "STATE_FILE": str(state_path),
            },
            test_ping=True,
            client=client,
        )
        rc_role_ping = await run_once(
            {
                "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
                "PING_TARGET": "987654321",
                "STATE_FILE": str(state_path),
            },
            test_mode=True,
            ping_enabled=True,
            client=client,
        )

    assert rc_silent == 0
    assert rc_ping == 0
    assert rc_standalone_test_ping == 0
    assert rc_role_ping == 0
    assert not state_path.exists()
    assert len(captured) == 4
    assert captured[0]["allowed_mentions"] == {"parse": []}
    assert captured[1]["allowed_mentions"] == {"parse": ["everyone"]}
    assert str(captured[1]["content"]).startswith("@everyone ")
    assert captured[2]["allowed_mentions"] == {"parse": ["everyone"]}
    assert captured[3]["allowed_mentions"] == {"parse": [], "roles": ["987654321"]}
    assert str(captured[3]["content"]).startswith("<@&987654321> ")


async def test_webhook_runner_latest_mode_and_full_lifecycle(tmp_path: Path) -> None:
    state_path = tmp_path / "data" / "state.json"
    webhook_posts: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.twitterapi.io":
            if request.url.path == "/twitter/user/last_tweets":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {
                            "tweets": [
                                {
                                    "id": "5000",
                                    "url": "https://x.com/HYPEX/status/5000",
                                    "text": "Baseline tweet with actual news!",
                                    "createdAt": "Tue Dec 15 07:00:00 +0000 2026",
                                    "author": {"userName": "HYPEX", "name": "HYPEX"},
                                }
                            ]
                        },
                    },
                )
            if request.url.path == "/twitter/tweet/advanced_search":
                return httpx.Response(
                    200,
                    json={
                        "tweets": [
                            {
                                "id": "5001",
                                "url": "https://x.com/HYPEX/status/5001",
                                "text": "Brand new Fortnite leak!",
                                "createdAt": "Tue Dec 15 08:05:00 +0000 2026",
                                "author": {"userName": "HYPEX", "name": "HYPEX"},
                            }
                        ]
                    },
                )
        if request.url.host == "discord.com":
            webhook_posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(204)
        return httpx.Response(404)

    env = {
        "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
        "X_PROVIDER": "twitterapi_io",
        "TWITTERAPI_IO_KEY": "tapio-key",
        "PING_TARGET": "@everyone",
        "STATE_FILE": str(state_path),
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # Latest mode sends real latest post immediately (with ping and without touching state)
        rc_latest_ping = await run_once(env, latest_mode=True, ping_enabled=True, client=client)
        rc_latest_silent = await run_once(env, latest_mode=True, ping_enabled=False, client=client)
        assert rc_latest_ping == 0
        assert rc_latest_silent == 0
        assert not state_path.exists()
        assert len(webhook_posts) == 2
        assert webhook_posts[0]["allowed_mentions"] == {"parse": ["everyone"]}
        assert "Baseline tweet with actual news!" in str(webhook_posts[0]["content"])
        assert webhook_posts[1]["allowed_mentions"] == {"parse": []}
        assert "Baseline tweet with actual news!" in str(webhook_posts[1]["content"])

        webhook_posts.clear()

        # Run 1 (normal poll): Seeds baseline silently (0 Discord webhook requests)
        rc1 = await run_once(env, client=client)
        assert rc1 == 0
        assert len(webhook_posts) == 0

        # Run 2 (normal poll): Finds new post 5001 and pings @everyone with post text
        rc2 = await run_once(env, client=client)
        assert rc2 == 0
        assert len(webhook_posts) == 1
        assert webhook_posts[0]["allowed_mentions"] == {"parse": ["everyone"]}
        assert str(webhook_posts[0]["content"]) == (
            "@everyone **@HYPEX** just posted on X!\n\nBrand new Fortnite leak!"
        )

    saved_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved_state["initialized"] is True
    assert saved_state["last_seen_id"] == "5001"


async def test_send_webhook_notification_retries_5xx_and_connect_timeout_but_not_read_timeout(
) -> None:
    attempts_5xx = 0

    def handler_5xx(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts_5xx
        attempts_5xx += 1
        if attempts_5xx == 1:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_5xx)) as client:
        await send_webhook_notification(
            client,
            _FAKE_WEBHOOK,
            {"content": "hello"},
            max_retry_wait=0.01,
        )
    assert attempts_5xx == 2

    attempts_connect = 0

    def handler_connect(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts_connect
        attempts_connect += 1
        if attempts_connect == 1:
            raise httpx.ConnectTimeout("")
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_connect)) as client:
        await send_webhook_notification(
            client,
            _FAKE_WEBHOOK,
            {"content": "hello"},
            max_retry_wait=0.01,
        )
    assert attempts_connect == 2

    attempts_read = 0

    def handler_read(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts_read
        attempts_read += 1
        raise httpx.ReadTimeout("")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_read)) as client:
        with pytest.raises(WebhookDeliveryError, match="ReadTimeout"):
            await send_webhook_notification(
                client,
                _FAKE_WEBHOOK,
                {"content": "hello"},
                max_retry_wait=0.01,
            )
    assert attempts_read == 1


async def test_webhook_runner_soft_warns_transient_errors_only_on_routine_gha_polls(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "initialized": True,
                "last_seen_id": "5000",
                "seen_ids": ["5000"],
                "last_poll_unix": 1765782000,
            }
        ),
        encoding="utf-8",
    )

    def handler_429(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "60"})

    base_env = {
        "DISCORD_WEBHOOK_URL": _FAKE_WEBHOOK,
        "X_PROVIDER": "twitterapi_io",
        "TWITTERAPI_IO_KEY": "tapio-key",
        "STATE_FILE": str(state_path),
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_429)) as client:
        rc_routine_gha = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            client=client,
        )
        assert rc_routine_gha == 0
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        assert saved["last_poll_unix"] == 1765782000

        rc_latest_gha = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            latest_mode=True,
            client=client,
        )
        assert rc_latest_gha == 1

        rc_routine_local = await run_once(base_env, client=client)
        assert rc_routine_local == 1

    def handler_402(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"message": "Insufficient credits"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_402)) as client:
        rc_402 = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            client=client,
        )
        assert rc_402 == 1

    def handler_401(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Unauthorized")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_401)) as client:
        rc_401 = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            client=client,
        )
        assert rc_401 == 1

    def _make_webhook_handler(discord_status: int):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.twitterapi.io":
                return httpx.Response(
                    200,
                    json={
                        "tweets": [
                            {
                                "id": "5001",
                                "url": "https://x.com/HYPEX/status/5001",
                                "text": "New leak!",
                                "createdAt": "Sun Dec 20 00:05:00 +0000 2026",
                                "author": {"userName": "HYPEX", "name": "HYPEX"},
                            }
                        ]
                    },
                )
            if request.url.host == "discord.com":
                return httpx.Response(discord_status, text="Webhook error")
            return httpx.Response(404)

        return handler

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_make_webhook_handler(503))
    ) as c503:
        rc_wh_503 = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            client=c503,
        )
        assert rc_wh_503 == 0
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        assert saved["last_poll_unix"] == 1765782000
        assert "5001" not in saved["seen_ids"]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_make_webhook_handler(404))
    ) as c404:
        rc_wh_404 = await run_once(
            {**base_env, "GITHUB_ACTIONS": "true"},
            client=c404,
        )
        assert rc_wh_404 == 1
