from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import flet as ft
from result import Err, Ok

from models.errors import AppError
from models.installment_model import InstallmentCuotaEstado, InstallmentPurchase
from views.pages.expenses_view import ExpensesView
from views.pages.planes_view import PlanesView


class _StubInstallmentController:
    def __init__(
        self,
        plan: InstallmentPurchase,
        states: list[InstallmentCuotaEstado],
        *,
        bulk_result: Any = None,
        state_result: Any = None,
    ) -> None:
        self.plan = plan
        self.states = states
        self.bulk_result = bulk_result if bulk_result is not None else Ok([])
        self.declare_result: Any = Ok(None)
        self.undo_result: Any = Ok(None)
        self.bulk_calls: list[tuple[int, list[int], date | None]] = []
        self.declare_calls: list[tuple[int, int, date | None]] = []
        self.undo_calls: list[tuple[int, int]] = []
        self.state_reads = 0
        self.state_result = state_result
        self.monthly_items: list[dict[str, Any]] = []

    def obtener_todos_los_planes(self) -> list[InstallmentPurchase]:
        return [self.plan]

    def obtener_cuotas_pendientes(self) -> list[InstallmentPurchase]:
        return []

    def obtener_resumen_mes(self, _year: int, _month: int, ref_date=None):
        return {
            "totales_por_moneda": {"UYU": Decimal("300")},
            "cantidad": len(self.monthly_items),
            "items": self.monthly_items,
        }

    def obtener_estado_cuotas(self, _purchase_id: int):
        self.state_reads += 1
        return self.state_result if self.state_result is not None else Ok(self.states)

    def declarar_pago_cuota(self, purchase_id: int, numero_cuota: int, fecha_pago=None):
        self.declare_calls.append((purchase_id, numero_cuota, fecha_pago))
        return self.declare_result

    def declarar_pagos_cuotas(
        self, purchase_id: int, numeros_cuotas: list[int], fecha_pago=None
    ):
        self.bulk_calls.append((purchase_id, numeros_cuotas, fecha_pago))
        return self.bulk_result

    def deshacer_pago_cuota(self, purchase_id: int, numero_cuota: int):
        self.undo_calls.append((purchase_id, numero_cuota))
        return self.undo_result


class _StubExpenseController:
    def __init__(self, expense: Any) -> None:
        self.expense = expense

    def list_expenses_by_month(self, _year: int, _month: int, *, entorno: str):
        return [self.expense]


def _make_plan() -> InstallmentPurchase:
    return InstallmentPurchase(
        id=10,
        familia_id=1,
        nombre_tarjeta="Visa",
        monto_total=Decimal("300"),
        numero_cuotas=3,
        cuotas_pagadas=1,
        numeros_cuotas_declaradas={2},
        monto_por_cuota=Decimal("100"),
        fecha_compra=date(2020, 1, 1),
        mes_inicio_pago=date(2020, 2, 1),
        descripcion="Compra de prueba",
    )


def _make_states() -> list[InstallmentCuotaEstado]:
    return [
        InstallmentCuotaEstado(
            numero_cuota=1,
            monto_cuota=Decimal("100"),
            fecha_vencimiento=date(2020, 2, 1),
            estado="VENCIDA_SIN_CONFIRMAR",
        ),
        InstallmentCuotaEstado(
            numero_cuota=2,
            monto_cuota=Decimal("100"),
            fecha_vencimiento=date(2020, 3, 1),
            estado="PAGADA",
            fecha_pago=date(2024, 10, 5),
        ),
        InstallmentCuotaEstado(
            numero_cuota=3,
            monto_cuota=Decimal("100"),
            fecha_vencimiento=date(2020, 4, 1),
            estado="VENCIDA_SIN_CONFIRMAR",
        ),
    ]


def _walk_controls(control: Any):
    pending = [control]
    while pending:
        current = pending.pop()
        yield current
        pending.extend(getattr(current, "controls", None) or [])
        content = getattr(current, "content", None)
        if content is not None:
            pending.append(content)


def _texts(control: Any) -> list[str]:
    return [
        item.value
        for item in _walk_controls(control)
        if isinstance(item, ft.Text) and isinstance(item.value, str)
    ]


def _make_plan_view(
    controller: _StubInstallmentController,
) -> tuple[PlanesView, SimpleNamespace]:
    page = SimpleNamespace(overlay=[], update=lambda: None)
    view = PlanesView.__new__(PlanesView)
    view.page = page
    view.controller = controller
    view._planes_column = ft.Column(spacing=14)
    view._selected_cuotas = {}
    view._render_planes()
    return view, page


