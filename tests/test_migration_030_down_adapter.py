"""
T2b / blocker B1 (odd/tasks/round3-judge-followups.md, L4) — el down() de la
migración 030 debe funcionar en el camino REAL del rollback.

El rollback real (`fleting db rollback` → core/migrations.py:34-38) pasa a
down() el adaptador de core.database.get_connection():
_PostgreSQLConnectionAdapter, cuyo execute() devuelve un cursor CRUDO de
psycopg2 — con fetchone/fetchall y SIN scalar_one. El guard que agregó
ad1021d llamaba `db.execute(...).scalar_one()`, así que el rollback
revienta con AttributeError ANTES del chequeo en AMBAS ramas: con filas
no-UYU el dato sobrevive pero el operador nunca ve el mensaje de ruta
segura; con solo UYU el rollback queda IMPOSIBLE (regresión funcional).

Por eso los tests de T2 (tests/test_migration_030_down.py) no lo vieron:
usan la db_session de SQLAlchemy, que SÍ tiene scalar_one. Este archivo
ejercita el camino del ADAPTADOR:

1. adaptador psycopg2 real (mismo constructor que get_connection) con la
   transacción revertida al final → el schema del dev DB queda intacto;
2. un fake con la interfaz EXACTA del adaptador (execute → objeto con
   fetchone/fetchall y SIN scalar_one) que fija el contrato sin BD.

RED (estado actual): AttributeError — 'cursor' object has no attribute
'scalar_one' — exactamente el blocker B1, en los 4 tests.
"""

from __future__ import annotations

import importlib

import pytest

MIG030 = importlib.import_module(
    "migrations.030_add_currency_to_household_settlements"
)

# Familias ficticias: no existen en producción; viven solo en la transacción
FAM_PAYER = 999930
FAM_RECIP = 999931


@pytest.fixture
def adapter_db():
    """La MISMA conexión/adapter que usa el runner de rollback real.

    core/migrations.py:rollback_migration llama get_connection(), que para
    PostgreSQL devuelve _PostgreSQLConnectionAdapter (execute → cursor
    psycopg2 crudo, commit, close; sin scalar_one). Se usa get_connection()
    tal cual — el runner jamás hace close, solo commit — y el rollback de
    la transacción se hace al final para no dejar rastro en el dev DB.
    """
    from core.database import get_connection

    db = get_connection()
    try:
        yield db
    finally:
        # El adaptador NO expone rollback() (parte de su interfaz mínima
        # execute/commit/close): se revierte sobre el psycopg2 subyacente.
        # El ROLLBACK deshace seeds, el DROP COLUMN y cualquier cambio,
        # restaurando el schema del dev DB exactamente como estaba.
        db._conn.rollback()


def _seed_household(db) -> int:
    """Hogar + familias de prueba (hermético: solo vive en la transacción)."""
    db.execute(
        "INSERT INTO familias (id, nombre, email, activo, created_at) "
        "VALUES (%s, 'Mig 030 Adapter Payer', 'mig030_adapter_p@test.com', "
        "TRUE, NOW()) ON CONFLICT (id) DO NOTHING",
        (FAM_PAYER,),
    )
    db.execute(
        "INSERT INTO familias (id, nombre, email, activo, created_at) "
        "VALUES (%s, 'Mig 030 Adapter Recip', 'mig030_adapter_r@test.com', "
        "TRUE, NOW()) ON CONFLICT (id) DO NOTHING",
        (FAM_RECIP,),
    )
    row = db.execute(
        "INSERT INTO hogares (nombre) VALUES ('Mig 030 Adapter Test') "
        "RETURNING id"
    ).fetchone()
    return row[0]


def _insert_settlement(db, hid: int, currency: str, monto: str) -> None:
    db.execute(
        "INSERT INTO household_settlements "
        "(household_id, payer_familia_id, recipient_familia_id, "
        " monto, fecha, currency) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (hid, FAM_PAYER, FAM_RECIP, monto, "2026-05-25", currency),
    )


def _has_currency_column(db) -> bool:
    return bool(
        db.execute(
            "SELECT EXISTS ("
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'household_settlements' "
            "  AND column_name = 'currency')"
        ).fetchone()[0]
    )


def _count_non_uyu(db) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM household_settlements "
        "WHERE currency IS DISTINCT FROM 'UYU'"
    ).fetchone()[0]


def _purge_non_uyu(db) -> None:
    """Filas no-UYU ajenas: visibles solo en ESTA transacción (se revierten).

    Mismo criterio que el DELETE del test T2 en db_session: si el dev DB
    tuviera filas no-UYU de otro lado, el rollback del fixture las restaura.
    """
    db.execute(
        "DELETE FROM household_settlements WHERE currency IS DISTINCT FROM 'UYU'"
    )


