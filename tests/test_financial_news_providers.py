"""Unit tests for YouTube Atom and official RSS/Atom news providers."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from models.financial_news_model import NewsSource, NewsSourceType
from services.infrastructure.rss_news_providers import (
    OfficialRssProvider,
    YouTubeRssProvider,
    build_youtube_channel_feed_url,
    clean_excerpt,
    parse_rss_or_atom_feed,
    parse_youtube_atom_feed,
)


@pytest.mark.parametrize(
    ("channel_id", "expected_url"),
    [
        (
            "UC1234567890abcdef",
            "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef",
        ),
        (
            "  UC_ab-CD12345678  ",
            "https://www.youtube.com/feeds/videos.xml?channel_id=UC_ab-CD12345678",
        ),
    ],
)
def test_build_youtube_channel_feed_url_accepts_valid_channel_ids(
    channel_id: str,
    expected_url: str,
) -> None:
    result = build_youtube_channel_feed_url(channel_id)

    assert result.is_ok()
    assert result.unwrap() == expected_url


@pytest.mark.parametrize(
    "invalid_id",
    [
        "",
        "   ",
        "PL1234567890abcdef",
        "UCshort",
        "https://youtube.com/channel/UC1234567890abcdef",
        "UC1234567890&foo=bar",
    ],
)
def test_build_youtube_channel_feed_url_rejects_invalid_channel_ids(
    invalid_id: str,
) -> None:
    result = build_youtube_channel_feed_url(invalid_id)

    assert result.is_err()


def test_clean_excerpt_strips_html_and_truncates_on_word_boundary() -> None:
    raw = (
        "<p>El <b>SUCIVE</b> confirmó que la patente 2027 mantiene su valor "
        "nominal en pesos uruguayos para vehículos de uso particular.</p>"
    )

    cleaned = clean_excerpt(raw, max_length=65)

    assert "<" not in cleaned
    assert cleaned.endswith("...")
    assert len(cleaned) <= 65
    assert cleaned.startswith("El SUCIVE confirmó")


def test_parse_youtube_atom_feed_extracts_metadata_and_skips_unsafe_urls() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns:media="http://search.yahoo.com/mrss/"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>yt:video:abc123</id>
        <yt:videoId>abc123</yt:videoId>
        <title>Sucive 2027: patente y dólar en Uruguay</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=abc123"/>
        <published>2026-12-01T15:30:00+00:00</published>
        <media:group>
          <media:description>
            Análisis sobre aforos y dólar &lt;b&gt;BCU&lt;/b&gt;.
          </media:description>
        </media:group>
      </entry>
      <entry>
        <id>yt:video:unsafe999</id>
        <yt:videoId>unsafe999</yt:videoId>
        <title>Enlace malicioso</title>
        <link rel="alternate" href="javascript:alert(1)"/>
        <published>2026-12-01T16:00:00Z</published>
      </entry>
      <entry>
        <id>yt:video:def456</id>
        <yt:videoId>def456</yt:videoId>
        <title>Cómo calcular IRPF 2027</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=def456"/>
        <published>2026-11-30T10:00:00-03:00</published>
      </entry>
    </feed>
    """

    result = parse_youtube_atom_feed(xml, source_name="Canal Finanzas UY", limit=2)

    assert result.is_ok()
    items = result.unwrap()
    assert len(items) == 2
    assert items[0].external_id == "yt:abc123"
    assert items[0].source_type == NewsSourceType.CREATOR
    assert items[0].url == "https://www.youtube.com/watch?v=abc123"
    assert items[0].summary == "Análisis sobre aforos y dólar BCU."
    assert items[0].published_at == datetime(2026, 12, 1, 15, 30)
    assert items[0].published_at.tzinfo is None

    assert items[1].external_id == "yt:def456"
    assert items[1].published_at == datetime(2026, 11, 30, 13, 0)


def test_parse_youtube_atom_feed_returns_error_on_malformed_xml() -> None:
    result = parse_youtube_atom_feed("<feed><entry></feed>", source_name="Canal")

    assert result.is_err()


