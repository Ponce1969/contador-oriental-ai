"""
T2 / S2 (JD-B-002) — el down() de la migración 030 debe NEGARSE a borrar la
columna currency cuando existan filas que no sean UYU.

Evidencia del juez (odd/tasks/round3-judge-followups.md, S2):
`migrations/030_add_currency_to_household_settlements.py` down() solo hacía
DROP COLUMN IF EXISTS currency. Un rollback + re-migrar relabelaba cada
settlement USD como UYU (up() re-agrega la columna NOT NULL DEFAULT 'UYU'),
destruyendo la moneda de pagos REALES y reinstalando el neteo mixto que la
030 existe para arreglar.

Asimetría de seguridad con la 029: los snapshots mensuales son datos
DERIVADOS (el down() de 029 los colapsa y se regeneran solos), pero
household_settlements registra transacciones reales — su moneda es dato
primario y no puede colapsarse ni falsificarse. down() solo procede cuando
CERO filas difieren de 'UYU'; con filas no-UYU falla con un mensaje para el
operador que nombra la ruta segura.

Todo corre dentro de la transacción de `db_session` (el DDL de PostgreSQL es
transaccional): el rollback del fixture restaura el schema del dev DB
(migración 030 aplicada) intacto. Nunca se ejecuta `fleting db rollback`.
"""

from __future__ import annotations

import importlib

import pytest
from sqlalchemy import text

MIG030 = importlib.import_module(
    "migrations.030_add_currency_to_household_settlements"
)

# Familias ficticias del fixture setup_test_data (no existen en producción)
FAM_PAYER = 999901
FAM_RECIP = 999902


def _has_currency_column(db) -> bool:
    return (
        db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'household_settlements' "
                "  AND column_name = 'currency'"
            )
        ).scalar_one()
        == 1
    )


def _count_non_uyu(db) -> int:
    return db.execute(
        text(
            "SELECT COUNT(*) FROM household_settlements "
            "WHERE currency IS DISTINCT FROM 'UYU'"
        )
    ).scalar_one()


def _seed_household(db) -> int:
    """Hogar de prueba (hermético: solo existe dentro de la transacción)."""
    hid = db.execute(
        text(
            "INSERT INTO hogares (nombre) VALUES ('Mig 030 Down Test') "
            "RETURNING id"
        )
    ).scalar_one()
    db.flush()
    return hid


def _insert_settlement(db, hid: int, currency: str, monto: str = "100") -> None:
    db.execute(
        text(
            "INSERT INTO household_settlements "
            "(household_id, payer_familia_id, recipient_familia_id, "
            " monto, fecha, currency) "
            "VALUES (:h, :p, :r, :monto, '2026-05-25', :ccy)"
        ),
        {"h": hid, "p": FAM_PAYER, "r": FAM_RECIP, "monto": monto, "ccy": currency},
    )
    db.flush()


def _currencies_of(db, hid: int) -> list[str]:
    return [
        r[0]
        for r in db.execute(
            text(
                "SELECT currency FROM household_settlements "
                "WHERE household_id = :h ORDER BY id"
            ),
            {"h": hid},
        ).fetchall()
    ]


def test_down_elimina_currency_cuando_solo_hay_filas_uyu(
    db_session, setup_test_data
):
    """Solo filas UYU → down() procede y elimina la columna, sin tocar filas."""
    MIG030.up(db_session)  # idempotente: garantiza estado post-030

    # Aislamiento: la BD de dev podría tener filas no-UYU de otros tests;
    # el rollback del fixture las restaura (mismo criterio que el DELETE
    # FROM exchange_rates de test_household_balance_currency.py).
    db_session.execute(
        text(
            "DELETE FROM household_settlements "
            "WHERE currency IS DISTINCT FROM 'UYU'"
        )
    )
    db_session.flush()

    hid = _seed_household(db_session)
    _insert_settlement(db_session, hid, "UYU", monto="250")

    # Precondición: la columna existe y no hay filas no-UYU
    assert _has_currency_column(db_session), "precondición: falta currency"
    assert _count_non_uyu(db_session) == 0

    # ---- down() con solo UYU: debe SUCEDER y borrar la columna ----
    MIG030.down(db_session)

    assert not _has_currency_column(db_session), "currency debe eliminarse"
    # La fila (el pago real) sobrevive: solo se pierde la columna
    n_filas = db_session.execute(
        text(
            "SELECT COUNT(*) FROM household_settlements WHERE household_id = :h"
        ),
        {"h": hid},
    ).scalar_one()
    assert n_filas == 1, f"la fila del pago debe conservarse, hay {n_filas}"

    # Reversibilidad: up() dentro de la misma transacción repone el estado
    MIG030.up(db_session)
    assert _has_currency_column(db_session), "up() debe reponer currency"
    # La fila quedó etiquetada UYU por el DEFAULT de up() (era UYU antes)
    assert _currencies_of(db_session, hid) == ["UYU"]


