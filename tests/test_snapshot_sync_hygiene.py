"""
T2 / S4 — Higiene de snapshots: re-upsert del mes origen y fallos visibles.

Evidencia (auditoría 2026-11-30): `ExpenseController.update_expense` solo
re-upserteaba el mes NUEVO (`controllers/expense_controller.py`), dejando el
snapshot del mes ORIGEN desactualizado al mover un gasto de un mes a otro; y
todos los fallos de sincronización se tragaban en silencio
(`except Exception: pass` en add/update/delete y `logger.debug` en
`InstallmentController._sync_snapshots`).

Cobertura:
(a) mover un gasto de mes A a mes B recalcula AMBOS snapshots: el mes A ya
    no incluye el gasto movido; el mes B sí lo incluye.
(b) un fallo de upsert NO rompe el flujo de actualización y se registra a
    nivel WARNING con contexto de mes (anio, mes, familia).
(c) un update sin cambio de mes hace UN solo upsert (deduplicación).
(d) add y delete también registran el fallo de upsert a WARNING.
(e) `_sync_snapshots` de cuotas registra el fallo a WARNING (antes debug).

Patrón de BD: PostgreSQL real con rollback por test (tests/conftest.py);
familia dedicada 999850 limpiada con commits reales antes/después (mismo
patrón que tests/test_monthly_snapshot_currency.py).
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from result import Ok
from sqlalchemy import text
from sqlalchemy.orm import Session

from controllers.expense_controller import ExpenseController
from controllers.installment_controller import InstallmentController
from models.categories import ExpenseCategory, PaymentMethod
from models.expense_model import Expense
from repositories.monthly_snapshot_repository import MonthlySnapshotRepository

FAM_ID = 999850
CAT = ExpenseCategory.ALMACEN
JUNIO = date(2026, 6, 15)
JULIO = date(2026, 7, 15)

EXP_LOGGER = "controllers.expense_controller"
INST_LOGGER = "controllers.installment_controller"


def _clean_family(db_engine) -> None:
    """Deja la familia 999850 limpia y la (re)crea con commit real."""
    with db_engine.connect() as conn:
        conn.execute(
            text("DELETE FROM monthly_expense_snapshots WHERE familia_id = :f"),
            {"f": FAM_ID},
        )
        conn.execute(text("DELETE FROM expenses WHERE familia_id = :f"), {"f": FAM_ID})
        conn.execute(text("DELETE FROM familias WHERE id = :f"), {"f": FAM_ID})
        conn.execute(
            text(
                "INSERT INTO familias (id, nombre, email, activo) "
                "VALUES (:f, 'Snap Hygiene Test', 'snaphygiene@test.com', TRUE)"
            ),
            {"f": FAM_ID},
        )
        conn.commit()


def _cleanup_family(db_engine) -> None:
    with db_engine.connect() as conn:
        conn.execute(
            text("DELETE FROM monthly_expense_snapshots WHERE familia_id = :f"),
            {"f": FAM_ID},
        )
        conn.execute(text("DELETE FROM expenses WHERE familia_id = :f"), {"f": FAM_ID})
        conn.execute(text("DELETE FROM familias WHERE id = :f"), {"f": FAM_ID})
        conn.commit()


@pytest.fixture
def hygiene_family(db_engine):
    """Familia dedicada 999850, limpia antes y después del test."""
    _clean_family(db_engine)
    yield FAM_ID
    _cleanup_family(db_engine)


def _expense(monto: str, fecha: date, descripcion: str) -> Expense:
    return Expense(
        monto=Decimal(monto),
        currency="UYU",
        fecha=fecha,
        descripcion=descripcion,
        categoria=CAT,
        metodo_pago=PaymentMethod.EFECTIVO,
        es_recurrente=False,
    )


def _total_mes(db_session: Session, anio: int, mes: int) -> tuple[int, Decimal]:
    """(cantidad de filas, suma de total_dinero) del snapshot de un mes."""
    row = db_session.execute(
        text(
            "SELECT COUNT(*), COALESCE(SUM(total_dinero), 0) "
            "FROM monthly_expense_snapshots "
            "WHERE familia_id = :f AND anio = :a AND mes = :m"
        ),
        {"f": FAM_ID, "a": anio, "m": mes},
    ).one()
    return int(row[0]), Decimal(str(row[1]))


def _warnings(caplog, logger_name: str) -> str:
    """Concatena los mensajes WARNING emitidos por un logger concreto."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name == logger_name and record.levelno >= logging.WARNING
    )


