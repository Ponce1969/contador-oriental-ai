"""
T5 / S1-followup — el down() de la migración 029 debe ser ejecutable y
autoconsistente.

Evidencia del verificador (odd/tasks/round2-mixed-currencies-recurrentes.md, L6):

1. up() crea la única de 5 columnas con un nombre literal de 68 caracteres;
   PostgreSQL trunca identificadores a 63 bytes, así que el nombre guardado
   termina en `..._categoria_currenc` (up() ya lo sabía: su chequeo de
   idempotencia es por definición, no por nombre). down() la soltaba por el
   literal de 68 caracteres.
2. down() re-agregaba la única de 4 columnas (familia_id, anio, mes,
   categoria) sin colapsar antes las filas que hoy son una por
   (categoría, moneda): duplicate key en cualquier mes mezclado.

Todo corre dentro de la transacción de `db_session` (el DDL de PostgreSQL es
transaccional): el rollback del fixture restaura el schema del dev DB
(migración 030 aplicada) intacto. Nunca se ejecuta `fleting db rollback`.
"""

from __future__ import annotations

import importlib
import logging
from decimal import Decimal

from sqlalchemy import text

MIG029 = importlib.import_module("migrations.029_add_currency_to_monthly_snapshots")

# Familia y meses ficticios: no existen en el dev DB, el test es hermético.
FAM_ID = 999929
ANIO = 2099
MES_MIX = 12
MES_CLEAN = 11
CAT_MIX = "🛒 Almacén"
CAT_CLEAN = "🏠 Hogar"

OLD_UQ = "monthly_expense_snapshots_familia_id_anio_mes_categoria_key"
NEW_UQ = "monthly_expense_snapshots_familia_id_anio_mes_categoria_currency_key"

# Conjuntos de columnas de las dos claves únicas, en orden alfabético
# (mismo criterio que usa up() para comparar por definición).
NEW_COLS = ("anio", "categoria", "currency", "familia_id", "mes")
OLD_COLS = ("anio", "categoria", "familia_id", "mes")


def _unique_constraints(db) -> dict[tuple[str, ...], str]:
    """Únicas de monthly_expense_snapshots: {columnas -> nombre guardado}."""
    rows = db.execute(
        text(
            "SELECT c.conname, "
            " (SELECT array_agg(a.attname::text ORDER BY a.attname)"
            "  FROM pg_attribute a"
            "  WHERE a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)"
            ") AS cols "
            "FROM pg_constraint c "
            "WHERE c.conrelid = 'monthly_expense_snapshots'::regclass "
            "  AND c.contype = 'u'"
        )
    ).fetchall()
    return {tuple(r.cols): r.conname for r in rows}


def _has_currency_column(db) -> bool:
    return (
        db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'monthly_expense_snapshots' "
                "  AND column_name = 'currency'"
            )
        ).scalar_one()
        == 1
    )


