from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from result import Err, Ok
from sqlalchemy import text

from controllers.expense_controller import ExpenseController
from controllers.installment_controller import InstallmentController
from database.tables import InstallmentPaymentTable
from models.categories import ExpenseCategory, PaymentMethod
from models.expense_model import Expense
from repositories.monthly_snapshot_repository import MonthlySnapshotRepository


@pytest.fixture
def installment_controller(db_session, setup_test_data):
    familia_id = setup_test_data["familia_id_1"]
    return InstallmentController(session=db_session, familia_id=familia_id)


def _crear_plan(
    controller: InstallmentController,
    *,
    inicio: date,
    numero_cuotas: int,
    ref_date: date = date(2026, 12, 3),
):
    result = controller.crear_compra_cuotas(
        expense=Expense(
            monto=Decimal("4000"),
            currency="UYU",
            fecha=inicio,
            descripcion="Plan declarado de prueba",
            categoria=ExpenseCategory.OTROS,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        ),
        nombre_tarjeta="OCA",
        numero_cuotas=numero_cuotas,
        mes_inicio_pago=inicio,
        ref_date=ref_date,
    )
    assert isinstance(result, Ok)
    return result.ok()


def _estados(controller, purchase_id: int, ref_date: date):
    result = controller.obtener_estado_cuotas(purchase_id, ref_date=ref_date)
    states = result.ok() if isinstance(result, Ok) else result
    return {state.numero_cuota: state for state in states}


def test_no_payment_rows_never_report_paid_even_for_old_due_dates(
    db_session, installment_controller
):
    plan = _crear_plan(
        installment_controller,
        inicio=date(2010, 1, 1),
        numero_cuotas=3,
    )

    db_session.execute(
        text(
            "UPDATE installment_purchases SET cuotas_pagadas = 3, activo = FALSE, "
            "completado = TRUE WHERE id = :purchase_id"
        ),
        {"purchase_id": plan.id},
    )
    stored_before = db_session.execute(
        text(
            "SELECT cuotas_pagadas, completado, activo "
            "FROM installment_purchases WHERE id = :purchase_id"
        ),
        {"purchase_id": plan.id},
    ).one()
    states = _estados(installment_controller, plan.id, date(2026, 12, 3))
    loaded_plans = installment_controller.obtener_todos_los_planes()
    summary = installment_controller.obtener_resumen_mes(
        2010, 1, ref_date=date(2026, 12, 3)
    )
    item = next(item for item in summary["items"] if item["purchase"].id == plan.id)
    stored_after = db_session.execute(
        text(
            "SELECT cuotas_pagadas, completado, activo "
            "FROM installment_purchases WHERE id = :purchase_id"
        ),
        {"purchase_id": plan.id},
    ).one()

    assert item["pagada"] is False
    assert item["estado"] == "VENCIDA_SIN_CONFIRMAR"
    assert plan.cuotas_pagadas == 0
    assert len(loaded_plans) == 1
    assert installment_controller.obtener_historial(plan.id) == []
    assert {state.estado for state in states.values()} == {"VENCIDA_SIN_CONFIRMAR"}
    assert stored_before == (3, True, False)
    assert stored_after == stored_before


def test_declaration_reconciles_stale_counter_on_mutation(
    db_session, installment_controller
):
    plan = _crear_plan(
        installment_controller,
        inicio=date(2010, 1, 1),
        numero_cuotas=3,
    )
    db_session.execute(
        text(
            "UPDATE installment_purchases SET cuotas_pagadas = 3, activo = FALSE, "
            "completado = TRUE WHERE id = :purchase_id"
        ),
        {"purchase_id": plan.id},
    )

    declared = installment_controller.declarar_pago_cuota(
        plan.id, numero_cuota=2, fecha_pago=date(2026, 12, 3)
    )
    stored_after = db_session.execute(
        text(
            "SELECT cuotas_pagadas, completado, activo "
            "FROM installment_purchases WHERE id = :purchase_id"
        ),
        {"purchase_id": plan.id},
    ).one()

    assert isinstance(declared, Ok)
    assert stored_after == (1, False, True)


