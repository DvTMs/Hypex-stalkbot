from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from hypex_bot.models import ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers.rss import RssProvider
from hypex_bot.providers.twitterapi_io import TwitterApiIoProvider
from hypex_bot.providers.x_api import OfficialXApiProvider
from hypex_bot.state import StateStore


async def test_twitterapi_io_fetch_latest_and_advanced_search() -> None:
    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        assert request.headers.get("X-API-Key") == "secret-key"
        if request.url.path == "/twitter/user/last_tweets":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "pin_tweet": {"id": "100", "text": "Old pinned tweet"},
                        "tweets": [
                            {
                                "id": "2001",
                                "url": "https://x.com/HYPEX/status/2001",
                                "text": "Fortnite update &amp; trailer!",
                                "createdAt": "Tue Dec 15 07:00:00 +0000 2026",
                                "isReply": False,
                                "author": {
                                    "userName": "HYPEX",
                                    "name": "HYPEX",
                                    "profilePicture": "https://pbs.twimg.com/avatar.jpg",
                                },
                                "extendedEntities": {
                                    "media": [
                                        {
                                            "type": "video",
                                            "media_url_https": "https://pbs.twimg.com/thumb.jpg",
                                        }
                                    ]
                                },
                            },
                            {
                                "id": "2000",
                                "text": "RT @EpicGames: Truncated...",
                                "createdAt": "Tue Dec 15 06:00:00 +0000 2026",
                                "author": {"userName": "HYPEX", "name": "HYPEX"},
                                "retweeted_tweet": {
                                    "id": "1999",
                                    "text": "Full original announcement text",
                                    "author": {"userName": "EpicGames", "name": "Epic Games"},
                                },
                            },
                        ],
                    },
                },
            )
        if request.url.path == "/twitter/tweet/advanced_search":
            return httpx.Response(
                200,
                json={
                    "tweets": [
                        {
                            "id": "2002",
                            "url": "https://x.com/HYPEX/status/2002",
                            "text": "Brand new leak!",
                            "createdAt": "Tue Dec 15 07:30:00 +0000 2026",
                            "author": {"userName": "HYPEX", "name": "HYPEX"},
                            "extendedEntities": {
                                "media": [
                                    {
                                        "type": "photo",
                                        "media_url_https": "https://pbs.twimg.com/leak.png",
                                    }
                                ]
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TwitterApiIoProvider(api_key="secret-key", client=client)

        latest = await provider.fetch_latest("HYPEX", include_replies=True, include_retweets=True)
        assert [p.id for p in latest] == ["2001", "2000"]
        assert latest[0].text == "Fortnite update & trailer!"
        assert latest[0].has_video is True
        assert latest[1].is_retweet is True
        assert latest[1].text == "RT @EpicGames: Full original announcement text"

        since = await provider.fetch_since(
            "HYPEX",
            since_id="2001",
            since_unix=1765782000,
            include_replies=False,
            include_retweets=False,
        )
        assert [p.id for p in since] == ["2002"]
        assert since[0].media_urls == ("https://pbs.twimg.com/leak.png",)
        assert since[0].has_video is False

    search_req = requests_seen[1]
    assert search_req.url.params["queryType"] == "Latest"
    assert (
        search_req.url.params["query"]
        == "from:HYPEX -filter:retweets -filter:replies since_time:1765781400"
    )


async def test_twitterapi_io_errors() -> None:
    def error_status_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "error", "msg": "user not found"})

    def rate_limit_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "95"})

    def auth_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Unauthorized")

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_status_handler)) as c1:
        p1 = TwitterApiIoProvider(api_key="k", client=c1)
        with pytest.raises(ProviderError, match="user not found"):
            await p1.fetch_latest("HYPEX", include_replies=False, include_retweets=False)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limit_handler)) as c2:
        p2 = TwitterApiIoProvider(api_key="k", client=c2)
        with pytest.raises(RateLimitError) as exc_info:
            await p2.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_info.value.retry_after == 95.0

    async with httpx.AsyncClient(transport=httpx.MockTransport(auth_error_handler)) as c3:
        p3 = TwitterApiIoProvider(api_key="k", client=c3)
        with pytest.raises(ProviderAuthError):
            await p3.fetch_latest("HYPEX", include_replies=False, include_retweets=False)


