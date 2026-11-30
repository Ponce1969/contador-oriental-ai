"""
Vista de "Mis Planes" - Compras en cuotas con barras de progreso.
Diseño claro y cálido, alineado con el resto de la app.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import flet as ft
from result import Err, Ok

from controllers.family_member_controller import FamilyMemberController
from controllers.installment_controller import InstallmentController
from controllers.savings_goal_controller import SavingsGoalController
from core.session import SessionManager
from core.state import AppState
from services.infrastructure.formatters import format_pesos
from views.components.savings_goals_card import SavingsGoalsCard
from views.layouts.main_layout import MainLayout

# ── Light Palette ───────────────────────────────────────────────────
_BG = "#F8F6FA"  # fondo general
_CARD = "#FAF8F5"  # fondo tarjetas
_DARK = "#1E293B"  # texto principal
_GREY = "#64748B"  # texto secundario
_EMERALD = "#10b981"  # positivo, progreso
_EMERALD_MINT = "#34d399"  # brillo del gradiente
_RUBY = "#e11d48"  # alerta, deuda
_AMBER = "#f59e0b"  # advertencia intermedia
_BORDER = "#E8E2D9"  # borde de tarjetas


def _color_semaforo(ratio: float) -> str:
    """Colores semaforicos: 80%+ emerald, 40-80% amber, <40% ruby."""
    if ratio >= 0.80:
        return _EMERALD
    elif ratio >= 0.40:
        return _AMBER
    else:
        return _RUBY


def _barra_progreso(pagadas: int, total: int) -> ft.Control:
    """Barra de progreso premium con degradado y glow, fluida al 100%."""
    ratio = float(pagadas / total) if total > 0 else 0.0
    color = _color_semaforo(ratio)
    celebrando = ratio >= 0.80

    pct = min(max(ratio, 0.0), 1.0)
    flex_filled = max(1, round(pct * 1000)) if pct > 0 else 0
    flex_empty = max(1, 1000 - flex_filled) if pct < 1.0 else 0

    row_controls: list[ft.Control] = []
    if flex_filled > 0:
        row_controls.append(
            ft.Container(
                expand=flex_filled,
                height=8,
                border_radius=10,
                gradient=ft.LinearGradient(
                    begin=ft.Alignment(-1, 0),
                    end=ft.Alignment(1, 0),
                    colors=[_EMERALD, _EMERALD_MINT],
                ),
                shadow=(
                    ft.BoxShadow(
                        spread_radius=2 if celebrando else 0.5,
                        blur_radius=8 if celebrando else 3,
                        color=f"{_EMERALD}44" if celebrando else f"{_EMERALD}22",
                    )
                ),
            )
        )
    if flex_empty > 0:
        row_controls.append(ft.Container(expand=flex_empty))

    return ft.Column(
        controls=[
            # Contenedor exterior con sombra glow y ancho fluido al 100%
            ft.Container(
                content=ft.Row(
                    controls=row_controls,
                    spacing=0,
                ),
                border_radius=10,
                bgcolor="#E5E7EB",
                height=8,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ),
            ft.Row(
                controls=[
                    ft.Text(
                        f"{pagadas}/{total} cuotas",
                        size=11,
                        color=color,
                        weight=ft.FontWeight.W_600,
                    ),
                ],
            ),
        ],
        spacing=4,
    )


class PlanesView:
    """Vista premium de compras en cuotas activas."""

    def __init__(self, page: ft.Page, router):
        self.page = page
        self.router = router

        if not SessionManager.is_logged_in(page):
            router.navigate("/login")
            return

        familia_id = SessionManager.get_familia_id(page)
        self.controller = InstallmentController(familia_id=familia_id)
        self.savings_controller = SavingsGoalController(familia_id=familia_id)
        self.member_controller = FamilyMemberController(familia_id=familia_id)
        self._savings_card = SavingsGoalsCard(
            self.savings_controller,
            self.member_controller,
        )
        self._planes_column = ft.Column(spacing=14)

    def render(self):
        is_mobile = AppState.device == "mobile"

        content = ft.Container(
            bgcolor=_BG,
            content=ft.Column(
                controls=[
                    ft.Container(
                        content=ft.Row(
                            controls=[
                                ft.Text(
                                    value="Mis Planes",
                                    size=22 if is_mobile else 28,
                                    weight=ft.FontWeight.BOLD,
                                    color=_DARK,
                                ),
                            ],
                        ),
                        padding=ft.Padding.only(bottom=4),
                    ),
                    ft.Text(
                        "Planificación familiar: metas de ahorro y compras en cuotas",
                        size=12,
                        color=_GREY,
                    ),
                    self._savings_card,
                    ft.Container(
                        content=ft.Row(
                            controls=[
                                ft.Icon(
                                    ft.Icons.CREDIT_CARD,
                                    size=18,
                                    color=_DARK,
                                ),
                                ft.Text(
                                    "Compras en Cuotas Activas",
                                    size=15,
                                    weight=ft.FontWeight.BOLD,
                                    color=_DARK,
                                ),
                            ],
                            spacing=6,
                        ),
                        padding=ft.Padding.only(top=10, bottom=4),
                    ),
                    self._planes_column,
                ],
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
            ),
            padding=20,
            expand=True,
        )

        self._render_planes()

        return MainLayout(
            page=self.page,
            content=content,
            router=self.router,
        )

    def _render_planes(self) -> None:
        self._planes_column.controls.clear()

        planes = self.controller.obtener_cuotas_pendientes()

        if not planes:
            self._planes_column.controls.append(
                ft.Container(
                    content=ft.Column(
                        controls=[
                            ft.Icon(
                                ft.Icons.CHECK_CIRCLE_OUTLINE,
                                size=64,
                                color=_EMERALD,
                            ),
                            ft.Text(
                                "No tenes cuotas pendientes",
                                size=16,
                                weight=ft.FontWeight.W_600,
                                color=_DARK,
                            ),
                            ft.Text(
                                "Todas tus compras estan pagas.",
                                size=12,
                                color=_GREY,
                            ),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=10,
                    ),
                    padding=60,
                    alignment=ft.Alignment(0, 0),
                )
            )
            return

        # ── Header: total del mes por moneda ──
        hoy = date.today()
        resumen_mes = self.controller.obtener_resumen_mes(
            hoy.year, hoy.month, ref_date=hoy
        )
        total_mes: dict[str, Decimal] = resumen_mes.get("totales_por_moneda", {})
        cantidad_mes = int(resumen_mes.get("cantidad", 0))

        partes_total = [
            format_pesos(total_mes[ccy], currency=ccy)
            for ccy in sorted(total_mes.keys())
        ]
        resumen_texto = (
            f"Cuotas de este mes: {' / '.join(partes_total)}"
            if partes_total
            else "Sin cuotas que venzan este mes"
        )

        self._planes_column.controls.append(
            ft.Container(
                content=ft.Row(
                    controls=[
                        ft.Icon(ft.Icons.CREDIT_CARD, color=_EMERALD, size=20),
                        ft.Text(
                            resumen_texto,
                            size=14,
                            weight=ft.FontWeight.W_600,
                            color=_DARK,
                        ),
                        ft.Text(
                            (
                                f"({cantidad_mes} cuotas este mes · "
                                f"{len(planes)} planes activos)"
                            ),
                            size=12,
                            color=_GREY,
                        ),
                    ],
                    spacing=8,
                    wrap=True,
                ),
                bgcolor="#ECFDF5",
                padding=ft.Padding(left=16, top=10, right=16, bottom=10),
                border_radius=8,
                border=ft.Border.all(1, "#A7F3D0"),
                margin=ft.Margin(left=0, top=0, right=0, bottom=12),
            ),
        )

        # ── Cards de planes ──
        for plan in sorted(planes, key=lambda p: p.cuotas_restantes):
            pagadas = plan.cuotas_pagadas_calculada
            ratio = float(pagadas / plan.numero_cuotas)
            celebrando = ratio >= 0.80
            cuota_fmt = format_pesos(plan.monto_por_cuota, currency=plan.currency)
            restante_fmt = format_pesos(plan.monto_restante, currency=plan.currency)
            inicio_str = plan.base_mes_inicio().strftime("%m/%Y")
            fin_str = (
                plan.fecha_ultima_cuota or plan.fecha_cuota(plan.numero_cuotas)
            ).strftime("%m/%Y")

            self._planes_column.controls.append(
                ft.Container(
                    content=ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.Column(
                                        controls=[
                                            ft.Text(
                                                plan.descripcion,
                                                size=15,
                                                weight=ft.FontWeight.BOLD,
                                                color=_DARK,
                                            ),
                                            ft.Text(
                                                (
                                                    f"{plan.nombre_tarjeta} · "
                                                    f"{cuota_fmt} c/u · "
                                                    f"{inicio_str} → {fin_str}"
                                                ),
                                                size=11,
                                                color=_GREY,
                                            ),
                                        ],
                                        expand=True,
                                    ),
                                    ft.Text(
                                        value=format_pesos(
                                            plan.monto_total,
                                            currency=plan.currency,
                                        ),
                                        size=20,
                                        weight=ft.FontWeight.BOLD,
                                        color=_DARK,
                                    ),
                                    ft.IconButton(
                                        icon=ft.Icons.DELETE_OUTLINE,
                                        icon_color=_RUBY,
                                        tooltip="Eliminar plan de cuotas",
                                        on_click=lambda _, p=plan: (
                                            self._confirm_delete_plan(p)
                                        ),
                                    ),
                                ],
                            ),
                            ft.Container(height=10),
                            _barra_progreso(pagadas, plan.numero_cuotas),
                            ft.Container(height=4),
                            ft.Row(
                                controls=[
                                    ft.Text(
                                        (
                                            f"Restan {plan.cuotas_restantes} cuotas "
                                            f"({restante_fmt})"
                                        ),
                                        size=11,
                                        weight=ft.FontWeight.W_600,
                                        color=_EMERALD,
                                    ),
                                    (
                                        ft.Container(
                                            content=ft.Row(
                                                controls=[
                                                    ft.Icon(
                                                        ft.Icons.LOCAL_FIRE_DEPARTMENT,
                                                        size=12,
                                                        color=_EMERALD_MINT,
                                                    ),
                                                    ft.Text(
                                                        "Casi listo!",
                                                        size=11,
                                                        weight=ft.FontWeight.W_600,
                                                        color=_EMERALD_MINT,
                                                    ),
                                                ],
                                                spacing=4,
                                            ),
                                        )
                                        if celebrando
                                        else ft.Container()
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                        ],
                        spacing=2,
                    ),
                    padding=20,
                    border_radius=12,
                    bgcolor=_CARD,
                    border=ft.Border.all(1, _BORDER),
                    shadow=ft.BoxShadow(
                        spread_radius=0,
                        blur_radius=8,
                        color="#0000001F",
                        offset=ft.Offset(0, 2),
                    ),
                    animate=ft.Animation(500, ft.AnimationCurve.EASE_OUT),
                )
            )

    def _confirm_delete_plan(self, plan) -> None:
        """Confirmar y eliminar un plan de cuotas junto con sus gastos mensuales."""
        if plan.id is None:
            return
        purchase_id = plan.id

        def _cerrar(_):
            dialog.open = False
            self.page.update()

        def _confirmar(_):
            dialog.open = False
            self.page.update()
            res = self.controller.eliminar_plan(purchase_id)
            match res:
                case Ok(_):
                    self._render_planes()
                    self.page.update()
                case Err(err):
                    self.page.overlay.append(
                        ft.SnackBar(
                            ft.Text(f"No se pudo eliminar el plan: {err}"),
                            open=True,
                            bgcolor=ft.Colors.RED_600,
                        )
                    )
                    self.page.update()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Eliminar plan de cuotas"),
            content=ft.Text(
                f"¿Eliminar '{plan.descripcion}' ({plan.numero_cuotas} cuotas)?\n"
                "Se quitarán todas sus cuotas del presupuesto mensual."
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=_cerrar),
                ft.ElevatedButton(
                    "Eliminar",
                    bgcolor=_RUBY,
                    color=ft.Colors.WHITE,
                    on_click=_confirmar,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.overlay.append(dialog)
        dialog.open = True
        self.page.update()
