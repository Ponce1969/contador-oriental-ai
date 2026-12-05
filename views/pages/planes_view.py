"""
Vista de "Mis Planes" - Compras en cuotas con barras de progreso.
Diseño claro y cálido, alineado con el resto de la app.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import flet as ft
from result import Err, Ok

from controllers.family_member_controller import FamilyMemberController
from controllers.installment_controller import InstallmentController
from controllers.savings_goal_controller import SavingsGoalController
from core.session import SessionManager
from core.state import AppState
from models.installment_model import InstallmentCuotaEstado
from services.infrastructure.formatters import format_pesos
from views.components.date_picker_manager import DatePickerManager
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


def _texto_estado_cuota(
    estado: str,
    fecha_pago: date | None,
    fecha_vencimiento: date,
) -> str:
    """Describir el estado declarado sin inferir un pago por el vencimiento."""
    if estado == "PAGADA":
        if fecha_pago is None:
            return "La marcaste pagada"
        return f"La marcaste pagada el {fecha_pago.strftime('%d/%m/%Y')}"
    if estado == "VENCIDA_SIN_CONFIRMAR":
        return "Vencida — ¿la pagaste?"
    return f"Pendiente — vence el {fecha_vencimiento.strftime('%d/%m/%Y')}"


def _color_semaforo(ratio: float) -> str:
    """Colores semaforicos: 80%+ emerald, 40-80% amber, <40% ruby."""
    if ratio >= 0.80:
        return _EMERALD
    elif ratio >= 0.40:
        return _AMBER
    else:
        return _RUBY


def _barra_progreso(
    pagadas: int, total: int, *, has_overdue: bool = False
) -> ft.Control:
    """Barra de progreso premium con degradado y glow, fluida al 100%."""
    ratio = float(pagadas / total) if total > 0 else 0.0
    if total > 0 and pagadas >= total:
        color = _EMERALD
    elif has_overdue:
        color = _RUBY
    elif pagadas > 0:
        color = _EMERALD
    else:
        color = _GREY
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
        self._planes_column = ft.Column(
            spacing=14,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self._selected_cuotas: dict[int, set[int]] = {}
        self._expanded_plans: set[int] = set()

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
                                    "Planes de Compras en Cuotas",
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
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                scroll=ft.ScrollMode.AUTO,
            ),
            padding=12 if is_mobile else 20,
            expand=True,
        )

        self._render_planes()

        return MainLayout(
            page=self.page,
            content=content,
            router=self.router,
        )

    def _render_planes(self) -> None:
        is_mobile = AppState.device == "mobile"
        self._planes_column.controls.clear()

        planes = self.controller.obtener_todos_los_planes()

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
                                "No hay planes de cuotas registrados",
                                size=16,
                                weight=ft.FontWeight.W_600,
                                color=_DARK,
                            ),
                            ft.Text(
                                "Cuando registres una compra en cuotas, aparecerá acá.",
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

        estados_por_plan: dict[int, list[InstallmentCuotaEstado]] = {}
        for plan in planes:
            if plan.id is None:
                continue
            estado_result = self.controller.obtener_estado_cuotas(plan.id)
            match estado_result:
                case Ok(estados):
                    estados_por_plan[plan.id] = estados
                case Err(error):
                    self._show_payment_error(error)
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
                                f"{len(planes)} planes registrados)"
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
            estados_cuotas = (
                estados_por_plan.get(plan.id, []) if plan.id is not None else []
            )
            seleccionadas = (
                self._selected_cuotas.setdefault(plan.id, set())
                if plan.id is not None
                else set()
            )
            vencidas_sin_confirmar = {
                estado.numero_cuota
                for estado in estados_cuotas
                if estado.estado == "VENCIDA_SIN_CONFIRMAR"
            }
            seleccionadas.intersection_update(vencidas_sin_confirmar)

            filas_cuotas: list[ft.Control] = []
            for estado in estados_cuotas:
                if estado.estado == "PAGADA":
                    color_estado = _EMERALD
                    pill_bg = "#ECFDF5"
                    row_bg = "#F7FEFA"
                elif estado.estado == "VENCIDA_SIN_CONFIRMAR":
                    color_estado = _RUBY
                    pill_bg = "#FEF2F2"
                    row_bg = "#FFF8F8"
                else:
                    color_estado = _AMBER
                    pill_bg = "#FFFBEB"
                    row_bg = ft.Colors.TRANSPARENT

                info_izquierda = ft.Row(
                    controls=[
                        ft.Text(
                            f"Cuota {estado.numero_cuota}/{plan.numero_cuotas}",
                            size=12,
                            weight=ft.FontWeight.W_600,
                            color=_DARK,
                        ),
                        ft.Text(
                            estado.fecha_vencimiento.strftime("%m/%Y"),
                            size=11,
                            color=_GREY,
                        ),
                        ft.Container(
                            content=ft.Text(
                                _texto_estado_cuota(
                                    estado.estado,
                                    estado.fecha_pago,
                                    estado.fecha_vencimiento,
                                ),
                                size=11,
                                weight=ft.FontWeight.W_500,
                                color=color_estado,
                            ),
                            bgcolor=pill_bg,
                            border_radius=6,
                            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                        ),
                    ],
                    spacing=8,
                    run_spacing=4,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )

                acciones_fila: list[ft.Control] = []
                if estado.estado == "VENCIDA_SIN_CONFIRMAR" and plan.id is not None:
                    acciones_fila.extend(
                        [
                            ft.Checkbox(
                                value=estado.numero_cuota in seleccionadas,
                                data=estado.numero_cuota,
                                tooltip="Seleccionar para marcar varias cuotas",
                                on_change=lambda e, p=plan.id, n=estado.numero_cuota: (
                                    self._on_cuota_selection_changed(e, p, n)
                                ),
                            ),
                            ft.TextButton(
                                "Marcar como pagada",
                                data=estado.numero_cuota,
                                on_click=lambda _, pid=plan.id, n=estado.numero_cuota: (
                                    self._open_single_payment_date_picker(pid, n)
                                ),
                            ),
                        ]
                    )
                elif estado.estado == "PAGADA" and plan.id is not None:
                    acciones_fila.append(
                        ft.TextButton(
                            "Deshacer",
                            data=estado.numero_cuota,
                            on_click=lambda _, pid=plan.id, n=estado.numero_cuota: (
                                self._deshacer_pago_cuota(pid, n)
                            ),
                        )
                    )

                row_parts: list[ft.Control] = [info_izquierda]
                if acciones_fila:
                    row_parts.append(
                        ft.Row(
                            controls=acciones_fila,
                            spacing=4,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            tight=True,
                        )
                    )

                filas_cuotas.append(
                    ft.Container(
                        content=ft.Row(
                            controls=row_parts,
                            spacing=8,
                            run_spacing=4,
                            wrap=True,
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        bgcolor=row_bg,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        border=ft.Border.only(
                            bottom=ft.BorderSide(1, "#EFEAE2"),
                        ),
                    )
                )

            bulk_action: ft.Control | None = None
            if vencidas_sin_confirmar and plan.id is not None:
                todas_seleccionadas = vencidas_sin_confirmar.issubset(seleccionadas)
                overdue_set = set(vencidas_sin_confirmar)

                def _on_toggle_all(
                    _, pid: int = plan.id, nums: set[int] = overdue_set
                ) -> None:
                    self._toggle_select_all_overdue(pid, nums)

                bulk_action = ft.Container(
                    content=ft.Row(
                        controls=[
                            ft.Text(
                                "Seleccioná cuotas vencidas para confirmar.",
                                size=11,
                                color=_DARK,
                            ),
                            ft.Row(
                                controls=[
                                    ft.TextButton(
                                        (
                                            "Quitar selección"
                                            if todas_seleccionadas
                                            else "Seleccionar todas"
                                        ),
                                        on_click=_on_toggle_all,
                                    ),
                                    ft.Button(
                                        f"Marcar como pagadas ({len(seleccionadas)})",
                                        on_click=lambda _, pid=plan.id: (
                                            self._open_bulk_payment_date_picker(pid)
                                        ),
                                        disabled=not seleccionadas,
                                    ),
                                ],
                                spacing=6,
                                wrap=True,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                        ],
                        spacing=8,
                        run_spacing=6,
                        wrap=True,
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    bgcolor="#FEF2F2",
                    border=ft.Border.all(1, "#FECACA"),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    margin=ft.Margin.only(bottom=8),
                )

            cuotas_detail: ft.Control = ft.Container()
            if estados_cuotas:
                if vencidas_sin_confirmar:
                    subtitle_texto = (
                        f"{len(vencidas_sin_confirmar)} vencida(s) sin confirmar"
                    )
                    subtitle_color = _RUBY
                else:
                    pendientes = len(estados_cuotas) - pagadas
                    subtitle_texto = f"{pagadas} pagadas · {pendientes} pendientes"
                    subtitle_color = _GREY

                cuotas_list_column = ft.Column(
                    controls=filas_cuotas,
                    spacing=0,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                    scroll=ft.ScrollMode.AUTO if len(filas_cuotas) > 8 else None,
                )
                cuotas_list_container = ft.Container(
                    content=cuotas_list_column,
                    height=(300 if is_mobile else 360)
                    if len(filas_cuotas) > 8
                    else None,
                    border=ft.Border.all(1, _BORDER),
                    border_radius=8,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                )
                tile_controls: list[ft.Control] = []
                if bulk_action is not None:
                    tile_controls.append(bulk_action)
                tile_controls.append(cuotas_list_container)

                cuotas_detail = ft.ExpansionTile(
                    title=ft.Text(
                        f"Detalle de cuotas ({len(estados_cuotas)})",
                        size=12,
                        weight=ft.FontWeight.W_600,
                        color=_DARK,
                    ),
                    subtitle=ft.Text(subtitle_texto, size=11, color=subtitle_color),
                    expanded=(
                        plan.id in self._get_expanded_plans()
                        if plan.id is not None
                        else False
                    ),
                    tile_padding=ft.Padding.symmetric(horizontal=0, vertical=0),
                    controls_padding=ft.Padding.only(top=6, bottom=4),
                    expanded_alignment=ft.Alignment(-1, 0),
                    expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
                    on_change=(
                        (lambda e, pid=plan.id: self._on_plan_expand_changed(e, pid))
                        if plan.id is not None
                        else None
                    ),
                    controls=tile_controls,
                )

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
                                        size=16 if is_mobile else 20,
                                        weight=ft.FontWeight.BOLD,
                                        color=_DARK,
                                        no_wrap=True,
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
                                vertical_alignment=ft.CrossAxisAlignment.START,
                            ),
                            ft.Container(height=10),
                            _barra_progreso(
                                pagadas,
                                plan.numero_cuotas,
                                has_overdue=bool(vencidas_sin_confirmar),
                            ),
                            ft.Container(height=4),
                            cuotas_detail,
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
                                        color=(
                                            _EMERALD
                                            if plan.cuotas_restantes == 0
                                            else _RUBY
                                            if vencidas_sin_confirmar
                                            else _GREY
                                        ),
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
                                spacing=8,
                                run_spacing=4,
                                wrap=True,
                            ),
                        ],
                        spacing=2,
                        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                    ),
                    padding=14 if is_mobile else 20,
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

    def _get_expanded_plans(self) -> set[int]:
        if not hasattr(self, "_expanded_plans"):
            self._expanded_plans = set()
        return self._expanded_plans

    def _on_plan_expand_changed(self, event: ft.ControlEvent, purchase_id: int) -> None:
        raw = getattr(event, "data", None)
        is_expanded = raw if isinstance(raw, bool) else str(raw).lower() == "true"
        expanded_plans = self._get_expanded_plans()
        if is_expanded:
            expanded_plans.add(purchase_id)
        else:
            expanded_plans.discard(purchase_id)

    def _toggle_select_all_overdue(
        self, purchase_id: int, overdue_numbers: set[int]
    ) -> None:
        seleccionadas = self._selected_cuotas.setdefault(purchase_id, set())
        if overdue_numbers.issubset(seleccionadas):
            seleccionadas.difference_update(overdue_numbers)
        else:
            seleccionadas.update(overdue_numbers)
        self._render_planes()
        self.page.update()

    def _on_cuota_selection_changed(
        self, event: ft.ControlEvent, purchase_id: int, numero_cuota: int
    ) -> None:
        seleccionadas = self._selected_cuotas.setdefault(purchase_id, set())
        if event.control.value:
            seleccionadas.add(numero_cuota)
        else:
            seleccionadas.discard(numero_cuota)
        self._render_planes()
        self.page.update()

    def _open_payment_date_picker(self, on_selected: Callable[[date], None]) -> None:
        DatePickerManager.open_date_picker(self.page, date.today(), on_selected)

    def _open_single_payment_date_picker(
        self, purchase_id: int, numero_cuota: int
    ) -> None:
        self._open_payment_date_picker(
            lambda fecha_pago: self._declarar_pago_cuota(
                purchase_id, numero_cuota, fecha_pago
            )
        )

    def _open_bulk_payment_date_picker(self, purchase_id: int) -> None:
        numeros = sorted(self._selected_cuotas.get(purchase_id, set()))
        if not numeros:
            return
        self._open_payment_date_picker(
            lambda fecha_pago: self._declarar_cuotas_seleccionadas(
                purchase_id, numeros, fecha_pago
            )
        )

    def _declarar_pago_cuota(
        self, purchase_id: int, numero_cuota: int, fecha_pago: date
    ) -> None:
        result = self.controller.declarar_pago_cuota(
            purchase_id, numero_cuota, fecha_pago=fecha_pago
        )
        self._handle_payment_result(result, purchase_id, {numero_cuota})

    def _declarar_cuotas_seleccionadas(
        self, purchase_id: int, numeros: list[int], fecha_pago: date
    ) -> None:
        result = self.controller.declarar_pagos_cuotas(
            purchase_id, numeros, fecha_pago=fecha_pago
        )
        self._handle_payment_result(result, purchase_id, set(numeros))

    def _deshacer_pago_cuota(self, purchase_id: int, numero_cuota: int) -> None:
        result = self.controller.deshacer_pago_cuota(purchase_id, numero_cuota)
        self._handle_payment_result(result, purchase_id, set())

    def _handle_payment_result(
        self, result, purchase_id: int, declared_numbers: set[int]
    ) -> None:
        match result:
            case Ok(_):
                self._selected_cuotas.setdefault(purchase_id, set()).difference_update(
                    declared_numbers
                )
                self._render_planes()
                self.page.update()
            case Err(error):
                self._show_payment_error(error)

    def _show_payment_error(self, error) -> None:
        self.page.overlay.append(
            ft.SnackBar(
                ft.Text(f"❌ {error.message}"),
                open=True,
                bgcolor=ft.Colors.RED_600,
            )
        )
        self.page.update()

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
