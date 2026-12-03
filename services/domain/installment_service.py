"""
Service para gestión de compras en cuotas
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from result import Err, Ok, Result

from models.categories import PaymentMethod
from models.errors import DatabaseError, ValidationError
from models.expense_model import Expense
from models.installment_model import (
    InstallmentCuotaEstado,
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
        purchase = InstallmentPurchase(
            expense_id=None,
            familia_id=int(getattr(expense, "familia_id", 0) or 0),
            nombre_tarjeta=tarjeta,
            monto_total=monto_total_final,
            currency=expense.currency,
            numero_cuotas=numero_cuotas,
            cuotas_pagadas=0,
            numeros_cuotas_declaradas=set(),
            monto_por_cuota=cuota_base,
            fecha_compra=expense.fecha,
            mes_inicio_pago=start_month,
            fecha_ultima_cuota=fecha_ultima,
            activo=True,
            completado=False,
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

    def _sync_payment_state(
        self, purchase: InstallmentPurchase, payments: Iterable[InstallmentPayment]
    ) -> bool:
        """Actualizar el estado en memoria usando las declaraciones existentes."""
        previous_state = (
            purchase.cuotas_pagadas,
            set(purchase.numeros_cuotas_declaradas),
            purchase.completado,
            purchase.activo,
        )
        declared_numbers = {
            payment.numero_cuota
            for payment in payments
            if 1 <= payment.numero_cuota <= purchase.numero_cuotas
        }
        purchase.numeros_cuotas_declaradas = declared_numbers
        purchase.cuotas_pagadas = len(declared_numbers)
        purchase.completado = len(declared_numbers) >= purchase.numero_cuotas
        purchase.activo = not purchase.completado
        return previous_state != (
            purchase.cuotas_pagadas,
            declared_numbers,
            purchase.completado,
            purchase.activo,
        )

    @staticmethod
    def _is_duplicate_declaration_error(error: object) -> bool:
        message = str(error).lower()
        return any(
            marker in message
            for marker in (
                "uq_installment_number",
                "unique constraint",
                "uniqueviolation",
            )
        )

    def obtener_estado_cuotas(
        self, purchase_id: int, ref_date: date | None = None
    ) -> Result[list[InstallmentCuotaEstado], DatabaseError]:
        """Calcular los estados por cuota; los errores de lectura se propagan."""
        purchase_result = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(purchase_result, Err):
            return purchase_result

        try:
            purchase = purchase_result.ok()
            payments = list(self._payment_repo.get_by_purchase(purchase_id))
        except Exception as exc:
            return Err(DatabaseError(message=f"Error al leer estado de cuotas: {exc}"))

        self._sync_payment_state(purchase, payments)
        payments_by_number = {payment.numero_cuota: payment for payment in payments}
        hoy = ref_date or date.today()
        states: list[InstallmentCuotaEstado] = []

        for numero_cuota in range(1, purchase.numero_cuotas + 1):
            payment = payments_by_number.get(numero_cuota)
            fecha_vencimiento = purchase.fecha_cuota(numero_cuota)
            if payment is not None:
                estado = "PAGADA"
            elif fecha_vencimiento <= hoy:
                estado = "VENCIDA_SIN_CONFIRMAR"
            else:
                estado = "PENDIENTE"
            states.append(
                InstallmentCuotaEstado(
                    numero_cuota=numero_cuota,
                    monto_cuota=purchase.monto_cuota(numero_cuota),
                    fecha_vencimiento=fecha_vencimiento,
                    estado=estado,
                    fecha_pago=payment.fecha_pago if payment is not None else None,
                )
            )
        return Ok(states)

    def declarar_pago_cuota(
        self,
        purchase_id: int,
        numero_cuota: int,
        fecha_pago: date | None = None,
    ) -> Result[InstallmentPayment, ValidationError | DatabaseError]:
        """Declarar una cuota específica, con fecha real por defecto a hoy."""
        result = self.declarar_pagos_cuotas(
            purchase_id, [numero_cuota], fecha_pago=fecha_pago
        )
        if isinstance(result, Err):
            return result
        return Ok(result.ok()[0])

    def declarar_pagos_cuotas(
        self,
        purchase_id: int,
        numeros_cuotas: Iterable[int],
        fecha_pago: date | None = None,
    ) -> Result[list[InstallmentPayment], ValidationError | DatabaseError]:
        """Declarar varias cuotas de un plan en una única transacción."""
        purchase_result = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(purchase_result, Err):
            return purchase_result
        purchase = purchase_result.ok()

        try:
            requested_numbers = list(numeros_cuotas)
        except TypeError:
            return Err(
                ValidationError("Debe indicar una colección de números de cuota")
            )
        if not requested_numbers:
            return Err(ValidationError("Debe indicar al menos una cuota"))
        if any(
            not isinstance(number, int) or isinstance(number, bool)
            for number in requested_numbers
        ):
            return Err(ValidationError("El número de cuota debe ser un entero"))
        if len(set(requested_numbers)) != len(requested_numbers):
            return Err(
                ValidationError("No se puede repetir una cuota en la declaración")
            )
        invalid_numbers = [
            number
            for number in requested_numbers
            if number < 1 or number > purchase.numero_cuotas
        ]
        if invalid_numbers:
            return Err(
                ValidationError(f"Número de cuota fuera de rango: {invalid_numbers[0]}")
            )

        existing_payments = list(self._payment_repo.get_by_purchase(purchase_id))
        existing_numbers = {payment.numero_cuota for payment in existing_payments}
        already_declared = sorted(existing_numbers.intersection(requested_numbers))
        if already_declared:
            return Err(
                ValidationError(
                    f"La cuota {already_declared[0]} ya tiene una declaración de pago"
                )
            )

        declared_on = fecha_pago or date.today()
        transaction = self._payment_repo.session.begin_nested()
        created_payments: list[InstallmentPayment] = []
        try:
            for numero_cuota in sorted(requested_numbers):
                payment = InstallmentPayment(
                    installment_purchase_id=purchase_id,
                    familia_id=purchase.familia_id,
                    numero_cuota=numero_cuota,
                    monto_pagado=purchase.monto_cuota(numero_cuota),
                    fecha_pago=declared_on,
                )
                payment_result = self._payment_repo.add(payment)
                if isinstance(payment_result, Err):
                    transaction.rollback()
                    error = payment_result.err()
                    if self._is_duplicate_declaration_error(error):
                        return Err(
                            ValidationError(
                                "Una o más cuotas ya tienen una declaración de pago"
                            )
                        )
                    return payment_result
                created_payments.append(payment_result.ok())

            self._sync_payment_state(purchase, [*existing_payments, *created_payments])
            update_result = self._purchase_repo.update(purchase)
            if isinstance(update_result, Err):
                transaction.rollback()
                return update_result
            transaction.commit()
            return Ok(created_payments)
        except Exception as exc:
            if transaction.is_active:
                transaction.rollback()
            if self._is_duplicate_declaration_error(exc):
                return Err(
                    ValidationError(
                        "Una o más cuotas ya tienen una declaración de pago"
                    )
                )
            return Err(DatabaseError(message=f"Error al declarar pago: {exc}"))

    def deshacer_pago_cuota(
        self, purchase_id: int, numero_cuota: int
    ) -> Result[None, ValidationError | DatabaseError]:
        """Eliminar una declaración concreta y sincronizar el contador del plan."""
        purchase_result = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(purchase_result, Err):
            return purchase_result
        purchase = purchase_result.ok()
        if numero_cuota < 1 or numero_cuota > purchase.numero_cuotas:
            return Err(
                ValidationError(f"Número de cuota fuera de rango: {numero_cuota}")
            )
        if (
            self._payment_repo.get_by_purchase_and_number(purchase_id, numero_cuota)
            is None
        ):
            return Err(
                ValidationError("La cuota no tiene una declaración para deshacer")
            )

        transaction = self._payment_repo.session.begin_nested()
        try:
            if not self._payment_repo.delete_by_purchase_and_number(
                purchase_id, numero_cuota
            ):
                transaction.rollback()
                return Err(
                    ValidationError("La cuota no tiene una declaración para deshacer")
                )
            remaining_payments = list(self._payment_repo.get_by_purchase(purchase_id))
            self._sync_payment_state(purchase, remaining_payments)
            update_result = self._purchase_repo.update(purchase)
            if isinstance(update_result, Err):
                transaction.rollback()
                return update_result
            transaction.commit()
            return Ok(None)
        except Exception as exc:
            if transaction.is_active:
                transaction.rollback()
            return Err(DatabaseError(message=f"Error al deshacer declaración: {exc}"))

    def pagar_cuota(
        self, purchase_id: int, fecha_pago: date | None = None
    ) -> Result[InstallmentPayment, ValidationError | DatabaseError]:
        """Compatibilidad: declarar la primera cuota todavía no declarada."""
        purchase_result = self._purchase_repo.get_by_id(purchase_id)
        if isinstance(purchase_result, Err):
            return purchase_result
        purchase = purchase_result.ok()
        declared_numbers = {
            payment.numero_cuota
            for payment in self._payment_repo.get_by_purchase(purchase_id)
        }
        numero_cuota = next(
            (
                number
                for number in range(1, purchase.numero_cuotas + 1)
                if number not in declared_numbers
            ),
            None,
        )
        if numero_cuota is None:
            return Err(ValidationError("Esta compra ya está completamente pagada"))
        return self.declarar_pago_cuota(purchase_id, numero_cuota, fecha_pago)

    def get_pending(self) -> list[InstallmentPurchase]:
        """Obtener compras con cuotas que aún no tienen declaración."""
        return [
            purchase for purchase in self.get_all() if not purchase.esta_completado()
        ]

    def get_all(self) -> list[InstallmentPurchase]:
        """Leer planes con progreso derivado en memoria desde las declaraciones."""
        purchases = list(self._purchase_repo.get_all())
        for purchase in purchases:
            payments = self._payment_repo.get_by_purchase(purchase.id)
            self._sync_payment_state(purchase, payments)
        return purchases

    def get_payment_history(self, purchase_id: int) -> list[InstallmentPayment]:
        """Obtener historial de pagos de una compra."""
        return list(self._payment_repo.get_by_purchase(purchase_id))