async def test_official_x_api_user_caching_and_empty_response(tmp_path: Path) -> None:
    calls: list[str] = []
    call_num = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_num
        calls.append(f"{request.method} {request.url.path}")
        assert request.headers.get("Authorization") == "Bearer x-token"

        if request.url.path == "/2/users/by/username/HYPEX":
            return httpx.Response(
                200,
                json={"data": {"id": "10987654321", "username": "HYPEX", "name": "HYPEX"}},
            )
        if request.url.path == "/2/users/10987654321/tweets":
            call_num += 1
            if call_num == 1:
                assert request.url.params["max_results"] == "5"
                assert request.url.params["exclude"] == "replies,retweets"
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "3001",
                                "author_id": "10987654321",
                                "text": "Short preview...",
                                "note_tweet": {"text": "Full long-form X post &amp; details"},
                                "created_at": "2026-12-15T07:15:00Z",
                                "attachments": {"media_keys": ["m1"]},
                                "referenced_tweets": [{"type": "quoted", "id": "2500"}],
                            }
                        ],
                        "includes": {
                            "users": [
                                {
                                    "id": "10987654321",
                                    "username": "HYPEX",
                                    "name": "HYPEX",
                                    "profile_image_url": "https://pbs.twimg.com/hypex.jpg",
                                }
                            ],
                            "media": [
                                {
                                    "media_key": "m1",
                                    "type": "photo",
                                    "url": "https://pbs.twimg.com/media1.jpg",
                                }
                            ],
                        },
                    },
                )
            assert request.url.params["since_id"] == "3001"
            return httpx.Response(200, json={"meta": {"result_count": 0}})
        return httpx.Response(404)

    state = StateStore(tmp_path / "state.json")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OfficialXApiProvider(bearer_token="x-token", state=state, client=client)

        posts = await provider.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert len(posts) == 1
        assert posts[0].text == "Full long-form X post & details"
        assert posts[0].media_urls == ("https://pbs.twimg.com/media1.jpg",)
        assert posts[0].is_quote is True
        assert posts[0].quoted_url == "https://x.com/i/web/status/2500"

        # Second call must reuse cached user ID without calling /users/by/username again
        empty_posts = await provider.fetch_since(
            "HYPEX",
            since_id="3001",
            since_unix=None,
            include_replies=False,
            include_retweets=False,
        )
        assert empty_posts == []

    assert calls == [
        "GET /2/users/by/username/HYPEX",
        "GET /2/users/10987654321/tweets",
        "GET /2/users/10987654321/tweets",
    ]
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["cached_user_ids"]["hypex"] == "10987654321"


async def test_official_x_api_rate_limit_header(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-rate-limit-reset": "9999999999"},
        )

    state = StateStore(tmp_path / "state.json")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OfficialXApiProvider(
            bearer_token="x-token",
            state=state,
            client=client,
            default_user_id="123",
            configured_username="HYPEX",
        )
        with pytest.raises(RateLimitError) as exc_info:
            await provider.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_info.value.retry_after >= 5.0


async def test_rss_provider_parses_rss2_and_atom() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>HYPEX / @HYPEX</title>
        <item>
          <title>New Fortnite skin &amp; bundle!</title>
          <link>https://nitter.example.com/HYPEX/status/5001#m</link>
          <guid>https://nitter.example.com/HYPEX/status/5001#m</guid>
          <pubDate>Tue, 15 Dec 2026 07:05:00 GMT</pubDate>
          <description><![CDATA[
            <p>New Fortnite skin &amp; bundle!</p>
            <img src="https://nitter.example.com/pic/abc.jpg" />
          ]]></description>
        </item>
        <item>
          <title>RT by @HYPEX: Official patch notes</title>
          <link>https://nitter.example.com/Fortnite/status/5000</link>
          <pubDate>Tue, 15 Dec 2026 06:00:00 GMT</pubDate>
          <description><![CDATA[<p>RT by @HYPEX: Official patch notes</p>]]></description>
        </item>
      </channel>
    </rss>"""

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>HYPEX Atom</title>
      <entry>
        <title>Atom update</title>
        <link rel="alternate" href="https://x.com/HYPEX/status/6001"/>
        <id>https://x.com/HYPEX/status/6001</id>
        <updated>2026-12-15T07:30:00Z</updated>
        <content type="html">&lt;p&gt;Video teaser&lt;/p&gt;&lt;video src="https://video.example.com/v.mp4"/&gt;</content>
      </entry>
    </feed>"""

    def rss_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=rss_xml)

    def atom_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=atom_xml)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as c1:
        p1 = RssProvider(rss_url="https://rss.example.com/hypex", client=c1)
        posts = await p1.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert len(posts) == 1
        assert posts[0].id == "5001"
        assert posts[0].url == "https://x.com/HYPEX/status/5001"
        assert posts[0].text == "New Fortnite skin & bundle!"
        assert posts[0].media_urls == ("https://nitter.example.com/pic/abc.jpg",)

    async with httpx.AsyncClient(transport=httpx.MockTransport(atom_handler)) as c2:
        p2 = RssProvider(rss_url="https://atom.example.com/hypex", client=c2)
        posts = await p2.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert len(posts) == 1
        assert posts[0].id == "6001"
        assert posts[0].url == "https://x.com/HYPEX/status/6001"
        assert posts[0].has_video is True
        assert posts[0].text == "Video teaser"


