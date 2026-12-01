"""
Migración 030 - Moneda en household_settlements
household_settlements pasa a registrar la moneda de cada pago (S2):
sin esto, un settlement en USD se neteaba contra deuda en UYU.

Aditiva y no destructiva (estilo migración 029):
- Agrega `currency VARCHAR(3) NOT NULL DEFAULT 'UYU'`; las filas existentes
  (legacy, todas en pesos) quedan etiquetadas como UYU.
- No se borra ni reescribe ningún dato.
"""

from sqlalchemy import text


def up(db):
    """Agregar columna currency (default 'UYU' para filas legacy)."""

    db.execute(
        text("""
        ALTER TABLE household_settlements
            ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'UYU'
    """)
    )

    print("✅ household_settlements: columna currency agregada")
    print("   - Filas existentes quedan en 'UYU' (default de la columna)")


def _is_sqlalchemy_db(db) -> bool:
    """True cuando db es una Session/Connection de SQLAlchemy (patrón 028)."""
    return hasattr(db, "begin") or "sqlalchemy" in type(db).__module__


def _exec(db, sql: str):
    """Ejecuta SQL en el adaptador psycopg2 del runner o en SQLAlchemy.

    El rollback real (fleting db rollback → core/migrations.py) pasa el
    adaptador de core.database.get_connection(): su execute() devuelve un
    cursor psycopg2 CRUDO (fetchone/fetchall, SIN scalar_one). Patrón
    duck-typed de la migración 028, que funciona en ambos caminos.
    """
    if _is_sqlalchemy_db(db):
        from sqlalchemy import text

        return db.execute(text(sql))
    return db.execute(sql)


def _fetchone(db, sql: str):
    """Primera fila del resultado en ambos caminos (cursor o Result)."""
    return _exec(db, sql).fetchone()


def down(db):
    """Quitar la columna currency SOLO si no hay datos primarios que destruir.

    Asimetría con la 029 (arreglo JD-B-002): los snapshots mensuales son
    datos derivados, pero household_settlements registra pagos REALES — la
    moneda es dato primario. Si se borrara la columna con filas que no sean
    UYU, el próximo up() las etiquetaría 'UYU' (DEFAULT de la columna),
    destruyendo la moneda de pagos reales y reinstalando el neteo mixto que
    esta migración existe para arreglar. Con filas no-UYU, down() se NIEGA
    con un mensaje para el operador; solo procede con CERO filas no-UYU.
    """
    row = _fetchone(
        db,
        """
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'household_settlements'
              AND column_name = 'currency'
        )
    """,
    )
    tiene_columna = bool(row and row[0])

    if tiene_columna:
        row = _fetchone(
            db,
            """
            SELECT COUNT(*) FROM household_settlements
            WHERE currency IS DISTINCT FROM 'UYU'
        """,
        )
        no_uyu = int(row[0]) if row else 0
        if no_uyu:
            raise RuntimeError(
                f"Migración 030: down() RECHAZADA — {no_uyu} fila(s) de "
                "household_settlements tienen currency distinto de 'UYU'. "
                "Borrar la columna destruiría la moneda de pagos reales: "
                "el próximo up() los etiquetaría 'UYU'. Ruta segura: "
                "MANTENGA la migración 030 aplicada (no ejecute el rollback), "
                "o RECONCILIE manualmente esos settlements (reconvertirlos a "
                "UYU o eliminarlos) y vuelva a ejecutar el rollback."
            )

    _exec(
        db,
        """
        ALTER TABLE household_settlements
            DROP COLUMN IF EXISTS currency
    """,
    )
    print("↩️ household_settlements: columna currency eliminada")