def test_down_rechaza_borrar_currency_con_filas_no_uyu(db_session, setup_test_data):
    """Con una fila USD, down() FALLA con mensaje claro y la columna sobrevive.

    RED (estado actual): down() no se niega — hace DROP COLUMN igual y la
    moneda USD queda destruida (al re-migrar, up() la etiquetaría 'UYU').
    """
    MIG030.up(db_session)
    hid = _seed_household(db_session)
    _insert_settlement(db_session, hid, "UYU", monto="250")
    _insert_settlement(db_session, hid, "USD", monto="50")

    assert _count_non_uyu(db_session) == 1, "precondición: falta la fila USD"

    # ---- RED: aquí debe fallar en el código actual (no lanza nada) ----
    with pytest.raises(RuntimeError) as excinfo:
        MIG030.down(db_session)

    msg = str(excinfo.value)
    # Mensaje para el operador: nombra la tabla, la moneda peligrosa y la
    # ruta segura (mantener la migración aplicada / reconciliar a mano)
    assert "household_settlements" in msg, f"mensaje sin la tabla: {msg!r}"
    assert "UYU" in msg, f"mensaje sin la moneda: {msg!r}"
    assert "rollback" in msg.lower(), f"mensaje sin la ruta segura: {msg!r}"
    assert "reconcil" in msg.lower(), f"mensaje sin reconciliación: {msg!r}"

    # La columna SOBREVIVE al rechazo…
    assert _has_currency_column(db_session), "la columna no debe eliminarse"
    # …y la moneda del pago USD queda intacta (dato primario preservado)
    assert set(_currencies_of(db_session, hid)) == {"UYU", "USD"}


def test_tras_rechazo_up_sigue_consistente(db_session, setup_test_data):
    """Tras un down() rechazado, up() es idempotente y los datos no cambian.

    Demuestra el defecto del rollback + re-migrar: en el código actual el
    down() SÍ borra la columna, up() la re-agrega con DEFAULT 'UYU' y la
    fila USD sale relabelada como UYU — exactamente la destrucción que el
    guard evita.
    """
    MIG030.up(db_session)
    hid = _seed_household(db_session)
    _insert_settlement(db_session, hid, "UYU", monto="250")
    _insert_settlement(db_session, hid, "USD", monto="50")

    with pytest.raises(RuntimeError):
        MIG030.down(db_session)  # rechazado: nada cambió

    # up() otra vez: idempotente (ADD COLUMN IF NOT EXISTS), sin tocar filas
    MIG030.up(db_session)

    assert _has_currency_column(db_session), "currency debe seguir existiendo"
    # La definición sigue siendo la de 030: NOT NULL DEFAULT 'UYU'
    col = db_session.execute(
        text(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'household_settlements' "
            "  AND column_name = 'currency'"
        )
    ).one()
    assert col.is_nullable == "NO", f"nullable inesperado: {col.is_nullable!r}"
    assert col.column_default == "'UYU'::character varying", (
        f"default inesperado: {col.column_default!r}"
    )

    # Y las monedas reales NO fueron relabeladas (el bug JD-B-002)
    assert set(_currencies_of(db_session, hid)) == {"UYU", "USD"}
    assert _count_non_uyu(db_session) == 1
