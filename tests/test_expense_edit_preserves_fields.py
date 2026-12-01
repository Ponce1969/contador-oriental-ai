"""
Regresión T1 / spec S1: editar un gasto no debe perder campos que el
formulario de edición no expone.

Flujo bajo prueba (views/pages/expenses_view.py::_on_add_expense, modo
edición): se construye un Expense solo con los campos del formulario y se
llama a ExpenseController.update_expense. Antes del fix, el repository
copiaba installment_purchase_id / installment_number / pendiente / notas
desde la entidad (defaults None/False) sobre la fila almacenada, con el
resultado documentado en odd/tasks/fix-audit-high-bugs.md (S1):

- la cuota quedaba huérfana del plan y delete_by_installment_purchase ya
  no la encontraba,
- se borraba notas en cada edición,
- se perdía el flag pendiente (badge "Pendiente").

El helper _payload_edicion replica el Expense que arma la vista (campos que
el formulario expone; sin notas/pendiente/installment_*): los campos no
provistos son los que el repository debe preservar.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from result import Ok

from controllers.expense_controller import ExpenseController
from controllers.installment_controller import InstallmentController
from models.categories import ExpenseCategory, PaymentMethod
from models.expense_model import Expense
from models.installment_model import add_months
from repositories.expense_repository import ExpenseRepository


def _payload_edicion(stored: Expense, **overrides) -> Expense:
    """Expense con solo los campos que el formulario de edición expone."""
    values: dict = dict(
        id=stored.id,
        monto=stored.monto,
        currency=stored.currency,
        fecha=stored.fecha,
        descripcion=stored.descripcion,
        categoria=stored.categoria,
        subcategoria=stored.subcategoria,
        metodo_pago=stored.metodo_pago,
        es_recurrente=False,
        frecuencia=None,
        entorno=stored.entorno,
    )
    values.update(overrides)
    return Expense(**values)


class TestEditarPreservaCamposNoExpuestos:
    """S1: la edición conserva campos que el formulario no expone."""

    def test_editar_cuota_conserva_plan_notas_y_pendiente(
        self, db_session, setup_test_data
    ):
        """La cuota editada sigue ligada al plan y el plan puede borrarla."""
        fid = setup_test_data["familia_id_1"]
        hoy = date.today()
        # Todas las cuotas futuras -> pendiente=True al crear
        mes_inicio = add_months(hoy, 1).replace(day=1)
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)
        repo = ExpenseRepository(db_session, fid)

        res = inst_ctrl.crear_compra_cuotas(
            expense=Expense(
                monto=Decimal("15600"),
                currency="UYU",
                fecha=hoy,
                descripcion="Heladera en cuotas",
                categoria=ExpenseCategory.HOGAR,
                metodo_pago=PaymentMethod.TARJETA_CREDITO,
                notas="Garantía 1 año",
            ),
            nombre_tarjeta="OCA",
            numero_cuotas=6,
            mes_inicio_pago=mes_inicio,
        )
        assert isinstance(res, Ok)
        plan = res.ok()

        cuotas = repo.get_by_installment_purchase(plan.id)
        assert len(cuotas) == 6
        cuota = cuotas[0]
        assert cuota.notas == "Garantía 1 año"
        assert cuota.pendiente is True
        assert cuota.installment_number == 1

        # Editar la cuota exactamente como la vista: solo campos del formulario
        upd = exp_ctrl.update_expense(
            _payload_edicion(cuota, monto=Decimal("14000"))
        )
        assert isinstance(upd, Ok)
        db_session.expire_all()

        # 1) Conserva los campos que el formulario no expone
        guardada = repo.get_by_id(cuota.id).unwrap()
        assert guardada.installment_purchase_id == plan.id
        assert guardada.installment_number == 1
        assert guardada.pendiente is True
        assert guardada.notas == "Garantía 1 año"
        # 2) Los campos que el formulario sí expone se actualizan
        assert guardada.monto == Decimal("14000")

        # 3) El plan sigue pudiendo borrar TODAS sus cuotas (sin huérfanas)
        assert len(repo.get_by_installment_purchase(plan.id)) == 6
        afectados = repo.delete_by_installment_purchase(plan.id)
        assert len(afectados) == 6  # 6 cuotas en 6 meses distintos
        assert repo.get_by_installment_purchase(plan.id) == []

    def test_editar_gasto_normal_conserva_notas_y_pendiente(
        self, db_session, setup_test_data
    ):
        """Un gasto sin cuotas también conserva notas y pendiente al editar."""
        fid = setup_test_data["familia_id_1"]
        repo = ExpenseRepository(db_session, fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)

        guardado = repo.add(
            Expense(
                monto=Decimal("500"),
                currency="UYU",
                fecha=date(2026, 10, 5),
                descripcion="Regalo",
                categoria=ExpenseCategory.ALMACEN,
                metodo_pago=PaymentMethod.EFECTIVO,
                notas="comprar envoltorio",
                pendiente=True,
            )
        ).unwrap()

        upd = exp_ctrl.update_expense(
            _payload_edicion(
                guardado,
                monto=Decimal("750"),
                descripcion="Regalo caro",
                fecha=date(2026, 10, 6),
            )
        )
        assert isinstance(upd, Ok)
        db_session.expire_all()

        final = repo.get_by_id(guardado.id).unwrap()
        # Conserva lo que el formulario no expone
        assert final.notas == "comprar envoltorio"
        assert final.pendiente is True
        # Actualiza lo que el formulario sí expone
        assert final.monto == Decimal("750")
        assert final.descripcion == "Regalo caro"
        assert final.fecha == date(2026, 10, 6)

    def test_campos_pasados_explicitamente_si_se_actualizan(
        self, db_session, setup_test_data
    ):
        """Triangulación: pasar un campo explícitamente sí lo actualiza/limpia.

        La preservación no puede congelar los campos: un caller que los
        provea (p. ej. notas="nueva" o pendiente=False) debe poder cambiarlos
        o limpiarlos.
        """
        fid = setup_test_data["familia_id_1"]
        repo = ExpenseRepository(db_session, fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)

        guardado = repo.add(
            Expense(
                monto=Decimal("300"),
                currency="UYU",
                fecha=date(2026, 9, 1),
                descripcion="Pago",
                categoria=ExpenseCategory.ALMACEN,
                metodo_pago=PaymentMethod.EFECTIVO,
                notas="original",
                pendiente=True,
            )
        ).unwrap()

        upd = exp_ctrl.update_expense(
            _payload_edicion(guardado, notas="actualizada", pendiente=False)
        )
        assert isinstance(upd, Ok)
        db_session.expire_all()

        final = repo.get_by_id(guardado.id).unwrap()
        assert final.notas == "actualizada"
        assert final.pendiente is False
