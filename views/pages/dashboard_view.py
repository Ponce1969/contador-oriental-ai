"""
Vista del Dashboard - Balance de Ingresos vs Gastos
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import flet as ft

from constants.responsive import Responsive
from controllers.exchange_rate_controller import ExchangeRateController
from controllers.expense_controller import ExpenseController
from controllers.family_member_controller import FamilyMemberController
from controllers.financial_news_controller import FinancialNewsController
from controllers.history_controller import HistoryController
from controllers.income_controller import IncomeController
from controllers.installment_controller import InstallmentController
from controllers.labor_controller import LaborController
from core.session import SessionManager
from core.state import AppState
from services.infrastructure.formatters import format_pesos
from views.components.benefits_projection_card import BenefitsProjectionCard
from views.components.financial_news_banner import FinancialNewsBanner
from views.components.month_selector import MonthSelector
from views.components.summary_renderer import SummaryRenderer
from views.layouts.main_layout import MainLayout

_MESES: dict[int, str] = {
    1: "Enero",
    2: "Febrero",
    3: "Marzo",
    4: "Abril",
    5: "Mayo",
    6: "Junio",
    7: "Julio",
    8: "Agosto",
    9: "Septiembre",
    10: "Octubre",
    11: "Noviembre",
    12: "Diciembre",
}


class DashboardView:
    """Vista del dashboard con balance de ingresos y gastos"""

    def __init__(self, page, router):
        self.page = page
        self.router = router

        # Verificar login
        if not SessionManager.is_logged_in(page):
            router.navigate("/login")
            return

        pending_invite = SessionManager.get_pending_invite(page)
        if pending_invite:
            SessionManager.clear_pending_invite(page)
            router.navigate(f"/invite?token={pending_invite}")
            return

        # Obtener familia_id de la sesión
        familia_id = SessionManager.get_familia_id(page)
        self._familia_id: int | None = familia_id

        # Controllers
        self.income_controller = IncomeController(familia_id=familia_id)
        self.expense_controller = ExpenseController(familia_id=familia_id)
        self.installment_controller = InstallmentController(familia_id=familia_id)
        self.history_controller = HistoryController(familia_id=familia_id)
        self.member_controller = FamilyMemberController(familia_id=familia_id)
        self.labor_controller = LaborController(familia_id=familia_id)
        self.financial_news_controller = FinancialNewsController()

        # Proyección de beneficios laborales
        self.benefits_card = BenefitsProjectionCard(
            labor_controller=self.labor_controller,
            member_controller=self.member_controller,
            show_header=False,
        )

        # Selector de mes y período auditado
        self.month_selector = MonthSelector(
            page=self.page,
            on_change=self._on_month_changed,
        )

        # Contenedores para los datos
        self.balance_card = ft.Container()
        self.income_card = ft.Container()
        self.expense_card = ft.Container()
        self.chart_container = ft.Container()

    def _on_month_changed(self, year: int, month: int) -> None:
        """Actualizar dashboard al cambiar mes en el selector"""
        self.router.navigate("/dashboard")

    def render(self):
        """Renderizar la vista completa"""
        # Si __init__ abortó temprano por una redirección, los controllers no existirán
        if not hasattr(self, "income_controller"):
            return ft.Container()

        # Obtener mes y año del período seleccionado
        year = self.month_selector.year
        month = self.month_selector.month
        month_name = self._get_month_name(month)

        campo_enabled = SessionManager.is_campo_enabled(self.page)

        # Totales consolidados (Hogar + Campo)
        ingresos_uyu = self._get_total_ingresos(year, month, "UYU")
        gastos_uyu = self._get_total_gastos(year, month, "UYU")
        balance_uyu = ingresos_uyu - gastos_uyu

        ingresos_usd = self._get_total_ingresos(year, month, "USD")
        gastos_usd = self._get_total_gastos(year, month, "USD")
        balance_usd = ingresos_usd - gastos_usd

        # Desglose para progressive disclosure si el modo campo está activo
        split_ingresos_ctrl = None
        split_gastos_ctrl = None
        if campo_enabled:
            g_hogar_uyu = self._get_total_gastos(year, month, "UYU", entorno="hogar")
            g_hogar_usd = self._get_total_gastos(year, month, "USD", entorno="hogar")
            g_campo_uyu = self._get_total_gastos(year, month, "UYU", entorno="campo")
            g_campo_usd = self._get_total_gastos(year, month, "USD", entorno="campo")

            i_hogar_uyu = self._get_total_ingresos(year, month, "UYU", entorno="hogar")
            i_hogar_usd = self._get_total_ingresos(year, month, "USD", entorno="hogar")
            i_campo_uyu = self._get_total_ingresos(year, month, "UYU", entorno="campo")
            i_campo_usd = self._get_total_ingresos(year, month, "USD", entorno="campo")

            def _format_parts(uyu: Decimal, usd: Decimal) -> str:
                parts = []
                if uyu > 0:
                    parts.append(format_pesos(uyu, currency="UYU"))
                if usd > 0:
                    parts.append(format_pesos(usd, currency="USD"))
                return " / ".join(parts) if parts else "$ 0"

            gh_str = _format_parts(g_hogar_uyu, g_hogar_usd)
            gc_str = _format_parts(g_campo_uyu, g_campo_usd)
            ih_str = _format_parts(i_hogar_uyu, i_hogar_usd)
            ic_str = _format_parts(i_campo_uyu, i_campo_usd)

            split_gastos_ctrl = ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Divider(height=1, color=ft.Colors.ORANGE_200),
                        ft.Row(
                            controls=[
                                ft.Text(
                                    f"🏠 Hogar: {gh_str}",
                                    size=11,
                                    color=ft.Colors.ORANGE_900,
                                ),
                                ft.Text(
                                    f"🚜 Campo: {gc_str}",
                                    size=11,
                                    color=ft.Colors.ORANGE_900,
                                    weight=ft.FontWeight.W_500,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                ),
                margin=ft.Margin.only(top=2),
            )

            split_ingresos_ctrl = ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Divider(height=1, color=ft.Colors.TEAL_200),
                        ft.Row(
                            controls=[
                                ft.Text(
                                    f"🏠 Hogar: {ih_str}",
                                    size=11,
                                    color=ft.Colors.TEAL_900,
                                ),
                                ft.Text(
                                    f"🚜 Campo: {ic_str}",
                                    size=11,
                                    color=ft.Colors.TEAL_900,
                                    weight=ft.FontWeight.W_500,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                ),
                margin=ft.Margin.only(top=2),
            )

        # Cotización y Patrimonio Consolidado
        exchange_ctrl = ExchangeRateController()
        today = date.today()
        if (year, month) == (today.year, today.month):
            compra, venta, _ = exchange_ctrl.get_display_rate()
        else:
            target_date = date(year, month, 28)
            compra, venta = exchange_ctrl.get_rate_for_date(target_date)

        patrimonio_total_uyu = balance_uyu
        equivalencia_usd: Decimal | None = None

        if compra > 0 and venta > 0:
            if balance_usd < 0:
                equivalencia_usd = balance_usd * venta
                patrimonio_total_uyu += equivalencia_usd
            else:
                equivalencia_usd = balance_usd * compra
                patrimonio_total_uyu += equivalencia_usd

        # Formatear montos
        balance_uyu_fmt = format_pesos(balance_uyu, currency="UYU")
        balance_usd_fmt = format_pesos(balance_usd, currency="USD")

        is_mobile = AppState.device == "mobile"
        title_size = 20 if is_mobile else 28

        header_title_controls = [
            ft.Text(
                value=f"📊 Dashboard - {month_name} {year}",
                size=title_size,
                weight=ft.FontWeight.BOLD,
            )
        ]
        if campo_enabled:
            header_title_controls.append(
                ft.Container(
                    content=ft.Row(
                        controls=[
                            ft.Icon(
                                ft.Icons.ALL_INCLUSIVE,
                                size=14,
                                color=ft.Colors.GREEN_800,
                            ),
                            ft.Text(
                                "Consolidado: Hogar + Campo",
                                size=11,
                                weight=ft.FontWeight.W_600,
                                color=ft.Colors.GREEN_800,
                            ),
                        ],
                        spacing=4,
                        tight=True,
                    ),
                    bgcolor=ft.Colors.GREEN_50,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                    border_radius=6,
                    border=ft.Border.all(1, ft.Colors.GREEN_200),
                )
            )

        content = ft.ListView(
            controls=[
                ft.Row(
                    controls=header_title_controls,
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    wrap=True,
                ),
                self.month_selector,
                self._build_history_hook(year, month),
                self._build_financial_news_section(is_mobile),
                ft.Divider(),
                # Tarjetas de Balance por moneda
                ft.ResponsiveRow(
                    controls=[
                        self._build_balance_card(
                            "Balance UYU",
                            balance_uyu,
                            balance_uyu_fmt,
                            ft.Colors.LIGHT_BLUE_50,
                            is_mobile,
                            "UYU",
                            patrimonio_total_uyu=patrimonio_total_uyu,
                            equivalencia=None,
                        ),
                        self._build_balance_card(
                            "Balance USD",
                            balance_usd,
                            balance_usd_fmt,
                            ft.Colors.BLUE_GREY_50,
                            is_mobile,
                            "USD",
                            patrimonio_total_uyu=patrimonio_total_uyu,
                            equivalencia=equivalencia_usd,
                        ),
                    ],
                    spacing=16,
                    run_spacing=16,
                ),
                self._build_cuotas_card(year, month),
                self._build_benefits_card(),
                # Tarjetas de Ingresos y Gastos — ResponsiveRow
                ft.ResponsiveRow(
                    controls=[
                        self._build_summary_total_card(
                            title="Ingresos",
                            icon=ft.Icons.ACCOUNT_BALANCE_WALLET,
                            icon_color=ft.Colors.TEAL_600,
                            title_color=ft.Colors.TEAL_900,
                            amount_color=ft.Colors.GREEN_600,
                            bg_color=ft.Colors.CYAN_50,
                            shadow_color=ft.Colors.TEAL_100,
                            uyu_amount=ingresos_uyu,
                            usd_amount=ingresos_usd,
                            is_mobile=is_mobile,
                            split_control=split_ingresos_ctrl,
                        ),
                        self._build_summary_total_card(
                            title="Gastos",
                            icon=ft.Icons.MONEY_OFF,
                            icon_color=ft.Colors.ORANGE_600,
                            title_color=ft.Colors.ORANGE_900,
                            amount_color=ft.Colors.DEEP_ORANGE_600,
                            bg_color=ft.Colors.ORANGE_50,
                            shadow_color=ft.Colors.ORANGE_100,
                            uyu_amount=gastos_uyu,
                            usd_amount=gastos_usd,
                            is_mobile=is_mobile,
                            split_control=split_gastos_ctrl,
                        ),
                    ],
                    spacing=16,
                    run_spacing=16,
                ),
                ft.Divider(height=24),
                # Resumen por categorías — ResponsiveRow
                ft.Text(
                    value="📈 Resumen detallado",
                    size=18 if is_mobile else 20,
                    weight=ft.FontWeight.BOLD,
                ),
                ft.ResponsiveRow(
                    controls=[
                        self._build_category_summary_card(
                            title="💰 Ingresos por categoría",
                            summary=self.income_controller.get_summary_by_categories(
                                year=year, month=month
                            ),
                            color=ft.Colors.GREEN,
                            color_bg=ft.Colors.GREEN_100,
                            title_color=ft.Colors.TEAL_700,
                            border_color=ft.Colors.TEAL_200,
                            bg_color=ft.Colors.CYAN_50,
                            empty_msg="No hay ingresos registrados",
                        ),
                        self._build_category_summary_card(
                            title="💸 Gastos por categoría",
                            summary=self.expense_controller.get_summary_by_categories(
                                year=year, month=month
                            ),
                            color=ft.Colors.RED,
                            color_bg=ft.Colors.RED_100,
                            title_color=ft.Colors.ORANGE_700,
                            border_color=ft.Colors.ORANGE_200,
                            bg_color=ft.Colors.ORANGE_50,
                            empty_msg="No hay gastos registrados",
                        ),
                    ],
                    spacing=16,
                    run_spacing=16,
                ),
            ],
            spacing=16,
        )

        return MainLayout(
            page=self.page,
            content=content,
            router=self.router,
        )

    def _build_balance_card(
        self,
        title: str,
        balance: Decimal,
        balance_fmt: str,
        bgcolor: str,
        is_mobile: bool,
        currency: str,
        patrimonio_total_uyu: Decimal = Decimal("0"),
        equivalencia: Decimal | None = None,
    ) -> ft.Container:
        """Construir tarjeta de balance para una moneda."""
        color = self._balance_color(balance, patrimonio_total_uyu, currency)
        icon = self._balance_icon(balance, patrimonio_total_uyu, currency)
        msg = self._balance_msg(balance, currency, patrimonio_total_uyu)

        # Si hay equivalencia, la mostramos chiquito al lado o abajo
        equiv_text = None
        if equivalencia is not None:
            equiv_fmt = format_pesos(equivalencia, currency="UYU")
            equiv_text = ft.Text(
                value=f"(≈ {equiv_fmt})",
                size=12 if is_mobile else 14,
                color=ft.Colors.BLUE_GREY_400,
                weight=ft.FontWeight.W_500,
            )

        column_controls = [
            ft.Text(
                value=title,
                size=14 if is_mobile else 16,
                color=ft.Colors.BLUE_GREY_700,
            ),
            ft.Text(
                value=balance_fmt,
                size=28 if is_mobile else 36,
                weight=ft.FontWeight.BOLD,
                color=color,
            ),
        ]

        if equiv_text:
            column_controls.append(equiv_text)

        column_controls.append(
            ft.Text(
                value=msg,
                size=12 if is_mobile else 14,
                italic=True,
                color=color,
            )
        )

        return ft.Container(
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Icon(
                                icon=icon,
                                color=color,
                                size=36 if is_mobile else 40,
                            ),
                            ft.Column(
                                controls=column_controls,
                                spacing=4,
                                expand=True,
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=16,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
            ),
            padding=20 if is_mobile else 30,
            bgcolor=bgcolor,
            border_radius=15,
            margin=ft.Margin.only(bottom=16),
            shadow=ft.BoxShadow(
                spread_radius=1,
                blur_radius=8,
                color=ft.Colors.BLUE_GREY_100,
            ),
            col=Responsive.COL_HALF,
        )

    def _balance_color(
        self, balance: Decimal, patrimonio_total: Decimal, currency: str
    ) -> str:
        if balance > 0:
            return ft.Colors.GREEN
        if balance < 0:
            if currency == "USD" and patrimonio_total >= 0:
                return ft.Colors.ORANGE_600  # Es negativo pero hay respaldo
            return ft.Colors.RED
        return ft.Colors.ORANGE

    def _balance_icon(
        self, balance: Decimal, patrimonio_total: Decimal, currency: str
    ) -> str:
        if balance > 0:
            return ft.Icons.TRENDING_UP
        if balance < 0:
            if currency == "USD" and patrimonio_total >= 0:
                return ft.Icons.SWAP_HORIZ  # Refleja conversión
            return ft.Icons.TRENDING_DOWN
        return ft.Icons.TRENDING_FLAT

    def _balance_msg(
        self, balance: Decimal, currency: str, patrimonio_total: Decimal
    ) -> str:
        if balance > 0:
            return "¡Excelente! Tienes un superávit"
        if balance < 0:
            if currency == "USD" and patrimonio_total >= 0:
                return "Saldo cubierto por cuenta en pesos"
            return f"⚠️ Atención: Gastos superan ingresos en {currency}"
        return "Balance equilibrado"

    def _build_summary_total_card(
        self,
        title: str,
        icon: str,
        icon_color: str,
        title_color: str,
        amount_color: str,
        bg_color: str,
        shadow_color: str,
        uyu_amount: Decimal,
        usd_amount: Decimal,
        is_mobile: bool,
        split_control: ft.Control | None = None,
    ) -> ft.Container:
        """Construir tarjeta de totales (Ingresos/Gastos) mostrando UYU y USD."""
        amounts = []
        if uyu_amount > 0 or usd_amount == 0:
            amounts.append(
                ft.Text(
                    value=format_pesos(uyu_amount, currency="UYU"),
                    size=24 if is_mobile else 28,
                    weight=ft.FontWeight.BOLD,
                    color=amount_color,
                )
            )
        if usd_amount > 0:
            amounts.append(
                ft.Text(
                    value=format_pesos(usd_amount, currency="USD"),
                    size=20 if is_mobile else 24,
                    weight=ft.FontWeight.BOLD,
                    color=amount_color,
                )
            )

        card_content = [
            ft.Row(
                controls=[
                    ft.Icon(
                        icon=icon,
                        color=icon_color,
                        size=28,
                    ),
                    ft.Text(
                        value=title,
                        size=16,
                        weight=ft.FontWeight.BOLD,
                        color=title_color,
                    ),
                ],
                spacing=10,
            ),
            *amounts,
        ]
        if split_control is not None:
            card_content.append(split_control)

        return ft.Container(
            content=ft.Column(
                controls=card_content,
                spacing=10,
                horizontal_alignment=ft.CrossAxisAlignment.START,
            ),
            padding=16,
            bgcolor=bg_color,
            border_radius=10,
            shadow=ft.BoxShadow(
                spread_radius=1,
                blur_radius=6,
                color=shadow_color,
            ),
            col=Responsive.COL_HALF,
        )

    def _build_category_summary_card(
        self,
        title: str,
        summary: dict[tuple[str, str], Decimal],
        color: str,
        color_bg: str,
        title_color: str,
        border_color: str,
        bg_color: str,
        empty_msg: str,
    ) -> ft.Container:
        """Construir card de resumen por categoría separado por moneda."""
        by_currency: dict[str, dict[str, Decimal]] = {}
        for (categoria, currency), monto in summary.items():
            by_currency.setdefault(currency, {})[categoria] = monto

        controls: list[ft.Control] = [
            ft.Text(
                value=title,
                size=14,
                weight=ft.FontWeight.BOLD,
                color=title_color,
            ),
            ft.Divider(),
        ]

        if not by_currency:
            controls.append(
                ft.Text(value=empty_msg, italic=True, color=ft.Colors.GREY_600)
            )
        else:
            for currency in sorted(by_currency.keys()):
                controls.append(
                    ft.Text(
                        value="UYU" if currency == "UYU" else "USD",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.BLUE_GREY_600,
                    )
                )
                controls.append(
                    SummaryRenderer.render(
                        by_currency[currency],
                        color=color,
                        color_bg=color_bg,
                        currency=currency,
                        empty_msg="No hay registros",
                    )
                )
                controls.append(ft.Divider(height=8))

        return ft.Container(
            content=ft.ListView(
                controls=controls,
                spacing=10,
            ),
            padding=14,
            bgcolor=bg_color,
            border=ft.Border.all(2, border_color),
            border_radius=10,
            height=280,
            col=Responsive.COL_HALF,
        )

    def _build_history_hook(self, year: int, month: int) -> ft.Container:
        """Strip con los últimos 3 meses y link al Historial completo."""
        try:
            data = self.history_controller.get_last_3_months()
        except Exception:
            return ft.Container()

        if not data.meses:
            return ft.Container()

        # Armar strip: "Mayo: $890 / USD 100 | ..."
        strip_parts: list[str] = []
        for m in data.meses:
            gastos_uyu = m.total_gastos.get("UYU", Decimal("0"))
            part = f"{m.label}: {format_pesos(gastos_uyu, currency='UYU')}"
            if m.total_gastos.get("USD"):
                part += f" / {format_pesos(m.total_gastos['USD'], currency='USD')}"
            strip_parts.append(part)

        strip_text = "  |  ".join(strip_parts)

        return ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.ASSESSMENT, size=18, color=ft.Colors.INDIGO_600),
                    ft.Text(
                        value=strip_text,
                        size=12 if AppState.device == "mobile" else 13,
                        color=ft.Colors.BLUE_GREY_700,
                        expand=True,
                    ),
                    ft.TextButton(
                        content=ft.Text(
                            value="Ver historial →",
                            size=12,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.INDIGO_600,
                        ),
                        on_click=lambda _: self.router.navigate("/history"),
                    ),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.symmetric(horizontal=14, vertical=8),
            bgcolor=ft.Colors.INDIGO_50,
            border_radius=10,
            border=ft.Border.all(1, ft.Colors.INDIGO_200),
        )

    def _build_cuotas_card(self, year: int, month: int) -> ft.Container:
        """Card informativo de cuotas del período (ya incluidas en Gastos)."""
        resumen: dict[str, Any]
        try:
            resumen = self.installment_controller.obtener_resumen_mes(year, month)
        except Exception:
            resumen = {"totales_por_moneda": {}, "cantidad": 0, "items": []}

        cantidad = int(resumen.get("cantidad", 0))
        if cantidad == 0:
            return ft.Container()  # Sin cuotas en el período

        total_mes: dict[str, Decimal] = resumen.get("totales_por_moneda", {})
        partes_cuotas = [
            format_pesos(total_mes[ccy], currency=ccy)
            for ccy in sorted(total_mes.keys())
        ]
        month_name = self._get_month_name(month)

        return ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(
                        ft.Icons.CREDIT_CARD,
                        color=ft.Colors.BLUE_600,
                        size=22,
                    ),
                    ft.Text(
                        f"Cuotas de {month_name} {year}: {' / '.join(partes_cuotas)}",
                        size=14,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.BLUE_700,
                    ),
                    ft.Text(
                        f"({cantidad} cuotas · incluidas en Gastos)",
                        size=12,
                        color=ft.Colors.GREY_600,
                    ),
                ],
                spacing=8,
                wrap=True,
            ),
            padding=12,
            bgcolor=ft.Colors.BLUE_50,
            border_radius=10,
            margin=ft.Margin.only(bottom=12),
            on_click=lambda _: self.router.navigate("/planes"),
        )

    def _get_total_ingresos(
        self, year: int, month: int, currency: str, entorno: str | None = None
    ) -> Decimal:
        """Obtener total de ingresos del mes para una moneda."""
        totals = self.income_controller.get_total_by_month(
            year, month, currency=currency, entorno=entorno
        )
        return totals.get(currency, Decimal("0"))

    def _get_total_gastos(
        self, year: int, month: int, currency: str, entorno: str | None = None
    ) -> Decimal:
        """Obtener total de gastos del mes para una moneda."""
        totals = self.expense_controller.get_total_by_month(
            year, month, currency=currency, entorno=entorno
        )
        return totals.get(currency, Decimal("0"))

    def _get_month_name(self, month: int) -> str:
        """Obtener nombre del mes en español"""
        months = {
            1: "Enero",
            2: "Febrero",
            3: "Marzo",
            4: "Abril",
            5: "Mayo",
            6: "Junio",
            7: "Julio",
            8: "Agosto",
            9: "Septiembre",
            10: "Octubre",
            11: "Noviembre",
            12: "Diciembre",
        }
        return months.get(month, "")

    def _build_benefits_card(self) -> ft.Control:
        """Construye el panel desplegable de previsión de beneficios laborales."""
        return ft.ExpansionTile(
            leading=ft.Icon(
                ft.Icons.CARD_GIFTCARD,
                color=ft.Colors.PURPLE_700,
            ),
            title=ft.Text(
                "Aguinaldos y Vacacionales",
                weight=ft.FontWeight.BOLD,
                size=15,
                color=ft.Colors.PURPLE_900,
            ),
            subtitle=ft.Text(
                "Estimación para los integrantes del hogar.",
                size=12,
                color=ft.Colors.PURPLE_700,
            ),
            expanded=False,
            controls=[
                ft.Container(
                    content=self.benefits_card,
                    padding=ft.Padding.only(top=6, bottom=6),
                )
            ],
            bgcolor=ft.Colors.PURPLE_50,
            collapsed_bgcolor=ft.Colors.PURPLE_50,
            collapsed_icon_color=ft.Colors.PURPLE_700,
            icon_color=ft.Colors.PURPLE_700,
            shape=ft.RoundedRectangleBorder(radius=10),
            collapsed_shape=ft.RoundedRectangleBorder(radius=10),
        )

    def _build_financial_news_section(self, is_mobile: bool) -> ft.Control:
        """Build responsive financial news banner (pill on mobile, card on desktop)."""
        familia_id = getattr(self, "_familia_id", None)
        if familia_id is None:
            return FinancialNewsBanner(briefs=[], compact_mobile=is_mobile)
        briefs = self.financial_news_controller.get_active_briefs(
            familia_id=familia_id,
            limit=3,
        )
        return FinancialNewsBanner(
            briefs=briefs,
            compact_mobile=is_mobile,
            on_dismiss=lambda brief_id: self.financial_news_controller.dismiss_brief(
                familia_id,
                brief_id,
            ),
            on_open_all=lambda: self.router.navigate("/noticias"),
        )
