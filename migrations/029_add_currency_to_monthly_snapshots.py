"""
Migración 029 - Dimensión de moneda en snapshots mensuales
monthly_expense_snapshots pasa a tener una fila por categoría POR MONEDA:
UNIQUE (familia_id, anio, mes, categoria, currency).

Aditiva y no destructiva (gastos = fuente de verdad; snapshots = datos
derivados que se regeneran con MonthlySnapshotRepository.upsert_mes):
- Agrega `currency VARCHAR(3) NOT NULL DEFAULT 'UYU'` (las filas existentes
  quedan etiquetadas como UYU hasta el próximo re-upsert de su mes).
- Reemplaza la clave única anterior por la de 5 columnas.
"""

from sqlalchemy import text

_OLD_UQ = "monthly_expense_snapshots_familia_id_anio_mes_categoria_key"
_NEW_UQ = "monthly_expense_snapshots_familia_id_anio_mes_categoria_currency_key"


def up(db):
    """Agregar columna currency y ampliar la clave única del snapshot."""

    # 1. Dimensión de moneda (backfill: filas viejas quedan en 'UYU' hasta
    #    que su mes se re-upserte; nunca se borra ni reescribe nada aquí)
    db.execute(
        text("""
        ALTER TABLE monthly_expense_snapshots
            ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'UYU'
    """)
    )

    # 2. Quitar la clave única vieja (4 columnas)…
    db.execute(
        text(f"""
        ALTER TABLE monthly_expense_snapshots
            DROP CONSTRAINT IF EXISTS {_OLD_UQ}
    """)
    )

    # 3. …y crear la de 5 columnas (idempotente: se chequea por las columnas,
    #    no por el nombre, porque PostgreSQL trunca nombres > 63 caracteres)
    db.execute(
        text(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint c
                WHERE c.conrelid = 'monthly_expense_snapshots'::regclass
                  AND c.contype = 'u'
                  AND (
                      SELECT array_agg(a.attname::text ORDER BY a.attname)
                      FROM pg_attribute a
                      WHERE a.attrelid = c.conrelid
                        AND a.attnum = ANY (c.conkey)
                  ) = ARRAY['anio','categoria','currency','familia_id','mes']
            ) THEN
                ALTER TABLE monthly_expense_snapshots
                    ADD CONSTRAINT {_NEW_UQ}
                    UNIQUE (familia_id, anio, mes, categoria, currency);
            END IF;
        END $$;
    """)
    )

    print("✅ monthly_expense_snapshots: columna currency agregada")
    print("   - UNIQUE ampliado a (familia_id, anio, mes, categoria, currency)")
    print("   - Filas existentes quedan en 'UYU' hasta el próximo upsert_mes")


def down(db):
    """Revertir a la clave única original y quitar la columna currency."""
    db.execute(
        text(f"""
        ALTER TABLE monthly_expense_snapshots
            DROP CONSTRAINT IF EXISTS {_NEW_UQ}
    """)
    )
    db.execute(
        text("""
        ALTER TABLE monthly_expense_snapshots
            DROP COLUMN IF EXISTS currency
    """)
    )
    db.execute(
        text(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = '{_OLD_UQ}'
                  AND conrelid = 'monthly_expense_snapshots'::regclass
            ) THEN
                ALTER TABLE monthly_expense_snapshots
                    ADD CONSTRAINT {_OLD_UQ}
                    UNIQUE (familia_id, anio, mes, categoria);
            END IF;
        END $$;
    """)
    )
    print("↩️ monthly_expense_snapshots: columna currency eliminada")
