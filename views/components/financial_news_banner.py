"""Dashboard banner component for Uruguayan financial news with clear attribution."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable

import flet as ft

from flet_types.flet_types import CorrectSnackBar
from models.financial_news_model import FinancialBrief, FinancialNewsCategory

CATEGORY_LABELS: dict[FinancialNewsCategory, str] = {
    FinancialNewsCategory.PATENTE: "PATENTE",
    FinancialNewsCategory.IMPUESTOS: "IMPUESTOS",
    FinancialNewsCategory.DOLAR: "DÓLAR / BCU",
    FinancialNewsCategory.TARIFAS: "TARIFAS",
    FinancialNewsCategory.AHORRO: "AHORRO",
    FinancialNewsCategory.SALARIOS: "SALARIOS",
    FinancialNewsCategory.GENERAL: "FINANZAS UY",
}


def launch_external_url(page: ft.Page | None, url: str) -> None:
    """Safely launch an external URL using Flet 0.81's async UrlLauncher."""
    if page is None:
        return
    if hasattr(page, "run_task"):

        async def _launch() -> None:
            await ft.UrlLauncher().launch_url(url)

        page.run_task(_launch)
        return

    result = page.launch_url(url)
    if inspect.isawaitable(result):
        try:
            asyncio.get_running_loop()
            asyncio.ensure_future(result)
        except RuntimeError:
            if inspect.iscoroutine(result):
                result.close()


def build_attribution_button(
    *,
    label: str,
    icon: ft.IconData,
    target_url: str,
    on_open_url: Callable[[str], None] | None,
    font_size: float = 11.5,
    padding: ft.Padding | None = None,
) -> ft.TextButton:
    """Build an attribution TextButton with native external target and test hook."""
    return ft.TextButton(
        content=ft.Text(
            label,
            size=font_size,
            weight=ft.FontWeight.W_600,
        ),
        icon=icon,
        url=ft.Url(target_url, target=ft.UrlTarget.BLANK),
        on_click=(
            (lambda _e, target=target_url: on_open_url(target))
            if on_open_url is not None
            else None
        ),
        style=ft.ButtonStyle(padding=padding) if padding is not None else None,
    )


