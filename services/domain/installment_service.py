"""
Service para gestión de compras en cuotas
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from result import Err, Ok, Result

from models.categories import PaymentMethod
from models.errors import DatabaseError, ValidationError
from models.expense_model import Expense
from models.installment_model import (
    InstallmentPayment,
    InstallmentPurchase,
    add_months,
)
from repositories.expense_repository import ExpenseRepository
from repositories.installment_repository import (
    InstallmentPaymentRepository,
    InstallmentPurchaseRepository,
)

_add_months = add_months


def calcular_montos_cuotas(
    monto_total: Decimal,
    numero_cuotas: int,
    currency: str = "UYU",
    monto_por_cuota: Decimal | None = None,
) -> tuple[Decimal, Decimal, list[Decimal]]:
    """
    Calcula (monto_total_final, monto_cuota_base, lista_montos_por_cuota).
    Garantiza que la suma de las cuotas coincida exactamente con monto_total_final.
    """
    total = (
        monto_total if isinstance(monto_total, Decimal) else Decimal(str(monto_total))
    )

    if monto_por_cuota is not None and monto_por_cuota > 0:
        raw_cuota = Decimal(str(monto_por_cuota))
        quantum = (
            Decimal("0.01")
            if (currency.upper() == "USD" or raw_cuota % 1 != 0)
            else Decimal("1")
        )
        cuota_base = raw_cuota.quantize(quantum, rounding=ROUND_HALF_UP)
        total_final = cuota_base * numero_cuotas
        return total_final, cuota_base, [cuota_base] * numero_cuotas

    if numero_cuotas == 1:
        return total, total, [total]

    quantum = (
        Decimal("0.01")
        if (currency.upper() == "USD" or total % 1 != 0)
        else Decimal("1")
    )
    cuota_base = (total / numero_cuotas).quantize(quantum, rounding=ROUND_DOWN)
    if cuota_base <= Decimal("0"):
        cuota_base = (total / numero_cuotas).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )

    ultima = total - (cuota_base * (numero_cuotas - 1))
    montos = [cuota_base] * (numero_cuotas - 1) + [ultima]
    return total, cuota_base, montos


def _format_cuota_descripcion(
    base_desc: str, numero_cuota: int, total_cuotas: int
) -> str:
    """Construye descripción de cuota respetando el límite de 200 caracteres."""
    suffix = f" (Cuota {numero_cuota}/{total_cuotas})"
    cleaned = (base_desc or "").strip() or "Compra en cuotas"
    max_len = 200 - len(suffix)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return f"{cleaned}{suffix}"


class InstallmentService:
    """Lógica de negocio para compras en cuotas"""

    def __init__(
        self,
        purchase_repo: InstallmentPurchaseRepository,
        payment_repo: InstallmentPaymentRepository,
        expense_repo: ExpenseRepository | None = None,
    ) -> None:
        self._purchase_repo = purchase_repo
        self._payment_repo = payment_repo
        self._expense_repo = expense_repo

    def create_installment_with_expenses(
        self,
        expense: Expense,
        nombre_tarjeta: str,
        numero_cuotas: int,
        mes_inicio_pago: date | None = None,
        monto_por_cuota: Decimal | None = None,
        ref_date: date | None = None,
    ) -> Result[
        tuple[InstallmentPurchase, list[Expense]], ValidationError | DatabaseError
    ]:
        """Crear un plan de cuotas y sus N gastos mensuales asociados."""
        if numero_cuotas < 1 or numero_cuotas > 48:
            return Err(ValidationError("Las cuotas deben ser entre 1 y 48"))

        if expense.monto <= 0:
            return Err(ValidationError("El monto debe ser mayor a 0"))

        tarjeta = (nombre_tarjeta or "").strip()
        if not tarjeta:
            return Err(ValidationError("El nombre de la tarjeta es obligatorio"))

        monto_total_final, cuota_base, montos = calcular_montos_cuotas(
            monto_total=expense.monto,
            numero_cuotas=numero_cuotas,
            currency=expense.currency,
            monto_por_cuota=monto_por_cuota,
        )

        if mes_inicio_pago is None:
            start_month = add_months(expense.fecha, 1).replace(day=1)
        else:
            start_month = mes_inicio_pago

        due_dates = [add_months(start_month, i) for i in range(numero_cuotas)]
        fecha_ultima = due_dates[-1]
        today = ref_date or date.today()
        paid_count = sum(1 for d in due_dates if d <= today)
        is_completed = paid_count >= numero_cuotas

        purchase = InstallmentPurchase(
            expense_id=None,
            familia_id=int(getattr(expense, "familia_id", 0) or 0),
            nombre_tarjeta=tarjeta,
            monto_total=monto_total_final,
            currency=expense.currency,
            numero_cuotas=numero_cuotas,
            cuotas_pagadas=paid_count,
            monto_por_cuota=cuota_base,
            fecha_compra=expense.fecha,
            mes_inicio_pago=start_month,
            fecha_ultima_cuota=fecha_ultima,
            activo=not is_completed,
            completado=is_completed,
            vectorizado=False,
            descripcion=expense.descripcion,
            categoria=expense.categoria,
            subcategoria=expense.subcategoria,
            entorno=expense.entorno,
            notas=expense.notas,
        )

        purchase_res = self._purchase_repo.add(purchase)
        if isinstance(purchase_res, Err):
            return purchase_res

        saved_purchase = purchase_res.ok()
        created_expenses: list[Expense] = []

        if self._expense_repo is not None:
            for idx, due_date in enumerate(due_dates):
                slot = idx + 1
                cuota_expense = Expense(
                    monto=montos[idx],
                    currency=saved_purchase.currency,
                    fecha=due_date,
                    descripcion=_format_cuota_descripcion(
                        saved_purchase.descripcion, slot, numero_cuotas
                    ),
                    categoria=saved_purchase.categoria,
                    subcategoria=saved_purchase.subcategoria,
                    entorno=saved_purchase.entorno,
                    metodo_pago=PaymentMethod.TARJETA_CREDITO,
                    es_recurrente=False,
                    frecuencia=None,
                    notas=saved_purchase.notas,
                    installment_purchase_id=saved_purchase.id,
                    installment_number=slot,
                    pendiente=(due_date > today),
                )
                exp_res = self._expense_repo.add(cuota_expense)
                if isinstance(exp_res, Err):
                    return exp_res
                created_expenses.append(exp_res.ok())

        return Ok((saved_purchase, created_expenses))

    def create_installment(
        self,
        expense: Expense,
        nombre_tarjeta: str,
        numero_cuotas: int,
        mes_inicio_pago: date | None = None,
        monto_por_cuota: Decimal | None = None,
    ) -> Result[InstallmentPurchase, ValidationError | DatabaseError]:
        """Crear una compra en cuotas (compatibilidad con llamadores existentes)."""
        res = self.create_installment_with_expenses(
            expense=expense,
            nombre_tarjeta=nombre_tarjeta,
            numero_cuotas=numero_cuotas,
            mes_inicio_pago=mes_inicio_pago,
            monto_por_cuota=monto_por_cuota,
        )
        if isinstance(res, Err):
            return res
        purchase, _ = res.ok()
        return Ok(purchase)

    def delete_installment_plan(
        self, purchase_id: int
    ) -> Result[list[tuple[int, int]], DatabaseError]:
        """Eliminar un plan de cuotas y todos sus gastos mensuales asociados."""
        existing = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(existing, Err):
            return existing

        affected_months: list[tuple[int, int]] = []
        if self._expense_repo is not None:
            affected_months = self._expense_repo.delete_by_installment_purchase(
                purchase_id
            )

        del_res = self._purchase_repo.delete(purchase_id)
        if isinstance(del_res, Err):
            return del_res

        return Ok(affected_months)

    def pagar_cuota(
        self, purchase_id: int, fecha_pago: date | None = None
    ) -> Result[InstallmentPayment, ValidationError | DatabaseError]:
        """Registrar el pago de una cuota (compatibilidad con flujos legacy/tests)."""
        purchase_result = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(purchase_result, Err):
            return purchase_result

        purchase = purchase_result.ok()

        if purchase.completado:
            return Err(ValidationError("Esta compra ya está completamente pagada"))

        numero_cuota = purchase.cuotas_pagadas + 1
        monto_pagado = purchase.monto_cuota(numero_cuota)

        if fecha_pago is None:
            fecha_pago = date.today()

        payment = InstallmentPayment(
            installment_purchase_id=purchase_id,
            familia_id=purchase.familia_id,
            numero_cuota=numero_cuota,
            monto_pagado=monto_pagado,
            fecha_pago=fecha_pago,
        )

        payment_result = self._payment_repo.add(payment)
        if isinstance(payment_result, Err):
            return payment_result

        purchase.cuotas_pagadas = numero_cuota
        if purchase.cuotas_pagadas >= purchase.numero_cuotas:
            purchase.completado = True
            purchase.activo = False

        self._purchase_repo.update(purchase)

        return payment_result

    def get_pending(self) -> list[InstallmentPurchase]:
        """Obtener compras con cuotas pendientes."""
        return list(self._purchase_repo.get_pending())

    def get_all(self) -> list[InstallmentPurchase]:
        """Obtener todas las compras en cuotas de la familia."""
        return list(self._purchase_repo.get_all())

    def get_payment_history(self, purchase_id: int) -> list[InstallmentPayment]:
        """Obtener historial de pagos de una compra."""
        return list(self._payment_repo.get_by_purchase(purchase_id))
