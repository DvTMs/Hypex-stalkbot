from __future__ import annotations

import email.utils
import html
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import httpx

from hypex_bot.models import Post, ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers import XProvider

_STATUS_ID_RE = re.compile(r"/status/(\d+)")
_IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
_VIDEO_RE = re.compile(
    r"<video\b|\.mp4\b|\.m3u8\b|video_thumb|ext_tw_video|amplify_video|tweet_video",
    re.IGNORECASE,
)
_BR_P_RE = re.compile(r"<(?:br|/?p)\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _find_child_text(element: ET.Element, *names: str) -> str:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_name(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _parse_rss_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    try:
        dt = email.utils.parsedate_to_datetime(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = _BR_P_RE.sub("\n", raw_html)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _extract_id_and_url(link: str, guid: str, username: str) -> tuple[str, str]:
    for candidate in (link, guid):
        match = _STATUS_ID_RE.search(candidate)
        if match:
            post_id = match.group(1)
            return post_id, f"https://x.com/{username}/status/{post_id}"
    fallback_id = guid or link
    return fallback_id, link or f"https://x.com/{username}"


def _parse_feed_items(xml_text: str, username: str) -> list[Post]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ProviderError(f"RSS/Atom feed XML parse error: {exc}") from exc

    root_name = _local_name(root.tag)
    if root_name == "rss":
        channel = next((c for c in root if _local_name(c.tag) == "channel"), None)
        elements = (
            [c for c in channel if _local_name(c.tag) == "item"]
            if channel is not None
            else []
        )
    elif root_name == "feed":
        elements = [c for c in root if _local_name(c.tag) == "entry"]
    else:
        elements = [
            el for el in root.iter() if _local_name(el.tag) in {"item", "entry"}
        ]

    posts: list[Post] = []
    for el in elements:
        title = _find_child_text(el, "title")
        guid = _find_child_text(el, "guid", "id")

        link = _find_child_text(el, "link")
        if not link:
            for child in el:
                if _local_name(child.tag) == "link":
                    rel = (child.attrib.get("rel") or "alternate").lower()
                    href = child.attrib.get("href") or ""
                    if href and rel in {"alternate", ""}:
                        link = href.strip()
                        break

        post_id, post_url = _extract_id_and_url(link, guid, username)
        if not post_id:
            continue

        raw_body = _find_child_text(el, "encoded", "content", "description", "summary")
        text = _strip_html(raw_body) or html.unescape(title)

        media_urls: list[str] = []
        seen_media: set[str] = set()
        has_video = bool(_VIDEO_RE.search(raw_body))

        for img_url in _IMG_SRC_RE.findall(raw_body):
            unescaped = html.unescape(img_url).strip()
            if unescaped and unescaped not in seen_media:
                seen_media.add(unescaped)
                media_urls.append(unescaped)

        for child in el:
            cname = _local_name(child.tag)
            if cname in {"enclosure", "content"}:
                murl = (child.attrib.get("url") or "").strip()
                mtype = (child.attrib.get("type") or "").lower()
                medium = (child.attrib.get("medium") or "").lower()
                if mtype.startswith("video/") or medium == "video":
                    has_video = True
                elif murl and (
                    mtype.startswith("image/") or medium == "image" or cname == "enclosure"
                ):
                    if murl not in seen_media:
                        seen_media.add(murl)
                        media_urls.append(murl)

        date_str = _find_child_text(el, "pubDate", "published", "updated", "date")
        created_at = _parse_rss_datetime(date_str)

        title_clean = html.unescape(title).strip()
        is_retweet = title_clean.startswith(("RT by @", "RT @")) or text.startswith(
            ("RT by @", "RT @")
        )
        is_reply = title_clean.startswith(("R to @", "Replied to @")) or text.startswith(
            ("R to @", "@")
        )

        posts.append(
            Post(
                id=post_id,
                url=post_url,
                author_handle=username,
                author_name=username,
                author_avatar=None,
                text=text,
                created_at=created_at,
                media_urls=tuple(media_urls),
                has_video=has_video,
                is_retweet=is_retweet,
                is_reply=is_reply,
            )
        )
    return posts


class RssProvider(XProvider):
    """RSS 2.0 / Atom provider for custom RSSHub or self-hosted Nitter feeds."""

    name = "rss"

    def __init__(self, *, rss_url: str, client: httpx.AsyncClient) -> None:
        self.rss_url = rss_url
        self.client = client

    async def _fetch_feed(self, username: str) -> list[Post]:
        clean = username.strip().lstrip("@")
        try:
            response = await self.client.get(self.rss_url, follow_redirects=True)
        except httpx.HTTPError as exc:
            detail = str(exc).strip()
            err_text = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
            raise ProviderError(f"RSS feed network error: {err_text}", transient=True) from exc

        if response.status_code == 429:
            raw_retry = response.headers.get("retry-after") or "60"
            try:
                retry_after = max(1.0, float(raw_retry))
            except ValueError:
                retry_after = 60.0
            raise RateLimitError(
                f"RSS feed rate limit hit (HTTP 429, retry in {retry_after:.0f}s)",
                retry_after=retry_after,
            )
        if response.status_code in {401, 403}:
            raise ProviderAuthError(
                f"RSS feed unauthorized (HTTP {response.status_code})"
            )
        if response.status_code >= 500:
            raise ProviderError(
                f"RSS feed HTTP {response.status_code}: {response.text[:300]}",
                transient=True,
            )
        if response.status_code >= 400:
            raise ProviderError(f"RSS feed HTTP {response.status_code}: {response.text[:300]}")

        return _parse_feed_items(response.text, clean)

    async def fetch_latest(
        self,
        username: str,
        *,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        posts = await self._fetch_feed(username)
        return [
            p
            for p in posts
            if (include_replies or not p.is_reply) and (include_retweets or not p.is_retweet)
        ]

    async def fetch_since(
        self,
        username: str,
        *,
        since_id: str | None,
        since_unix: int | None,
        include_replies: bool,
        include_retweets: bool,
    ) -> list[Post]:
        return await self._fetch_feed(username)