class FinancialNewsBanner(ft.Container):
    """Responsive financial news banner (pill on mobile, full card on desktop)."""

    def __init__(
        self,
        briefs: list[FinancialBrief] | None = None,
        on_dismiss: Callable[[int], bool | None] | None = None,
        on_open_url: Callable[[str], None] | None = None,
        compact_mobile: bool = False,
        on_open_all: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._briefs: list[FinancialBrief] = list(briefs or [])
        self._index: int = 0
        self._on_dismiss = on_dismiss
        self._on_open_url = on_open_url
        self._compact_mobile = compact_mobile
        self._on_open_all = on_open_all

        self.bgcolor = ft.Colors.BLUE_50
        self.border = ft.Border.all(1, ft.Colors.BLUE_200)

        self.official_button: ft.TextButton | None = None
        self.creator_button: ft.TextButton | None = None
        self.view_all_button: ft.TextButton | None = None
        self.prev_button: ft.IconButton | None = None
        self.next_button: ft.IconButton | None = None
        self.dismiss_button: ft.IconButton | None = None
        self.counter_text: ft.Text | None = None
        self.headline_text: ft.Text | None = None
        self.impact_text: ft.Text | None = None
        self.category_badge_text: ft.Text | None = None
        self.mobile_pill_text: ft.Text | None = None

        self._render()

    @property
    def current_brief(self) -> FinancialBrief | None:
        """Return the currently displayed brief, or None if the list is empty."""
        if not self._briefs or self._index >= len(self._briefs):
            return None
        return self._briefs[self._index]

    def set_briefs(self, briefs: list[FinancialBrief]) -> None:
        """Replace displayed briefs and reset cursor to the first item."""
        self._briefs = list(briefs)
        self._index = 0
        self._render()
        self._safe_update()

    def next_brief(self, _e: ft.ControlEvent | None = None) -> None:
        """Advance to the next brief, wrapping around at the end."""
        if len(self._briefs) <= 1:
            return
        self._index = (self._index + 1) % len(self._briefs)
        self._render()
        self._safe_update()

    def prev_brief(self, _e: ft.ControlEvent | None = None) -> None:
        """Move to the previous brief, wrapping around at the beginning."""
        if len(self._briefs) <= 1:
            return
        self._index = (self._index - 1) % len(self._briefs)
        self._render()
        self._safe_update()

    def dismiss_current(self, _e: ft.ControlEvent | None = None) -> None:
        """Dismiss the current brief, notify caller, and advance or hide banner."""
        brief = self.current_brief
        if brief is None:
            return
        if self._on_dismiss is not None and brief.id is not None:
            if self._on_dismiss(brief.id) is False:
                self._show_dismiss_error()
                return

        del self._briefs[self._index]
        if self._index >= len(self._briefs):
            self._index = 0
        self._render()
        self._safe_update()

    def _show_dismiss_error(self) -> None:
        try:
            page = self.page
            if page is None:
                return
            page.overlay.append(
                CorrectSnackBar(
                    content=ft.Text(
                        value=(
                            "❌ No se pudo ocultar la novedad financiera. "
                            "Intentá nuevamente."
                        )
                    ),
                    open=True,
                )
            )
            page.update()
        except (RuntimeError, AttributeError):
            pass

    def open_url(self, url: str) -> None:
        """Open an attribution URL via injected handler or Flet page launcher."""
        if self._on_open_url is not None:
            self._on_open_url(url)
            return
        try:
            page = self.page
        except RuntimeError:
            return
        launch_external_url(page, url)

    def _handle_open_all(self, _e: ft.ControlEvent | None = None) -> None:
        if self._on_open_all is not None:
            self._on_open_all()

    def _reset_control_refs(self) -> None:
        self.official_button = None
        self.creator_button = None
        self.view_all_button = None
        self.prev_button = None
        self.next_button = None
        self.dismiss_button = None
        self.counter_text = None
        self.headline_text = None
        self.impact_text = None
        self.category_badge_text = None
        self.mobile_pill_text = None

    def _render(self) -> None:
        self._reset_control_refs()
        brief = self.current_brief

        if brief is None:
            self.visible = False
            self.content = None
            self.on_click = None
            return

        self.visible = True

        if self._compact_mobile:
            self._render_mobile_pill()
            return

        self._render_desktop_card(brief)

    def _render_mobile_pill(self) -> None:
        count = len(self._briefs)
        label = (
            "1 novedad financiera" if count == 1 else f"{count} novedades financieras"
        )
        self.border_radius = 20
        self.padding = ft.Padding.symmetric(horizontal=12, vertical=6)
        self.on_click = self._handle_open_all

        self.mobile_pill_text = ft.Text(
            label,
            size=12,
            weight=ft.FontWeight.W_600,
            color=ft.Colors.BLUE_900,
            expand=True,
        )
        self.content = ft.Row(
            controls=[
                ft.Icon(
                    ft.Icons.CAMPAIGN_OUTLINED,
                    size=16,
                    color=ft.Colors.BLUE_800,
                ),
                self.mobile_pill_text,
                ft.Text(
                    "Ver →",
                    size=12,
                    weight=ft.FontWeight.BOLD,
                    color=ft.Colors.BLUE_700,
                ),
            ],
            spacing=8,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _render_desktop_card(self, brief: FinancialBrief) -> None:
        self.border_radius = 12
        self.padding = 14
        self.on_click = None

        category_label = CATEGORY_LABELS.get(brief.category, "FINANZAS UY")

        self.category_badge_text = ft.Text(
            category_label,
            size=10,
            weight=ft.FontWeight.BOLD,
            color=ft.Colors.BLUE_900,
        )
        badge = ft.Container(
            content=self.category_badge_text,
            bgcolor=ft.Colors.BLUE_100,
            border_radius=6,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        )

        self.dismiss_button = ft.IconButton(
            icon=ft.Icons.CLOSE,
            icon_size=16,
            tooltip="Ocultar aviso",
            icon_color=ft.Colors.BLUE_GREY_600,
            on_click=self.dismiss_current,
        )

        top_controls: list[ft.Control] = [
            ft.Icon(ft.Icons.CAMPAIGN_OUTLINED, size=18, color=ft.Colors.BLUE_800),
            badge,
        ]

        if len(self._briefs) > 1:
            self.prev_button = ft.IconButton(
                icon=ft.Icons.CHEVRON_LEFT,
                icon_size=18,
                tooltip="Aviso anterior",
                on_click=self.prev_brief,
            )
            self.counter_text = ft.Text(
                f"{self._index + 1} / {len(self._briefs)}",
                size=11,
                color=ft.Colors.BLUE_GREY_700,
            )
            self.next_button = ft.IconButton(
                icon=ft.Icons.CHEVRON_RIGHT,
                icon_size=18,
                tooltip="Siguiente aviso",
                on_click=self.next_brief,
            )
            top_controls.extend([self.prev_button, self.counter_text, self.next_button])

        top_controls.append(self.dismiss_button)

        header_row = ft.Row(
            controls=[
                ft.Row(controls=top_controls[:2], spacing=6),
                ft.Row(controls=top_controls[2:], spacing=2),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.headline_text = ft.Text(
            brief.headline,
            size=13.5,
            weight=ft.FontWeight.BOLD,
            color=ft.Colors.BLUE_GREY_900,
        )
        self.impact_text = ft.Text(
            brief.impact_line,
            size=12,
            color=ft.Colors.BLUE_GREY_800,
        )

        link_controls: list[ft.Control] = []
        button_click_handler = self.open_url if self._on_open_url is not None else None
        button_padding = ft.Padding.symmetric(horizontal=8, vertical=4)

        if brief.official_url and brief.official_source_name:
            self.official_button = build_attribution_button(
                label=f"Fuente: {brief.official_source_name}",
                icon=ft.Icons.OPEN_IN_NEW,
                target_url=brief.official_url,
                on_open_url=button_click_handler,
                font_size=11.5,
                padding=button_padding,
            )
            link_controls.append(self.official_button)

        if brief.creator_video_url and brief.creator_name:
            self.creator_button = build_attribution_button(
                label=f"Ver análisis de {brief.creator_name} en YouTube",
                icon=ft.Icons.PLAY_CIRCLE_OUTLINE,
                target_url=brief.creator_video_url,
                on_open_url=button_click_handler,
                font_size=11.5,
                padding=button_padding,
            )
            link_controls.append(self.creator_button)

        if self._on_open_all is not None:
            self.view_all_button = ft.TextButton(
                content=ft.Text(
                    "Ver todas",
                    size=11.5,
                    weight=ft.FontWeight.W_500,
                ),
                on_click=self._handle_open_all,
                style=ft.ButtonStyle(
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4)
                ),
            )
            link_controls.append(self.view_all_button)

        actions_row = ft.Row(
            controls=link_controls,
            spacing=8,
            wrap=True,
        )

        self.content = ft.Column(
            controls=[
                header_row,
                self.headline_text,
                self.impact_text,
                actions_row,
            ],
            spacing=6,
        )

    def _safe_update(self) -> None:
        try:
            if self.page:
                self.page.update()
        except (RuntimeError, AttributeError):
            pass