def _find_button(root: Any, label: str, data: int | None = None) -> Any:
    return next(
        control
        for control in _walk_controls(root)
        if getattr(control, "content", None) == label
        and callable(getattr(control, "on_click", None))
        and (data is None or getattr(control, "data", None) == data)
    )


def _find_date_picker(page: SimpleNamespace) -> ft.DatePicker:
    return next(
        control for control in page.overlay if isinstance(control, ft.DatePicker)
    )


def _make_expenses_view(
    controller: _StubInstallmentController, state: str, payment_date: date | None
) -> ExpensesView:
    expense = SimpleNamespace(
        descripcion="Cuota registrada",
        categoria=SimpleNamespace(value="Hogar"),
        subcategoria=None,
        metodo_pago=SimpleNamespace(value="Tarjeta de crédito"),
        es_cuota=True,
        installment_purchase_id=10,
        installment_number=1,
        fecha=date(2020, 2, 1),
        esta_pendiente=False,
        monto=Decimal("100"),
        currency="UYU",
    )
    controller.monthly_items = [
        {
            "purchase": SimpleNamespace(id=10),
            "numero_cuota": 1,
            "estado": state,
            "pagada": state == "PAGADA",
            "fecha_pago": payment_date,
            "fecha_vencimiento": date(2020, 2, 1),
        }
    ]
    view = ExpensesView.__new__(ExpensesView)
    view.controller = _StubExpenseController(expense)
    view.installment_controller = controller
    view.month_selector = SimpleNamespace(year=2020, month=2)
    view.search_input = SimpleNamespace(value="")
    view.expenses_count_label = ft.Text("")
    view.expenses_column = ft.Column(spacing=10)
    view.page = SimpleNamespace(update=lambda: None)
    view.entorno = "hogar"
    view._render_expenses(update=False)
    return view


def test_plan_cuota_labels_distinguish_overdue_and_declared_payment_date() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, _page = _make_plan_view(controller)

    rendered_text = _texts(view._planes_column)

    assert "Vencida — ¿la pagaste?" in rendered_text
    assert "La marcaste pagada el 05/10/2024" in rendered_text
    assert "✅ Pagada" not in rendered_text


def test_plan_state_read_error_shows_snackbar_without_fabricated_progress() -> None:
    controller = _StubInstallmentController(
        _make_plan(),
        _make_states(),
        state_result=Err(AppError("No se pudo leer el estado de cuotas")),
    )

    view, page = _make_plan_view(controller)

    rendered_text = _texts(view._planes_column)
    snackbar_text = [text for control in page.overlay for text in _texts(control)]
    assert any("No se pudo leer el estado de cuotas" in text for text in snackbar_text)
    assert "0/3 cuotas" not in rendered_text
    assert "Compra de prueba" not in rendered_text


def test_future_cuota_stays_pending_without_declare_or_bulk_actions() -> None:
    controller = _StubInstallmentController(
        _make_plan(),
        [
            InstallmentCuotaEstado(
                numero_cuota=3,
                monto_cuota=Decimal("100"),
                fecha_vencimiento=date(2030, 4, 1),
                estado="PENDIENTE",
            )
        ],
    )
    view, _page = _make_plan_view(controller)

    rendered_text = _texts(view._planes_column)
    rendered_controls = list(_walk_controls(view._planes_column))

    assert "Pendiente — vence el 01/04/2030" in rendered_text
    assert not any(isinstance(control, ft.Checkbox) for control in rendered_controls)
    assert not any(
        getattr(control, "content", None) == "Marcar como pagada"
        for control in rendered_controls
    )


def test_plan_progress_counts_only_declared_cuotas() -> None:
    plan = _make_plan()
    plan.cuotas_pagadas = 3  # El contador legado no es la fuente de verdad.
    controller = _StubInstallmentController(plan, _make_states())
    view, _page = _make_plan_view(controller)

    assert "1/3 cuotas" in _texts(view._planes_column)


def test_completed_plan_remains_visible_so_its_declaration_can_be_undone() -> None:
    plan = _make_plan()
    plan.cuotas_pagadas = 3
    plan.numeros_cuotas_declaradas = {1, 2, 3}
    states = [
        InstallmentCuotaEstado(
            numero_cuota=number,
            monto_cuota=Decimal("100"),
            fecha_vencimiento=date(2020, number + 1, 1),
            estado="PAGADA",
            fecha_pago=date(2024, 10, number),
        )
        for number in range(1, 4)
    ]
    controller = _StubInstallmentController(plan, states)
    view, _page = _make_plan_view(controller)

    assert "3/3 cuotas" in _texts(view._planes_column)
    assert (
        sum(
            1
            for control in _walk_controls(view._planes_column)
            if getattr(control, "content", None) == "Deshacer"
        )
        == 3
    )


