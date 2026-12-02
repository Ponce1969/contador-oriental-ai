"""
T4 / spec S4: salir del hogar nunca borra el historial de gastos
compartidos (hallazgo R1 del verificador, escenario F).

Bug: `HouseholdService.leave_household` borraba los links del miembro que
se iba (`delete_all_for_member`). Si ese miembro era el ÚNICO vínculo de un
gasto compartido, el gasto quedaba con 0 links y el historial del hogar se
borraba para todos (la vista del otro miembro perdía el registro de que el
gasto fue compartido).

Contrato nuevo (S4):
- La salida está BLOQUEADA con un error claro cuando el miembro que se va es
  el único vinculante de ALGÚN gasto compartido; el mensaje nombra la
  resolución ejecutable: dejar de compartir esos gastos primero.
- La salida procede normalmente en los demás casos: sin vínculos, o si cada
  gasto conserva el vínculo de otro miembro tras la salida.
- Una salida bloqueada NO borra nada (ni links ni membresías).
- Preservado: guards round-1/2/3 (BalanceNotZeroError si el neto != 0 en
  ALGUNA moneda), semántica de fechas de T3, flujo de salida sin vínculos.

Nota de adaptación (decisión del orquestador, opción A): el esquema impone
UNIQUE(household_id, gasto_id) y solo el dueño del gasto puede
vincularlo, por lo que "dos miembros vinculan el MISMO gasto" es
imposible de construir. El caso positivo (ii) usa el equivalente
construible: el miembro que sale NO tiene vínculos mientras el otro
miembro conserva el suyo (en otro gasto) — la salida procede y el vínculo
y el feed del hogar sobreviven.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from result import Err, Ok
from sqlalchemy import select, text, update

from controllers.household_controller import HouseholdController
from database.tables import HouseholdMemberTable, SharedExpenseLinkTable
from models.categories import ExpenseCategory, PaymentMethod
from models.errors import BalanceNotZeroError
from models.expense_model import Expense
from models.household_model import MemberBalance
from repositories.expense_repository import ExpenseRepository
from repositories.household.member_repository import HouseholdMemberRepository
from services.domain.household.household_service import SoleLinkHolderError

BalanceSnapshot = tuple[Decimal, Decimal, Decimal, tuple[tuple[str, Decimal], ...]]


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


def _crear_hogar(db_session, setup_test_data, creador_fid: int | None = None):
    """Hogar de 2 miembros.

    Por defecto fid_1 crea el hogar (admin) y fid_2 se une. `creador_fid`
    permite invertir quién crea (para escenarios donde el miembro que
    luego se va se unió DESPUÉS).
    """
    fid_1 = setup_test_data["familia_id_1"]
    fid_2 = setup_test_data["familia_id_2"]
    creador = fid_1 if creador_fid is None else creador_fid
    otro = fid_2 if creador == fid_1 else fid_1

    hh_creador = HouseholdController(session=db_session, familia_id=creador)
    res = hh_creador.create_household("Hogar Leave Preserves Links")
    assert isinstance(res, Ok), f"create_household falló: {res}"
    household = res.ok()

    inv = hh_creador.create_invitation()
    assert isinstance(inv, Ok), f"create_invitation falló: {inv}"
    join = HouseholdController(session=db_session, familia_id=otro).accept_invitation(
        inv.ok().token
    )
    assert isinstance(join, Ok), f"accept_invitation falló: {join}"

    hh_otro = HouseholdController(session=db_session, familia_id=otro)
    return household, hh_creador, hh_otro, creador, otro


def _compartir(
    db_session,
    hh_owner: HouseholdController,
    fid_owner: int,
    monto: Decimal,
    fecha: date,
    currency: str = "UYU",
) -> int:
    """Crea un gasto de `fid_owner` y lo comparte en el hogar."""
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


def _balance_snapshot(b: MemberBalance) -> BalanceSnapshot:
    nets_por_moneda = tuple(
        sorted((ccy, cb.net_balance) for ccy, cb in b.balances_by_currency.items())
    )
    return (b.net_balance, b.equal_share, b.total_contributed, nets_por_moneda)


def _links(db_session, household_id: int) -> list[tuple[int, int]]:
    """Filas de shared_expense_links del hogar, ordenadas de forma estable."""
    rows = db_session.execute(
        select(SharedExpenseLinkTable.gasto_id, SharedExpenseLinkTable.familia_id)
        .where(SharedExpenseLinkTable.household_id == household_id)
        .order_by(SharedExpenseLinkTable.gasto_id, SharedExpenseLinkTable.familia_id)
    ).all()
    return [(r[0], r[1]) for r in rows]


def _members(db_session, household_id: int) -> list[tuple[int, str]]:
    """Filas de household_members del hogar, ordenadas de forma estable."""
    rows = db_session.execute(
        select(HouseholdMemberTable.familia_id, HouseholdMemberTable.role)
        .where(HouseholdMemberTable.household_id == household_id)
        .order_by(HouseholdMemberTable.familia_id)
    ).all()
    return [(r[0], r[1]) for r in rows]


def _hogar_status(db_session, household_id: int) -> str:
    return db_session.execute(
        text("SELECT status FROM hogares WHERE id = :id"), {"id": household_id}
    ).scalar_one()


class TestSalidaBloqueadaPreservaVinculos:
    """S4: la salida del hogar nunca destruye el historial de gastos
    compartidos."""

    def test_escenario_f_miembro_unico_vinculante_no_puede_salir(
        self, db_session, setup_test_data
    ):
        """(i) Escenario F exacto del R1: A (alta 01-01) es el ÚNICO
        vínculo de un gasto de 500 del 01-15; B entra el 03-01. Con
        cuotas por fecha (T3) el neto de A es 0, así que el guard de
        balance lo dejaría pasar — pero salir borraría el link y el
        historial para todos: S4 lo bloquea."""
        household, hh_a, hh_b, fid_a, fid_b = _crear_hogar(db_session, setup_test_data)
        _set_joined(db_session, household.id, fid_a, datetime(2026, 1, 1))
        _set_joined(db_session, household.id, fid_b, datetime(2026, 3, 1))
        gasto_id = _compartir(
            db_session, hh_a, fid_a, Decimal("500"), date(2026, 1, 15)
        )

        # Precondición T3: ambos netos en cero → el guard de balance no
        # bloquea la salida de A.
        por_fam = _por_familia(hh_a.get_balance().ok())
        assert por_fam[fid_a].net_balance == Decimal("0")
        assert por_fam[fid_b].net_balance == Decimal("0")

        # A es admin y hay más miembros → debe transferir primero (r1)
        assert isinstance(hh_a.transfer_admin(fid_b), Ok)

        balance_b_antes = _balance_snapshot(por_fam[fid_b])
        res = hh_a.leave_household()

        # La salida está bloqueada con un error que nombra la resolución
        assert isinstance(res, Err), f"A no debería poder salir: {res}"
        err = res.unwrap_err()
        assert isinstance(err, SoleLinkHolderError)
        assert "Dejalos de compartir" in err.message
        assert f"#{gasto_id}" in err.message

        # El link sobrevive: el historial del hogar queda intacto
        assert _links(db_session, household.id) == [(gasto_id, fid_a)]

        # El balance de B no cambió
        balance_b_despues = _balance_snapshot(
            _por_familia(hh_a.get_balance().ok())[fid_b]
        )
        assert balance_b_despues == balance_b_antes

        # Membresías intactas: A sigue siendo miembro (rol member), B admin
        assert _members(db_session, household.id) == [
            (fid_a, "member"),
            (fid_b, "admin"),
        ]

    def test_salida_procede_y_vinculo_del_otro_miembro_sobrevive(
        self, db_session, setup_test_data
    ):
        """(ii, adaptado — opción A): el que sale NO tiene vínculos y su
        neto es 0; el otro miembro conserva su propio vínculo (en otro
        gasto). La salida procede, el vínculo del otro y el feed del
        hogar sobreviven."""
        # B (fid_2) crea el hogar; A (fid_1) se une después
        household, hh_b, hh_a, fid_b, fid_a = _crear_hogar(
            db_session, setup_test_data, creador_fid=setup_test_data["familia_id_2"]
        )
        _set_joined(db_session, household.id, fid_b, datetime(2026, 1, 1))
        _set_joined(db_session, household.id, fid_a, datetime(2026, 3, 1))
        # B comparte su gasto del 02-15 (previo al alta de A): A no le debe
        gasto_b = _compartir(
            db_session, hh_b, fid_b, Decimal("1000"), date(2026, 2, 15)
        )

        # A: sin vínculos y neto 0
        assert _links(db_session, household.id) == [(gasto_b, fid_b)]
        por_fam = _por_familia(hh_a.get_balance().ok())
        assert por_fam[fid_a].net_balance == Decimal("0")

        res = hh_a.leave_household()
        assert isinstance(res, Ok), f"A debería poder salir (sin vínculos): {res}"

        # El vínculo de B sobrevive y el feed del hogar sigue el gasto
        assert _links(db_session, household.id) == [(gasto_b, fid_b)]
        feed = hh_b.get_expense_feed().ok()
        assert gasto_b in [item.gasto_id for item in feed.items]

        # A ya no es miembro; B sigue siendo admin
        assert _members(db_session, household.id) == [(fid_b, "admin")]

    def test_miembro_sin_vinculos_y_neto_cero_puede_salir(
        self, db_session, setup_test_data
    ):
        """(iii) Miembro sin vínculos y neto 0 sale normalmente; el
        vínculo del miembro que queda (y su feed) no se toca."""
        household, hh_a, hh_b, fid_a, fid_b = _crear_hogar(db_session, setup_test_data)
        _set_joined(db_session, household.id, fid_a, datetime(2026, 1, 1))
        _set_joined(db_session, household.id, fid_b, datetime(2026, 3, 1))
        gasto_a = _compartir(db_session, hh_a, fid_a, Decimal("500"), date(2026, 1, 15))

        # B no tiene vínculos y el gasto es previo a su alta → neto 0
        por_fam = _por_familia(hh_a.get_balance().ok())
        assert por_fam[fid_b].net_balance == Decimal("0")
        assert _links(db_session, household.id) == [(gasto_a, fid_a)]

        res = hh_b.leave_household()
        assert isinstance(res, Ok), f"B debería poder salir (sin vínculos): {res}"

        # B salió; el vínculo de A queda intacto
        assert _members(db_session, household.id) == [(fid_a, "admin")]
        assert _links(db_session, household.id) == [(gasto_a, fid_a)]
        feed = hh_a.get_expense_feed().ok()
        assert gasto_a in [item.gasto_id for item in feed.items]

    def test_neto_no_cero_sigue_bloqueado_por_balance(
        self, db_session, setup_test_data
    ):
        """(iv) El guard de S4 no enmascara al guard de balance: A tiene
        neto distinto de 0 Y es el único vínculo → el error sigue siendo
        BalanceNotZeroError (el guard de balance corre antes)."""
        household, hh_a, hh_b, fid_a, fid_b = _crear_hogar(db_session, setup_test_data)
        _set_joined(db_session, household.id, fid_a, datetime(2026, 1, 1))
        _set_joined(db_session, household.id, fid_b, datetime(2026, 3, 1))
        # Gasto del 04-15 (ambos activos): A aportó 1000 y le corresponde
        # la mitad → neto -500 ≠ 0, y A es el único vínculo (R1 presente).
        gasto_a = _compartir(
            db_session, hh_a, fid_a, Decimal("1000"), date(2026, 4, 15)
        )

        por_fam = _por_familia(hh_a.get_balance().ok())
        assert por_fam[fid_a].net_balance == Decimal("-500")
        assert _links(db_session, household.id) == [(gasto_a, fid_a)]

        res = hh_a.leave_household()
        assert isinstance(res, Err)
        assert isinstance(res.unwrap_err(), BalanceNotZeroError)

        # Tampoco muta nada
        assert _links(db_session, household.id) == [(gasto_a, fid_a)]
        member_repo = HouseholdMemberRepository(db_session)
        assert member_repo.is_active_member(household.id, fid_a)

    def test_salida_bloqueada_no_muta_nada_multi_gasto(
        self, db_session, setup_test_data
    ):
        """(v) Determinación multi-gasto: A es el único vínculo de UN
        gasto (el suyo) mientras B es el único del OTRO. La salida de A se
        bloquea por SU gasto y NO borra nada: ni links, ni membresías, ni
        el estado del hogar."""
        household, hh_a, hh_b, fid_a, fid_b = _crear_hogar(db_session, setup_test_data)
        _set_joined(db_session, household.id, fid_a, datetime(2026, 1, 1))
        _set_joined(db_session, household.id, fid_b, datetime(2026, 3, 1))
        gasto_a = _compartir(
            db_session, hh_a, fid_a, Decimal("1000"), date(2026, 4, 15)
        )
        gasto_b = _compartir(
            db_session, hh_b, fid_b, Decimal("1000"), date(2026, 4, 15)
        )

        # Netos en cero (cada uno aportó su gasto y debe su mitad)
        por_fam = _por_familia(hh_a.get_balance().ok())
        assert por_fam[fid_a].net_balance == Decimal("0")
        assert por_fam[fid_b].net_balance == Decimal("0")
        assert isinstance(hh_a.transfer_admin(fid_b), Ok)

        links_antes = _links(db_session, household.id)
        members_antes = _members(db_session, household.id)
        status_antes = _hogar_status(db_session, household.id)
        assert links_antes == [(gasto_a, fid_a), (gasto_b, fid_b)]

        res = hh_a.leave_household()
        assert isinstance(res, Err), f"A no debería poder salir: {res}"
        err = res.unwrap_err()
        assert isinstance(err, SoleLinkHolderError)
        # Enumera SOLO el gasto de A (el de B no está en riesgo)
        assert f"#{gasto_a}" in err.message
        assert "1 gasto(s)" in err.message

        # CERO mutación
        assert _links(db_session, household.id) == links_antes
        assert _members(db_session, household.id) == members_antes
        assert _hogar_status(db_session, household.id) == status_antes == "active"
