"""Dedicated page for browsing curated Uruguayan financial news briefs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import flet as ft

from controllers.financial_news_controller import FinancialNewsController
from core.session import SessionManager
from core.state import AppState
from flet_types.flet_types import CorrectSnackBar
from models.financial_news_model import FinancialBrief, FinancialNewsCategory
from views.components.financial_news_banner import (
    CATEGORY_LABELS,
    build_attribution_button,
    launch_external_url,
)
from views.layouts.main_layout import MainLayout

_FILTER_OPTIONS: tuple[tuple[FinancialNewsCategory | None, str], ...] = (
    (None, "Todas"),
    (FinancialNewsCategory.PATENTE, "Patente"),
    (FinancialNewsCategory.IMPUESTOS, "Impuestos"),
    (FinancialNewsCategory.DOLAR, "Dólar / BCU"),
    (FinancialNewsCategory.TARIFAS, "Tarifas"),
    (FinancialNewsCategory.SALARIOS, "Salarios"),
    (FinancialNewsCategory.AHORRO, "Ahorro"),
)


class FinancialNewsView:
    """Full-page view listing active financial briefs with category filters."""

    def __init__(
        self,
        page: Any,
        router: Any,
        news_controller: FinancialNewsController | None = None,
        on_open_url: Callable[[str], None] | None = None,
    ) -> None:
        self.page = page
        self.router = router

        self._familia_id: int | None = SessionManager.get_familia_id(page)
        if not SessionManager.is_logged_in(page) or self._familia_id is None:
            router.navigate("/login")
            return

        familia_id = self._familia_id
        self.news_controller = news_controller or FinancialNewsController()
        self._on_open_url = on_open_url
        self.selected_category: FinancialNewsCategory | None = None

        self._briefs: list[FinancialBrief] = self.news_controller.get_all_active_briefs(
            familia_id=familia_id,
            limit=12,
            category=None,
        )
        self.filter_row = ft.Row(scroll=ft.ScrollMode.AUTO, spacing=8)
        self.cards_list = ft.ListView(spacing=12, expand=True)

        self._rebuild_filters()
        self._rebuild_cards()

    @property
    def visible_briefs(self) -> list[FinancialBrief]:
        """Return briefs matching the currently selected category filter."""
        if self.selected_category is None:
            return list(self._briefs)
        return [b for b in self._briefs if b.category == self.selected_category]

    def select_category(self, category: FinancialNewsCategory | None) -> None:
        """Load a bounded, ordered list of active briefs for the selected category."""
        self.selected_category = category
        familia_id = self._familia_id
        if familia_id is not None:
            self._briefs = self.news_controller.get_all_active_briefs(
                familia_id=familia_id,
                limit=12,
                category=category,
            )
        self._rebuild_filters()
        self._rebuild_cards()
        self._safe_update()

    def dismiss_brief(self, brief_id: int) -> None:
        """Persist dismissal for the family and remove brief from local state."""
        familia_id = getattr(self, "_familia_id", None)
        if familia_id is None:
            return
        if not self.news_controller.dismiss_brief(familia_id, brief_id):
            self._show_dismiss_error()
            return
        self._briefs = [b for b in self._briefs if b.id != brief_id]
        self._rebuild_cards()
        self._safe_update()

    def _show_dismiss_error(self) -> None:
        snack_bar = CorrectSnackBar(
            content=ft.Text(
                value="❌ No se pudo ocultar la novedad financiera. Intentá nuevamente."
            ),
            open=True,
        )
        self.page.overlay.append(snack_bar)
        self.page.update()

    def open_url(self, url: str) -> None:
        """Open an attribution URL via injected handler or Flet page launcher."""
        if self._on_open_url is not None:
            self._on_open_url(url)
            return
        launch_external_url(self.page, url)

    def _rebuild_filters(self) -> None:
        chips: list[ft.Control] = []
        for cat, label in _FILTER_OPTIONS:
            is_selected = self.selected_category == cat
            chips.append(
                ft.Container(
                    content=ft.Text(
                        label,
                        size=12,
                        weight=ft.FontWeight.W_600
                        if is_selected
                        else ft.FontWeight.W_400,
                        color=ft.Colors.WHITE if is_selected else ft.Colors.BLUE_900,
                    ),
                    bgcolor=ft.Colors.BLUE_700 if is_selected else ft.Colors.BLUE_50,
                    border=ft.Border.all(
                        1,
                        ft.Colors.BLUE_700 if is_selected else ft.Colors.BLUE_200,
                    ),
                    border_radius=16,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                    on_click=lambda _e, target=cat: self.select_category(target),
                )
            )
        self.filter_row.controls = chips

    def _rebuild_cards(self) -> None:
        briefs = self.visible_briefs
        if not briefs:
            self.cards_list.controls = [
                ft.Container(
                    bgcolor=ft.Colors.BLUE_GREY_50,
                    border=ft.Border.all(1, ft.Colors.BLUE_GREY_200),
                    border_radius=12,
                    padding=20,
                    content=ft.Column(
                        controls=[
                            ft.Icon(
                                ft.Icons.NEWSPAPER,
                                size=32,
                                color=ft.Colors.BLUE_GREY_400,
                            ),
                            ft.Text(
                                "No hay novedades financieras activas para mostrar.",
                                size=14,
                                weight=ft.FontWeight.W_600,
                                color=ft.Colors.BLUE_GREY_800,
                            ),
                            ft.Text(
                                "Las fuentes oficiales y canales curados se "
                                "actualizan automáticamente cada 6 horas.",
                                size=12,
                                color=ft.Colors.BLUE_GREY_600,
                            ),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                    ),
                )
            ]
            return

        self.cards_list.controls = [self._build_brief_card(b) for b in briefs]

    def _build_brief_card(self, brief: FinancialBrief) -> ft.Container:
        category_label = CATEGORY_LABELS.get(brief.category, "FINANZAS UY")
        published_label = brief.published_at.strftime("%d/%m/%Y")

        badge = ft.Container(
            content=ft.Text(
                category_label,
                size=10,
                weight=ft.FontWeight.BOLD,
                color=ft.Colors.BLUE_900,
            ),
            bgcolor=ft.Colors.BLUE_100,
            border_radius=6,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        )

        header_controls: list[ft.Control] = [
            badge,
            ft.Text(
                published_label,
                size=11,
                color=ft.Colors.BLUE_GREY_600,
            ),
        ]

        dismiss_controls: list[ft.Control] = []
        if brief.id is not None:
            target_id = brief.id
            dismiss_controls.append(
                ft.IconButton(
                    icon=ft.Icons.CLOSE,
                    icon_size=16,
                    tooltip="Ocultar aviso",
                    icon_color=ft.Colors.BLUE_GREY_600,
                    on_click=lambda _e, bid=target_id: self.dismiss_brief(bid),
                )
            )

        action_buttons: list[ft.Control] = []
        button_click_handler = self.open_url if self._on_open_url is not None else None
        if brief.official_url and brief.official_source_name:
            action_buttons.append(
                build_attribution_button(
                    label=f"Fuente: {brief.official_source_name}",
                    icon=ft.Icons.OPEN_IN_NEW,
                    target_url=brief.official_url,
                    on_open_url=button_click_handler,
                    font_size=12,
                )
            )

        if brief.creator_video_url and brief.creator_name:
            action_buttons.append(
                build_attribution_button(
                    label=f"Ver análisis de {brief.creator_name} en YouTube",
                    icon=ft.Icons.PLAY_CIRCLE_OUTLINE,
                    target_url=brief.creator_video_url,
                    on_open_url=button_click_handler,
                    font_size=12,
                )
            )

        return ft.Container(
            bgcolor=ft.Colors.WHITE,
            border=ft.Border.all(1, ft.Colors.BLUE_200),
            border_radius=12,
            padding=14,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Row(controls=header_controls, spacing=8),
                            ft.Row(controls=dismiss_controls, spacing=0),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Text(
                        brief.headline,
                        size=14,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.BLUE_GREY_900,
                    ),
                    ft.Text(
                        brief.impact_line,
                        size=12.5,
                        color=ft.Colors.BLUE_GREY_800,
                    ),
                    ft.Row(controls=action_buttons, spacing=8, wrap=True),
                ],
                spacing=6,
            ),
        )

    def _safe_update(self) -> None:
        try:
            if self.page:
                self.page.update()
        except (RuntimeError, AttributeError):
            pass

    def render(self) -> ft.Control:
        """Render the responsive financial news page wrapped in MainLayout."""
        is_mobile = AppState.device == "mobile"
        title_size = 20 if is_mobile else 26

        header = ft.Row(
            controls=[
                ft.Column(
                    controls=[
                        ft.Text(
                            "📰 Noticias Financieras (Uruguay)",
                            size=title_size,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.BLUE_GREY_900,
                        ),
                        ft.Text(
                            "Resumen de novedades oficiales y análisis recomendados "
                            "con enlace directo a cada fuente.",
                            size=12,
                            color=ft.Colors.BLUE_GREY_600,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

        body = ft.Column(
            controls=[
                header,
                self.filter_row,
                ft.Divider(height=8),
                self.cards_list,
            ],
            spacing=12,
            expand=True,
        )

        return MainLayout(self.page, body, self.router)
