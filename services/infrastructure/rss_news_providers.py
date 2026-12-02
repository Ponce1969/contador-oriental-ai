"""Infrastructure providers for YouTube official Atom feeds and gub.uy RSS feeds."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from bs4 import BeautifulSoup
from pydantic import ValidationError as PydanticValidationError
from result import Err, Ok, Result

from models.errors import AppError, ValidationError
from models.financial_news_model import (
    NewsSource,
    NewsSourceType,
    RawNewsItem,
    normalize_utc_naive,
    validate_http_url,
)

logger = logging.getLogger(__name__)

_ATOM_NS = "http://www.w3.org/2005/Atom"
_YT_NS = "http://www.youtube.com/xml/schemas/2015"
_MEDIA_NS = "http://search.yahoo.com/mrss/"
_CHANNEL_ID_PATTERN = re.compile(r"^UC[A-Za-z0-9_-]{10,40}$")


def build_youtube_channel_feed_url(channel_id: str) -> Result[str, ValidationError]:
    """Build the official YouTube XML feed URL for a validated channel ID."""
    cleaned = channel_id.strip()
    if not _CHANNEL_ID_PATTERN.match(cleaned):
        return Err(
            ValidationError(
                "Invalid YouTube channel_id format; expected 'UC...' identifier."
            )
        )
    return Ok(f"https://www.youtube.com/feeds/videos.xml?channel_id={cleaned}")


def clean_excerpt(raw_text: str | None, max_length: int = 220) -> str:
    """Strip HTML markup, collapse whitespace, and truncate on word boundary."""
    if not raw_text:
        return ""
    plain = BeautifulSoup(raw_text, "html.parser").get_text(" ")
    collapsed = re.sub(r"\s+", " ", plain).strip()
    collapsed = re.sub(r"\s+([.,;:!?])", r"\1", collapsed)
    if len(collapsed) <= max_length:
        return collapsed
    cutoff = max(0, max_length - 3)
    sliced = collapsed[:cutoff].rstrip()
    last_space = sliced.rfind(" ")
    if last_space > cutoff // 2:
        sliced = sliced[:last_space]
    return f"{sliced.rstrip(' ,;:-')}..."


def parse_feed_datetime(
    raw_date: str | None,
    fallback: datetime | None = None,
) -> datetime:
    """Parse ISO-8601 or RFC-2822 timestamps into naive UTC datetimes."""
    default_dt = (
        normalize_utc_naive(fallback)
        if fallback is not None
        else datetime.now(UTC).replace(tzinfo=None)
    )
    if not raw_date or not raw_date.strip():
        return default_dt

    cleaned = raw_date.strip()
    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith("Z") else cleaned
    try:
        return normalize_utc_naive(datetime.fromisoformat(iso_candidate))
    except ValueError:
        pass

    try:
        return normalize_utc_naive(parsedate_to_datetime(cleaned))
    except (TypeError, ValueError):
        return default_dt


def _extract_atom_link(entry: ET.Element, atom_ns: str = _ATOM_NS) -> str | None:
    ns_prefix = f"{{{atom_ns}}}" if atom_ns else ""
    links = entry.findall(f"{ns_prefix}link")
    for link in links:
        if link.attrib.get("rel", "alternate") == "alternate":
            href = (link.attrib.get("href") or "").strip()
            if href:
                return href
    for link in links:
        href = (link.attrib.get("href") or "").strip()
        if href:
            return href
        if link.text and link.text.strip():
            return link.text.strip()
    return None


def _child_text(parent: ET.Element, tag: str) -> str:
    node = parent.find(tag)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _build_raw_item(
    *,
    external_id: str,
    source_name: str,
    source_type: NewsSourceType,
    title: str,
    summary: str,
    url: str,
    published_at: datetime,
) -> RawNewsItem | None:
    try:
        validate_http_url(url)
        return RawNewsItem(
            external_id=external_id[:255],
            source_name=source_name[:120],
            source_type=source_type,
            title=title[:300],
            summary=summary[:300],
            url=url,
            published_at=published_at,
        )
    except (ValueError, PydanticValidationError):
        return None


def parse_youtube_atom_feed(
    xml_content: str,
    source_name: str,
    limit: int = 10,
    source_type: NewsSourceType = NewsSourceType.CREATOR,
) -> Result[list[RawNewsItem], AppError]:
    """Parse a YouTube channel's official Atom feed into RawNewsItem entries."""
    if limit <= 0:
        return Ok([])
    if not xml_content or not xml_content.strip():
        return Err(ValidationError("Empty YouTube Atom feed response."))

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as exc:
        return Err(ValidationError(f"Malformed YouTube Atom XML: {exc}"))

    items: list[RawNewsItem] = []
    for entry in root.findall(f"{{{_ATOM_NS}}}entry"):
        if len(items) >= limit:
            break

        title = clean_excerpt(
            _child_text(entry, f"{{{_ATOM_NS}}}title"),
            max_length=300,
        )
        url = _extract_atom_link(entry, _ATOM_NS) or ""
        video_id = _child_text(entry, f"{{{_YT_NS}}}videoId")
        atom_id = _child_text(entry, f"{{{_ATOM_NS}}}id")
        external_id = f"yt:{video_id}" if video_id else atom_id or url

        published_raw = _child_text(entry, f"{{{_ATOM_NS}}}published") or _child_text(
            entry, f"{{{_ATOM_NS}}}updated"
        )
        published_at = parse_feed_datetime(published_raw)

        description_raw = ""
        media_group = entry.find(f"{{{_MEDIA_NS}}}group")
        if media_group is not None:
            description_raw = _child_text(media_group, f"{{{_MEDIA_NS}}}description")
        summary = clean_excerpt(description_raw, max_length=220)

        if not title or not url or not external_id:
            continue

        item = _build_raw_item(
            external_id=external_id,
            source_name=source_name,
            source_type=source_type,
            title=title,
            summary=summary,
            url=url,
            published_at=published_at,
        )
        if item is not None:
            items.append(item)

    return Ok(items)