def test_mover_gasto_recalcula_mes_origen_y_destino(
    hygiene_family, db_session, db_engine
):
    """(a) Mover un gasto de junio a julio recalcula AMBOS snapshots."""
    ctrl = ExpenseController(session=db_session, familia_id=FAM_ID)

    res1 = ctrl.add_expense(_expense("4500", JUNIO, "Super junio"))
    assert isinstance(res1, Ok)
    res2 = ctrl.add_expense(_expense("700", JUNIO, "Café junio"))
    assert isinstance(res2, Ok)

    # Estado previo: junio incluye AMBOS gastos (4500 + 700).
    filas_junio, total_junio = _total_mes(db_session, 2026, 6)
    assert filas_junio == 1, (
        f"junio debe tener 1 fila (misma categoría) y hay {filas_junio}"
    )
    assert total_junio == Decimal("5200"), (
        f"sanity: junio previo debe sumar 5200 y suma {total_junio}"
    )

    # Mover el segundo gasto (700) de junio a julio.
    gasto = res2.ok()
    gasto.fecha = JULIO
    upd = ctrl.update_expense(gasto)
    assert upd.is_ok()

    # El mes ORIGEN ya no incluye el gasto movido.
    filas_junio2, total_junio2 = _total_mes(db_session, 2026, 6)
    assert filas_junio2 == 1, (
        f"junio debe conservar 1 fila (el gasto que quedó) y hay {filas_junio2}"
    )
    assert total_junio2 == Decimal("4500"), (
        "el snapshot de junio quedó DESACTUALIZADO tras mover el gasto: "
        f"suma {total_junio2} pero solo debía quedar 4500"
    )

    # El mes DESTINO sí incluye el gasto movido.
    filas_julio, total_julio = _total_mes(db_session, 2026, 7)
    assert filas_julio == 1, f"julio debe tener 1 fila y hay {filas_julio}"
    assert total_julio == Decimal("700"), (
        f"julio debe sumar el gasto movido (700) y suma {total_julio}"
    )


def test_update_mismo_mes_hace_un_solo_upsert(hygiene_family, db_session):
    """(c) Actualizar sin cambiar de fecha debe hacer UN solo upsert."""
    ctrl = ExpenseController(session=db_session, familia_id=FAM_ID)
    res = ctrl.add_expense(_expense("4500", JUNIO, "Gasto junio"))
    assert isinstance(res, Ok)
    gasto = res.ok()

    calls: list[tuple[int, int]] = []
    gasto.monto = Decimal("5000")
    with patch.object(
        MonthlySnapshotRepository,
        "upsert_mes",
        side_effect=lambda anio, mes: calls.append((anio, mes)),
    ):
        upd = ctrl.update_expense(gasto)

    assert upd.is_ok()
    assert calls == [(2026, 6)], (
        f"un update sin cambio de mes debe hacer 1 solo upsert y hizo {calls}"
    )


def test_update_fallo_upsert_no_rompe_y_se_registra_warning(
    hygiene_family, db_session, caplog
):
    """(b) Un fallo de upsert en update no rompe el flujo y se registra a WARNING."""
    ctrl = ExpenseController(session=db_session, familia_id=FAM_ID)
    res = ctrl.add_expense(_expense("4500", JUNIO, "Gasto junio"))
    assert isinstance(res, Ok)
    gasto = res.ok()

    gasto.fecha = JULIO
    with caplog.at_level(logging.WARNING, logger=EXP_LOGGER):
        with patch.object(
            MonthlySnapshotRepository,
            "upsert_mes",
            side_effect=RuntimeError("boom"),
        ):
            upd = ctrl.update_expense(gasto)

    # El flujo de usuario NO se rompe.
    assert upd.is_ok(), f"update_expense no debe fallar por un fallo de sync: {upd}"

    # ...y el fallo es observable en logs, con contexto de mes.
    mensajes = _warnings(caplog, EXP_LOGGER)
    assert mensajes, "el fallo de upsert debe registrarse a nivel WARNING"
    assert f"familia={FAM_ID}" in mensajes, f"falta familia en: {mensajes}"
    assert "anio=2026" in mensajes, f"falta anio en: {mensajes}"
    assert "mes=6" in mensajes, f"falta el mes origen (6) en: {mensajes}"
    assert "mes=7" in mensajes, f"falta el mes destino (7) en: {mensajes}"
    assert "boom" in mensajes, f"el error debe propagarse al log: {mensajes}"

    # La actualización de la fecha sí quedó aplicada.
    db_session.expire_all()
    fecha_db = db_session.execute(
        text("SELECT fecha FROM expenses WHERE id = :id"), {"id": gasto.id}
    ).scalar_one()
    assert fecha_db == JULIO, (
        f"la fecha debió actualizarse a {JULIO} y quedó {fecha_db}"
    )