def test_mixed_plan_state_uses_declarations_not_due_dates(installment_controller):
    plan = _crear_plan(
        installment_controller,
        inicio=date(2026, 1, 1),
        numero_cuotas=3,
        ref_date=date(2026, 2, 15),
    )
    paid = installment_controller.declarar_pago_cuota(
        plan.id, numero_cuota=1, fecha_pago=date(2026, 2, 10)
    )
    assert isinstance(paid, Ok)

    states = _estados(installment_controller, plan.id, date(2026, 2, 15))
    assert [states[n].estado for n in (1, 2, 3)] == [
        "PAGADA",
        "VENCIDA_SIN_CONFIRMAR",
        "PENDIENTE",
    ]
    assert states[1].fecha_pago == date(2026, 2, 10)


def test_explicit_middle_installment_keeps_other_states_and_real_payment_date(
    installment_controller,
):
    ref_date = date(2026, 2, 15)
    plan = _crear_plan(
        installment_controller,
        inicio=date(2026, 1, 1),
        numero_cuotas=4,
        ref_date=ref_date,
    )

    out_of_range = installment_controller.declarar_pago_cuota(
        plan.id, numero_cuota=5, fecha_pago=date(2026, 2, 10)
    )
    assert isinstance(out_of_range, Err)
    assert installment_controller.obtener_historial(plan.id) == []

    paid = installment_controller.declarar_pago_cuota(
        plan.id, numero_cuota=4, fecha_pago=date(2026, 2, 10)
    )
    assert isinstance(paid, Ok)
    assert paid.ok().numero_cuota == 4
    assert paid.ok().fecha_pago == date(2026, 2, 10)

    states = _estados(installment_controller, plan.id, ref_date)
    assert [states[n].estado for n in (1, 2, 3, 4)] == [
        "VENCIDA_SIN_CONFIRMAR",
        "VENCIDA_SIN_CONFIRMAR",
        "PENDIENTE",
        "PAGADA",
    ]
    assert states[4].fecha_pago == date(2026, 2, 10)
    saved_plan = next(
        item
        for item in installment_controller.obtener_todos_los_planes()
        if item.id == plan.id
    )
    assert saved_plan.cuotas_pagadas == 1

    summary = installment_controller.obtener_resumen_mes(2026, 4, ref_date=ref_date)
    item = next(item for item in summary["items"] if item["purchase"].id == plan.id)
    assert item["pagada"] is True
    assert item["fecha_pago"] == date(2026, 2, 10)


def test_duplicate_declaration_is_a_clean_error_and_default_date_is_today(
    installment_controller,
):
    plan = _crear_plan(
        installment_controller,
        inicio=date(2027, 1, 1),
        numero_cuotas=2,
        ref_date=date(2026, 12, 3),
    )

    first = installment_controller.declarar_pago_cuota(plan.id, numero_cuota=1)
    assert isinstance(first, Ok)
    assert first.ok().fecha_pago == date.today()

    duplicate = installment_controller.declarar_pago_cuota(plan.id, numero_cuota=1)
    assert isinstance(duplicate, Err)
    assert "IntegrityError" not in str(duplicate.err())
    assert len(installment_controller.obtener_historial(plan.id)) == 1


def test_undo_restores_overdue_state_and_preserves_other_declarations(
    installment_controller,
):
    ref_date = date(2026, 2, 15)
    plan = _crear_plan(
        installment_controller,
        inicio=date(2026, 1, 1),
        numero_cuotas=4,
        ref_date=ref_date,
    )
    assert isinstance(
        installment_controller.declarar_pago_cuota(
            plan.id, numero_cuota=1, fecha_pago=date(2026, 1, 20)
        ),
        Ok,
    )
    assert isinstance(
        installment_controller.declarar_pago_cuota(
            plan.id, numero_cuota=2, fecha_pago=date(2026, 2, 10)
        ),
        Ok,
    )

    undone = installment_controller.deshacer_pago_cuota(plan.id, numero_cuota=2)
    assert isinstance(undone, Ok)

    states = _estados(installment_controller, plan.id, ref_date)
    assert states[1].estado == "PAGADA"
    assert states[2].estado == "VENCIDA_SIN_CONFIRMAR"
    assert states[3].estado == "PENDIENTE"
    assert [
        payment.numero_cuota
        for payment in installment_controller.obtener_historial(plan.id)
    ] == [1]
    saved_plan = next(
        item
        for item in installment_controller.obtener_todos_los_planes()
        if item.id == plan.id
    )
    assert saved_plan.cuotas_pagadas == 1


