"""
Tests para el sistema de compras en cuotas
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from result import Err

from models.categories import ExpenseCategory, PaymentMethod
from models.errors import DatabaseError
from models.expense_model import Expense
from models.installment_model import add_months
from repositories.installment_repository import (
    InstallmentPaymentRepository,
    InstallmentPurchaseRepository,
)
from services.domain.installment_service import InstallmentService, _add_months


class TestInstallmentService:
    """Tests para el servicio de compras en cuotas"""

    @pytest.fixture
    def service(self, db_session):
        """Fixture: servicio de cuotas con repositorios reales"""
        familia_id = 1
        purchase_repo = InstallmentPurchaseRepository(db_session, familia_id)
        payment_repo = InstallmentPaymentRepository(db_session, familia_id)
        return InstallmentService(purchase_repo, payment_repo)

    @pytest.fixture
    def sample_expense(self):
        """Fixture: gasto de ejemplo futuro-relativo para cuotas."""
        return Expense(
            id=None,
            monto=Decimal("12000.0"),
            fecha=date.today(),
            descripcion="Compra en Tienda Inglesa",
            categoria=ExpenseCategory.ALMACEN,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        )

    def test_create_installment(self, service, sample_expense):
        """Test: crear compra en 4 cuotas futuras arranca con 0 pagadas."""
        next_month = add_months(date.today().replace(day=1), 1)
        result = service.create_installment(
            sample_expense,
            nombre_tarjeta="OCA",
            numero_cuotas=4,
            mes_inicio_pago=next_month,
        )
        assert result.is_ok()
        purchase = result.ok()
        assert purchase.nombre_tarjeta == "OCA"
        assert purchase.numero_cuotas == 4
        assert purchase.cuotas_pagadas == 0
        assert purchase.monto_por_cuota == Decimal("3000")
        assert purchase.activo is True
        assert purchase.completado is False
        assert purchase.mes_inicio_pago == next_month

    def test_create_installment_with_start_month(self, service, sample_expense):
        """Test: crear compra con mes de inicio específico."""
        start_month = add_months(date.today().replace(day=1), 2)
        result = service.create_installment(
            sample_expense,
            nombre_tarjeta="Scotia",
            numero_cuotas=3,
            mes_inicio_pago=start_month,
        )
        assert result.is_ok()
        purchase = result.ok()
        assert purchase.mes_inicio_pago == start_month

    def test_pay_cuota(self, service, sample_expense, db_session):
        """Test: pagar cuotas manualmente sigue funcionando como compatibilidad."""
        next_month = add_months(date.today().replace(day=1), 1)
        result = service.create_installment(
            sample_expense,
            nombre_tarjeta="Santander",
            numero_cuotas=3,
            mes_inicio_pago=next_month,
        )
        assert result.is_ok()
        purchase = result.ok()

        pay_result = service.pagar_cuota(purchase.id, next_month)
        assert pay_result.is_ok()
        payment = pay_result.ok()
        assert payment.numero_cuota == 1
        assert payment.monto_pagado == Decimal("4000")

        db_session.flush()

        pay_result2 = service.pagar_cuota(purchase.id, add_months(next_month, 1))
        assert pay_result2.is_ok()
        assert pay_result2.ok().numero_cuota == 2

        pay_result3 = service.pagar_cuota(purchase.id, add_months(next_month, 2))
        assert pay_result3.is_ok()

        history = service.get_payment_history(purchase.id)
        assert len(history) == 3

    def test_cannot_pay_completed_installment(self, service, sample_expense):
        """Test: no se puede pagar cuota extra si ya está completo."""
        next_month = add_months(date.today().replace(day=1), 1)
        result = service.create_installment(
            sample_expense,
            nombre_tarjeta="BBVA",
            numero_cuotas=1,
            mes_inicio_pago=next_month,
        )
        assert result.is_ok()
        purchase = result.ok()

        service.pagar_cuota(purchase.id)

        pay_result = service.pagar_cuota(purchase.id)
        assert pay_result.is_err()

    def test_get_pending(self, service, sample_expense):
        """Test: obtener cuotas pendientes incluye compras con cuotas futuras."""
        next_month = add_months(date.today().replace(day=1), 1)
        result = service.create_installment(
            sample_expense,
            nombre_tarjeta="OCA Test Pending",
            numero_cuotas=4,
            mes_inicio_pago=next_month,
        )
        assert result.is_ok()
        created = result.ok()

        pending = service.get_pending()
        matched = [p for p in pending if p.id == created.id]
        assert len(matched) == 1
        assert matched[0].nombre_tarjeta == "OCA Test Pending"
        assert matched[0].cuotas_pagadas == 0


def test_obtener_estado_cuotas_propagates_purchase_repository_error():
    error = DatabaseError("No se pudo leer el plan")
    purchase_repo = Mock()
    purchase_repo.get_by_id.return_value = Err(error)
    payment_repo = Mock()
    service = InstallmentService(purchase_repo, payment_repo)

    result = service.obtener_estado_cuotas(999)

    assert isinstance(result, Err)
    assert result.err() is error
    payment_repo.get_by_purchase.assert_not_called()


class TestHelperFunctions:
    """Tests para funciones auxiliares"""

    def test_add_months_basic(self):
        """Test: agregar meses a fecha"""
        result = _add_months(date(2026, 5, 15), 1)
        assert result == date(2026, 6, 15)

        result = _add_months(date(2026, 1, 31), 1)
        assert result == date(2026, 2, 28)

        result = _add_months(date(2026, 12, 1), 3)
        assert result == date(2027, 3, 1)
