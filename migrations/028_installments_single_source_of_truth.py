"""
Migration: installments_single_source_of_truth
Created at: 2026-11-30
Migrates all historical and active installment purchases to Option B:
- Single source of truth in `expenses` (one row per installment slot 1..N)
- Automatic paid/pending semantics by due date (fecha <= today -> paid)
- Lossless archival of legacy parent expenses and shared_expense_links
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Any

_PARAM_RE = re.compile(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)")
_CUOTA_DESC_RE = re.compile(r"\(Cuota\s+(\d+)\s*/\s*(\d+)\)\s*$")


def _is_sqlalchemy_db(db: Any) -> bool:
    """Return True when db is a SQLAlchemy Session or Connection."""
    return hasattr(db, "begin") or "sqlalchemy" in type(db).__module__


def _exec(db: Any, sql: str, params: dict[str, Any] | None = None) -> Any:
    """Execute SQL transparently on SQLAlchemy or psycopg2 adapter."""
    if _is_sqlalchemy_db(db):
        from sqlalchemy import text

        return db.execute(text(sql), params or {})
    pg_sql = _PARAM_RE.sub(r"%(\1)s", sql)
    return db.execute(pg_sql, params or {})


def _fetchall(
    db: Any, sql: str, params: dict[str, Any] | None = None
) -> list[tuple[Any, ...]]:
    """Fetch all rows from SQL execution."""
    res = _exec(db, sql, params)
    return list(res.fetchall())


def _fetchone(
    db: Any, sql: str, params: dict[str, Any] | None = None
) -> tuple[Any, ...] | None:
    """Fetch a single row from SQL execution."""
    res = _exec(db, sql, params)
    return res.fetchone()


def _add_months(source_date: date, months: int) -> date:
    """Add calendar months clamping day to 28 to avoid invalid dates."""
    month = source_date.month + months - 1
    year = source_date.year + month // 12
    month = month % 12 + 1
    day = min(source_date.day, 28)
    return date(year, month, day)


def _to_decimal(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val))


def _compute_slot_amounts(
    monto_total: Decimal,
    monto_por_cuota: Decimal,
    numero_cuotas: int,
    currency: str,
) -> tuple[Decimal, list[Decimal]]:
    """Compute per-installment amounts so sum(amounts) == monto_total exactly."""
    if numero_cuotas <= 1:
        return monto_total, [monto_total]

    quantum = (
        Decimal("0.01") if (currency == "USD" or monto_total % 1 != 0) else Decimal("1")
    )

    if monto_por_cuota > 0 and (monto_por_cuota * (numero_cuotas - 1)) < monto_total:
        base = monto_por_cuota
    else:
        base = (monto_total / numero_cuotas).quantize(quantum, rounding=ROUND_DOWN)
        if base <= 0:
            base = Decimal("0.01")

    last = monto_total - (base * (numero_cuotas - 1))
    if last <= 0:
        base = (monto_total / numero_cuotas).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )
        last = monto_total - (base * (numero_cuotas - 1))

    amounts = [base] * (numero_cuotas - 1) + [last]
    return base, amounts


def _format_cuota_desc(base_desc: str, slot: int, total: int) -> str:
    cleaned = _CUOTA_DESC_RE.sub("", (base_desc or "").strip()).strip()
    if not cleaned:
        cleaned = "Compra en cuotas"
    suffix = f" (Cuota {slot}/{total})"
    max_base = 200 - len(suffix)
    if len(cleaned) > max_base:
        cleaned = cleaned[:max_base].rstrip()
    return f"{cleaned}{suffix}"


def _rebuild_snapshots(db: Any, affected_months: set[tuple[int, int, int]]) -> None:
    """Rebuild monthly_expense_snapshots for touched (familia_id, year, month)."""
    for familia_id, anio, mes in sorted(affected_months):
        _exec(
            db,
            """
            DELETE FROM monthly_expense_snapshots
            WHERE familia_id = :familia_id AND anio = :anio AND mes = :mes
            """,
            {"familia_id": familia_id, "anio": anio, "mes": mes},
        )
        _exec(
            db,
            """
            INSERT INTO monthly_expense_snapshots
                (familia_id, anio, mes, categoria, total_dinero,
                 cantidad_compras, ticket_promedio)
            SELECT
                :familia_id,
                :anio,
                :mes,
                categoria,
                SUM(monto) AS total_dinero,
                COUNT(id) AS cantidad_compras,
                ROUND(SUM(monto)::NUMERIC / COUNT(id), 2) AS ticket_promedio
            FROM expenses
            WHERE familia_id = :familia_id
              AND EXTRACT(YEAR FROM fecha) = :anio
              AND EXTRACT(MONTH FROM fecha) = :mes
            GROUP BY categoria
            """,
            {"familia_id": familia_id, "anio": anio, "mes": mes},
        )


def up(db: Any) -> None:
    """Apply Option B schema, backfill cuotas, archive parents, check invariants."""
    # 1. Extend installment_purchases metadata columns
    _exec(
        db,
        """
        ALTER TABLE installment_purchases
            ADD COLUMN IF NOT EXISTS categoria VARCHAR(50) NOT NULL DEFAULT '📦 Otros',
            ADD COLUMN IF NOT EXISTS subcategoria VARCHAR(100),
            ADD COLUMN IF NOT EXISTS entorno VARCHAR(20) NOT NULL DEFAULT 'hogar',
            ADD COLUMN IF NOT EXISTS notas TEXT,
            ADD COLUMN IF NOT EXISTS ticket_image_path TEXT,
            ADD COLUMN IF NOT EXISTS ocr_texto_crudo TEXT,
            ADD COLUMN IF NOT EXISTS ocr_confianza DOUBLE PRECISION
        """,
    )

    # 2. Add installment_number to expenses and enforce slot uniqueness
    _exec(
        db,
        """
        ALTER TABLE expenses
            ADD COLUMN IF NOT EXISTS installment_number INTEGER
        """,
    )
    _exec(
        db,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_expenses_installment_slot
            ON expenses (installment_purchase_id, installment_number)
            WHERE installment_purchase_id IS NOT NULL
              AND installment_number IS NOT NULL
        """,
    )

    # 3. Create immutable backup tables for lossless reversal
    _exec(
        db,
        """
        CREATE TABLE IF NOT EXISTS legacy_installment_parent_expenses (
            original_expense_id INTEGER PRIMARY KEY,
            installment_purchase_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            monto NUMERIC(12, 2) NOT NULL,
            currency VARCHAR(3) NOT NULL DEFAULT 'UYU',
            fecha DATE NOT NULL,
            descripcion VARCHAR(200) NOT NULL,
            categoria VARCHAR(50) NOT NULL,
            subcategoria VARCHAR(100),
            entorno VARCHAR(20) NOT NULL DEFAULT 'hogar',
            metodo_pago VARCHAR(50) NOT NULL,
            es_recurrente BOOLEAN NOT NULL DEFAULT FALSE,
            frecuencia VARCHAR(50),
            notas TEXT,
            pendiente BOOLEAN NOT NULL DEFAULT FALSE,
            parent_installment_purchase_id INTEGER,
            embedding_text TEXT,
            ticket_image_path TEXT,
            ocr_texto_crudo TEXT,
            ocr_confianza DOUBLE PRECISION,
            migrated_at TIMESTAMP NOT NULL DEFAULT NOW()
        )
        """,
    )
    _exec(
        db,
        """
        CREATE TABLE IF NOT EXISTS legacy_installment_parent_shared_links (
            id SERIAL PRIMARY KEY,
            original_expense_id INTEGER NOT NULL,
            installment_purchase_id INTEGER NOT NULL,
            household_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            linked_at TIMESTAMP,
            CONSTRAINT uq_legacy_shared_link UNIQUE (original_expense_id, household_id)
        )
        """,
    )

    # 4. Copy parent metadata to installment_purchases and archive parent rows
    parent_rows = _fetchall(
        db,
        """
        SELECT
            ip.id AS ip_id,
            e.id AS exp_id,
            e.familia_id,
            e.monto,
            e.currency,
            e.fecha,
            e.descripcion,
            e.categoria,
            e.subcategoria,
            e.entorno,
            e.metodo_pago,
            e.es_recurrente,
            e.frecuencia,
            e.notas,
            e.pendiente,
            e.installment_purchase_id,
            e.embedding::TEXT,
            e.ticket_image_path,
            e.ocr_texto_crudo,
            e.ocr_confianza
        FROM installment_purchases ip
        JOIN expenses e ON e.id = ip.expense_id
        WHERE ip.expense_id IS NOT NULL
        """,
    )

    affected_months: set[tuple[int, int, int]] = set()
    parent_by_ip: dict[int, int] = {}

    for row in parent_rows:
        (
            ip_id,
            exp_id,
            fam_id,
            monto,
            currency,
            fecha,
            descripcion,
            categoria,
            subcategoria,
            entorno,
            metodo_pago,
            es_recurrente,
            frecuencia,
            notas,
            pendiente,
            parent_ip_id,
            embedding_text,
            ticket_image_path,
            ocr_texto_crudo,
            ocr_confianza,
        ) = row

        parent_by_ip[ip_id] = exp_id
        affected_months.add((fam_id, fecha.year, fecha.month))

        _exec(
            db,
            """
            UPDATE installment_purchases
            SET categoria = :categoria,
                subcategoria = :subcategoria,
                entorno = :entorno,
                notas = COALESCE(notas, :notas),
                ticket_image_path = COALESCE(ticket_image_path, :ticket_image_path),
                ocr_texto_crudo = COALESCE(ocr_texto_crudo, :ocr_texto_crudo),
                ocr_confianza = COALESCE(ocr_confianza, :ocr_confianza),
                currency = COALESCE(NULLIF(currency, ''), :currency),
                descripcion = COALESCE(NULLIF(descripcion, ''), :descripcion)
            WHERE id = :ip_id
            """,
            {
                "ip_id": ip_id,
                "categoria": categoria or "📦 Otros",
                "subcategoria": subcategoria,
                "entorno": entorno or "hogar",
                "notas": notas,
                "ticket_image_path": ticket_image_path,
                "ocr_texto_crudo": ocr_texto_crudo,
                "ocr_confianza": ocr_confianza,
                "currency": currency or "UYU",
                "descripcion": descripcion,
            },
        )

        _exec(
            db,
            """
            INSERT INTO legacy_installment_parent_expenses (
                original_expense_id,
                installment_purchase_id,
                familia_id,
                monto,
                currency,
                fecha,
                descripcion,
                categoria,
                subcategoria,
                entorno,
                metodo_pago,
                es_recurrente,
                frecuencia,
                notas,
                pendiente,
                parent_installment_purchase_id,
                embedding_text,
                ticket_image_path,
                ocr_texto_crudo,
                ocr_confianza
            )
            VALUES (
                :original_expense_id,
                :installment_purchase_id,
                :familia_id,
                :monto,
                :currency,
                :fecha,
                :descripcion,
                :categoria,
                :subcategoria,
                :entorno,
                :metodo_pago,
                :es_recurrente,
                :frecuencia,
                :notas,
                :pendiente,
                :parent_installment_purchase_id,
                :embedding_text,
                :ticket_image_path,
                :ocr_texto_crudo,
                :ocr_confianza
            )
            ON CONFLICT (original_expense_id) DO NOTHING
            """,
            {
                "original_expense_id": exp_id,
                "installment_purchase_id": ip_id,
                "familia_id": fam_id,
                "monto": monto,
                "currency": currency or "UYU",
                "fecha": fecha,
                "descripcion": descripcion,
                "categoria": categoria,
                "subcategoria": subcategoria,
                "entorno": entorno or "hogar",
                "metodo_pago": metodo_pago,
                "es_recurrente": bool(es_recurrente),
                "frecuencia": frecuencia,
                "notas": notas,
                "pendiente": bool(pendiente),
                "parent_installment_purchase_id": parent_ip_id,
                "embedding_text": embedding_text,
                "ticket_image_path": ticket_image_path,
                "ocr_texto_crudo": ocr_texto_crudo,
                "ocr_confianza": ocr_confianza,
            },
        )

        _exec(
            db,
            """
            INSERT INTO legacy_installment_parent_shared_links (
                original_expense_id,
                installment_purchase_id,
                household_id,
                familia_id,
                linked_at
            )
            SELECT
                gasto_id,
                :ip_id,
                household_id,
                familia_id,
                linked_at
            FROM shared_expense_links
            WHERE gasto_id = :exp_id
            ON CONFLICT (original_expense_id, household_id) DO NOTHING
            """,
            {"ip_id": ip_id, "exp_id": exp_id},
        )

    # 5. Reconcile and backfill slots 1..N for EVERY installment purchase
    today = date.today()
    purchases = _fetchall(
        db,
        """
        SELECT
            id,
            familia_id,
            monto_total,
            currency,
            numero_cuotas,
            monto_por_cuota,
            fecha_compra,
            mes_inicio_pago,
            descripcion,
            categoria,
            subcategoria,
            entorno,
            notas,
            ticket_image_path,
            ocr_texto_crudo,
            ocr_confianza
        FROM installment_purchases
        ORDER BY id ASC
        """,
    )

    slot_expense_map: dict[tuple[int, int], int] = {}

    for p_row in purchases:
        (
            ip_id,
            fam_id,
            monto_total_raw,
            currency_raw,
            numero_cuotas,
            monto_por_cuota_raw,
            fecha_compra,
            mes_inicio_pago,
            descripcion,
            categoria,
            subcategoria,
            entorno,
            notas,
            ticket_image_path,
            ocr_texto_crudo,
            ocr_confianza,
        ) = p_row

        currency = (currency_raw or "UYU").upper()
        monto_total = _to_decimal(monto_total_raw)
        monto_por_cuota = _to_decimal(monto_por_cuota_raw)

        base_start = mes_inicio_pago or _add_months(fecha_compra, 1).replace(day=1)
        fecha_ultima = _add_months(base_start, numero_cuotas - 1)
        base_cuota, amounts = _compute_slot_amounts(
            monto_total, monto_por_cuota, numero_cuotas, currency
        )

        # Fetch existing child expenses linked to this plan
        children = _fetchall(
            db,
            """
            SELECT id, fecha, descripcion, installment_number
            FROM expenses
            WHERE installment_purchase_id = :ip_id
              AND id NOT IN (
                  SELECT original_expense_id FROM legacy_installment_parent_expenses
              )
            ORDER BY fecha ASC, id ASC
            """,
            {"ip_id": ip_id},
        )

        matched_by_slot: dict[int, int] = {}
        unmatched_children: list[tuple[int, date, str]] = []

        # Pass 1: explicit installment_number
        for cid, cfecha, cdesc, cnum in children:
            if (
                cnum is not None
                and 1 <= cnum <= numero_cuotas
                and cnum not in matched_by_slot
            ):
                matched_by_slot[cnum] = cid
            else:
                unmatched_children.append((cid, cfecha, cdesc or ""))

        # Pass 2: regex "(Cuota X/Y)" in description
        still_unmatched: list[tuple[int, date, str]] = []
        for cid, cfecha, cdesc in unmatched_children:
            m = _CUOTA_DESC_RE.search(cdesc)
            if m:
                parsed_slot = int(m.group(1))
                if (
                    1 <= parsed_slot <= numero_cuotas
                    and parsed_slot not in matched_by_slot
                ):
                    matched_by_slot[parsed_slot] = cid
                    continue
            still_unmatched.append((cid, cfecha, cdesc))

        # Pass 3: match by (year, month) of due date
        due_dates = [
            _add_months(base_start, slot - 1) for slot in range(1, numero_cuotas + 1)
        ]
        extra_children: list[int] = []
        for cid, cfecha, _cdesc in still_unmatched:
            assigned = False
            for slot in range(1, numero_cuotas + 1):
                if slot in matched_by_slot:
                    continue
                d = due_dates[slot - 1]
                if cfecha.year == d.year and cfecha.month == d.month:
                    matched_by_slot[slot] = cid
                    assigned = True
                    break
            if not assigned:
                extra_children.append(cid)

        # Archive and remove any unexpected extra duplicate child rows beyond N
        for extra_id in extra_children:
            _exec(
                db,
                """
                INSERT INTO legacy_installment_parent_expenses (
                    original_expense_id, installment_purchase_id, familia_id,
                    monto, currency, fecha, descripcion, categoria, subcategoria,
                    entorno, metodo_pago, es_recurrente, frecuencia, notas, pendiente,
                    parent_installment_purchase_id, embedding_text,
                    ticket_image_path, ocr_texto_crudo, ocr_confianza
                )
                SELECT
                    id, :ip_id, familia_id,
                    monto, currency, fecha, descripcion, categoria, subcategoria,
                    entorno, metodo_pago, es_recurrente, frecuencia, notas, pendiente,
                    installment_purchase_id, embedding::TEXT,
                    ticket_image_path, ocr_texto_crudo, ocr_confianza
                FROM expenses
                WHERE id = :extra_id
                ON CONFLICT (original_expense_id) DO NOTHING
                """,
                {"ip_id": ip_id, "extra_id": extra_id},
            )
            _exec(
                db,
                (
                    "UPDATE installment_payments SET expense_id = NULL "
                    "WHERE expense_id = :eid"
                ),
                {"eid": extra_id},
            )
            _exec(db, "DELETE FROM expenses WHERE id = :eid", {"eid": extra_id})

        cuotas_ids: list[int] = []
        paid_count = 0

        for slot in range(1, numero_cuotas + 1):
            due_date = due_dates[slot - 1]
            amount = amounts[slot - 1]
            is_pending = due_date > today
            if not is_pending:
                paid_count += 1
            cuota_desc = _format_cuota_desc(descripcion or "", slot, numero_cuotas)
            affected_months.add((fam_id, due_date.year, due_date.month))

            if slot in matched_by_slot:
                cid = matched_by_slot[slot]
                old_row = _fetchone(
                    db, "SELECT fecha FROM expenses WHERE id = :cid", {"cid": cid}
                )
                if old_row and old_row[0]:
                    affected_months.add((fam_id, old_row[0].year, old_row[0].month))
                _exec(
                    db,
                    """
                    UPDATE expenses
                    SET monto = :monto,
                        currency = :currency,
                        fecha = :fecha,
                        descripcion = :descripcion,
                        categoria = :categoria,
                        subcategoria = :subcategoria,
                        entorno = :entorno,
                        metodo_pago = 'Tarjeta crédito',
                        notas = COALESCE(notas, :notas),
                        pendiente = :pendiente,
                        installment_purchase_id = :ip_id,
                        installment_number = :slot,
                        ticket_image_path = COALESCE(
                            ticket_image_path, :ticket_image_path
                        ),
                        ocr_texto_crudo = COALESCE(ocr_texto_crudo, :ocr_texto_crudo),
                        ocr_confianza = COALESCE(ocr_confianza, :ocr_confianza)
                    WHERE id = :cid
                    """,
                    {
                        "cid": cid,
                        "monto": amount,
                        "currency": currency,
                        "fecha": due_date,
                        "descripcion": cuota_desc,
                        "categoria": categoria or "📦 Otros",
                        "subcategoria": subcategoria,
                        "entorno": entorno or "hogar",
                        "notas": notas,
                        "pendiente": is_pending,
                        "ip_id": ip_id,
                        "slot": slot,
                        "ticket_image_path": ticket_image_path,
                        "ocr_texto_crudo": ocr_texto_crudo,
                        "ocr_confianza": ocr_confianza,
                    },
                )
                cuota_exp_id = cid
            else:
                inserted = _fetchone(
                    db,
                    """
                    INSERT INTO expenses (
                        familia_id, monto, currency, fecha, descripcion,
                        categoria, subcategoria, entorno, metodo_pago,
                        es_recurrente, frecuencia, notas, pendiente,
                        installment_purchase_id, installment_number,
                        ticket_image_path, ocr_texto_crudo, ocr_confianza
                    )
                    VALUES (
                        :familia_id, :monto, :currency, :fecha, :descripcion,
                        :categoria, :subcategoria, :entorno, 'Tarjeta crédito',
                        FALSE, NULL, :notas, :pendiente,
                        :ip_id, :slot,
                        :ticket_image_path, :ocr_texto_crudo, :ocr_confianza
                    )
                    RETURNING id
                    """,
                    {
                        "familia_id": fam_id,
                        "monto": amount,
                        "currency": currency,
                        "fecha": due_date,
                        "descripcion": cuota_desc,
                        "categoria": categoria or "📦 Otros",
                        "subcategoria": subcategoria,
                        "entorno": entorno or "hogar",
                        "notas": notas,
                        "pendiente": is_pending,
                        "ip_id": ip_id,
                        "slot": slot,
                        "ticket_image_path": ticket_image_path,
                        "ocr_texto_crudo": ocr_texto_crudo,
                        "ocr_confianza": ocr_confianza,
                    },
                )
                assert inserted is not None
                cuota_exp_id = int(inserted[0])

            cuotas_ids.append(cuota_exp_id)
            slot_expense_map[(ip_id, slot)] = cuota_exp_id

        # Replicate shared_expense_links from archived parent to all N cuotas
        shared_links = _fetchall(
            db,
            """
            SELECT DISTINCT household_id, familia_id, linked_at
            FROM legacy_installment_parent_shared_links
            WHERE installment_purchase_id = :ip_id
            """,
            {"ip_id": ip_id},
        )
        for household_id, link_fam_id, linked_at in shared_links:
            for cuota_exp_id in cuotas_ids:
                _exec(
                    db,
                    """
                    INSERT INTO shared_expense_links
                        (household_id, gasto_id, familia_id, linked_at)
                    VALUES (
                        :household_id, :gasto_id, :familia_id,
                        COALESCE(:linked_at, NOW())
                    )
                    ON CONFLICT (household_id, gasto_id) DO NOTHING
                    """,
                    {
                        "household_id": household_id,
                        "gasto_id": cuota_exp_id,
                        "familia_id": link_fam_id,
                        "linked_at": linked_at,
                    },
                )

        is_completed = paid_count >= numero_cuotas
        _exec(
            db,
            """
            UPDATE installment_purchases
            SET mes_inicio_pago = :mes_inicio_pago,
                fecha_ultima_cuota = :fecha_ultima_cuota,
                monto_por_cuota = :monto_por_cuota,
                cuotas_pagadas = :cuotas_pagadas,
                completado = :completado,
                activo = :activo,
                updated_at = NOW()
            WHERE id = :ip_id
            """,
            {
                "ip_id": ip_id,
                "mes_inicio_pago": base_start,
                "fecha_ultima_cuota": fecha_ultima,
                "monto_por_cuota": base_cuota,
                "cuotas_pagadas": paid_count,
                "completado": is_completed,
                "activo": not is_completed,
            },
        )

    # 6. Remap installment_payments.expense_id and detach FKs from archived parent rows
    payment_rows = _fetchall(
        db,
        """
        SELECT ipay.id, ipay.installment_purchase_id, ipay.numero_cuota, ipay.expense_id
        FROM installment_payments ipay
        WHERE ipay.expense_id IN (
            SELECT original_expense_id FROM legacy_installment_parent_expenses
        )
        """,
    )
    for pay_id, pay_ip_id, pay_num, _old_exp_id in payment_rows:
        new_exp_id = slot_expense_map.get((pay_ip_id, pay_num))
        _exec(
            db,
            "UPDATE installment_payments SET expense_id = :new_eid WHERE id = :pid",
            {"new_eid": new_exp_id, "pid": pay_id},
        )

    _exec(
        db,
        """
        UPDATE installment_purchases
        SET expense_id = NULL
        WHERE expense_id IN (
            SELECT original_expense_id FROM legacy_installment_parent_expenses
        )
        """,
    )

    # 7. Delete archived parent rows (shared_expense_links already replicated)
    _exec(
        db,
        """
        DELETE FROM expenses
        WHERE id IN (
            SELECT original_expense_id FROM legacy_installment_parent_expenses
        )
        """,
    )

    # 8. Rebuild snapshots for all affected (familia_id, anio, mes)
    _rebuild_snapshots(db, affected_months)

    # 9. Verify post-migration accounting invariants inside the same transaction
    mismatches = _fetchall(
        db,
        """
        SELECT
            ip.id,
            ip.numero_cuotas,
            ip.monto_total,
            COUNT(e.id) AS actual_count,
            COALESCE(SUM(e.monto), 0) AS actual_sum
        FROM installment_purchases ip
        LEFT JOIN expenses e
            ON e.installment_purchase_id = ip.id
            AND e.installment_number IS NOT NULL
        GROUP BY ip.id, ip.numero_cuotas, ip.monto_total
        HAVING COUNT(e.id) != ip.numero_cuotas
            OR COALESCE(SUM(e.monto), 0) != ip.monto_total
        """,
    )
    if mismatches:
        raise RuntimeError(f"Migration 028 invariant check failed: {mismatches}")

    remaining_parents = _fetchone(
        db,
        """
        SELECT COUNT(*)
        FROM expenses e
        JOIN legacy_installment_parent_expenses l
            ON l.original_expense_id = e.id
        """,
    )
    if remaining_parents and int(remaining_parents[0]) > 0:
        raise RuntimeError(
            f"Migration 028 failed to remove {remaining_parents[0]} parents"
        )


