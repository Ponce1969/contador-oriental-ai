"""
T1 / S1 — Los snapshots mensuales nunca deben sumar UYU + USD en una cifra.

Evidencia del bug (auditoría 2026-11-30): `upsert_mes` agrupaba solo por
`categoria` y `monthly_expense_snapshots` no tenía columna de moneda, así que
1000 UYU + 10 USD en la misma categoría quedaban como un solo registro de
1010 "UYU" para la comparativa del Asesor IA.

Cobertura:
(a) upsert_mes genera una fila por (categoría, moneda) — nunca 1010.
(b) obtener_comparativa_mensual expone cifras por moneda.
(c) un mes solo USD no infla las cifras UYU.
(d) ticket_promedio se calcula por moneda.
(e) la narrativa de la IA presenta UYU y USD por separado.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import text

from models.ai_model import AIContext, CategoryMetric
from repositories.monthly_snapshot_repository import MonthlySnapshotRepository
from services.ai.ai_advisor_service import AIAdvisorService

FAM_ID = 999401
CAT = "🛒 Almacén"


def _clean_family(db_engine, fam_id: int) -> None:
    with db_engine.connect() as conn:
        conn.execute(
            text("DELETE FROM monthly_expense_snapshots WHERE familia_id = :f"),
            {"f": fam_id},
        )
        conn.execute(text("DELETE FROM expenses WHERE familia_id = :f"), {"f": fam_id})
        conn.execute(text("DELETE FROM familias WHERE id = :f"), {"f": fam_id})
        conn.execute(
            text(
                "INSERT INTO familias (id, nombre, email, activo) "
                "VALUES (:f, 'Snap Currency Test', 'snapcurrency@test.com', TRUE)"
            ),
            {"f": fam_id},
        )
        conn.commit()


def _cleanup_family(db_engine, fam_id: int) -> None:
    with db_engine.connect() as conn:
        conn.execute(
            text("DELETE FROM monthly_expense_snapshots WHERE familia_id = :f"),
            {"f": fam_id},
        )
        conn.execute(text("DELETE FROM expenses WHERE familia_id = :f"), {"f": fam_id})
        conn.execute(text("DELETE FROM familias WHERE id = :f"), {"f": fam_id})
        conn.commit()


def _add_expense(db_session, monto: str, currency: str, fecha: date, desc: str) -> None:
    db_session.execute(
        text(
            "INSERT INTO expenses (familia_id, monto, currency, fecha, descripcion, "
            "categoria, subcategoria, entorno, metodo_pago, es_recurrente, notas, "
            "pendiente) "
            "VALUES (:f, :monto, :ccy, :fecha, :desc, :cat, 'Test', 'hogar', "
            "'Efectivo', FALSE, NULL, FALSE)"
        ),
        {
            "f": FAM_ID,
            "monto": monto,
            "ccy": currency,
            "fecha": fecha,
            "desc": desc,
            "cat": CAT,
        },
    )
    db_session.flush()


def _mixed_month(db_session) -> MonthlySnapshotRepository:
    """1000 UYU + 10 USD en la misma categoría y mes (septiembre 2026)."""
    _add_expense(db_session, "1000.00", "UYU", date(2026, 9, 5), "Super UYU")
    _add_expense(db_session, "10.00", "USD", date(2026, 9, 12), "Import USD")
    repo = MonthlySnapshotRepository(db_session, FAM_ID)
    repo.upsert_mes(2026, 9)
    return repo


def test_upsert_mes_genera_una_fila_por_moneda(db_session, db_engine):
    """(a) Una fila por (categoría, moneda): 1000 y 10 por separado, nunca 1010."""
    _clean_family(db_engine, FAM_ID)
    try:
        _mixed_month(db_session)

        rows = db_session.execute(
            text(
                "SELECT COUNT(*) FROM monthly_expense_snapshots "
                "WHERE familia_id = :f AND anio = 2026 AND mes = 9"
            ),
            {"f": FAM_ID},
        ).scalar_one()
        assert rows == 2, (
            f"Se esperaban 2 filas (una por moneda) y hay {rows}: "
            "el upsert está sumando UYU + USD en una sola cifra"
        )

        det = db_session.execute(
            text(
                "SELECT currency, total_dinero, ticket_promedio "
                "FROM monthly_expense_snapshots "
                "WHERE familia_id = :f AND anio = 2026 AND mes = 9"
            ),
            {"f": FAM_ID},
        ).fetchall()
        por_moneda = {str(r.currency): Decimal(str(r.total_dinero)) for r in det}
        assert por_moneda == {"UYU": Decimal("1000.00"), "USD": Decimal("10.00")}
        assert Decimal("1010") not in por_moneda.values()
    finally:
        _cleanup_family(db_engine, FAM_ID)


def test_comparativa_mensual_expone_cifras_por_moneda(db_session, db_engine):
    """(b) La lectura devuelve una CategoryMetric por moneda con su cifra."""
    _clean_family(db_engine, FAM_ID)
    try:
        repo = _mixed_month(db_session)
        metrics = [
            m
            for m in repo.obtener_comparativa_mensual(2026, 9)
            if m.categoria == CAT
        ]
        assert len(metrics) == 2, (
            f"Se esperaban 2 métricas (UYU y USD) para {CAT} y hay {len(metrics)}"
        )
        por_moneda = {m.currency: m for m in metrics}
        assert set(por_moneda) == {"UYU", "USD"}
        assert por_moneda["UYU"].total_actual == Decimal("1000")
        assert por_moneda["USD"].total_actual == Decimal("10")
        assert Decimal("1010") not in [m.total_actual for m in metrics]
    finally:
        _cleanup_family(db_engine, FAM_ID)


def test_mes_solo_usd_no_infla_cifras_uyu(db_session, db_engine):
    """(c) Un mes solo USD no debe aparecer como gasto UYU."""
    _clean_family(db_engine, FAM_ID)
    try:
        _add_expense(db_session, "10.00", "USD", date(2026, 10, 5), "Import USD")
        repo = MonthlySnapshotRepository(db_session, FAM_ID)
        repo.upsert_mes(2026, 10)

        metrics = repo.obtener_comparativa_mensual(2026, 10)
        usd = [m for m in metrics if m.currency == "USD"]
        uyu = [m for m in metrics if m.currency == "UYU"]
        assert len(usd) == 1, "El gasto en USD debe leerse como USD"
        assert usd[0].total_actual == Decimal("10")
        # No hay gasto UYU en ese mes: la cifra UYU no puede contener los 10 USD
        assert all(m.total_actual == Decimal("0") or m.categoria != CAT for m in uyu)
        assert not any(
            m.categoria == CAT and m.total_actual == Decimal("10") for m in uyu
        )
    finally:
        _cleanup_family(db_engine, FAM_ID)


def test_ticket_promedio_se_calcula_por_moneda(db_session, db_engine):
    """(d) Ticket promedio por moneda: USD (10+20)/2 = 15, UYU 1000/1 = 1000."""
    _clean_family(db_engine, FAM_ID)
    try:
        _add_expense(db_session, "1000.00", "UYU", date(2026, 11, 5), "Super UYU")
        _add_expense(db_session, "10.00", "USD", date(2026, 11, 6), "Café USD")
        _add_expense(db_session, "20.00", "USD", date(2026, 11, 7), "Libro USD")
        repo = MonthlySnapshotRepository(db_session, FAM_ID)
        repo.upsert_mes(2026, 11)

        metrics = {
            m.currency: m
            for m in repo.obtener_comparativa_mensual(2026, 11)
            if m.categoria == CAT
        }
        assert set(metrics) == {"UYU", "USD"}
        assert metrics["UYU"].total_actual == Decimal("1000")
        assert metrics["UYU"].ticket_actual == Decimal("1000")
        assert metrics["USD"].total_actual == Decimal("30")
        assert metrics["USD"].ticket_actual == Decimal("15")
        assert metrics["USD"].cantidad_actual == 2
    finally:
        _cleanup_family(db_engine, FAM_ID)


def test_narrativa_comparativa_separa_uyu_y_usd():
    """(e) El prompt de la IA etiqueta cada cifra con su moneda, sin mezclar."""
    svc = AIAdvisorService()
    ctx = AIContext(
        comparativa_meses=[
            CategoryMetric(
                categoria=CAT,
                mes_actual=9,
                anio_actual=2026,
                total_actual=Decimal("1000"),
                cantidad_actual=1,
                ticket_actual=Decimal("1000"),
                total_anterior=Decimal("800"),
                cantidad_anterior=1,
                ticket_anterior=Decimal("800"),
                currency="UYU",
            ),
            CategoryMetric(
                categoria=CAT,
                mes_actual=9,
                anio_actual=2026,
                total_actual=Decimal("10"),
                cantidad_actual=1,
                ticket_actual=Decimal("10"),
                total_anterior=Decimal("8"),
                cantidad_anterior=1,
                ticket_anterior=Decimal("8"),
                currency="USD",
            ),
        ]
    )
    texto = svc._formatear_comparativa(ctx, pregunta="comparativa con el mes anterior")

    assert "[UYU]" in texto, f"Falta la etiqueta UYU en la narrativa:\n{texto}"
    assert "[USD]" in texto, f"Falta la etiqueta USD en la narrativa:\n{texto}"
    assert "$ 1000" in texto, f"Falta la cifra UYU en la narrativa:\n{texto}"
    assert "USD 10.00" in texto, f"Falta la cifra USD en la narrativa:\n{texto}"
