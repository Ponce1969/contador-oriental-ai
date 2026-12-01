"""
T3 / spec S3: división por FECHA DE GASTO (decisión del owner 2026-12-01,
"División por fecha de gasto").

Bug (audit): `HouseholdBalanceService.compute_balance` repartía el total del
periodo entre TODOS los miembros actuales del hogar, sin importar cuándo
entró cada uno. Un miembro que se unió a media historia debía (y pagaba)
cuotas de gastos compartidos ANTERIORES a su ingreso.

Contrato nuevo:
- Cada gasto compartido se reparte SOLO entre los miembros que pertenecían
  al hogar EN LA FECHA del gasto (membresía activa sii
  `joined_at.date() <= fecha del gasto`; fuente: `household_members.joined_at`,
  database/tables.py:481).
- La cuota de un miembro en un periodo = suma de SUS cuotas de los gastos
  del periodo (solo gastos en/after su fecha de alta) − sus aportes, POR
  MONEDA (semántica round-2 preservada).
- Settlements netean con esas mismas cuotas por fecha.
- Borde: gasto anterior a la fecha de alta de TODOS los miembros actuales
  → se reparte entre todos (nunca división por cero; conserva el invariante
  de suma cero, Property 15 de design.md:1096).
- Preservado de round 1/2: límites de periodo, cifras por moneda, campos
  legacy del DTO = moneda principal, línea de equivalente al tipo medio,
  leave-guard (net != 0 en ALGUNA moneda ⇒ no puede salir).

Escenarios históricos fijos (independientes de hoy):
- fid_1 da de alta el 2026-01-01; fid_2 el 2026-02-01 (salvo indicación).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from result import Err, Ok
from sqlalchemy import update

from controllers.household_controller import HouseholdController
from database.tables import HouseholdMemberTable
from models.categories import ExpenseCategory, PaymentMethod
from models.errors import BalanceNotZeroError
from models.expense_model import Expense
from models.household_model import MemberBalance
from repositories.expense_repository import ExpenseRepository
from repositories.household.link_repository import SharedExpenseLinkRepository
from repositories.household.member_repository import HouseholdMemberRepository
from repositories.household.settlement_repository import (
    HouseholdSettlementRepository,
)
from services.domain.household.balance_service import HouseholdBalanceService

ALTA_FID_1 = datetime(2026, 1, 1, 0, 0, 0)
ALTA_FID_2 = datetime(2026, 2, 1, 0, 0, 0)


def _set_joined(db_session, household_id: int, fid: int, when: datetime) -> None:
    """Fija la fecha de alta de la membresía (joined_at) de un miembro."""
    db_session.execute(
        update(HouseholdMemberTable)
        .where(
            HouseholdMemberTable.household_id == household_id,
            HouseholdMemberTable.familia_id == fid,
        )
        .values(joined_at=when)
    )
    db_session.flush()


def _crear_hogar(db_session, setup_test_data):
    """Hogar de 2 miembros: fid_1 admin (alta 2026-01-01), fid_2 (alta 2026-02-01)."""
    fid_1 = setup_test_data["familia_id_1"]
    fid_2 = setup_test_data["familia_id_2"]

    hh_1 = HouseholdController(session=db_session, familia_id=fid_1)
    res = hh_1.create_household("Hogar Fechas de Membresia")
    assert isinstance(res, Ok), f"create_household falló: {res}"
    household = res.ok()

    inv = hh_1.create_invitation()
    assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
    join = HouseholdController(session=db_session, familia_id=fid_2).accept_invitation(
        inv.ok().token
    )
    assert isinstance(join, Ok), f"accept_invitation falló: {join}"

    _set_joined(db_session, household.id, fid_1, ALTA_FID_1)
    _set_joined(db_session, household.id, fid_2, ALTA_FID_2)

    hh_2 = HouseholdController(session=db_session, familia_id=fid_2)
    return household, hh_1, hh_2, fid_1, fid_2


def _compartir(
    db_session,
    hh_owner: HouseholdController,
    fid_owner: int,
    monto: Decimal,
    fecha: date,
    currency: str = "UYU",
) -> int:
    gasto = ExpenseRepository(db_session, fid_owner).add(
        Expense(
            monto=monto,
            currency=currency,
            fecha=fecha,
            descripcion=f"Gasto {fecha.isoformat()} {currency}",
            categoria=ExpenseCategory.HOGAR,
            metodo_pago=PaymentMethod.EFECTIVO,
        )
    )
    assert isinstance(gasto, Ok), f"add expense falló: {gasto}"
    gasto_id = gasto.ok().id
    assert gasto_id is not None
    share = hh_owner.share_expense(gasto_id)
    assert isinstance(share, Ok), f"share_expense falló: {share}"
    return gasto_id


def _por_familia(balances) -> dict[int, MemberBalance]:
    return {b.familia_id: b for b in balances}


def _servicio(db_session) -> HouseholdBalanceService:
    return HouseholdBalanceService(
        SharedExpenseLinkRepository(db_session),
        HouseholdSettlementRepository(db_session),
        HouseholdMemberRepository(db_session),
        db_session,
    )


class TestDivisionPorFechaDeGasto:
    """S3: cada gasto se reparte entre los miembros activos EN ESA FECHA."""

    def test_miembro_que_entro_a_media_periodo_no_debe_gastos_previos(
        self, db_session, setup_test_data
    ):
        """(i) El hallazgo exacto del audit: fid_2 entra el 2026-02-01.

        Gasto de 3000 el 2026-01-15 (previo a fid_2): fid_2 NO le debe nada.
        Gasto de 1000 el 2026-02-15 (posterior): fid_2 debe la mitad (500).
        """
        _, hh_1, _, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        _compartir(db_session, hh_1, fid_1, Decimal("1000"), date(2026, 2, 15))

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        # fid_1 estaba solo el 01-15 (debía el 3000 entero) y era 2 el
        # 02-15 (debía 500): cuota total 3500; aportó 4000 → net -500.
        assert b1.equal_share == Decimal("3500")
        assert b1.total_contributed == Decimal("4000")
        assert b1.net_balance == Decimal("-500")

        # fid_2 NO debe nada del gasto previo a su alta: solo 500 (la
        # mitad del gasto posterior). Comportamiento viejo: 2000.
        assert b2.equal_share == Decimal("500")
        assert b2.total_contributed == Decimal("0")
        assert b2.net_balance == Decimal("500")

        # Cifras legacy del DTO = moneda principal (mono-moneda = misma cifra)
        assert b2.equal_share == b2.balances_by_currency["UYU"].equal_share
        assert b2.net_balance == b2.balances_by_currency["UYU"].net_balance
        assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")

    def test_miembro_activo_todo_el_periodo_debe_su_cuota_completa(
        self, db_session, setup_test_data
    ):
        """(ii) Miembro dado de alta antes de todos los gastos: cuota completa."""
        _, hh_1, hh_2, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _set_joined(
            db_session,
            _household_id(db_session, fid_1),
            fid_2,
            ALTA_FID_1,  # fid_2 también activo desde el 2026-01-01
        )
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        _compartir(db_session, hh_2, fid_2, Decimal("1000"), date(2026, 2, 15))

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        # Ambos activos en ambas fechas → división igualitaria de todo:
        # total 4000 / 2 = 2000 por miembro (igual que antes del fix).
        assert b1.equal_share == Decimal("2000")
        assert b2.equal_share == Decimal("2000")
        assert b1.net_balance == Decimal("-1000")  # 2000 - 3000
        assert b2.net_balance == Decimal("1000")  # 2000 - 1000
        assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")

    def test_gasto_anterior_a_toda_membresia_no_explota(
        self, db_session, setup_test_data
    ):
        """(iii) Borde: gasto con fecha ANTERIOR a la alta de todos los
        miembros → sin división por cero ni excepción; se reparte entre los
        miembros actuales (conserva suma cero, Property 15)."""
        _, hh_1, _, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("900"), date(2025, 6, 1))

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        assert b1.equal_share == Decimal("450")
        assert b2.equal_share == Decimal("450")
        assert b1.net_balance == Decimal("-450")  # 450 - 900
        assert b2.net_balance == Decimal("450")
        assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")

    def test_split_por_moneda_se_preserva_con_fechas(self, db_session, setup_test_data):
        """(iv) Per-currency jamás se mezcla, incluso con cuotas por fecha:
        el gasto USD es previo a fid_2 → fid_2 NO le debe nada en USD."""
        _, hh_1, hh_2, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(
            db_session,
            hh_1,
            fid_1,
            Decimal("100"),
            date(2026, 1, 10),
            currency="USD",
        )
        _compartir(
            db_session,
            hh_2,
            fid_2,
            Decimal("3000"),
            date(2026, 3, 1),
            currency="UYU",
        )

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        usd1, uyu1 = b1.balances_by_currency["USD"], b1.balances_by_currency["UYU"]
        usd2, uyu2 = b2.balances_by_currency["USD"], b2.balances_by_currency["UYU"]

        # fid_1: solo él activo el 01-10 → USD share 100 (igual que aportó)
        assert usd1.equal_share == Decimal("100")
        assert usd1.net_balance == Decimal("0")
        # UYU (03-01, ambos activos): 3000/2 = 1500; no aportó UYU
        assert uyu1.equal_share == Decimal("1500")
        assert uyu1.net_balance == Decimal("1500")

        # fid_2: NO debe nada del gasto USD previo a su alta (viejo: 50)
        assert usd2.equal_share == Decimal("0")
        assert usd2.net_balance == Decimal("0")
        assert uyu2.equal_share == Decimal("1500")
        assert uyu2.net_balance == Decimal("-1500")  # 1500 - 3000 aportado
        # (convención: negativo = el hogar le debe; fid_2 pagó 3000)

        # Cero-suma por moneda y jamás cifras mezcladas
        assert usd1.net_balance + usd2.net_balance == Decimal("0")
        assert uyu1.net_balance + uyu2.net_balance == Decimal("0")
        # Cifras legacy del DTO = moneda principal (UYU, mayor |net|)
        assert b2.equal_share == Decimal("1500")
        assert b2.net_balance == Decimal("-1500")

    def test_settlement_netea_con_cuotas_por_fecha(self, db_session, setup_test_data):
        """(v) El neteo de settlements usa las MISMAS cuotas por fecha:
        fid_2 paga exactamente lo que le debe por fecha de gasto (500) y
        ambos quedan en cero."""
        _, hh_1, hh_2, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        _compartir(db_session, hh_1, fid_1, Decimal("1000"), date(2026, 2, 15))

        settle = hh_2.record_settlement(fid_1, Decimal("500"), date(2026, 3, 1))
        assert isinstance(settle, Ok), f"record_settlement falló: {settle}"

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        # Cuotas por fecha: fid_1 3500 (aportó 4000, recibió 500) → 0;
        # fid_2 500 (pagó 500) → 0. Con cuotas viejas (2000 c/u) quedaría
        # ∓1500.
        assert b1.equal_share == Decimal("3500")
        assert b2.equal_share == Decimal("500")
        assert b1.net_balance == Decimal("0")
        assert b2.net_balance == Decimal("0")
        assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")

    def test_periodo_sin_limites_usa_la_fecha_de_cada_gasto(
        self, db_session, setup_test_data
    ):
        """(vi) All-time (sin límites) usa la fecha de CADA gasto, igual que
        un rango que lo cubra entero: resultados idénticos."""
        _, hh_1, _, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        _compartir(db_session, hh_1, fid_1, Decimal("1000"), date(2026, 2, 15))

        sin_limites = _por_familia(hh_1.get_balance().ok())
        con_rango = _por_familia(hh_1.get_balance("2026-01-01", "2026-12-31").ok())

        for por_fam in (sin_limites, con_rango):
            assert por_fam[fid_1].equal_share == Decimal("3500")
            assert por_fam[fid_2].equal_share == Decimal("500")
            assert por_fam[fid_2].net_balance == Decimal("500")
            assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")


class TestLeaveGuardConFechas:
    """S3: el leave-guard sigue correcto con cuotas por fecha."""

    def test_leave_guard_bloquea_al_que_debe_algo(self, db_session, setup_test_data):
        """(viia) Miembro con neto distinto de cero en la moneda principal
        NO puede salir (BalanceNotZeroError)."""
        _, hh_1, hh_2, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        _compartir(db_session, hh_1, fid_1, Decimal("1000"), date(2026, 2, 15))

        # fid_2 debe 500 → neto +500 → bloqueado
        res = hh_2.leave_household()
        assert isinstance(res, Err), "fid_2 debe salir bloqueado con neto != 0"
        assert isinstance(res.unwrap_err(), BalanceNotZeroError)

        # Y sigue siendo miembro
        member_repo = HouseholdMemberRepository(db_session)
        household = (
            HouseholdController(session=db_session, familia_id=fid_1)
            .get_current_household()
            .ok()
        )
        assert member_repo.is_active_member(household.id, fid_2)

    def test_leave_guard_permite_salir_a_quien_no_debe_nada(
        self, db_session, setup_test_data
    ):
        """(viib) Miembro que entró DESPUÉS de todos los gastos no debe
        nada (cuota 0) → PUEDE salir. Con la semántica vieja su cuota era
        total/2 ≠ 0 y quedaba bloqueado indefinidamente."""
        _, hh_1, hh_2, fid_1, fid_2 = _crear_hogar(db_session, setup_test_data)
        _compartir(db_session, hh_1, fid_1, Decimal("3000"), date(2026, 1, 15))
        # fid_2 no comparte nada y entró el 2026-02-01, después del gasto

        res = hh_2.leave_household()
        assert isinstance(res, Ok), f"fid_2 no debería estar bloqueado: {res}"

        member_repo = HouseholdMemberRepository(db_session)
        household = (
            HouseholdController(session=db_session, familia_id=fid_1)
            .get_current_household()
            .ok()
        )
        assert not member_repo.is_active_member(household.id, fid_2)


def _household_id(db_session, fid_1: int) -> int:
    hh = HouseholdController(session=db_session, familia_id=fid_1)
    household = hh.get_current_household().ok()
    assert household is not None and household.id is not None
    return household.id
