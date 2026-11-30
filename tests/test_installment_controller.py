"""
Tests para InstallmentController — foco en herencia de moneda y pre-generación Opción B.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from result import Ok

from controllers.expense_controller import ExpenseController
from controllers.installment_controller import InstallmentController
from models.categories import ExpenseCategory, PaymentMethod
from models.expense_model import Expense


class TestInstallmentControllerCurrency:
    """Tests de herencia de moneda desde compra en cuotas a gastos generados."""

    @pytest.fixture
    def controller(self, db_session):
        """Controller de cuotas con familia_id=1."""
        return InstallmentController(session=db_session, familia_id=1)

    @pytest.fixture
    def expense_controller(self, db_session):
        """Controller de gastos con familia_id=1."""
        return ExpenseController(session=db_session, familia_id=1)

    def _build_expense(self, currency: str) -> Expense:
        """Helper: construir un gasto de prueba en la moneda indicada."""
        return Expense(
            monto=Decimal("12000"),
            currency=currency,
            fecha=date(2026, 5, 15),
            descripcion="Compra en Tienda Inglesa",
            categoria=ExpenseCategory.ALMACEN,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        )

    def test_crear_compra_cuotas_usd_inherits_currency_and_generates_all_slots(
        self,
        controller: InstallmentController,
        expense_controller: ExpenseController,
    ):
        """Una compra USD pre-genera sus cuotas en USD sin gasto padre."""
        expense = self._build_expense("USD")

        result = controller.crear_compra_cuotas(
            expense=expense,
            nombre_tarjeta="OCA",
            numero_cuotas=4,
            mes_inicio_pago=date(2026, 6, 1),
        )
        assert isinstance(result, Ok)
        purchase = result.ok()

        gastos_mayo = [
            g
            for g in expense_controller.list_expenses_by_month(2026, 5)
            if g.installment_purchase_id == purchase.id
        ]
        assert gastos_mayo == []

        for mes in (6, 7, 8, 9):
            gastos_mes = [
                g
                for g in expense_controller.list_expenses_by_month(2026, mes)
                if g.installment_purchase_id == purchase.id
            ]
            assert len(gastos_mes) == 1
            assert gastos_mes[0].currency == "USD"
            assert gastos_mes[0].monto == Decimal("3000.00")

        # El respaldo idempotente no crea duplicados
        assert controller.generar_gastos_programados(2026, 6) == 0

    def test_crear_compra_cuotas_uyu_default(
        self,
        controller: InstallmentController,
        expense_controller: ExpenseController,
    ):
        """Una compra UYU pre-genera sus cuotas en UYU y respeta idempotencia."""
        expense = self._build_expense("UYU")

        result = controller.crear_compra_cuotas(
            expense=expense,
            nombre_tarjeta="Santander",
            numero_cuotas=3,
            mes_inicio_pago=date(2026, 7, 1),
        )
        assert isinstance(result, Ok)
        purchase = result.ok()

        gastos_julio = [
            g
            for g in expense_controller.list_expenses_by_month(2026, 7)
            if g.installment_purchase_id == purchase.id
        ]
        assert len(gastos_julio) == 1
        assert gastos_julio[0].currency == "UYU"
        assert gastos_julio[0].monto == Decimal("4000.00")
        assert controller.generar_gastos_programados(2026, 7) == 0
