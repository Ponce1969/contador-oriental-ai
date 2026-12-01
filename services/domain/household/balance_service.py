from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from repositories.household.link_repository import SharedExpenseLinkRepository
    from repositories.household.member_repository import HouseholdMemberRepository
    from repositories.household.settlement_repository import (
        HouseholdSettlementRepository,
    )

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.tables import FamiliaTable
from models.errors import NotAMemberError, ValidationError
from models.household_model import CurrencyBalance, MemberBalance


class HouseholdBalanceService:
    def __init__(
        self,
        link_repo: SharedExpenseLinkRepository,
        settlement_repo: HouseholdSettlementRepository,
        member_repo: HouseholdMemberRepository,
        session: Session,
    ) -> None:
        self.link_repo = link_repo
        self.settlement_repo = settlement_repo
        self.member_repo = member_repo
        self.session = session

    @staticmethod
    def _parse_period_bound(value: str | date | None, label: str) -> date | None:
        """Parsea un límite de periodo ISO (AAAA-MM-DD) defensivamente.

        Cualquier entrada no parseable lanza ValidationError (nunca un
        ValueError crudo), con el estilo raise del módulo household.
        """
        if value is None:
            return None
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError):
            raise ValidationError(
                f"Fecha de {label} inválida: {value!r}. Usá el formato ISO AAAA-MM-DD."
            ) from None

    @classmethod
    def validate_period(
        cls, start_date: str | date | None, end_date: str | date | None
    ) -> tuple[date | None, date | None]:
        """Valida el rango del periodo ANTES de cualquier consulta.

        Property 14 (design.md:1090) y requisito 6.7: si start_date > end_date
        (o un límite no es parseable) se lanza ValidationError sin chequear
        membresías ni ejecutar queries. Devuelve los límites parseados.
        """
        start = cls._parse_period_bound(start_date, "inicio")
        end = cls._parse_period_bound(end_date, "fin")
        if start is not None and end is not None and start > end:
            raise ValidationError(
                "Período inválido: la fecha de inicio no puede ser "
                "posterior a la fecha de fin."
            )
        return start, end

    @staticmethod
    def _primary_currency(
        by_currency: dict[str, CurrencyBalance],
    ) -> CurrencyBalance | None:
        """Moneda principal del miembro para las cifras legacy del DTO.

        Es la moneda con mayor valor absoluto de net; empate → UYU (moneda
        base) y luego orden alfabético (determinista). Con esta regla
        `net_balance != 0` sii el miembro tiene deuda o crédito en ALGUNA
        moneda: es el invariante que chequea HouseholdService.leave_household
        (fuera de la superficie de T4), y en hogares mono-moneda coincide
        exactamente con el comportamiento histórico.
        """
        if not by_currency:
            return None
        return max(
            by_currency.values(),
            key=lambda cb: (abs(cb.net_balance), cb.currency == "UYU", cb.currency),
        )

    @staticmethod
    def uyu_equivalent_total(
        balances: list[MemberBalance], compra: Decimal, venta: Decimal
    ) -> Decimal | None:
        """Equivalente total del hogar en UYU al tipo medio (compra+venta)/2.

        Suma los aportes POR MONEDA (cada gasto compartido entra una sola
        vez: a lo sumo un link por gasto y hogar) y convierte a UYU:
        UYU × 1, USD × mid. Sin cotización válida (compra o venta <= 0, lo
        que ExchangeRateController devuelve cuando no hay filas) retorna
        None para que la vista OMITA la línea: nunca un número inventado.
        """
        if compra <= 0 or venta <= 0:
            return None
        mid = (compra + venta) / 2
        totals: dict[str, Decimal] = {}
        for member_balance in balances:
            for ccy, cb in member_balance.balances_by_currency.items():
                totals[ccy] = totals.get(ccy, Decimal("0")) + cb.total_contributed
        total = Decimal("0")
        for ccy, amount in totals.items():
            if ccy == "UYU":
                total += amount
            elif ccy == "USD":
                total += amount * mid
            # Otras divisas: sin tipo de cambio conocido (la app maneja
            # UYU/USD solamente) → no se convierten ni se inventan.
        return total

    def compute_balance(
        self,
        household_id: int,
        caller_familia_id: int,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[MemberBalance]:
        # Property 14: validar el periodo ANTES de cualquier consulta
        # (design.md:1090; requisito 6.7: sin chequear miembros ni computar)
        start, end = self.validate_period(start_date, end_date)

        if not self.member_repo.is_active_member(household_id, caller_familia_id):
            raise NotAMemberError("No sos miembro de este hogar.")

        members = self.member_repo.get_members(household_id)
        if not members:
            return []

        # Get names for display
        member_ids = [m.familia_id for m in members]
        familias = (
            self.session.execute(
                select(FamiliaTable).where(FamiliaTable.id.in_(member_ids))
            )
            .scalars()
            .all()
        )
        names = {f.id: f.nombre for f in familias}

        # Aportes y settlements POR MONEDA ((familia_id, moneda) → monto),
        # filtrados por el periodo pedido (None = sin filtro, como hasta ahora)
        contributions = self.link_repo.sum_contributions_per_member(
            household_id, start_date=start, end_date=end
        )
        settlements = self.settlement_repo.sum_per_member(
            household_id, start_date=start, end_date=end
        )

        # Total del hogar POR MONEDA: cada gasto compartido entra una sola
        # vez (a lo sumo un link por gasto y hogar), agrupado por moneda.
        # Nunca se suman monedas distintas (S2).
        totals: dict[str, Decimal] = {}
        for (_fid, ccy), amount in contributions.items():
            totals[ccy] = totals.get(ccy, Decimal("0")) + amount

        # S3 — "División por fecha de gasto" (decisión del owner
        # 2026-12-01): cada gasto compartido se reparte SOLO entre los
        # miembros que pertenecían al hogar EN LA FECHA del gasto (miembro
        # activo sii su alta, `joined_at`, es <= la fecha del gasto). Se
        # trae el detalle (fecha, moneda, total) en UNA query y los
        # denominadores se calculan POR FECHA DISTINTA en memoria: cero
        # queries por gasto (sin N+1). El numerador sigue siendo POR MONEDA
        # (S2): los resultados jamás se combinan entre sí.
        expense_rows = self.link_repo.sum_shared_expenses_by_fecha(
            household_id, start_date=start, end_date=end
        )

        # Fecha de alta de cada miembro (None = sin fecha → tratado como
        # miembro desde el inicio, nunca excluido).
        join_dates = {
            m.familia_id: (m.joined_at.date() if m.joined_at else None) for m in members
        }

        # Totales por (fecha, moneda) para repartir cada fecha una sola vez.
        by_fecha: dict[date, dict[str, Decimal]] = {}
        for fecha, ccy, monto in expense_rows:
            por_ccy = by_fecha.setdefault(fecha, {})
            por_ccy[ccy] = por_ccy.get(ccy, Decimal("0")) + monto

        # Miembros activos EN cada fecha (borde: si el gasto es ANTERIOR a
        # la alta de todos los miembros actuales — p. ej. un gasto con
        # fecha histórica compartido después — se reparte entre TODOS los
        # miembros actuales; nunca división por cero ni excepción, y se
        # conserva el invariante de suma cero (Property 15, design.md:1096)).
        activos_por_fecha: dict[date, list[int]] = {}
        for fecha in by_fecha:
            activos = [
                fid
                for fid in member_ids
                if join_dates[fid] is None or join_dates[fid] <= fecha
            ]
            activos_por_fecha[fecha] = activos or member_ids

        # Cuota POR MONEDA de CADA miembro: para cada (fecha, moneda) se
        # divide el total UNA vez entre los miembros activos en esa fecha y
        # la cuota se asigna solo a ellos. Mismo estilo de redondeo Decimal
        # que la división total/cantidad de round 1/2; un miembro activo
        # desde el inicio acumula exactamente la cuota histórica.
        equal_share_by_member: dict[tuple[int, str], Decimal] = {}
        for fecha, totales in by_fecha.items():
            activos = activos_por_fecha[fecha]
            denominador = Decimal(len(activos))
            for ccy, total in totales.items():
                cuota = total / denominador
                for fid in activos:
                    key = (fid, ccy)
                    equal_share_by_member[key] = (
                        equal_share_by_member.get(key, Decimal("0")) + cuota
                    )

        # Monedas con actividad del hogar en el periodo (aportes o
        # settlements); UYU primero (moneda base), el resto alfabético.
        currencies = sorted(
            set(totals) | {ccy for (_fid, ccy) in settlements},
            key=lambda ccy: (ccy != "UYU", ccy),
        )

        result: list[MemberBalance] = []
        for member in members:
            fid = member.familia_id
            by_currency: dict[str, CurrencyBalance] = {}
            for ccy in currencies:
                contributed = contributions.get((fid, ccy), Decimal("0"))
                equal_share = equal_share_by_member.get((fid, ccy), Decimal("0"))
                settlement_data = settlements.get(
                    (fid, ccy), {"paid": Decimal("0"), "received": Decimal("0")}
                )

                # Net POR MONEDA = (Equal Share de la moneda) − (Aportado en
                # la moneda) − (Settlements pagados) + (Settlements recibidos)
                # positivo = le debe al hogar; negativo = el hogar le debe.
                # La suma de los nets de CADA moneda es exactamente 0.
                net = (
                    equal_share
                    - contributed
                    - settlement_data["paid"]
                    + settlement_data["received"]
                )

                by_currency[ccy] = CurrencyBalance(
                    currency=ccy,
                    total_contributed=contributed,
                    equal_share=equal_share,
                    net_balance=net,
                )

            # Cifras legacy (total_contributed/equal_share/net_balance): la
            # moneda principal del miembro, JAMÁS una suma de monedas. La
            # verdad completa por moneda vive en balances_by_currency.
            primary = self._primary_currency(by_currency)
            result.append(
                MemberBalance(
                    familia_id=fid,
                    familia_nombre=names.get(fid, f"Familia {fid}"),
                    total_contributed=(
                        primary.total_contributed
                        if primary is not None
                        else Decimal("0")
                    ),
                    equal_share=(
                        primary.equal_share if primary is not None else Decimal("0")
                    ),
                    net_balance=(
                        primary.net_balance if primary is not None else Decimal("0")
                    ),
                    balances_by_currency=by_currency,
                )
            )

        return result
