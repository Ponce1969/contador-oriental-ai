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
    """Quitar la columna currency (aditiva: down solo la elimina)."""

    db.execute(
        text("""
        ALTER TABLE household_settlements
            DROP COLUMN IF EXISTS currency
    """)
    )
    print("↩️ household_settlements: columna currency eliminada")