def test_parse_rss_or_atom_feed_handles_rss2_and_atom_formats() -> None:
    rss2_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>MEF Noticias</title>
        <item>
          <guid>mef-2026-01</guid>
          <title>SUCIVE fija calendario de patente 2027</title>
          <link>https://www.gub.uy/mef/comunicacion/noticias/sucive-2027</link>
          <description>
            &lt;p&gt;Se mantienen los valores nominales.&lt;/p&gt;
          </description>
          <pubDate>Tue, 01 Dec 2026 12:00:00 -0300</pubDate>
        </item>
        <item>
          <guid>bad-url</guid>
          <title>Link inválido</title>
          <link>ftp://example.com/file</link>
        </item>
      </channel>
    </rss>
    """
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>dgi-2026-99</id>
        <title>DGI actualiza franjas de IRPF</title>
        <link rel="alternate" href="https://www.gub.uy/dgi/irpf-2027"/>
        <summary>Nuevas deducciones vigentes desde enero.</summary>
        <updated>2026-12-01T14:00:00Z</updated>
      </entry>
    </feed>
    """

    rss_result = parse_rss_or_atom_feed(rss2_xml, source_name="MEF")
    atom_result = parse_rss_or_atom_feed(atom_xml, source_name="DGI")

    assert rss_result.is_ok()
    rss_items = rss_result.unwrap()
    assert len(rss_items) == 1
    assert rss_items[0].external_id == "mef-2026-01"
    assert rss_items[0].published_at == datetime(2026, 12, 1, 15, 0)
    assert rss_items[0].summary == "Se mantienen los valores nominales."

    assert atom_result.is_ok()
    atom_items = atom_result.unwrap()
    assert len(atom_items) == 1
    assert atom_items[0].external_id == "dgi-2026-99"
    assert atom_items[0].url == "https://www.gub.uy/dgi/irpf-2027"


@pytest.mark.asyncio
async def test_youtube_provider_fetches_via_httpx_mock_transport() -> None:
    xml_body = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <yt:videoId>ylKH1ra287A</yt:videoId>
        <title>Sucive 2027: la patente no sube</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=ylKH1ra287A"/>
        <published>2026-12-01T18:00:00Z</published>
      </entry>
    </feed>
    """
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=xml_body))
    provider = YouTubeRssProvider(transport=transport)
    source = NewsSource(
        name="Finanzas UY",
        source_type=NewsSourceType.CREATOR,
        feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef",
    )

    result = await provider.fetch_items(source, limit=5)

    assert result.is_ok()
    items = result.unwrap()
    assert len(items) == 1
    assert items[0].external_id == "yt:ylKH1ra287A"
    assert items[0].source_name == "Finanzas UY"


@pytest.mark.asyncio
async def test_official_provider_returns_err_on_http_error_and_timeout() -> None:
    source = NewsSource(
        name="BCU",
        source_type=NewsSourceType.OFFICIAL,
        feed_url="https://www.bcu.gub.uy/rss.xml",
    )
    http_error_provider = OfficialRssProvider(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    )

    def _raise_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    timeout_provider = OfficialRssProvider(
        transport=httpx.MockTransport(_raise_timeout)
    )

    http_res = await http_error_provider.fetch_items(source)
    timeout_res = await timeout_provider.fetch_items(source)

    assert http_res.is_err()
    assert "503" in http_res.unwrap_err().message
    assert timeout_res.is_err()
    assert "Timeout" in timeout_res.unwrap_err().message


@pytest.mark.asyncio
async def test_official_provider_parses_official_youtube_feed_preserving_type() -> None:
    xml_body = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns:media="http://search.yahoo.com/mrss/"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <yt:videoId>mef12345678</yt:videoId>
        <title>Medidas tributarias para familias</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=mef12345678"/>
        <published>2026-12-01T14:00:00Z</published>
        <media:group>
          <media:description>Comunicado oficial del MEF sobre IRPF.</media:description>
        </media:group>
      </entry>
    </feed>
    """
    provider = OfficialRssProvider(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text=xml_body))
    )
    source = NewsSource(
        name="MEF Uruguay",
        source_type=NewsSourceType.OFFICIAL,
        feed_url=(
            "https://www.youtube.com/feeds/videos.xml"
            "?channel_id=UCu6vr8WRDa_4vxKeZZS7sxg"
        ),
    )

    result = await provider.fetch_items(source, limit=5)

    assert result.is_ok()
    items = result.unwrap()
    assert len(items) == 1
    assert items[0].external_id == "yt:mef12345678"
    assert items[0].source_type == NewsSourceType.OFFICIAL
    assert items[0].summary == "Comunicado oficial del MEF sobre IRPF."
