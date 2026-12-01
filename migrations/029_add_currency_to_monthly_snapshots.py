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
    """Revertir a la clave única original y quitar la columna currency.

    Autoconsistente (arreglo T5):
    1. La clave de 5 columnas se resuelve por DEFINICIÓN en pg_constraint,
       igual que en up(): su nombre literal mide 68 caracteres y PostgreSQL
       trunca identificadores a 63 bytes, así que el nombre guardado puede
       no coincidir con el literal (nunca se confía en el literal solo).
    2. Antes de re-agregar la única de 4 columnas se colapsan las filas que
       hoy son una por (categoría, moneda): ver comentario del paso 3.
    """
    # 1. Quitar la clave única de 5 columnas resolviendo su nombre REAL en
    #    pg_constraint (mismo criterio por definición que usa up()): el
    #    literal de 68 caracteres está truncado a 63 bytes en el catálogo
    db.execute(
        text("""
        DO $$
        DECLARE
            v_conname text;
        BEGIN
            SELECT c.conname INTO v_conname
            FROM pg_constraint c
            WHERE c.conrelid = 'monthly_expense_snapshots'::regclass
              AND c.contype = 'u'
              AND (
                  SELECT array_agg(a.attname::text ORDER BY a.attname)
                  FROM pg_attribute a
                  WHERE a.attrelid = c.conrelid
                    AND a.attnum = ANY (c.conkey)
              ) = ARRAY['anio','categoria','currency','familia_id','mes'];
            IF v_conname IS NOT NULL THEN
                EXECUTE format(
                    'ALTER TABLE monthly_expense_snapshots DROP CONSTRAINT %I',
                    v_conname
                );
            END IF;
        END $$;
    """)
    )

    # 2. Quitar la columna currency (ya sin la restricción que dependía)
    db.execute(
        text("""
        ALTER TABLE monthly_expense_snapshots
            DROP COLUMN IF EXISTS currency
    """)
    )

    # 3. Colapsar las filas por moneda ANTES de re-agregar la única de
    #    4 columnas: un mes con UYU y USD en la misma categoría tiene 2 filas
    #    y re-agregarla revienta con duplicate key. Los totales de un mismo
    #    (familia, año, mes, categoría) se SUMAN en UNA sola fila (ticket =
    #    total / cantidad, la misma fórmula que upsert_mes), reconstruyendo
    #    el layout pre-029 de una fila por categoría. Decisión documentada:
    #    se prefiere sumar antes que borrar, porque los snapshots son datos
    #    derivados que se regeneran solos en el próximo upsert_mes (los
    #    gastos son la fuente de verdad); la cifra mezclada solo vive hasta
    #    ese próximo upsert del mes.
    db.execute(
        text("""
        WITH grp AS (
            SELECT familia_id, anio, mes, categoria,
                   SUM(total_dinero)      AS total,
                   SUM(cantidad_compras)::INTEGER AS cant,
                   COALESCE(ROUND(SUM(total_dinero)
                                  / NULLIF(SUM(cantidad_compras), 0), 2), 0) AS ticket,
                   MIN(id)                AS keeper
            FROM monthly_expense_snapshots
            GROUP BY familia_id, anio, mes, categoria
            HAVING COUNT(*) > 1
        ),
        upd AS (
            UPDATE monthly_expense_snapshots s
            SET total_dinero     = g.total,
                cantidad_compras = g.cant,
                ticket_promedio  = g.ticket
            FROM grp g
            WHERE s.id = g.keeper
        )
        DELETE FROM monthly_expense_snapshots s
        USING grp g
        WHERE s.familia_id = g.familia_id
          AND s.anio       = g.anio
          AND s.mes        = g.mes
          AND s.categoria  = g.categoria
          AND s.id       <> g.keeper
    """)
    )

    # 4. Re-agregar la clave única original (idempotente por nombre: su
    #    literal mide 59 caracteres, por debajo del límite de 63)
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
    print("   - UNIQUE restaurado a (familia_id, anio, mes, categoria)")
    print("   - Filas por categoría×moneda colapsadas a una fila por categoría")
