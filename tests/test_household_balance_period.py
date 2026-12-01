"""
Regresión T2 / spec S2: el balance del hogar debe honrar el periodo.

`HouseholdBalanceService.compute_balance` aceptaba start_date / end_date pero
nunca los usaba (aparecían solo en la firma): los sumatorios de
`SharedExpenseLinkRepository.sum_contributions_per_member` y
`HouseholdSettlementRepository.sum_per_member` corrían sin filtro de fechas y
el controller pasaba las fechas por las que después se descartaban
(`controllers/household_controller.py::get_balance`).

Contrato (`.kiro/specs/shared-household-expenses/design.md`):
- líneas 198-199: "Sum monto … (filtered by period)" para aportes y settlements;
- Property 14 (design.md:1090): start > end ⇒ ValidationError ANTES de
  cualquier consulta (requisito 6.7: sin chequear miembros ni computar);
- S2 del audit (odd/tasks/fix-audit-high-bugs.md): fechas ISO del controller se
  parsean defensivamente (mismo ValidationError, nunca ValueError crudo); sin
  fechas se conserva el comportamiento histórico all-time.

Historical-member split semantics quedan fuera de alcance (follow-up aparte).

Historial fijo (3 meses, independiente de hoy):
- 2026-01-15  3000  (fuera de toda ventana de febrero/marzo)
- 2026-02-15  6000  (borde inclusivo de start=2026-02-15)
- 2026-03-01  4000  (borde inclusivo de start=2026-03-01)
- 2026-03-31  5000  (borde inclusivo de end=2026-03-31)
Settlements fid_1 → fid_2:
- 1000 el 2026-02-20 (FUERA de la ventana de marzo)
-  500 el 2026-03-15 (DENTRO de la ventana de marzo)
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from result import Err, Ok
from sqlalchemy import event

from controllers.household_controller import HouseholdController
from models.categories import ExpenseCategory, PaymentMethod
from models.errors import ValidationError
from models.expense_model import Expense
from repositories.expense_repository import ExpenseRepository
from repositories.household.link_repository import SharedExpenseLinkRepository
from repositories.household.member_repository import HouseholdMemberRepository
from repositories.household.settlement_repository import (
    HouseholdSettlementRepository,
)
from services.domain.household.balance_service import HouseholdBalanceService

GASTOS: tuple[tuple[date, Decimal], ...] = (
    (date(2026, 1, 15), Decimal("3000")),
    (date(2026, 2, 15), Decimal("6000")),
    (date(2026, 3, 1), Decimal("4000")),
    (date(2026, 3, 31), Decimal("5000")),
)

SETTLEMENTS: tuple[tuple[date, Decimal], ...] = (
    (date(2026, 2, 20), Decimal("1000")),
    (date(2026, 3, 15), Decimal("500")),
)


def _crear_hogar_con_historial(db_session, setup_test_data):
    """Hogar con 2 miembros, 4 gastos compartidos y 2 settlements."""
    fid_1 = setup_test_data["familia_id_1"]
    fid_2 = setup_test_data["familia_id_2"]

    hh_1 = HouseholdController(session=db_session, familia_id=fid_1)
    res = hh_1.create_household("Hogar Periodo Balance")
    assert isinstance(res, Ok), f"create_household falló: {res}"
    household = res.ok()

    inv = hh_1.create_invitation()
    assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
    join = HouseholdController(
        session=db_session, familia_id=fid_2
    ).accept_invitation(inv.ok().token)
    assert isinstance(join, Ok), f"accept_invitation falló: {join}"

    repo = ExpenseRepository(db_session, fid_1)
    for fecha, monto in GASTOS:
        gasto_res = repo.add(
            Expense(
                monto=monto,
                currency="UYU",
                fecha=fecha,
                descripcion=f"Gasto compartido {fecha.isoformat()}",
                categoria=ExpenseCategory.HOGAR,
                metodo_pago=PaymentMethod.EFECTIVO,
            )
        )
        assert isinstance(gasto_res, Ok), f"add expense falló: {gasto_res}"
        share = hh_1.share_expense(gasto_res.ok().id)
        assert isinstance(share, Ok), f"share_expense falló: {share}"

    for fecha, monto in SETTLEMENTS:
        settle = hh_1.record_settlement(fid_2, monto, fecha)
        assert isinstance(settle, Ok), f"record_settlement falló: {settle}"

    return household, hh_1, fid_1, fid_2


def _por_familia(balances) -> dict[int, object]:
    return {b.familia_id: b for b in balances}


def _servicio(db_session) -> HouseholdBalanceService:
    return HouseholdBalanceService(
        SharedExpenseLinkRepository(db_session),
        HouseholdSettlementRepository(db_session),
        HouseholdMemberRepository(db_session),
        db_session,
    )


class TestBalanceConPeriodo:
    """S2: compute_balance filtra por el periodo pedido y valida el rango."""

    def test_sin_fechas_conserva_comportamiento_historico(
        self, db_session, setup_test_data
    ):
        """(S2.3) Sin start/end: all-time exacto, igual que antes del fix."""
        _, hh_1, fid_1, fid_2 = _crear_hogar_con_historial(
            db_session, setup_test_data
        )

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())

        # Total gastos 18000 / 2 miembros = 9000; fid_1 pagó settlements 1500
        assert por_fam[fid_1].total_contributed == Decimal("18000")
        assert por_fam[fid_1].equal_share == Decimal("9000")
        assert por_fam[fid_1].net_balance == Decimal("-10500")
        assert por_fam[fid_2].total_contributed == Decimal("0")
        assert por_fam[fid_2].equal_share == Decimal("9000")
        assert por_fam[fid_2].net_balance == Decimal("10500")
        assert sum(b.net_balance for b in por_fam.values()) == Decimal("0")

    def test_ventana_un_mes_difiere_del_historico(
        self, db_session, setup_test_data
    ):
        """(S2.1) Ventana de 1 mes filtra gastos Y settlements; difiere del all-time."""
        _, hh_1, fid_1, fid_2 = _crear_hogar_con_historial(
            db_session, setup_test_data
        )

        historico = _por_familia(hh_1.get_balance().ok())
        ventana_res = hh_1.get_balance("2026-03-01", "2026-03-31")
        assert isinstance(ventana_res, Ok), f"get_balance(window) falló: {ventana_res}"
        ventana = _por_familia(ventana_res.ok())

        # (a) La ventana difiere del histórico
        assert ventana[fid_1].net_balance != historico[fid_1].net_balance

        # Marzo: gastos 4000 (03-01) + 5000 (03-31) = 9000 → bordes inclusivos;
        # settlements: solo el de 500 (03-15); el de 1000 (02-20) queda fuera.
        assert ventana[fid_1].total_contributed == Decimal("9000")
        assert ventana[fid_2].total_contributed == Decimal("0")
        assert ventana[fid_1].equal_share == Decimal("4500")
        assert ventana[fid_1].net_balance == Decimal("-5000")  # 4500 - 9000 - 500
        assert ventana[fid_2].net_balance == Decimal("5000")
        assert sum(b.net_balance for b in ventana.values()) == Decimal("0")

    def test_filtro_solo_start_date(self, db_session, setup_test_data):
        """(S2.1) Solo start_date: filtra desde la fecha (borde inclusive)."""
        _, hh_1, fid_1, fid_2 = _crear_hogar_con_historial(
            db_session, setup_test_data
        )

        res = hh_1.get_balance("2026-02-15", None)
        assert isinstance(res, Ok), f"get_balance(start) falló: {res}"
        por_fam = _por_familia(res.ok())

        # Desde 2026-02-15 (inclusive): 6000 + 4000 + 5000 = 15000;
        # settlements 1000 (02-20) + 500 (03-15) = 1500
        assert por_fam[fid_1].total_contributed == Decimal("15000")
        assert por_fam[fid_1].equal_share == Decimal("7500")
        assert por_fam[fid_1].net_balance == Decimal("-9000")  # 7500 - 15000 - 1500
        assert por_fam[fid_2].net_balance == Decimal("9000")

    def test_filtro_solo_end_date(self, db_session, setup_test_data):
        """(S2.1) Solo end_date: filtra hasta la fecha (borde inclusive)."""
        _, hh_1, fid_1, fid_2 = _crear_hogar_con_historial(
            db_session, setup_test_data
        )

        res = hh_1.get_balance(None, "2026-02-28")
        assert isinstance(res, Ok), f"get_balance(end) falló: {res}"
        por_fam = _por_familia(res.ok())

        # Hasta 2026-02-28: 3000 + 6000 = 9000; settlement del 02-20 (1000)
        assert por_fam[fid_1].total_contributed == Decimal("9000")
        assert por_fam[fid_1].equal_share == Decimal("4500")
        assert por_fam[fid_1].net_balance == Decimal("-5500")  # 4500 - 9000 - 1000
        assert por_fam[fid_2].net_balance == Decimal("5500")

    def test_rango_invertido_lanza_ValidationError_sin_consultas(
        self, db_session, setup_test_data
    ):
        """(S2.2 / Property 14) start > end ⇒ ValidationError antes de CUALQUIER query."""
        household, hh_1, fid_1, _ = _crear_hogar_con_historial(
            db_session, setup_test_data
        )
        service = _servicio(db_session)

        # Contar cursor executes reales durante la llamada al servicio
        ejecutadas: list[str] = []
        conn = db_session.connection()

        def _contar(connection, cursor, statement, parameters, context, many):
            ejecutadas.append(statement)

        event.listen(conn, "before_cursor_execute", _contar)
        try:
            with pytest.raises(ValidationError):
                service.compute_balance(
                    household.id, fid_1, "2026-04-01", "2026-03-01"
                )
            assert ejecutadas == [], (
                f"se ejecutaron consultas antes de validar el rango: {ejecutadas}"
            )
        finally:
            event.remove(conn, "before_cursor_execute", _contar)

        # También valida ANTES del chequeo de membresía (requisito 6.7):
        # un caller no miembro debe recibir ValidationError, no NotAMemberError.
        with pytest.raises(ValidationError):
            service.compute_balance(
                household.id, 999999999, "2026-04-01", "2026-03-01"
            )

        # El controller (estilo Result) envuelve el mismo ValidationError en Err
        res = hh_1.get_balance("2026-04-01", "2026-03-01")
        assert isinstance(res, Err), "rango invertido debería fallar en el controller"
        assert isinstance(res.unwrap_err(), ValidationError)

    def test_fecha_no_parseable_lanza_ValidationError(
        self, db_session, setup_test_data
    ):
        """(S2.4) Fecha ISO inválida ⇒ ValidationError, nunca ValueError crudo."""
        household, hh_1, fid_1, _ = _crear_hogar_con_historial(
            db_session, setup_test_data
        )
        service = _servicio(db_session)

        for mala in ("no-una-fecha", "2026-13-45"):
            with pytest.raises(ValidationError):
                service.compute_balance(household.id, fid_1, mala, None)
            with pytest.raises(ValidationError):
                service.compute_balance(household.id, fid_1, None, mala)

        # Vía controller: Err envuelve ValidationError (no un ValueError crudo)
        res = hh_1.get_balance("no-una-fecha", None)
        assert isinstance(res, Err)
        assert isinstance(res.unwrap_err(), ValidationError)
        res_end = hh_1.get_balance(None, "no-una-fecha")
        assert isinstance(res_end, Err)
        assert isinstance(res_end.unwrap_err(), ValidationError)