def parse_rss_or_atom_feed(
    xml_content: str,
    source_name: str,
    source_type: NewsSourceType = NewsSourceType.OFFICIAL,
    limit: int = 10,
) -> Result[list[RawNewsItem], AppError]:
    """Parse an RSS 2.0 or Atom feed into normalized RawNewsItem objects."""
    if limit <= 0:
        return Ok([])
    if not xml_content or not xml_content.strip():
        return Err(ValidationError("Empty RSS/Atom feed response."))

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as exc:
        return Err(ValidationError(f"Malformed RSS/Atom XML: {exc}"))

    root_tag = root.tag.lower()
    if root_tag.endswith("feed"):
        atom_ns = _ATOM_NS if root.tag.startswith("{") else ""
        return _parse_generic_atom_entries(
            root=root,
            atom_ns=atom_ns,
            source_name=source_name,
            source_type=source_type,
            limit=limit,
        )

    return _parse_rss2_items(
        root=root,
        source_name=source_name,
        source_type=source_type,
        limit=limit,
    )


def _parse_rss2_items(
    root: ET.Element,
    source_name: str,
    source_type: NewsSourceType,
    limit: int,
) -> Result[list[RawNewsItem], AppError]:
    channel = root.find("channel")
    entries = (
        channel.findall("item") if channel is not None else root.findall(".//item")
    )

    items: list[RawNewsItem] = []
    for entry in entries:
        if len(items) >= limit:
            break

        title = clean_excerpt(_child_text(entry, "title"), max_length=300)
        url = _child_text(entry, "link")
        guid = _child_text(entry, "guid")
        external_id = guid or url
        description = _child_text(entry, "description") or _child_text(entry, "summary")
        summary = clean_excerpt(description, max_length=220)
        published_at = parse_feed_datetime(_child_text(entry, "pubDate"))

        if not title or not url or not external_id:
            continue

        item = _build_raw_item(
            external_id=external_id,
            source_name=source_name,
            source_type=source_type,
            title=title,
            summary=summary,
            url=url,
            published_at=published_at,
        )
        if item is not None:
            items.append(item)

    return Ok(items)