def test_plan_per_cuota_actions_declare_and_undo_specific_cuotas() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, page = _make_plan_view(controller)
    picked_date = date(2025, 1, 15)

    _find_button(view._planes_column, "Marcar como pagada", data=1).on_click(None)
    picker = _find_date_picker(page)
    assert picker.value == date.today()
    assert controller.declare_calls == []
    picker.value = picked_date
    picker.on_change(None)
    _find_button(view._planes_column, "Deshacer", data=2).on_click(None)

    assert controller.declare_calls == [(10, 1, picked_date)]
    assert controller.undo_calls == [(10, 2)]
    assert controller.state_reads >= 3


def test_cancelling_single_declaration_date_picker_mutates_nothing() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, page = _make_plan_view(controller)

    _find_button(view._planes_column, "Marcar como pagada", data=1).on_click(None)
    picker = _find_date_picker(page)
    assert picker.cancel_text == "Cancelar"
    picker.open = False  # Cancel closes without firing the confirmation handler.

    assert controller.declare_calls == []
    assert controller.state_reads == 1


def test_bulk_action_declares_selected_cuotas_through_bulk_api() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, _page = _make_plan_view(controller)

    checkboxes = [
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.Checkbox)
    ]
    assert len(checkboxes) == 2
    for checkbox in checkboxes:
        checkbox.value = True
        checkbox.on_change(SimpleNamespace(control=checkbox))

    _find_button(view._planes_column, "Marcar como pagadas (2)").on_click(None)
    picker = _find_date_picker(_page)
    picked_date = date(2025, 1, 15)
    picker.value = picked_date
    picker.on_change(None)

    assert controller.bulk_calls == [(10, [1, 3], picked_date)]


def test_cancelling_bulk_date_picker_mutates_nothing() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, page = _make_plan_view(controller)
    checkbox = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.Checkbox) and control.data == 1
    )
    checkbox.value = True
    checkbox.on_change(SimpleNamespace(control=checkbox))

    _find_button(view._planes_column, "Marcar como pagadas (1)").on_click(None)
    picker = _find_date_picker(page)
    picker.open = False

    assert controller.bulk_calls == []
    assert controller.state_reads == 2


def test_bulk_error_surfaces_without_marking_any_cuota_paid() -> None:
    controller = _StubInstallmentController(
        _make_plan(), _make_states(), bulk_result=Err(AppError("No se pudo guardar"))
    )
    view, page = _make_plan_view(controller)
    checkbox = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.Checkbox) and control.data == 1
    )
    checkbox.value = True
    checkbox.on_change(SimpleNamespace(control=checkbox))
    reads_before_bulk = controller.state_reads

    _find_button(view._planes_column, "Marcar como pagadas (1)").on_click(None)
    picker = _find_date_picker(page)
    picked_date = date(2025, 1, 15)
    picker.value = picked_date
    picker.on_change(None)

    assert len(page.overlay) == 2
    assert any("No se pudo guardar" in text for text in _texts(page.overlay[-1]))
    assert controller.state_reads == reads_before_bulk
    assert controller.bulk_calls == [(10, [1], picked_date)]
    assert "Vencida — ¿la pagaste?" in _texts(view._planes_column)


def test_expenses_row_does_not_call_overdue_undeclared_cuota_paid() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view = _make_expenses_view(controller, "VENCIDA_SIN_CONFIRMAR", None)

    rendered_text = _texts(view.expenses_column)

    assert "Vencida — ¿la pagaste?" in rendered_text
    assert "✅ Pagada" not in rendered_text


def test_expenses_row_shows_declared_state_and_date() -> None:
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view = _make_expenses_view(controller, "PAGADA", date(2024, 10, 5))

    assert "La marcaste pagada el 05/10/2024" in _texts(view.expenses_column)


def test_plan_wrapped_rows_never_contain_expanded_children() -> None:
    states = _make_states() + [
        InstallmentCuotaEstado(
            numero_cuota=4,
            monto_cuota=Decimal("100"),
            fecha_vencimiento=date(2030, 5, 1),
            estado="PENDIENTE",
        )
    ]
    plan = _make_plan()
    plan.numero_cuotas = 4
    controller = _StubInstallmentController(plan, states)
    view, _page = _make_plan_view(controller)

    wrapped_rows = [
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.Row) and control.wrap is True
    ]
    assert wrapped_rows
    for row in wrapped_rows:
        for child in row.controls:
            assert not child.expand