def _seed_family(db) -> None:
    db.execute(
        text(
            "INSERT INTO familias (id, nombre, email, activo) "
            "VALUES (:f, 'Mig 029 Down Test', 'mig029_down@test.com', TRUE) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"f": FAM_ID},
    )
    db.flush()


def _insert_snapshot(db, mes: int, categoria: str, total: str, currency: str) -> None:
    db.execute(
        text(
            "INSERT INTO monthly_expense_snapshots "
            "(familia_id, anio, mes, categoria, total_dinero, "
            " cantidad_compras, ticket_promedio, currency) "
            "VALUES (:f, :anio, :mes, :cat, :total, 1, :total, :ccy)"
        ),
        {
            "f": FAM_ID,
            "anio": ANIO,
            "mes": mes,
            "cat": categoria,
            "total": total,
            "ccy": currency,
        },
    )
    db.flush()


def _seed_mixed_month(db) -> None:
    """Septiembre ficticio: 1000 UYU + 10 USD en la misma categoría."""
    _insert_snapshot(db, MES_MIX, CAT_MIX, "1000.00", "UYU")
    _insert_snapshot(db, MES_MIX, CAT_MIX, "10.00", "USD")
    # Mes limpio: una sola moneda, no debe tocarse.
    _insert_snapshot(db, MES_CLEAN, CAT_CLEAN, "500.00", "UYU")


def _group_row(db, mes: int, categoria: str):
    """(count, total, cantidad, ticket) del grupo (familia, año, mes, categoría)."""
    return db.execute(
        text(
            "SELECT COUNT(*), COALESCE(SUM(total_dinero), 0), "
            "       COALESCE(SUM(cantidad_compras), 0), MAX(ticket_promedio) "
            "FROM monthly_expense_snapshots "
            "WHERE familia_id = :f AND anio = :a AND mes = :m AND categoria = :c"
        ),
        {"f": FAM_ID, "a": ANIO, "m": mes, "c": categoria},
    ).one()


def test_down_completa_revierte_y_colapsa_filas_por_moneda(db_session):
    """down() termina en el estado pre-029 y colapsa las filas por moneda.

    RED (estado actual): revienta con duplicate key al re-agregar la única de
    4 columnas — las dos filas del mes mezclado (UYU y USD) aún coexisten.
    """
    MIG029.up(db_session)  # idempotente: garantiza estado post-029

    # Precondición: la única de 5 columnas existe con el nombre TRUNCADO.
    uqs = _unique_constraints(db_session)
    assert NEW_COLS in uqs, f"precondición: falta la única de 5 columnas: {uqs}"
    stored = uqs[NEW_COLS]
    assert len(stored) == 63, f"esperaba nombre truncado a 63 bytes: {stored!r}"
    assert stored != NEW_UQ, "el nombre literal de 68 caracteres NO es el guardado"
    assert _has_currency_column(db_session), "precondición: falta la columna currency"

    _seed_family(db_session)
    _seed_mixed_month(db_session)

    # ---- RED: aquí debe fallar en el código actual (duplicate key) ----
    MIG029.down(db_session)

    # 1. La única de 5 columnas y la columna currency desaparecieron…
    uqs = _unique_constraints(db_session)
    assert NEW_COLS not in uqs, f"la única de 5 columnas debe eliminarse: {uqs}"
    assert not _has_currency_column(db_session), "currency debe eliminarse"
    # 2. …y la única de 4 columnas volvió con su nombre original.
    assert OLD_COLS in uqs, f"falta la única de 4 columnas restaurada: {uqs}"
    assert uqs[OLD_COLS] == OLD_UQ, f"nombre inesperado: {uqs[OLD_COLS]!r}"

    # 3. Colapso: 1 fila por (familia, año, mes, categoría), totales sumados
    #    (el layout pre-029); el mes limpio queda intacto.
    mix = _group_row(db_session, MES_MIX, CAT_MIX)
    assert mix[0] == 1, f"las 2 filas por moneda deben colapsar a 1, hay {mix[0]}"
    assert Decimal(str(mix[1])) == Decimal("1010")
    assert mix[2] == 2
    assert Decimal(str(mix[3])) == Decimal("505")
    clean = _group_row(db_session, MES_CLEAN, CAT_CLEAN)
    assert clean[0] == 1, f"el mes limpio no debe duplicarse: {clean[0]}"
    assert Decimal(str(clean[1])) == Decimal("500")
    assert clean[2] == 1
    assert Decimal(str(clean[3])) == Decimal("500")

    # 4. Reversibilidad: up() dentro de la misma transacción repone el estado.
    MIG029.up(db_session)
    uqs = _unique_constraints(db_session)
    assert NEW_COLS in uqs, f"up() debe reponer la única de 5 columnas: {uqs}"
    assert OLD_COLS not in uqs, "up() debe volver a quitar la de 4 columnas"
    assert _has_currency_column(db_session), "up() debe reponer currency"


def test_down_suelta_la_unica_aunque_el_nombre_no_coincida_con_el_literal(
    db_session, caplog
):
    """down() resuelve la única de 5 columnas por definición, no por literal.

    Con el nombre truncado real el literal de 68 caracteres "funciona" porque
    PostgreSQL trunca identificadores al parsear. Para observar el fallo del
    verificador (problema 1: el IF EXISTS del literal hace no-op) el nombre
    guardado debe diferir del literal: aquí se simula renombrando la
    restricción. down() debe encontrarla igual por su definición en
    pg_constraint — emitiendo CERO avisos "does not exist" — en vez de
    confiar en el literal de 68 caracteres.

    (La consecuencia downstream que describe el verificador — DROP COLUMN
    fallando por dependencia — NO se reproduce: PostgreSQL elimina solo el
    índice/restricción única que involucra la columna al hacer DROP COLUMN.)
    """
    MIG029.up(db_session)
    _seed_family(db_session)
    _insert_snapshot(db_session, MES_CLEAN, CAT_CLEAN, "500.00", "UYU")

    real = _unique_constraints(db_session)[NEW_COLS]
    db_session.execute(
        text(
            f"ALTER TABLE monthly_expense_snapshots "
            f'RENAME CONSTRAINT "{real}" TO uq_mig029_down_test'
        )
    )
    db_session.flush()
    uqs = _unique_constraints(db_session)
    assert uqs[NEW_COLS] == "uq_mig029_down_test", "precondición: rename falló"

    # ---- RED: el IF EXISTS del literal hace no-op en el código actual ----
    with caplog.at_level(logging.INFO, logger="sqlalchemy.dialects.postgresql"):
        caplog.clear()
        MIG029.down(db_session)

    avisos_no_existe = [
        r.getMessage()
        for r in caplog.records
        if "constraint" in r.getMessage() and "does not exist" in r.getMessage()
    ]
    assert not avisos_no_existe, (
        "down() confió en el literal de 68 caracteres y el DROP CONSTRAINT "
        f"hizo no-op en vez de resolver el nombre real: {avisos_no_existe!r}"
    )

    uqs = _unique_constraints(db_session)
    assert NEW_COLS not in uqs, f"la única renombrada debe eliminarse: {uqs}"
    assert OLD_COLS in uqs, f"falta la única de 4 columnas restaurada: {uqs}"
    assert not _has_currency_column(db_session), "currency debe eliminarse"


def test_down_es_idempotente_con_meses_mezclados(db_session):
    """down() dos veces seguidas: la segunda pasada es un no-op sin errores."""
    MIG029.up(db_session)
    _seed_family(db_session)
    _seed_mixed_month(db_session)

    MIG029.down(db_session)
    MIG029.down(db_session)

    uqs = _unique_constraints(db_session)
    assert NEW_COLS not in uqs, f"la única de 5 columnas no debe existir: {uqs}"
    assert OLD_COLS in uqs, f"falta la única de 4 columnas: {uqs}"
    assert not _has_currency_column(db_session), "currency no debe existir"
    mix = _group_row(db_session, MES_MIX, CAT_MIX)
    assert mix[0] == 1, f"el colapso debe conservar 1 fila, hay {mix[0]}"
    assert Decimal(str(mix[1])) == Decimal("1010")