def _parse_generic_atom_entries(
    root: ET.Element,
    atom_ns: str,
    source_name: str,
    source_type: NewsSourceType,
    limit: int,
) -> Result[list[RawNewsItem], AppError]:
    prefix = f"{{{atom_ns}}}" if atom_ns else ""
    items: list[RawNewsItem] = []

    for entry in root.findall(f"{prefix}entry"):
        if len(items) >= limit:
            break

        title = clean_excerpt(_child_text(entry, f"{prefix}title"), max_length=300)
        url = _extract_atom_link(entry, atom_ns) or ""
        atom_id = _child_text(entry, f"{prefix}id")
        external_id = atom_id or url
        raw_summary = _child_text(entry, f"{prefix}summary") or _child_text(
            entry, f"{prefix}content"
        )
        summary = clean_excerpt(raw_summary, max_length=220)
        published_raw = _child_text(entry, f"{prefix}published") or _child_text(
            entry, f"{prefix}updated"
        )
        published_at = parse_feed_datetime(published_raw)

        if not title or not url or not external_id:
            continue

        item = _build_raw_item(
            external_id=external_id,
            source_name=source_name,
            source_type=source_type,
            title=title,
            summary=summary,
            url=url,
            published_at=published_at,
        )
        if item is not None:
            items.append(item)

    return Ok(items)


class _BaseHttpFeedProvider:
    """Shared async HTTP XML fetch logic with strict timeout and Result errors."""

    def __init__(
        self,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = timeout
        self._transport = transport

    async def _fetch_xml(self, feed_url: str) -> Result[str, AppError]:
        headers = {"User-Agent": "ContadorOriental/1.0 (+news-aggregator)"}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=True,
            ) as client:
                response = await client.get(feed_url, headers=headers)
                response.raise_for_status()
                return Ok(response.text)
        except httpx.TimeoutException as exc:
            return Err(AppError(f"Timeout fetching feed {feed_url}: {exc}"))
        except httpx.HTTPStatusError as exc:
            return Err(
                AppError(f"HTTP {exc.response.status_code} fetching feed {feed_url}")
            )
        except httpx.RequestError as exc:
            return Err(AppError(f"Network error fetching feed {feed_url}: {exc}"))
        except Exception as exc:
            logger.exception("Unexpected error fetching feed %s", feed_url)
            return Err(AppError(f"Unexpected error fetching feed {feed_url}: {exc}"))


class YouTubeRssProvider(_BaseHttpFeedProvider):
    """Fetches public video metadata from official YouTube channel Atom feeds."""

    async def fetch_items(
        self,
        source: NewsSource,
        limit: int = 10,
    ) -> Result[list[RawNewsItem], AppError]:
        xml_result = await self._fetch_xml(source.feed_url)
        if xml_result.is_err():
            return Err(xml_result.unwrap_err())
        return parse_youtube_atom_feed(
            xml_content=xml_result.unwrap(),
            source_name=source.name,
            limit=limit,
            source_type=source.source_type,
        )


class OfficialRssProvider(_BaseHttpFeedProvider):
    """Fetches public announcements from official Uruguayan RSS/Atom feeds."""

    async def fetch_items(
        self,
        source: NewsSource,
        limit: int = 10,
    ) -> Result[list[RawNewsItem], AppError]:
        xml_result = await self._fetch_xml(source.feed_url)
        if xml_result.is_err():
            return Err(xml_result.unwrap_err())
        xml_content = xml_result.unwrap()
        if "youtube.com/feeds/videos.xml" in source.feed_url.lower():
            return parse_youtube_atom_feed(
                xml_content=xml_content,
                source_name=source.name,
                limit=limit,
                source_type=source.source_type,
            )
        return parse_rss_or_atom_feed(
            xml_content=xml_content,
            source_name=source.name,
            source_type=source.source_type,
            limit=limit,
        )
