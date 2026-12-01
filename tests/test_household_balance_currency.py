"""
T4 / spec S2: balances del hogar POR MONEDA + línea informativa de
equivalente total en UYU.

Bug (audit verificado, evidencia en el task):
- `services/domain/household/balance_service.py` colapsaba la estructura
  (familia_id, currency) en un único número por miembro y dividía el total
  MEZCLADO por la cantidad de miembros (el comentario "equal_share is
  currency-independent" es falso). Un hogar que comparte 100 USD + 3000 UYU
  veía equal_share mezclado 1550 y nets de ±1450 en lugar de
  -50 USD / +1500 UYU.
- `household_settlements.monto` no tenía columna currency: un settlement en
  USD se neteaba contra deuda en UYU.

Contrato nuevo (decisión "híbrido" del usuario, 2026-11-30):
1. compute_balance devuelve net POR MONEDA por miembro; UYU y USD nunca se
   suman. El equal share también es por moneda: total de la moneda /
   cantidad de miembros del hogar (cada gasto se reparte entre TODOS los
   miembros, pero el numerador queda por moneda).
2. household_settlements tiene currency (migración 030); los settlements
   registran y suman por moneda; default UYU para filas legacy.
3. El dashboard muestra el net por moneda + UNA línea informativa
   "equivalente total en UYU" con mid = (compra + venta) / 2 de la ÚLTIMA
   cotización diaria almacenada. Sin fila de cotización la línea se omite
   (None, sin crash, sin número inventado).
4. El filtro de periodo del fix 864177f (Property 14) sigue funcionando y
   compone con el split por moneda.

Cifras del escenario mixto (2 miembros):
- fid_1 comparte 100 USD (2026-05-10); fid_2 comparte 3000 UYU (2026-05-20).
- Totales: USD 100 → 50 por miembro; UYU 3000 → 1500 por miembro.
- fid_1: USD net -50 (le debe al hogar), UYU net +1500 (el hogar le debe).
- fid_2: USD net +50, UYU net -1500.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from result import Ok
from sqlalchemy import select, text

from controllers.household_controller import HouseholdController
from database.tables import HouseholdSettlementTable
from models.categories import ExpenseCategory, PaymentMethod
from models.expense_model import Expense
from models.household_model import MemberBalance
from repositories.exchange_rate_repository import ExchangeRateRepository
from repositories.expense_repository import ExpenseRepository
from repositories.household.settlement_repository import (
    HouseholdSettlementRepository,
)
from services.domain.household.balance_service import HouseholdBalanceService

FECHA_USD = date(2026, 5, 10)
FECHA_UYU = date(2026, 5, 20)


def _crear_hogar_mixto(db_session, setup_test_data):
    """Hogar de 2 miembros: fid_1 comparte 100 USD, fid_2 comparte 3000 UYU."""
    fid_1 = setup_test_data["familia_id_1"]
    fid_2 = setup_test_data["familia_id_2"]

    hh_1 = HouseholdController(session=db_session, familia_id=fid_1)
    res = hh_1.create_household("Hogar Monedas Mixtas")
    assert isinstance(res, Ok), f"create_household falló: {res}"
    household = res.ok()

    inv = hh_1.create_invitation()
    assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
    join = HouseholdController(session=db_session, familia_id=fid_2).accept_invitation(
        inv.ok().token
    )
    assert isinstance(join, Ok), f"accept_invitation falló: {join}"
    hh_2 = HouseholdController(session=db_session, familia_id=fid_2)

    gasto_usd = ExpenseRepository(db_session, fid_1).add(
        Expense(
            monto=Decimal("100"),
            currency="USD",
            fecha=FECHA_USD,
            descripcion="Gasto de campo en dólares",
            categoria=ExpenseCategory.HOGAR,
            metodo_pago=PaymentMethod.EFECTIVO,
        )
    )
    assert isinstance(gasto_usd, Ok), f"add expense USD falló: {gasto_usd}"
    gasto_id = gasto_usd.ok().id
    assert gasto_id is not None
    share_usd = hh_1.share_expense(gasto_id)
    assert isinstance(share_usd, Ok), f"share USD falló: {share_usd}"

    gasto_uyu = ExpenseRepository(db_session, fid_2).add(
        Expense(
            monto=Decimal("3000"),
            currency="UYU",
            fecha=FECHA_UYU,
            descripcion="Gasto compartido en pesos",
            categoria=ExpenseCategory.HOGAR,
            metodo_pago=PaymentMethod.EFECTIVO,
        )
    )
    assert isinstance(gasto_uyu, Ok), f"add expense UYU falló: {gasto_uyu}"
    gasto_id = gasto_uyu.ok().id
    assert gasto_id is not None
    share_uyu = hh_2.share_expense(gasto_id)
    assert isinstance(share_uyu, Ok), f"share UYU falló: {share_uyu}"

    return household, hh_1, hh_2, fid_1, fid_2


def _por_familia(balances) -> dict[int, MemberBalance]:
    return {b.familia_id: b for b in balances}


class TestBalancesPorMoneda:
    """S2: compute_balance devuelve nets separados por moneda, nunca mezclados."""

    def test_nets_se_reportan_por_moneda_sin_mezclar(self, db_session, setup_test_data):
        """(a) 100 USD + 3000 UYU → nets por moneda exactos, jamás ±1450."""
        _, hh_1, _, fid_1, fid_2 = _crear_hogar_mixto(db_session, setup_test_data)

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        b1, b2 = por_fam[fid_1], por_fam[fid_2]

        # Cada miembro tiene su figura EN CADA moneda del hogar
        assert set(b1.balances_by_currency) == {"UYU", "USD"}
        assert set(b2.balances_by_currency) == {"UYU", "USD"}

        usd1, uyu1 = b1.balances_by_currency["USD"], b1.balances_by_currency["UYU"]
        usd2, uyu2 = b2.balances_by_currency["USD"], b2.balances_by_currency["UYU"]

        # fid_1 pagó el USD: aportó 100 USD, su parte USD es 50 → le deben 50 USD
        assert usd1.total_contributed == Decimal("100")
        assert usd1.equal_share == Decimal("50")
        assert usd1.net_balance == Decimal("-50")
        # ...y su parte UYU es 1500 que no pagó → le debe 1500 UYU al hogar
        assert uyu1.total_contributed == Decimal("0")
        assert uyu1.equal_share == Decimal("1500")
        assert uyu1.net_balance == Decimal("1500")

        # Espejo para fid_2 (pagó el UYU)
        assert usd2.total_contributed == Decimal("0")
        assert usd2.equal_share == Decimal("50")
        assert usd2.net_balance == Decimal("50")
        assert uyu2.total_contributed == Decimal("3000")
        assert uyu2.equal_share == Decimal("1500")
        assert uyu2.net_balance == Decimal("-1500")

        # Nunca la cifra mezclada del bug: total 3100 / 2 = 1550 de equal
        # share y nets de ±1450 (1550 - 100 / 1550 - 3000)
        for b in (b1, b2):
            assert b.equal_share != Decimal("1550"), (
                f"equal_share mezclado para {b.familia_id}: {b.equal_share}"
            )
            assert b.net_balance not in (Decimal("1450"), Decimal("-1450")), (
                f"net_balance mezclado para {b.familia_id}: {b.net_balance}"
            )
            for ccy, cb in b.balances_by_currency.items():
                assert cb.net_balance not in (Decimal("1450"), Decimal("-1450")), (
                    f"net {ccy} mezclado para {b.familia_id}: {cb.net_balance}"
                )

        # La suma de los nets es cero POR MONEDA (nunca entre monedas)
        for ccy in ("UYU", "USD"):
            assert b1.balances_by_currency[ccy].net_balance + b2.balances_by_currency[
                ccy
            ].net_balance == Decimal("0")

    def test_equal_share_se_divide_por_moneda(self, db_session, setup_test_data):
        """(b) Cada moneda se divide entre los miembros: 100/2 y 3000/2."""
        _, hh_1, _, fid_1, fid_2 = _crear_hogar_mixto(db_session, setup_test_data)

        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())

        for fid in (fid_1, fid_2):
            usd = por_fam[fid].balances_by_currency["USD"]
            uyu = por_fam[fid].balances_by_currency["UYU"]
            # 100 USD entre 2 miembros = 50 USD por miembro (NO 50 "pesos")
            assert usd.equal_share == Decimal("50")
            # 3000 UYU entre 2 miembros = 1500 UYU por miembro
            assert uyu.equal_share == Decimal("1500")
            # y el numerador de cada división es el total de ESA moneda
            assert usd.equal_share * 2 == Decimal("100")
            assert uyu.equal_share * 2 == Decimal("3000")

        # El total mezclado jamás entra en el reparto (3100 / 2 = 1550)
        assert por_fam[fid_1].equal_share != Decimal("1550")
        assert por_fam[fid_2].equal_share != Decimal("1550")


class TestSettlementsPorMoneda:
    """S2: los settlements registran y suman por moneda (migración 030)."""

    def test_settlement_en_usd_saldada_deuda_en_usd(self, db_session, setup_test_data):
        """(c) Un pago en USD salda la deuda USD y NO toca la deuda UYU."""
        household, hh_1, hh_2, fid_1, fid_2 = _crear_hogar_mixto(
            db_session, setup_test_data
        )

        # fid_2 le debe 50 USD a fid_1 → lo salda en USD
        settle = hh_2.record_settlement(
            fid_1, Decimal("50"), date(2026, 5, 25), currency="USD"
        )
        assert isinstance(settle, Ok), f"record_settlement(USD) falló: {settle}"
        assert settle.ok().currency == "USD"

        # La fila en la BD quedó etiquetada USD
        stored = (
            db_session.execute(
                select(HouseholdSettlementTable.currency).where(
                    HouseholdSettlementTable.household_id == household.id
                )
            )
            .scalars()
            .all()
        )
        assert stored == ["USD"]

        # El repo suma POR MONEDA
        sums = HouseholdSettlementRepository(db_session).sum_per_member(household.id)
        assert sums[(fid_2, "USD")]["paid"] == Decimal("50")
        assert sums[(fid_1, "USD")]["received"] == Decimal("50")
        assert (fid_2, "UYU") not in sums

        # Recalculado: la deuda USD queda en 0 y la UYU NO se tocó
        res = hh_1.get_balance()
        assert isinstance(res, Ok), f"get_balance falló: {res}"
        por_fam = _por_familia(res.ok())
        assert por_fam[fid_1].balances_by_currency["USD"].net_balance == Decimal("0")
        assert por_fam[fid_2].balances_by_currency["USD"].net_balance == Decimal("0")
        assert por_fam[fid_1].balances_by_currency["UYU"].net_balance == Decimal("1500")
        assert por_fam[fid_2].balances_by_currency["UYU"].net_balance == Decimal(
            "-1500"
        )

    def test_settlement_default_uyu_y_filas_legacy(self, db_session, setup_test_data):
        """(c) Sin currency → UYU; filas legacy (sin la columna) suman como UYU."""
        household, hh_1, _, fid_1, fid_2 = _crear_hogar_mixto(
            db_session, setup_test_data
        )

        settle = hh_1.record_settlement(fid_2, Decimal("1000"), date(2026, 5, 26))
        assert isinstance(settle, Ok), f"record_settlement falló: {settle}"
        assert settle.ok().currency == "UYU"

        # Fila legacy: INSERT SIN la columna currency (como las pre-030)
        db_session.execute(
            text(
                "INSERT INTO household_settlements "
                "(household_id, payer_familia_id, recipient_familia_id, "
                " monto, fecha, created_at) "
                "VALUES (:h, :p, :r, 250, '2026-05-27', NOW())"
            ),
            {"h": household.id, "p": fid_1, "r": fid_2},
        )
        db_session.flush()

        monedas = (
            db_session.execute(
                select(HouseholdSettlementTable.currency).where(
                    HouseholdSettlementTable.household_id == household.id
                )
            )
            .scalars()
            .all()
        )
        assert set(monedas) == {"UYU"}

        # Ambos (el nuevo y la fila legacy) suman juntos como UYU
        sums = HouseholdSettlementRepository(db_session).sum_per_member(household.id)
        assert sums[(fid_1, "UYU")]["paid"] == Decimal("1250")
        assert (fid_1, "USD") not in sums


class TestEquivalenteUyu:
    """S2: línea informativa al tipo medio de la última cotización almacenada."""

    def test_equivalente_con_cotizacion_y_sin_cotizacion(
        self, db_session, setup_test_data
    ):
        """(d) mid=(40+42)/2=41 → 3000 + 100*41 = 7100; sin fila → None."""
        _, hh_1, _, _, _ = _crear_hogar_mixto(db_session, setup_test_data)
        rate_repo = ExchangeRateRepository(db_session)

        # Aislar: la BD real puede tener cotizaciones del scheduler
        db_session.execute(text("DELETE FROM exchange_rates"))
        rate_repo.save(Decimal("40"), Decimal("42"), date(2026, 5, 1))
        latest = rate_repo.get_latest()
        assert latest is not None, "debería existir la cotización guardada"
        assert latest.compra == Decimal("40")
        assert latest.venta == Decimal("42")

        # (a) equivalente del total del hogar vía controller (misma sesión)
        res = hh_1.get_uyu_equivalent()
        assert isinstance(res, Ok), f"get_uyu_equivalent falló: {res}"
        # totales: UYU 3000 + USD 100; mid = (40 + 42) / 2 = 41
        assert res.ok() == Decimal("7100")  # 3000 + 100 * 41

        # y la función pura que usa el controller
        balances = hh_1.get_balance().ok()
        directo = HouseholdBalanceService.uyu_equivalent_total(
            balances, latest.compra, latest.venta
        )
        assert directo == Decimal("7100")

        # (b) SIN ninguna fila de cotización → None (la vista omite la
        # línea entera), sin crash y sin número inventado
        db_session.execute(text("DELETE FROM exchange_rates"))
        db_session.flush()
        assert rate_repo.get_latest() is None

        res_none = hh_1.get_uyu_equivalent()
        assert isinstance(res_none, Ok), (
            f"get_uyu_equivalent(sin fila) falló: {res_none}"
        )
        assert res_none.ok() is None

        # sentinela que ExchangeRateController devuelve sin filas (0, 0)
        assert (
            HouseholdBalanceService.uyu_equivalent_total(
                balances, Decimal("0"), Decimal("0")
            )
            is None
        )


class TestPeriodoPorMoneda:
    """S2 + fix 864177f: el filtro de periodo aplica POR MONEDA."""

    def _crear_hogar_historial(self, db_session, setup_test_data):
        """fid_1: 100 USD (02-10) y 2000 UYU (02-15); fid_2: 3000 UYU (03-05)."""
        fid_1 = setup_test_data["familia_id_1"]
        fid_2 = setup_test_data["familia_id_2"]

        hh_1 = HouseholdController(session=db_session, familia_id=fid_1)
        res = hh_1.create_household("Hogar Periodo Por Moneda")
        assert isinstance(res, Ok), f"create_household falló: {res}"
        household = res.ok()

        inv = hh_1.create_invitation()
        assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
        join = HouseholdController(
            session=db_session, familia_id=fid_2
        ).accept_invitation(inv.ok().token)
        assert isinstance(join, Ok), f"accept_invitation falló: {join}"
        hh_2 = HouseholdController(session=db_session, familia_id=fid_2)

        gastos = (
            (fid_1, hh_1, Decimal("100"), "USD", date(2026, 2, 10)),
            (fid_1, hh_1, Decimal("2000"), "UYU", date(2026, 2, 15)),
            (fid_2, hh_2, Decimal("3000"), "UYU", date(2026, 3, 5)),
        )
        for fid, ctrl, monto, moneda, fecha in gastos:
            gasto = ExpenseRepository(db_session, fid).add(
                Expense(
                    monto=monto,
                    currency=moneda,
                    fecha=fecha,
                    descripcion=f"Gasto {moneda} {fecha.isoformat()}",
                    categoria=ExpenseCategory.HOGAR,
                    metodo_pago=PaymentMethod.EFECTIVO,
                )
            )
            assert isinstance(gasto, Ok), f"add expense falló: {gasto}"
            gasto_id = gasto.ok().id
            assert gasto_id is not None
            share = ctrl.share_expense(gasto_id)
            assert isinstance(share, Ok), f"share_expense falló: {share}"

        return household, hh_1, fid_1, fid_2

    def test_ventana_mensual_difiere_por_moneda_del_historico(
        self, db_session, setup_test_data
    ):
        """(e) La ventana de marzo filtra USD y UYU; difiere del all-time."""
        _, hh_1, fid_1, fid_2 = self._crear_hogar_historial(db_session, setup_test_data)

        historico = _por_familia(hh_1.get_balance().ok())
        # All-time: UYU total 5000 → 2500 c/u; USD total 100 → 50 c/u
        assert historico[fid_1].balances_by_currency["UYU"].net_balance == Decimal(
            "500"
        )  # 2500 - 2000
        assert historico[fid_1].balances_by_currency["USD"].net_balance == Decimal(
            "-50"
        )  # 50 - 100
        assert historico[fid_2].balances_by_currency["UYU"].net_balance == Decimal(
            "-500"
        )  # 2500 - 3000
        assert historico[fid_2].balances_by_currency["USD"].net_balance == Decimal("50")

        # Ventana de marzo (2026-03-01..2026-03-31): solo el UYU del 03-05
        ventana_res = hh_1.get_balance("2026-03-01", "2026-03-31")
        assert isinstance(ventana_res, Ok), f"get_balance(window) falló: {ventana_res}"
        ventana = _por_familia(ventana_res.ok())

        # El net UYU de la ventana difiere del histórico (4500... no: 1500 vs 500)
        assert ventana[fid_1].balances_by_currency["UYU"].net_balance == Decimal("1500")
        assert ventana[fid_1].balances_by_currency["UYU"].net_balance != (
            historico[fid_1].balances_by_currency["UYU"].net_balance
        )
        assert ventana[fid_2].balances_by_currency["UYU"].net_balance == Decimal(
            "-1500"
        )
        # Y la ventana no tiene USD (sin gastos USD en el período): jamás
        # aparece un net USD heredado del histórico
        assert "USD" not in ventana[fid_1].balances_by_currency
        assert "USD" not in ventana[fid_2].balances_by_currency
        # Sigue sumando cero por moneda dentro de la ventana
        assert ventana[fid_1].balances_by_currency["UYU"].net_balance + ventana[
            fid_2
        ].balances_by_currency["UYU"].net_balance == Decimal("0")

        # Ventana de febrero: USD presente con su propio net (-50 / +50)
        feb_res = hh_1.get_balance("2026-02-01", "2026-02-28")
        assert isinstance(feb_res, Ok), f"get_balance(feb) falló: {feb_res}"
        feb = _por_familia(feb_res.ok())
        assert feb[fid_1].balances_by_currency["USD"].net_balance == Decimal("-50")
        assert feb[fid_2].balances_by_currency["USD"].net_balance == Decimal("50")
        assert feb[fid_1].balances_by_currency["UYU"].net_balance == Decimal("-1000")
        assert feb[fid_2].balances_by_currency["UYU"].net_balance == Decimal("1000")
