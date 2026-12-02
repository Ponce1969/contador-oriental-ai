"""Unit tests for the FinancialNewsBanner Flet component."""

from __future__ import annotations

from datetime import datetime, timedelta

from models.financial_news_model import FinancialBrief, FinancialNewsCategory
from views.components.financial_news_banner import FinancialNewsBanner


def _make_brief(
    *,
    brief_id: int,
    category: FinancialNewsCategory,
    headline: str,
    official_source_name: str | None = "SUCIVE",
    official_url: str | None = "https://www.gub.uy/sucive/patente-2027",
    creator_name: str | None = "Finanzas Uruguay",
    creator_video_url: str | None = "https://www.youtube.com/watch?v=ylKH1ra287A",
) -> FinancialBrief:
    published = datetime(2026, 12, 1, 12, 0)
    return FinancialBrief(
        id=brief_id,
        external_id=f"brief-{brief_id}",
        category=category,
        headline=headline,
        impact_line="Revisá el impacto en tu presupuesto familiar.",
        official_source_name=official_source_name,
        official_url=official_url,
        creator_name=creator_name,
        creator_video_title=headline if creator_video_url else None,
        creator_video_url=creator_video_url,
        published_at=published,
        expires_at=published + timedelta(days=14),
    )


def test_banner_is_hidden_when_briefs_list_is_empty() -> None:
    banner = FinancialNewsBanner(briefs=[])

    assert banner.visible is False
    assert banner.current_brief is None
    assert banner.content is None


def test_banner_renders_both_attribution_buttons_and_opens_exact_urls() -> None:
    opened_urls: list[str] = []
    brief = _make_brief(
        brief_id=10,
        category=FinancialNewsCategory.PATENTE,
        headline="SUCIVE 2027 mantiene valor nominal",
    )

    banner = FinancialNewsBanner(
        briefs=[brief],
        on_open_url=opened_urls.append,
    )

    assert banner.visible is True
    assert banner.category_badge_text is not None
    assert banner.category_badge_text.value == "PATENTE"
    assert banner.headline_text is not None
    assert banner.headline_text.value == "SUCIVE 2027 mantiene valor nominal"
    assert banner.official_button is not None
    assert banner.creator_button is not None
    assert banner.prev_button is None
    assert banner.next_button is None

    assert banner.official_button.on_click is not None
    assert banner.creator_button.on_click is not None
    banner.official_button.on_click(None)
    banner.creator_button.on_click(None)

    assert opened_urls == [
        "https://www.gub.uy/sucive/patente-2027",
        "https://www.youtube.com/watch?v=ylKH1ra287A",
    ]


def test_banner_navigation_wraps_across_multiple_briefs() -> None:
    briefs = [
        _make_brief(
            brief_id=1,
            category=FinancialNewsCategory.PATENTE,
            headline="Aviso 1",
        ),
        _make_brief(
            brief_id=2,
            category=FinancialNewsCategory.DOLAR,
            headline="Aviso 2",
            creator_name=None,
            creator_video_url=None,
        ),
        _make_brief(
            brief_id=3,
            category=FinancialNewsCategory.IMPUESTOS,
            headline="Aviso 3",
            official_source_name=None,
            official_url=None,
        ),
    ]

    banner = FinancialNewsBanner(briefs=briefs)

    assert banner.current_brief is not None
    assert banner.current_brief.id == 1
    assert banner.counter_text is not None
    assert banner.counter_text.value == "1 / 3"

    banner.prev_brief()
    assert banner.current_brief.id == 3
    assert banner.counter_text.value == "3 / 3"
    assert banner.official_button is None
    assert banner.creator_button is not None

    banner.next_brief()
    assert banner.current_brief.id == 1
    banner.next_brief()
    assert banner.current_brief.id == 2
    assert banner.counter_text.value == "2 / 3"
    assert banner.official_button is not None
    assert banner.creator_button is None


def test_banner_dismiss_current_invokes_callback_and_hides_when_empty() -> None:
    dismissed_ids: list[int] = []
    briefs = [
        _make_brief(
            brief_id=101,
            category=FinancialNewsCategory.PATENTE,
            headline="Primer aviso",
        ),
        _make_brief(
            brief_id=102,
            category=FinancialNewsCategory.IMPUESTOS,
            headline="Segundo aviso",
        ),
    ]

    banner = FinancialNewsBanner(
        briefs=briefs,
        on_dismiss=dismissed_ids.append,
    )

    banner.dismiss_current()
    assert dismissed_ids == [101]
    assert banner.visible is True
    assert banner.current_brief is not None
    assert banner.current_brief.id == 102

    banner.dismiss_current()
    assert dismissed_ids == [101, 102]
    assert banner.visible is False
    assert banner.current_brief is None
    assert banner.content is None