def test_plan_cuotas_section_is_collapsible_and_preserves_expanded_state() -> None:
    plan = InstallmentPurchase(
        id=20,
        familia_id=1,
        nombre_tarjeta="OCA",
        monto_total=Decimal("15600"),
        numero_cuotas=24,
        cuotas_pagadas=0,
        numeros_cuotas_declaradas=set(),
        monto_por_cuota=Decimal("650"),
        fecha_compra=date(2026, 4, 1),
        mes_inicio_pago=date(2026, 5, 1),
        descripcion="heladera",
    )
    states = [
        InstallmentCuotaEstado(
            numero_cuota=number,
            monto_cuota=Decimal("650"),
            fecha_vencimiento=date(2026, 5, 1),
            estado="PENDIENTE",
        )
        for number in range(1, 25)
    ]
    controller = _StubInstallmentController(plan, states)
    view, _page = _make_plan_view(controller)

    tile = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.ExpansionTile)
    )
    assert tile.expanded is False

    assert tile.on_change is not None
    tile.on_change(SimpleNamespace(data=True))
    view._render_planes()

    tile_after = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.ExpansionTile)
    )
    assert tile_after.expanded is True


def test_bulk_select_all_overdue_toggles_selection_and_places_toolbar_above_list() -> (
    None
):
    controller = _StubInstallmentController(_make_plan(), _make_states())
    view, _page = _make_plan_view(controller)

    tile = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.ExpansionTile)
    )
    assert tile.controls is not None
    assert len(tile.controls) == 2
    assert _find_button(tile.controls[0], "Seleccionar todas") is not None
    assert _find_button(tile.controls[0], "Marcar como pagadas (0)") is not None

    _find_button(view._planes_column, "Seleccionar todas").on_click(None)
    assert _find_button(view._planes_column, "Marcar como pagadas (2)") is not None
    assert _find_button(view._planes_column, "Quitar selección") is not None

    _find_button(view._planes_column, "Quitar selección").on_click(None)
    assert _find_button(view._planes_column, "Marcar como pagadas (0)") is not None


def test_cuotas_expansion_tile_is_left_aligned_and_long_plan_is_scroll_bounded() -> (
    None
):
    plan = InstallmentPurchase(
        id=20,
        familia_id=1,
        nombre_tarjeta="OCA",
        monto_total=Decimal("15600"),
        numero_cuotas=24,
        cuotas_pagadas=0,
        numeros_cuotas_declaradas=set(),
        monto_por_cuota=Decimal("650"),
        fecha_compra=date(2026, 4, 1),
        mes_inicio_pago=date(2026, 5, 1),
        descripcion="heladera",
    )
    states = [
        InstallmentCuotaEstado(
            numero_cuota=1,
            monto_cuota=Decimal("650"),
            fecha_vencimiento=date(2026, 5, 1),
            estado="VENCIDA_SIN_CONFIRMAR",
        )
    ] + [
        InstallmentCuotaEstado(
            numero_cuota=number,
            monto_cuota=Decimal("650"),
            fecha_vencimiento=date(2026, 6, 1),
            estado="PENDIENTE",
        )
        for number in range(2, 25)
    ]
    controller = _StubInstallmentController(plan, states)
    view, _page = _make_plan_view(controller)

    tile = next(
        control
        for control in _walk_controls(view._planes_column)
        if isinstance(control, ft.ExpansionTile)
    )
    assert tile.expanded_alignment == ft.Alignment(-1, 0)
    assert "05/2026" in _texts(tile)
    assert tile.controls is not None
    list_container = tile.controls[-1]
    assert isinstance(list_container, ft.Container)
    assert list_container.height == 360


def test_bottom_bar_highlights_active_router_route_not_stale_global() -> None:
    from core.state import AppState
    from views.layouts.main_layout import MainLayout

    previous_route = AppState.current_route
    AppState.current_route = "/"
    try:
        layout = MainLayout.__new__(MainLayout)
        layout._page = SimpleNamespace(data={"current_route": "/planes"})
        layout._router = SimpleNamespace(
            current_route="/planes",
            navigate=lambda _: None,
        )
        nav = layout._bottom_bar()
        selected_dest = nav.destinations[nav.selected_index]
        assert "Mis Planes" in selected_dest.label
    finally:
        AppState.current_route = previous_route