async def test_twitterapi_io_cleans_urls_quoted_text_and_reply_flags() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "tweets": [
                        {
                            "id": "7001",
                            "url": "https://x.com/HYPEX/status/7001",
                            "text": (
                                "Patch notes: https://t.co/link1 https://t.co/pic1"
                            ),
                            "isReply": False,
                            "inReplyToId": None,
                            "inReplyToUsername": "Fortnite",
                            "author": {"userName": "HYPEX", "name": "HYPEX"},
                            "entities": {
                                "urls": [
                                    {
                                        "url": "https://t.co/link1",
                                        "expanded_url": "https://fortnite.com/news",
                                    }
                                ]
                            },
                            "extendedEntities": {
                                "media": [
                                    {
                                        "type": "photo",
                                        "url": "https://t.co/pic1",
                                        "media_url_https": "https://pbs.twimg.com/p1.jpg",
                                    },
                                    {
                                        "type": "photo",
                                        "url": "https://t.co/pic1",
                                        "media_url_https": "https://pbs.twimg.com/p2.jpg",
                                    },
                                ]
                            },
                            "quoted_tweet": {
                                "id": "7000",
                                "url": "https://x.com/Fortnite/status/7000",
                                "text": "Season launch details &amp; more https://t.co/qpic",
                                "author": {"userName": "Fortnite"},
                                "extendedEntities": {
                                    "media": [{"url": "https://t.co/qpic"}]
                                },
                            },
                        }
                    ]
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TwitterApiIoProvider(api_key="k", client=client)
        posts = await provider.fetch_latest("HYPEX", include_replies=False, include_retweets=False)

    assert len(posts) == 1
    post = posts[0]
    assert post.is_reply is False
    assert post.text == "Patch notes: https://fortnite.com/news"
    assert post.media_urls == (
        "https://pbs.twimg.com/p1.jpg",
        "https://pbs.twimg.com/p2.jpg",
    )
    assert post.quoted_text == "Season launch details & more"
    assert post.quoted_url == "https://x.com/Fortnite/status/7000"


