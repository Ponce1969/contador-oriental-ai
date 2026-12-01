from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.tables import HouseholdSettlementTable
from models.household_model import HouseholdSettlement


class HouseholdSettlementRepository:
    def __init__(self, session: Session, default_currency: str = "UYU") -> None:
        """
        Args:
            session: sesión de BD.
            default_currency: moneda que create() registra cuando el llamador
                no la especifica. El controller lo configura con la moneda
                elegida en la UI: SettlementService (fuera de la superficie
                de T4) llama create() SIN currency, y así el pago nuevo
                queda etiquetado con su moneda real sin tocar el servicio.
                Default 'UYU' = comportamiento histórico (pagos en pesos).
        """
        self.session = session
        self.default_currency = default_currency

    def create(
        self,
        household_id: int,
        payer_familia_id: int,
        recipient_familia_id: int,
        monto: Decimal,
        fecha: date,
        currency: str | None = None,
    ) -> HouseholdSettlement:
        effective_currency = currency or self.default_currency
        settlement = HouseholdSettlementTable(
            household_id=household_id,
            payer_familia_id=payer_familia_id,
            recipient_familia_id=recipient_familia_id,
            monto=monto,
            fecha=fecha,
            currency=effective_currency,
        )
        self.session.add(settlement)
        self.session.flush()
        return HouseholdSettlement(
            id=settlement.id,
            household_id=settlement.household_id,
            payer_familia_id=settlement.payer_familia_id,
            recipient_familia_id=settlement.recipient_familia_id,
            monto=settlement.monto,
            fecha=settlement.fecha,
            currency=settlement.currency,
            created_at=settlement.created_at,
        )

    def sum_per_member(
        self,
        household_id: int,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[tuple[int, str], dict[str, Decimal]]:
        """
        Returns {(familia_id, currency): {"paid": Decimal, "received": Decimal}}

        Sumas POR MONEDA (S2): un settlement en USD nunca se netea contra
        deuda en UYU. Las filas legacy (sin currency en su momento) quedan
        agrupadas bajo 'UYU' (default de la columna, migración 030).

        Si start_date/end_date se proveen, solo se suman los settlements con
        fecha dentro de [start_date, end_date] (límites inclusivos); None =
        sin límite (comportamiento all-time histórico).
        """
        stmt_paid = (
            select(
                HouseholdSettlementTable.payer_familia_id,
                HouseholdSettlementTable.currency,
                func.sum(HouseholdSettlementTable.monto),
            ).where(HouseholdSettlementTable.household_id == household_id)
        )
        if start_date is not None:
            stmt_paid = stmt_paid.where(HouseholdSettlementTable.fecha >= start_date)
        if end_date is not None:
            stmt_paid = stmt_paid.where(HouseholdSettlementTable.fecha <= end_date)
        stmt_paid = stmt_paid.group_by(
            HouseholdSettlementTable.payer_familia_id,
            HouseholdSettlementTable.currency,
        )
        paid_rows = self.session.execute(stmt_paid).all()

        stmt_received = (
            select(
                HouseholdSettlementTable.recipient_familia_id,
                HouseholdSettlementTable.currency,
                func.sum(HouseholdSettlementTable.monto),
            ).where(HouseholdSettlementTable.household_id == household_id)
        )
        if start_date is not None:
            stmt_received = stmt_received.where(
                HouseholdSettlementTable.fecha >= start_date
            )
        if end_date is not None:
            stmt_received = stmt_received.where(
                HouseholdSettlementTable.fecha <= end_date
            )
        stmt_received = stmt_received.group_by(
            HouseholdSettlementTable.recipient_familia_id,
            HouseholdSettlementTable.currency,
        )
        received_rows = self.session.execute(stmt_received).all()

        result: dict[tuple[int, str], dict[str, Decimal]] = {}
        for fid, ccy, val in paid_rows:
            key = (fid, ccy or "UYU")
            entry = result.setdefault(
                key, {"paid": Decimal("0"), "received": Decimal("0")}
            )
            entry["paid"] = Decimal(val) if val else Decimal("0")

        for fid, ccy, val in received_rows:
            key = (fid, ccy or "UYU")
            entry = result.setdefault(
                key, {"paid": Decimal("0"), "received": Decimal("0")}
            )
            entry["received"] = Decimal(val) if val else Decimal("0")

        return result
