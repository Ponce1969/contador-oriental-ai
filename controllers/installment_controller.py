"""
Controller para gestión de compras en cuotas
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any

from result import Err, Ok, Result

from controllers.base_controller import BaseController
from core.events import Event, EventType
from models.categories import PaymentMethod
from models.errors import AppError
from models.expense_model import Expense
from models.installment_model import (
    InstallmentCuotaEstado,
    InstallmentPayment,
    InstallmentPurchase,
    add_months,
)
from repositories.expense_repository import ExpenseRepository
from repositories.household.audit_repository import HouseholdAuditLogRepository
from repositories.household.link_repository import SharedExpenseLinkRepository
from repositories.household.member_repository import HouseholdMemberRepository
from repositories.installment_repository import (
    InstallmentPaymentRepository,
    InstallmentPurchaseRepository,
)
from repositories.monthly_snapshot_repository import MonthlySnapshotRepository
from services.domain.household.expense_sharing_service import ExpenseSharingService
from services.domain.installment_service import (
    InstallmentService,
    _format_cuota_descripcion,
)

logger = logging.getLogger(__name__)


class InstallmentController(BaseController):
    """Controller para compras en cuotas con tarjeta"""

    def get_title(self) -> str:
        return "Compras en Cuotas"

    def crear_compra_cuotas(
        self,
        expense: Expense,
        nombre_tarjeta: str,
        numero_cuotas: int,
        mes_inicio_pago: date | None = None,
        monto_por_cuota: Decimal | None = None,
        share_with_household: bool = False,
        ref_date: date | None = None,
    ) -> Result[InstallmentPurchase, AppError]:
        """Crear un plan de cuotas y sus N gastos mensuales en una transacción."""
        created_expenses: list[Expense] = []
        shared_events: list[Event] = []
        result: Result[InstallmentPurchase, AppError]

        with self._get_session() as session:
            nested = session.begin_nested()
            try:
                purchase_repo = InstallmentPurchaseRepository(session, self._familia_id)
                payment_repo = InstallmentPaymentRepository(session, self._familia_id)
                expense_repo = ExpenseRepository(session, self._familia_id)
                service = InstallmentService(purchase_repo, payment_repo, expense_repo)
                svc_res = service.create_installment_with_expenses(
                    expense=expense,
                    nombre_tarjeta=nombre_tarjeta,
                    numero_cuotas=numero_cuotas,
                    mes_inicio_pago=mes_inicio_pago,
                    monto_por_cuota=monto_por_cuota,
                    ref_date=ref_date,
                )
                if isinstance(svc_res, Err):
                    nested.rollback()
                    return svc_res

                purchase, created_expenses = svc_res.ok()

                if share_with_household and self._familia_id is not None:
                    member_repo = HouseholdMemberRepository(session)
                    membership = member_repo.get_active_membership(self._familia_id)
                    if not membership:
                        nested.rollback()
                        return Err(
                            AppError(message="No sos miembro de un hogar activo.")
                        )
                    link_repo = SharedExpenseLinkRepository(session)
                    audit_repo = HouseholdAuditLogRepository(session)
                    sharing_service = ExpenseSharingService(
                        link_repo, member_repo, audit_repo, session
                    )
                    for cuota_exp in created_expenses:
                        if cuota_exp.id is not None:
                            sharing_service.create_link(
                                membership.household_id,
                                cuota_exp.id,
                                self._familia_id,
                            )
                            shared_events.append(
                                Event(
                                    type=EventType.SHARED_EXPENSE_LINK_CREADO,
                                    familia_id=self._familia_id,
                                    data={
                                        "household_id": membership.household_id,
                                        "gasto_id": cuota_exp.id,
                                    },
                                )
                            )

                nested.commit()
                result = Ok(purchase)
            except Exception as exc:
                nested.rollback()
                logger.error("Error creando compra en cuotas: %s", exc)
                return Err(AppError(message=f"Error al crear compra en cuotas: {exc}"))

        if isinstance(result, Ok):
            purchase = result.ok()
            self._sync_snapshots(
                {(exp.fecha.year, exp.fecha.month) for exp in created_expenses}
            )
            event = Event(
                type=EventType.COMPRA_CUOTAS_CREADA,
                familia_id=self._familia_id or 0,
                source_id=purchase.id or 0,
                data={
                    "descripcion": purchase.descripcion,
                    "monto_total": purchase.monto_total,
                    "monto_por_cuota": purchase.monto_por_cuota,
                    "numero_cuotas": purchase.numero_cuotas,
                    "cuotas_restantes": purchase.cuotas_restantes,
                    "tarjeta": purchase.nombre_tarjeta,
                    "is_installment": True,
                },
            )
            self._event_system.fire_and_forget(event)
            for sh_event in shared_events:
                self._event_system.fire_and_forget(sh_event)

        return result

    def eliminar_plan(self, purchase_id: int) -> Result[None, AppError]:
        """Eliminar un plan de cuotas y todas sus cuotas asociadas en expenses."""
        affected_months: list[tuple[int, int]] = []
        with self._get_session() as session:
            nested = session.begin_nested()
            try:
                purchase_repo = InstallmentPurchaseRepository(session, self._familia_id)
                payment_repo = InstallmentPaymentRepository(session, self._familia_id)
                expense_repo = ExpenseRepository(session, self._familia_id)
                service = InstallmentService(purchase_repo, payment_repo, expense_repo)
                del_res = service.delete_installment_plan(purchase_id)
                if isinstance(del_res, Err):
                    nested.rollback()
                    return del_res
                affected_months = del_res.ok()
                nested.commit()
            except Exception as exc:
                nested.rollback()
                logger.error("Error eliminando plan de cuotas %s: %s", purchase_id, exc)
                return Err(AppError(message=f"Error al eliminar plan: {exc}"))

        self._sync_snapshots(set(affected_months))
        return Ok(None)

    def pagar_cuota(
        self, purchase_id: int, fecha_pago: date | None = None
    ) -> Result[InstallmentPayment, AppError]:
        """Compatibilidad: declarar la primera cuota todavía no declarada."""
        with self._get_session() as session:
            purchase_repo = InstallmentPurchaseRepository(session, self._familia_id)
            payment_repo = InstallmentPaymentRepository(session, self._familia_id)
            service = InstallmentService(purchase_repo, payment_repo)
            return service.pagar_cuota(purchase_id, fecha_pago)

    def declarar_pago_cuota(
        self,
        purchase_id: int,
        numero_cuota: int,
        fecha_pago: date | None = None,
    ) -> Result[InstallmentPayment, AppError]:
        """Registrar que el usuario declaró pagada una cuota específica."""
        with self._get_session() as session:
            service = InstallmentService(
                InstallmentPurchaseRepository(session, self._familia_id),
                InstallmentPaymentRepository(session, self._familia_id),
            )
            return service.declarar_pago_cuota(purchase_id, numero_cuota, fecha_pago)

    def declarar_pagos_cuotas(
        self,
        purchase_id: int,
        numeros_cuotas: list[int] | set[int] | tuple[int, ...],
        fecha_pago: date | None = None,
    ) -> Result[list[InstallmentPayment], AppError]:
        """Declarar varias cuotas del mismo plan de forma atómica."""
        with self._get_session() as session:
            service = InstallmentService(
                InstallmentPurchaseRepository(session, self._familia_id),
                InstallmentPaymentRepository(session, self._familia_id),
            )
            return service.declarar_pagos_cuotas(
                purchase_id, numeros_cuotas, fecha_pago
            )

    def deshacer_pago_cuota(
        self, purchase_id: int, numero_cuota: int
    ) -> Result[None, AppError]:
        """Retirar una declaración específica sin alterar el gasto asociado."""
        with self._get_session() as session:
            service = InstallmentService(
                InstallmentPurchaseRepository(session, self._familia_id),
                InstallmentPaymentRepository(session, self._familia_id),
            )
            return service.deshacer_pago_cuota(purchase_id, numero_cuota)

    def obtener_estado_cuotas(
        self, purchase_id: int, ref_date: date | None = None
    ) -> Result[list[InstallmentCuotaEstado], AppError]:
        """Obtener el estado por cuota o propagar el error de lectura."""
        with self._get_session() as session:
            service = InstallmentService(
                InstallmentPurchaseRepository(session, self._familia_id),
                InstallmentPaymentRepository(session, self._familia_id),
            )
            return service.obtener_estado_cuotas(purchase_id, ref_date)

    def obtener_cuotas_pendientes(self) -> list[InstallmentPurchase]:
        """Obtener planes con cuotas que aún no tienen declaración."""
        with self._get_session() as session:
            repo = InstallmentPurchaseRepository(session, self._familia_id)
            payment_repo = InstallmentPaymentRepository(session, self._familia_id)
            service = InstallmentService(repo, payment_repo)
            return service.get_pending()

    def obtener_todos_los_planes(self) -> list[InstallmentPurchase]:
        """Obtener todas las compras en cuotas de la familia."""
        with self._get_session() as session:
            repo = InstallmentPurchaseRepository(session, self._familia_id)
            payment_repo = InstallmentPaymentRepository(session, self._familia_id)
            service = InstallmentService(repo, payment_repo)
            return service.get_all()

    def obtener_resumen_mes(
        self, anio: int, mes: int, ref_date: date | None = None
    ) -> dict[str, Any]:
        """Resumen de cuotas con importe programado y estado declarado."""
        hoy = ref_date or date.today()
        totales: dict[str, Decimal] = {}
        items: list[dict[str, Any]] = []

        with self._get_session() as session:
            purchase_repo = InstallmentPurchaseRepository(session, self._familia_id)
            payment_repo = InstallmentPaymentRepository(session, self._familia_id)
            service = InstallmentService(purchase_repo, payment_repo)

            for plan in service.get_all():
                match = plan.cuota_en_mes(anio, mes)
                if match is None:
                    continue
                numero_cuota, monto_cuota, fecha_venc = match
                payment = payment_repo.get_by_purchase_and_number(plan.id, numero_cuota)
                estado = (
                    "PAGADA"
                    if payment is not None
                    else ("VENCIDA_SIN_CONFIRMAR" if fecha_venc <= hoy else "PENDIENTE")
                )
                ccy = getattr(plan, "currency", "UYU") or "UYU"
                totales[ccy] = totales.get(ccy, Decimal("0")) + monto_cuota
                items.append(
                    {
                        "purchase": plan,
                        "numero_cuota": numero_cuota,
                        "monto_cuota": monto_cuota,
                        "fecha_vencimiento": fecha_venc,
                        "estado": estado,
                        "pagada": payment is not None,
                        "fecha_pago": (
                            payment.fecha_pago if payment is not None else None
                        ),
                    }
                )

        return {
            "totales_por_moneda": totales,
            "cantidad": len(items),
            "items": items,
        }

    def obtener_historial(self, purchase_id: int) -> list[InstallmentPayment]:
        """Obtener todos los pagos de una compra"""
        with self._get_session() as session:
            repo = InstallmentPaymentRepository(session, self._familia_id)
            service = InstallmentService(InstallmentPurchaseRepository(session), repo)
            return service.get_payment_history(purchase_id)

    def generar_gastos_programados(self, anio: int, mes: int) -> int:
        """
        Respaldo idempotente: asegura que exista el gasto de cuota del mes
        para cualquier plan que no lo tenga pre-generado.
        """
        creados = 0
        planes = self.obtener_todos_los_planes()
        hoy = date.today()

        for plan in planes:
            match = plan.cuota_en_mes(anio, mes)
            if match is None:
                continue
            cuota_num, monto_cuota, fecha_cuota = match

            with self._get_session() as session:
                expense_repo = ExpenseRepository(session, self._familia_id)
                existentes = [
                    e
                    for e in expense_repo.get_by_month(anio, mes)
                    if e.installment_purchase_id == plan.id
                    and (
                        e.installment_number == cuota_num
                        or f"Cuota {cuota_num}/{plan.numero_cuotas}" in e.descripcion
                    )
                ]
                if existentes:
                    continue

                gasto = Expense(
                    monto=monto_cuota,
                    currency=plan.currency,
                    fecha=fecha_cuota,
                    descripcion=_format_cuota_descripcion(
                        plan.descripcion, cuota_num, plan.numero_cuotas
                    ),
                    categoria=plan.categoria,
                    subcategoria=plan.subcategoria,
                    entorno=plan.entorno,
                    metodo_pago=PaymentMethod.TARJETA_CREDITO,
                    es_recurrente=False,
                    frecuencia=None,
                    notas=plan.notas,
                    installment_purchase_id=plan.id,
                    installment_number=cuota_num,
                    pendiente=(fecha_cuota > hoy),
                )

                result = expense_repo.add(gasto)
                if isinstance(result, Ok):
                    creados += 1

        if creados > 0:
            self._sync_snapshots({(anio, mes)})

        logger.info(
            "Gastos programados verificados: %d creados para %d/%d",
            creados,
            mes,
            anio,
        )
        return creados

    def proyectar_meses(
        self, meses: int = 6, ref_date: date | None = None
    ) -> dict[str, Decimal]:
        """Proyectar pagos de cuotas para N meses desde el mes actual, por moneda."""
        proyeccion: dict[str, Decimal] = {}
        planes = self.obtener_todos_los_planes()
        hoy = ref_date or date.today()
        base_month = date(hoy.year, hoy.month, 1)

        for offset in range(meses):
            target = add_months(base_month, offset)
            for plan in planes:
                match = plan.cuota_en_mes(target.year, target.month)
                if match is None:
                    continue
                _, monto_cuota, _ = match
                ccy = getattr(plan, "currency", "UYU") or "UYU"
                key = f"{ccy}-{target.year}-{target.month:02d}"
                proyeccion[key] = proyeccion.get(key, Decimal("0")) + monto_cuota

        return dict(sorted(proyeccion.items()))

    def _sync_snapshots(self, months: set[tuple[int, int]]) -> None:
        """Resincronizar snapshots mensuales de los períodos modificados."""
        if not months or self._familia_id is None:
            return
        for anio, mes in sorted(months):
            try:
                with self._get_session() as session:
                    snap_repo = MonthlySnapshotRepository(session, self._familia_id)
                    snap_repo.upsert_mes(anio, mes)
            except Exception as exc:
                logger.warning(
                    "Fallo al resincronizar snapshot: familia=%s anio=%s mes=%s: %s",
                    self._familia_id,
                    anio,
                    mes,
                    exc,
                )
