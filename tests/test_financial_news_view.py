"""Unit tests for the FinancialNewsView (/noticias) page."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import flet as ft
import pytest

from core.session import SessionManager
from flet_types.flet_types import CorrectSnackBar
from models.financial_news_model import FinancialBrief, FinancialNewsCategory
from models.user_model import User
from views.pages.financial_news_view import FinancialNewsView


class _StubNewsController:
    def __init__(
        self,
        briefs: list[FinancialBrief],
        dismiss_result: bool = True,
    ) -> None:
        self._briefs = list(briefs)
        self.dismiss_result = dismiss_result
        self.dismissed: list[tuple[int, int]] = []
        self.requested_categories: list[FinancialNewsCategory | None] = []
        self.requested_limits: list[int] = []

    def get_active_briefs(
        self, familia_id: int, limit: int = 3
    ) -> list[FinancialBrief]:
        return self._briefs[:limit]

    def get_all_active_briefs(
        self,
        familia_id: int,
        limit: int = 12,
        category: FinancialNewsCategory | None = None,
    ) -> list[FinancialBrief]:
        self.requested_categories.append(category)
        self.requested_limits.append(limit)
        briefs = self._briefs
        if category is not None:
            briefs = [brief for brief in briefs if brief.category == category]
        return briefs[:limit]

    def dismiss_brief(self, familia_id: int, brief_id: int) -> bool:
        self.dismissed.append((familia_id, brief_id))
        if self.dismiss_result:
            self._briefs = [b for b in self._briefs if b.id != brief_id]
        return self.dismiss_result


def _make_brief(
    brief_id: int,
    category: FinancialNewsCategory,
    headline: str,
) -> FinancialBrief:
    published = datetime(2026, 12, 1, 12, 0)
    return FinancialBrief(
        id=brief_id,
        external_id=f"view-brief-{brief_id}",
        category=category,
        headline=headline,
        impact_line="Resumen práctico para el hogar.",
        official_source_name="MEF Uruguay",
        official_url="https://www.gub.uy/mef/novedad",
        published_at=published,
        expires_at=published + timedelta(days=14),
    )


@pytest.fixture
def logged_page() -> Generator[Any, None, None]:
    fake_page = SimpleNamespace(
        session=SimpleNamespace(id="test-news-view-session"),
        controls=[],
        data={},
        overlay=[],
        update=lambda: None,
    )
    user = User(
        id=1,
        familia_id=42,
        username="testuser",
        password_hash="hash",
    )
    SessionManager.login(cast(Any, fake_page), user)
    yield fake_page
    SessionManager.logout(cast(Any, fake_page))


def test_financial_news_view_filters_by_category_and_dismisses_brief(
    logged_page: Any,
) -> None:
    briefs = [
        _make_brief(1, FinancialNewsCategory.PATENTE, "Patente 2027"),
        _make_brief(2, FinancialNewsCategory.DOLAR, "Dólar BCU"),
    ]
    controller = _StubNewsController(briefs)
    router = SimpleNamespace(navigate=lambda _route: None)
    opened: list[str] = []

    view = FinancialNewsView(
        logged_page,
        router,
        news_controller=cast(Any, controller),
        on_open_url=opened.append,
    )

    assert len(view.visible_briefs) == 2
    assert len(view.cards_list.controls) == 2

    view.select_category(FinancialNewsCategory.DOLAR)
    assert [b.id for b in view.visible_briefs] == [2]
    assert len(view.cards_list.controls) == 1

    view.select_category(None)
    assert len(view.visible_briefs) == 2

    view.dismiss_brief(1)
    assert controller.dismissed == [(42, 1)]
    assert [b.id for b in view.visible_briefs] == [2]

    view.open_url("https://www.gub.uy/mef/novedad")
    assert opened == ["https://www.gub.uy/mef/novedad"]


def test_financial_news_view_category_filter_includes_briefs_beyond_initial_limit(
    logged_page: Any,
) -> None:
    briefs = [
        _make_brief(index, FinancialNewsCategory.PATENTE, f"Patente {index}")
        for index in range(1, 15)
    ]
    briefs.extend(
        [
            _make_brief(15, FinancialNewsCategory.AHORRO, "Ahorro antiguo 1"),
            _make_brief(16, FinancialNewsCategory.AHORRO, "Ahorro antiguo 2"),
        ]
    )
    controller = _StubNewsController(briefs)
    router = SimpleNamespace(navigate=lambda _route: None)
    view = FinancialNewsView(
        logged_page,
        router,
        news_controller=cast(Any, controller),
    )

    assert len(view.visible_briefs) == 12
    view.select_category(FinancialNewsCategory.AHORRO)

    assert [brief.id for brief in view.visible_briefs] == [15, 16]
    assert controller.requested_categories[-1] == FinancialNewsCategory.AHORRO
    assert controller.requested_limits[-1] == 12


def test_financial_news_view_dismiss_failure_keeps_brief_and_shows_error(
    logged_page: Any,
) -> None:
    brief = _make_brief(1, FinancialNewsCategory.PATENTE, "Patente 2027")
    controller = _StubNewsController([brief], dismiss_result=False)
    router = SimpleNamespace(navigate=lambda _route: None)
    view = FinancialNewsView(
        logged_page,
        router,
        news_controller=cast(Any, controller),
    )

    view.dismiss_brief(1)

    assert [item.id for item in view.visible_briefs] == [1]
    assert len(view.cards_list.controls) == 1
    assert len(logged_page.overlay) == 1
    snack_bar = logged_page.overlay[0]
    assert isinstance(snack_bar, CorrectSnackBar)
    assert isinstance(snack_bar.content, ft.Text)
    assert "No se pudo ocultar" in snack_bar.content.value


def test_financial_news_view_shows_empty_state_when_no_briefs(
    logged_page: Any,
) -> None:
    controller = _StubNewsController([])
    router = SimpleNamespace(navigate=lambda _route: None)

    view = FinancialNewsView(
        logged_page,
        router,
        news_controller=cast(Any, controller),
    )

    assert view.visible_briefs == []
    assert len(view.cards_list.controls) == 1


def test_financial_news_view_cards_use_native_blank_url_in_production_mode(
    logged_page: Any,
) -> None:
    brief = _make_brief(1, FinancialNewsCategory.PATENTE, "Patente 2027")
    controller = _StubNewsController([brief])
    router = SimpleNamespace(navigate=lambda _route: None)

    view = FinancialNewsView(
        logged_page,
        router,
        news_controller=cast(Any, controller),
    )

    card = cast(ft.Container, view.cards_list.controls[0])
    column = cast(ft.Column, card.content)
    actions_row = cast(ft.Row, column.controls[3])
    btn = cast(ft.TextButton, actions_row.controls[0])

    assert isinstance(btn.url, ft.Url)
    assert btn.url.url == "https://www.gub.uy/mef/novedad"
    assert btn.url.target == ft.UrlTarget.BLANK
    assert btn.on_click is None
