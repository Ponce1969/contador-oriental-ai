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
    tiene_columna = db.execute(
        text("""
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'household_settlements'
              AND column_name = 'currency'
        )
    """)
    ).scalar_one()

    if tiene_columna:
        no_uyu = db.execute(
            text("""
            SELECT COUNT(*) FROM household_settlements
            WHERE currency IS DISTINCT FROM 'UYU'
        """)
        ).scalar_one()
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

    db.execute(
        text("""
        ALTER TABLE household_settlements
            DROP COLUMN IF EXISTS currency
    """)
    )
    print("↩️ household_settlements: columna currency eliminada")