async def test_twitterapi_io_retries_transient_errors_and_formats_timeout() -> None:
    attempts = 0

    def transient_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("")
        if attempts == 2:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "tweets": [
                        {
                            "id": "8001",
                            "text": "Recovered after retry",
                            "author": {"userName": "HYPEX", "name": "HYPEX"},
                        }
                    ]
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transient_handler)) as c1:
        p1 = TwitterApiIoProvider(api_key="k", client=c1, retry_base_delay=0.0)
        posts = await p1.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert attempts == 3
        assert [p.id for p in posts] == ["8001"]

    timeout_attempts = 0

    def persistent_timeout_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal timeout_attempts
        timeout_attempts += 1
        raise httpx.ReadTimeout("")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(persistent_timeout_handler)
    ) as c2:
        p2 = TwitterApiIoProvider(api_key="k", client=c2, retry_base_delay=0.0)
        with pytest.raises(ProviderError, match="ReadTimeout") as exc_info:
            await p2.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_info.value.transient is True
        assert timeout_attempts == 4

    auth_attempts = 0

    def auth_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal auth_attempts
        auth_attempts += 1
        return httpx.Response(401, text="Unauthorized")

    async with httpx.AsyncClient(transport=httpx.MockTransport(auth_handler)) as c3:
        p3 = TwitterApiIoProvider(api_key="k", client=c3, retry_base_delay=0.0)
        with pytest.raises(ProviderAuthError):
            await p3.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert auth_attempts == 1

    rate_attempts = 0

    def rate_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal rate_attempts
        rate_attempts += 1
        return httpx.Response(429, headers={"Retry-After": "60"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(rate_handler)) as c4:
        p4 = TwitterApiIoProvider(api_key="k", client=c4, retry_base_delay=0.0)
        with pytest.raises(RateLimitError) as rate_exc_info:
            await p4.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert rate_exc_info.value.transient is True
        assert rate_attempts == 1


async def test_twitterapi_io_retries_429_without_retry_after_and_marks_402_permanent() -> None:
    recover_attempts = 0

    def recover_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal recover_attempts
        recover_attempts += 1
        if recover_attempts <= 2:
            return httpx.Response(
                429,
                json={"message": "Too Many Requests. your qps is 0.2 requests per second."},
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "tweets": [
                        {
                            "id": "8101",
                            "text": "Recovered after 429 backoff",
                            "author": {"userName": "HYPEX", "name": "HYPEX"},
                        }
                    ]
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(recover_handler)) as c1:
        p1 = TwitterApiIoProvider(
            api_key="k",
            client=c1,
            retry_base_delay=0.0,
            rate_limit_retry_delay=0.0,
        )
        posts = await p1.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert recover_attempts == 3
        assert [p.id for p in posts] == ["8101"]

    exhausted_attempts = 0

    def persistent_429_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal exhausted_attempts
        exhausted_attempts += 1
        return httpx.Response(429, json={"message": "Too Many Requests"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(persistent_429_handler)) as c2:
        p2 = TwitterApiIoProvider(
            api_key="k",
            client=c2,
            retry_base_delay=0.0,
            rate_limit_retry_delay=0.0,
        )
        with pytest.raises(RateLimitError, match="Too Many Requests") as exc_429:
            await p2.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_429.value.transient is True
        assert exhausted_attempts == 4

    credits_attempts = 0

    def credits_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal credits_attempts
        credits_attempts += 1
        return httpx.Response(402, json={"message": "Insufficient credits"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(credits_handler)) as c3:
        p3 = TwitterApiIoProvider(
            api_key="k",
            client=c3,
            retry_base_delay=0.0,
            rate_limit_retry_delay=0.0,
        )
        with pytest.raises(ProviderError) as exc_402:
            await p3.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_402.value.transient is False
        assert credits_attempts == 1


async def test_free_rss_failover_enrichment_and_fxtwitter_fallback() -> None:
    from hypex_bot.providers.free_rss import FreeRssProvider

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>HYPEX / @HYPEX</title>
        <item>
          <title>New Fortnite leak!</title>
          <link>https://m3.example.com/HYPEX/status/9002#m</link>
          <guid>9002</guid>
          <pubDate>Sun, 20 Dec 2026 00:10:00 GMT</pubDate>
          <description><![CDATA[<p>Truncated RSS text...</p>]]></description>
        </item>
        <item>
          <title>Older video post</title>
          <link>https://m3.example.com/HYPEX/status/9001#m</link>
          <guid>9001</guid>
          <pubDate>Sun, 20 Dec 2026 00:05:00 GMT</pubDate>
          <description><![CDATA[
            <img src="https://pbs.twimg.com/ext_tw_video_thumb/abc.jpg" />
          ]]></description>
        </item>
      </channel>
    </rss>"""

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.host == "m1.example.com":
            return httpx.Response(502, text="Bad Gateway")
        if request.url.host == "m2.example.com":
            return httpx.Response(200, text="<!doctype html><html><body>Bot check</body></html>")
        if request.url.host == "m3.example.com":
            return httpx.Response(200, text="<rss><channel></channel></rss>")
        if request.url.host == "m4.example.com":
            return httpx.Response(200, text=rss_xml)
        if request.url.host == "api.fxtwitter.com":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "tweet": {
                        "id": "9002",
                        "url": "https://x.com/HYPEX/status/9002",
                        "text": "Full expanded Fortnite leak text!",
                        "created_timestamp": 1797725400,
                        "replying_to_status": None,
                        "author": {
                            "screen_name": "HYPEX",
                            "name": "HYPEX",
                            "avatar_url": "https://pbs.twimg.com/avatar.jpg",
                        },
                        "media": {
                            "photos": [
                                {"type": "photo", "url": "https://pbs.twimg.com/full1.png"},
                                {"type": "photo", "url": "https://pbs.twimg.com/full2.png"},
                            ],
                            "all": [
                                {"type": "photo", "url": "https://pbs.twimg.com/full1.png"},
                                {"type": "photo", "url": "https://pbs.twimg.com/full2.png"},
                                {"type": "video", "url": "https://video.twimg.com/clip.mp4"},
                            ],
                        },
                        "quote": {
                            "id": "8999",
                            "text": "Original teaser",
                            "author": {"screen_name": "Fortnite"},
                        },
                    },
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = FreeRssProvider(
            client=client,
            mirrors=(
                "https://m1.example.com",
                "https://m2.example.com",
                "https://m3.example.com",
                "https://m4.example.com",
            ),
            shuffle_mirrors=False,
            discover_mirrors=False,
        )
        posts = await provider.fetch_since(
            "HYPEX",
            since_id="9001",
            since_unix=None,
            include_replies=False,
            include_retweets=False,
        )

    assert len(posts) == 2
    enriched = next(p for p in posts if p.id == "9002")
    older = next(p for p in posts if p.id == "9001")
    assert enriched.text == "Full expanded Fortnite leak text!"
    assert enriched.author_avatar == "https://pbs.twimg.com/avatar.jpg"
    assert enriched.media_urls == (
        "https://pbs.twimg.com/full1.png",
        "https://pbs.twimg.com/full2.png",
    )
    assert enriched.has_video is True
    assert enriched.is_quote is True
    assert enriched.quoted_text == "Original teaser"
    assert enriched.quoted_url == "https://x.com/Fortnite/status/8999"
    assert older.has_video is True
    assert "https://api.fxtwitter.com/HYPEX/status/9002" in seen_urls
    assert "https://api.fxtwitter.com/HYPEX/status/9001" not in seen_urls

    # Graceful fallback when FxTwitter fails
    def fx_fail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "m4.example.com":
            return httpx.Response(200, text=rss_xml)
        if request.url.host == "api.fxtwitter.com":
            raise httpx.ReadTimeout("")
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fx_fail_handler)) as client:
        provider = FreeRssProvider(
            client=client,
            mirrors=("https://m4.example.com",),
            shuffle_mirrors=False,
            discover_mirrors=False,
        )
        latest = await provider.fetch_latest(
            "HYPEX", include_replies=False, include_retweets=False
        )
    assert latest[0].id == "9002"
    assert latest[0].text == "Truncated RSS text..."


async def test_free_rss_discovery_fallback_and_all_mirrors_down() -> None:
    from hypex_bot.providers.free_rss import FreeRssProvider

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><item>
      <title>Discovered post</title>
      <link>https://fresh.example.org/HYPEX/status/9500</link>
      <guid>9500</guid>
      <pubDate>Sun, 20 Dec 2026 00:20:00 GMT</pubDate>
      <description><![CDATA[<p>Fresh mirror worked</p>]]></description>
    </item></channel></rss>"""

    def discover_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "dead.example.com":
            return httpx.Response(502)
        if request.url.host == "status.example.net":
            return httpx.Response(
                200,
                text='<a href="https://status.d420.net/">self</a> '
                '<a href="https://fresh.example.org/">fresh</a>',
            )
        if request.url.host == "fresh.example.org":
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(discover_handler)) as client:
        provider = FreeRssProvider(
            client=client,
            mirrors=("https://dead.example.com",),
            status_url="https://status.example.net/",
            enrich_with_fxtwitter=False,
            shuffle_mirrors=False,
            discover_mirrors=True,
        )
        posts = await provider.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
    assert [p.id for p in posts] == ["9500"]
    assert posts[0].text == "Fresh mirror worked"

    def all_dead_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(all_dead_handler)) as client:
        provider = FreeRssProvider(
            client=client,
            mirrors=("https://dead1.example.com", "https://dead2.example.com"),
            status_url="https://status.example.net/",
            enrich_with_fxtwitter=False,
            shuffle_mirrors=False,
            discover_mirrors=True,
        )
        with pytest.raises(ProviderError, match="All free RSS mirrors failed") as exc_info:
            await provider.fetch_latest("HYPEX", include_replies=False, include_retweets=False)
        assert exc_info.value.transient is True