def test_bulk_declaration_is_atomic_and_defaults_to_today(installment_controller):
    plan = _crear_plan(
        installment_controller,
        inicio=date(2026, 1, 1),
        numero_cuotas=4,
        ref_date=date(2026, 2, 15),
    )

    declared = installment_controller.declarar_pagos_cuotas(
        plan.id, numeros_cuotas=[1, 3]
    )
    assert isinstance(declared, Ok)
    assert [payment.numero_cuota for payment in declared.ok()] == [1, 3]
    assert all(payment.fecha_pago == date.today() for payment in declared.ok())

    invalid = installment_controller.declarar_pagos_cuotas(
        plan.id, numeros_cuotas=[2, 5], fecha_pago=date(2026, 2, 10)
    )
    assert isinstance(invalid, Err)
    history_numbers = [
        payment.numero_cuota
        for payment in installment_controller.obtener_historial(plan.id)
    ]
    assert history_numbers == [1, 3]


def test_declare_and_undo_do_not_change_expense_totals_snapshots_or_slots(
    db_session, setup_test_data, installment_controller
):
    familia_id = setup_test_data["familia_id_1"]
    inicio = date(2026, 7, 1)
    plan = _crear_plan(
        installment_controller,
        inicio=inicio,
        numero_cuotas=3,
        ref_date=date(2026, 6, 1),
    )
    expense_controller = ExpenseController(session=db_session, familia_id=familia_id)
    MonthlySnapshotRepository(db_session, familia_id).upsert_mes(
        inicio.year, inicio.month
    )

    total_before = expense_controller.get_total_by_month(inicio.year, inicio.month)
    category_before = expense_controller.get_summary_by_categories(
        year=inicio.year, month=inicio.month
    )
    summary_before = installment_controller.obtener_resumen_mes(
        inicio.year, inicio.month, ref_date=date(2026, 6, 1)
    )["totales_por_moneda"]
    snapshots_before = db_session.execute(
        text(
            "SELECT categoria, currency, total_dinero, cantidad_compras, "
            "ticket_promedio FROM monthly_expense_snapshots "
            "WHERE familia_id = :familia_id AND anio = :anio AND mes = :mes "
            "ORDER BY categoria, currency"
        ),
        {"familia_id": familia_id, "anio": inicio.year, "mes": inicio.month},
    ).all()
    slots_before = db_session.execute(
        text(
            "SELECT COUNT(*), COUNT(DISTINCT installment_number), "
            "COALESCE(SUM(monto), 0) "
            "FROM expenses WHERE familia_id = :familia_id "
            "AND installment_purchase_id = :purchase_id"
        ),
        {"familia_id": familia_id, "purchase_id": plan.id},
    ).one()

    assert slots_before == (3, 3, Decimal("4000.00"))
    assert isinstance(
        installment_controller.declarar_pago_cuota(
            plan.id, numero_cuota=2, fecha_pago=date(2026, 6, 15)
        ),
        Ok,
    )
    assert isinstance(
        installment_controller.deshacer_pago_cuota(plan.id, numero_cuota=2), Ok
    )

    assert (
        expense_controller.get_total_by_month(inicio.year, inicio.month) == total_before
    )
    assert (
        expense_controller.get_summary_by_categories(
            year=inicio.year, month=inicio.month
        )
        == category_before
    )
    assert (
        installment_controller.obtener_resumen_mes(
            inicio.year, inicio.month, ref_date=date(2026, 6, 1)
        )["totales_por_moneda"]
        == summary_before
    )
    assert (
        db_session.execute(
            text(
                "SELECT categoria, currency, total_dinero, cantidad_compras, "
                "ticket_promedio FROM monthly_expense_snapshots "
                "WHERE familia_id = :familia_id AND anio = :anio AND mes = :mes "
                "ORDER BY categoria, currency"
            ),
            {"familia_id": familia_id, "anio": inicio.year, "mes": inicio.month},
        ).all()
        == snapshots_before
    )
    assert (
        db_session.execute(
            text(
                "SELECT COUNT(*), COUNT(DISTINCT installment_number), "
                "COALESCE(SUM(monto), 0) "
                "FROM expenses WHERE familia_id = :familia_id "
                "AND installment_purchase_id = :purchase_id"
            ),
            {"familia_id": familia_id, "purchase_id": plan.id},
        ).one()
        == slots_before
    )

    assert (
        db_session.query(InstallmentPaymentTable)
        .filter(InstallmentPaymentTable.installment_purchase_id == plan.id)
        .count()
        == 0
    )