def down(db: Any) -> None:
    """Restore archived parent expenses and shared links, remove backfilled cuotas."""
    affected_months: set[tuple[int, int, int]] = set()

    # Collect months of cuotas that will be removed
    cuota_months = _fetchall(
        db,
        """
        SELECT DISTINCT
            familia_id,
            EXTRACT(YEAR FROM fecha)::INT,
            EXTRACT(MONTH FROM fecha)::INT
        FROM expenses
        WHERE installment_purchase_id IS NOT NULL
          AND installment_number IS NOT NULL
        """,
    )
    for fam_id, anio, mes in cuota_months:
        affected_months.add((int(fam_id), int(anio), int(mes)))

    # Collect months of archived parents to restore
    archived_parents = _fetchall(
        db,
        """
        SELECT
            original_expense_id,
            installment_purchase_id,
            familia_id,
            monto,
            currency,
            fecha,
            descripcion,
            categoria,
            subcategoria,
            entorno,
            metodo_pago,
            es_recurrente,
            frecuencia,
            notas,
            pendiente,
            parent_installment_purchase_id,
            embedding_text,
            ticket_image_path,
            ocr_texto_crudo,
            ocr_confianza
        FROM legacy_installment_parent_expenses
        ORDER BY original_expense_id ASC
        """,
    )

    for row in archived_parents:
        (
            orig_id,
            ip_id,
            fam_id,
            monto,
            currency,
            fecha,
            descripcion,
            categoria,
            subcategoria,
            entorno,
            metodo_pago,
            es_recurrente,
            frecuencia,
            notas,
            pendiente,
            parent_ip_id,
            embedding_text,
            ticket_image_path,
            ocr_texto_crudo,
            ocr_confianza,
        ) = row
        affected_months.add((int(fam_id), fecha.year, fecha.month))

        _exec(
            db,
            """
            INSERT INTO expenses (
                id, familia_id, monto, currency, fecha, descripcion,
                categoria, subcategoria, entorno, metodo_pago,
                es_recurrente, frecuencia, notas, pendiente,
                installment_purchase_id,
                embedding, ticket_image_path, ocr_texto_crudo, ocr_confianza
            )
            VALUES (
                :id, :familia_id, :monto, :currency, :fecha, :descripcion,
                :categoria, :subcategoria, :entorno, :metodo_pago,
                :es_recurrente, :frecuencia, :notas, :pendiente,
                :parent_ip_id,
                CAST(:embedding_text AS vector),
                :ticket_image_path, :ocr_texto_crudo, :ocr_confianza
            )
            ON CONFLICT (id) DO NOTHING
            """,
            {
                "id": orig_id,
                "familia_id": fam_id,
                "monto": monto,
                "currency": currency,
                "fecha": fecha,
                "descripcion": descripcion,
                "categoria": categoria,
                "subcategoria": subcategoria,
                "entorno": entorno,
                "metodo_pago": metodo_pago,
                "es_recurrente": es_recurrente,
                "frecuencia": frecuencia,
                "notas": notas,
                "pendiente": pendiente,
                "parent_ip_id": parent_ip_id,
                "embedding_text": embedding_text,
                "ticket_image_path": ticket_image_path,
                "ocr_texto_crudo": ocr_texto_crudo,
                "ocr_confianza": ocr_confianza,
            },
        )
        _exec(
            db,
            """
            UPDATE installment_purchases
            SET expense_id = :orig_id
            WHERE id = :ip_id AND expense_id IS NULL
            """,
            {"orig_id": orig_id, "ip_id": ip_id},
        )

    # Sync expenses sequence after restoring explicit IDs
    _exec(
        db,
        """
        SELECT setval(
            pg_get_serial_sequence('expenses', 'id'),
            COALESCE((SELECT MAX(id) FROM expenses), 1),
            true
        )
        """,
    )

    # Restore shared_expense_links to original parent expenses
    _exec(
        db,
        """
        INSERT INTO shared_expense_links (household_id, gasto_id, familia_id, linked_at)
        SELECT household_id, original_expense_id, familia_id, COALESCE(linked_at, NOW())
        FROM legacy_installment_parent_shared_links
        ON CONFLICT (household_id, gasto_id) DO NOTHING
        """,
    )

    # Detach any installment_payments referencing backfilled cuotas, then delete cuotas
    _exec(
        db,
        """
        UPDATE installment_payments
        SET expense_id = NULL
        WHERE expense_id IN (
            SELECT id FROM expenses
            WHERE installment_purchase_id IS NOT NULL
              AND installment_number IS NOT NULL
        )
        """,
    )
    _exec(
        db,
        """
        DELETE FROM expenses
        WHERE installment_purchase_id IS NOT NULL
          AND installment_number IS NOT NULL
        """,
    )

    # Rebuild snapshots
    _rebuild_snapshots(db, affected_months)

    # Drop index, backup tables, and added columns
    _exec(db, "DROP INDEX IF EXISTS uq_expenses_installment_slot")
    _exec(db, "DROP TABLE IF EXISTS legacy_installment_parent_shared_links")
    _exec(db, "DROP TABLE IF EXISTS legacy_installment_parent_expenses")
    _exec(db, "ALTER TABLE expenses DROP COLUMN IF EXISTS installment_number")
    _exec(
        db,
        """
        ALTER TABLE installment_purchases
            DROP COLUMN IF EXISTS ocr_confianza,
            DROP COLUMN IF EXISTS ocr_texto_crudo,
            DROP COLUMN IF EXISTS ticket_image_path,
            DROP COLUMN IF EXISTS notas,
            DROP COLUMN IF EXISTS entorno,
            DROP COLUMN IF EXISTS subcategoria,
            DROP COLUMN IF EXISTS categoria
        """,
    )