def test_add_fallo_upsert_se_registra_warning(hygiene_family, db_session, caplog):
    """(d) add_expense registra el fallo de upsert a WARNING con el mes."""
    ctrl = ExpenseController(session=db_session, familia_id=FAM_ID)

    with caplog.at_level(logging.WARNING, logger=EXP_LOGGER):
        with patch.object(
            MonthlySnapshotRepository,
            "upsert_mes",
            side_effect=RuntimeError("boom"),
        ):
            res = ctrl.add_expense(_expense("4500", JUNIO, "Gasto junio"))

    assert res.is_ok(), f"add_expense no debe fallar por un fallo de sync: {res}"
    mensajes = _warnings(caplog, EXP_LOGGER)
    assert mensajes, "el fallo de upsert debe registrarse a nivel WARNING"
    assert f"familia={FAM_ID}" in mensajes, f"falta familia en: {mensajes}"
    assert "anio=2026" in mensajes, f"falta anio en: {mensajes}"
    assert "mes=6" in mensajes, f"falta mes en: {mensajes}"
    assert "boom" in mensajes, f"el error debe propagarse al log: {mensajes}"

    # El gasto quedó guardado pese al fallo de sync.
    db_session.expire_all()
    filas = db_session.execute(
        text("SELECT COUNT(*) FROM expenses WHERE familia_id = :f"), {"f": FAM_ID}
    ).scalar_one()
    assert filas == 1, f"el gasto debe persistir pese al fallo de sync y hay {filas}"


def test_delete_fallo_upsert_se_registra_warning(hygiene_family, db_session, caplog):
    """(d) delete_expense registra el fallo de upsert a WARNING con el mes."""
    ctrl = ExpenseController(session=db_session, familia_id=FAM_ID)
    res = ctrl.add_expense(_expense("4500", JUNIO, "Gasto junio"))
    assert isinstance(res, Ok)
    gasto_id = res.ok().id
    assert gasto_id is not None

    with caplog.at_level(logging.WARNING, logger=EXP_LOGGER):
        with patch.object(
            MonthlySnapshotRepository,
            "upsert_mes",
            side_effect=RuntimeError("boom"),
        ):
            borrado = ctrl.delete_expense(gasto_id)

    assert borrado.is_ok(), f"delete no debe fallar por un fallo de sync: {borrado}"
    mensajes = _warnings(caplog, EXP_LOGGER)
    assert mensajes, "el fallo de upsert debe registrarse a nivel WARNING"
    assert f"familia={FAM_ID}" in mensajes, f"falta familia en: {mensajes}"
    assert "anio=2026" in mensajes, f"falta anio en: {mensajes}"
    assert "mes=6" in mensajes, f"falta mes en: {mensajes}"
    assert "boom" in mensajes, f"el error debe propagarse al log: {mensajes}"


def test_sync_cuotas_fallo_upsert_se_registra_warning(
    hygiene_family, db_session, caplog
):
    """(e) _sync_snapshots de cuotas registra el fallo a WARNING (antes debug)."""
    ctrl = InstallmentController(session=db_session, familia_id=FAM_ID)

    with caplog.at_level(logging.WARNING, logger=INST_LOGGER):
        with patch.object(
            MonthlySnapshotRepository,
            "upsert_mes",
            side_effect=RuntimeError("boom"),
        ):
            ctrl._sync_snapshots({(2026, 8)})

    mensajes = _warnings(caplog, INST_LOGGER)
    assert mensajes, "el fallo de sync de cuotas debe registrarse a WARNING"
    assert f"familia={FAM_ID}" in mensajes, f"falta familia en: {mensajes}"
    assert "anio=2026" in mensajes, f"falta anio en: {mensajes}"
    assert "mes=8" in mensajes, f"falta mes en: {mensajes}"
    assert "boom" in mensajes, f"el error debe propagarse al log: {mensajes}"