def test_adapter_down_rechaza_con_filas_no_uyu(adapter_db):
    """Rama NO-UYU en el camino real: RuntimeError con mensaje, sin DROP."""
    MIG030.up(adapter_db)  # idempotente: garantiza estado post-030
    _purge_non_uyu(adapter_db)
    hid = _seed_household(adapter_db)
    _insert_settlement(adapter_db, hid, "UYU", monto="250")
    _insert_settlement(adapter_db, hid, "USD", monto="50")

    assert _count_non_uyu(adapter_db) == 1, "precondición: falta la fila USD"
    assert _has_currency_column(adapter_db), "precondición: falta currency"

    # ---- RED: AttributeError ('cursor' object has no attribute
    # 'scalar_one') en vez de RuntimeError — blocker B1 ----
    with pytest.raises(RuntimeError) as excinfo:
        MIG030.down(adapter_db)

    msg = str(excinfo.value)
    # Mensaje para el operador: tabla, moneda peligrosa y ruta segura
    assert "household_settlements" in msg, f"mensaje sin la tabla: {msg!r}"
    assert "UYU" in msg, f"mensaje sin la moneda: {msg!r}"
    assert "rollback" in msg.lower(), f"mensaje sin la ruta segura: {msg!r}"
    assert "reconcil" in msg.lower(), f"mensaje sin reconciliación: {msg!r}"

    # La columna y la moneda del pago USD sobreviven al rechazo
    assert _has_currency_column(adapter_db), "la columna no debe eliminarse"
    rows = adapter_db.execute(
        "SELECT currency FROM household_settlements "
        "WHERE household_id = %s ORDER BY id",
        (hid,),
    ).fetchall()
    assert {r[0] for r in rows} == {"UYU", "USD"}, f"monedas: {rows!r}"


def test_adapter_down_procede_con_solo_filas_uyu(adapter_db):
    """Rama solo-UYU en el camino real: sin AttributeError, DROP se ejecuta.

    En el código actual (B1) el rollback real era IMPOSIBLE acá: el
    AttributeError saltaba antes del chequeo aunque no hubiera nada que
    proteger.
    """
    MIG030.up(adapter_db)
    _purge_non_uyu(adapter_db)
    hid = _seed_household(adapter_db)
    _insert_settlement(adapter_db, hid, "UYU", monto="250")

    assert _count_non_uyu(adapter_db) == 0, "precondición: sobran filas no-UYU"
    assert _has_currency_column(adapter_db), "precondición: falta currency"

    # ---- RED: AttributeError antes del chequeo (B1) ----
    MIG030.down(adapter_db)  # debe completarse sin excepción

    assert not _has_currency_column(adapter_db), "currency debe eliminarse"
    # La fila (el pago real) sobrevive: solo se pierde la columna
    n_filas = adapter_db.execute(
        "SELECT COUNT(*) FROM household_settlements WHERE household_id = %s",
        (hid,),
    ).fetchone()[0]
    assert n_filas == 1, f"la fila del pago debe conservarse, hay {n_filas}"

    # Reversibilidad en la MISMA transacción: up() repone el estado y el
    # rollback del fixture deja el schema del dev DB idéntico al original.
    MIG030.up(adapter_db)
    assert _has_currency_column(adapter_db), "up() debe reponer currency"


# ---------------------------------------------------------------------------
# Contrato de la interfaz del adaptador (sin BD): execute() devuelve un
# objeto con fetchone/fetchall y NO tiene scalar_one — exactamente la
# interfaz que el runner real entrega a down() y contra la que B1 chocaba.
# ---------------------------------------------------------------------------


class _RawCursorResult:
    """Resultado crudo al estilo psycopg2: fetchone/fetchall, SIN scalar_one."""

    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeAdapter:
    """Interfaz EXACTA de core.database._PostgreSQLConnectionAdapter.

    execute() acepta str o TextClause (como el adaptador real, que convierte
    TextClause con str()) y devuelve un cursor crudo — NUNCA un objeto con
    scalar_one.
    """

    def __init__(self, non_uyu: int, column_exists: bool = True):
        self.non_uyu = non_uyu
        self.column_exists = column_exists
        self.dropped = False

    def execute(self, sql, params=None):
        sql = str(sql)  # el adaptador real convierte TextClause a str
        if "information_schema.columns" in sql:
            return _RawCursorResult([(self.column_exists,)])
        if "COUNT(*)" in sql:
            return _RawCursorResult([(self.non_uyu,)])
        if "DROP COLUMN" in sql:
            self.dropped = True
            self.column_exists = False
            return _RawCursorResult([])
        raise AssertionError(f"SQL inesperado en el guard de 030: {sql!r}")

    def commit(self):
        pass

    def close(self):
        pass


def test_fake_adapter_guard_rechaza_no_uyu_antes_del_drop():
    """Sin scalar_one: la rama no-UYU lanza RuntimeError ANTES del DROP."""
    db = _FakeAdapter(non_uyu=1)

    # ---- RED: AttributeError (B1) en vez de RuntimeError ----
    with pytest.raises(RuntimeError) as excinfo:
        MIG030.down(db)

    assert "household_settlements" in str(excinfo.value)
    assert not db.dropped, "el guard debe rechazar ANTES del DROP"


def test_fake_adapter_guard_procede_con_solo_uyu():
    """Sin scalar_one: la rama solo-UYU completa el DROP sin excepción."""
    db = _FakeAdapter(non_uyu=0)

    # ---- RED: AttributeError (B1) ----
    MIG030.down(db)

    assert db.dropped, "con cero filas no-UYU el DROP debe ejecutarse"
