"""Unit tests for the FinancialNewsBanner Flet component."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import flet as ft

from flet_types.flet_types import CorrectSnackBar
from models.financial_news_model import FinancialBrief, FinancialNewsCategory
from views.components.financial_news_banner import (
    FinancialNewsBanner,
    launch_external_url,
)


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


def test_banner_dismiss_failure_keeps_brief_and_shows_error() -> None:
    page = SimpleNamespace(overlay=[], update=lambda: None)

    class _PageAwareBanner(FinancialNewsBanner):
        @property
        def page(self) -> Any:
            return page

    brief = _make_brief(
        brief_id=101,
        category=FinancialNewsCategory.PATENTE,
        headline="Primer aviso",
    )
    banner = _PageAwareBanner(briefs=[brief], on_dismiss=lambda _brief_id: False)

    banner.dismiss_current()

    assert banner.visible is True
    assert banner.current_brief is not None
    assert banner.current_brief.id == 101
    assert len(page.overlay) == 1
    snack_bar = page.overlay[0]
    assert isinstance(snack_bar, CorrectSnackBar)
    assert isinstance(snack_bar.content, ft.Text)
    assert "No se pudo ocultar" in snack_bar.content.value


def test_banner_compact_mobile_pill_renders_count_and_opens_all_view() -> None:
    opened_all = []
    single = [
        _make_brief(
            brief_id=1,
            category=FinancialNewsCategory.PATENTE,
            headline="Aviso 1",
        )
    ]
    multiple = [
        _make_brief(
            brief_id=1,
            category=FinancialNewsCategory.PATENTE,
            headline="Aviso 1",
        ),
        _make_brief(
            brief_id=2,
            category=FinancialNewsCategory.DOLAR,
            headline="Aviso 2",
        ),
    ]

    pill = FinancialNewsBanner(
        briefs=single,
        compact_mobile=True,
        on_open_all=lambda: opened_all.append("clicked"),
    )
    assert pill.visible is True
    assert pill.mobile_pill_text is not None
    assert pill.mobile_pill_text.value == "1 novedad financiera"
    assert pill.official_button is None
    assert pill.on_click is not None
    pill.on_click(None)
    assert opened_all == ["clicked"]

    pill.set_briefs(multiple)
    assert pill.mobile_pill_text is not None
    assert pill.mobile_pill_text.value == "2 novedades financieras"

    pill.set_briefs([])
    assert pill.visible is False
    assert pill.content is None


def test_banner_desktop_includes_view_all_button_when_callback_provided() -> None:
    opened_all = []
    banner = FinancialNewsBanner(
        briefs=[
            _make_brief(
                brief_id=1,
                category=FinancialNewsCategory.PATENTE,
                headline="Aviso 1",
            )
        ],
        compact_mobile=False,
        on_open_all=lambda: opened_all.append("all"),
    )

    assert banner.view_all_button is not None
    assert banner.view_all_button.on_click is not None
    banner.view_all_button.on_click(None)
    assert opened_all == ["all"]


def test_banner_production_buttons_use_native_blank_url_without_on_click() -> None:
    brief = _make_brief(
        brief_id=7,
        category=FinancialNewsCategory.PATENTE,
        headline="SUCIVE 2027",
    )

    banner = FinancialNewsBanner(briefs=[brief])

    assert banner.official_button is not None
    assert isinstance(banner.official_button.url, ft.Url)
    assert banner.official_button.url.url == "https://www.gub.uy/sucive/patente-2027"
    assert banner.official_button.url.target == ft.UrlTarget.BLANK
    assert banner.official_button.on_click is None

    assert banner.creator_button is not None
    assert isinstance(banner.creator_button.url, ft.Url)
    assert (
        banner.creator_button.url.url == "https://www.youtube.com/watch?v=ylKH1ra287A"
    )
    assert banner.creator_button.url.target == ft.UrlTarget.BLANK
    assert banner.creator_button.on_click is None


def test_launch_external_url_schedules_async_launcher_via_run_task() -> None:
    scheduled: list[Any] = []
    fake_page = SimpleNamespace(
        run_task=lambda fn, *args, **kwargs: scheduled.append((fn, args, kwargs))
    )

    launch_external_url(
        cast(Any, fake_page),
        "https://www.youtube.com/watch?v=ylKH1ra287A",
    )

    assert len(scheduled) == 1
    assert inspect.iscoroutinefunction(scheduled[0][0])
