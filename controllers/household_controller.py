from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from result import Err, Ok, Result

from controllers.base_controller import BaseController
from core.events import Event, EventType
from models.errors import AppError, UnauthorizedError, ValidationError
from models.household_model import (
    ExpenseFeedPage,
    Household,
    HouseholdInvitation,
    HouseholdMember,
    HouseholdSettlement,
    MemberBalance,
    SharedExpenseLink,
)
from repositories.exchange_rate_repository import ExchangeRateRepository
from repositories.household.audit_repository import HouseholdAuditLogRepository
from repositories.household.household_repository import HouseholdRepository
from repositories.household.invitation_repository import HouseholdInvitationRepository
from repositories.household.link_repository import SharedExpenseLinkRepository
from repositories.household.member_repository import HouseholdMemberRepository
from repositories.household.settlement_repository import HouseholdSettlementRepository
from services.domain.household.balance_service import HouseholdBalanceService
from services.domain.household.expense_sharing_service import ExpenseSharingService
from services.domain.household.household_service import HouseholdService
from services.domain.household.invitation_service import InvitationService
from services.domain.household.settlement_service import SettlementService

logger = logging.getLogger(__name__)


class HouseholdController(BaseController):
    def _ensure_familia_id(self) -> int:
        if not self._familia_id:
            raise UnauthorizedError("Usuario no autenticado.")
        return self._familia_id

    def get_title(self) -> str:
        return "Hogar Compartido"

    def create_household(self, nombre: str) -> Result[Household, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                household_repo = HouseholdRepository(session)
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)
                balance_service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                service = HouseholdService(
                    household_repo, member_repo, link_repo, balance_service
                )

                household = service.create_household(nombre, familia_id)
                session.commit()
                return Ok(household)
        except Exception as e:
            logger.error(f"[HouseholdController] create_household error: {e}")
            return Err(e)

    def get_current_household(self) -> Result[Household | None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                household_repo = HouseholdRepository(session)
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)
                balance_service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                service = HouseholdService(
                    household_repo, member_repo, link_repo, balance_service
                )

                household = service.get_household_for_familia(familia_id)
                return Ok(household)
        except Exception as e:
            logger.error(f"[HouseholdController] get_current_household error: {e}")
            return Err(e)

    def leave_household(self) -> Result[None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                household_repo = HouseholdRepository(session)
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)
                balance_service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                service = HouseholdService(
                    household_repo, member_repo, link_repo, balance_service
                )

                household = service.get_household_for_familia(familia_id)
                if household and household.id is not None:
                    service.leave_household(household.id, familia_id)
                    session.commit()
                return Ok(None)
        except Exception as e:
            logger.error(f"[HouseholdController] leave_household error: {e}")
            return Err(e)

    def transfer_admin(self, to_familia_id: int) -> Result[None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                household_repo = HouseholdRepository(session)
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)
                balance_service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                service = HouseholdService(
                    household_repo, member_repo, link_repo, balance_service
                )

                household = service.get_household_for_familia(familia_id)
                if household and household.id is not None:
                    service.transfer_admin(household.id, familia_id, to_familia_id)
                    session.commit()
                return Ok(None)

        except Exception as e:
            logger.error(f"[HouseholdController] transfer_admin error: {e}")
            return Err(e)

    def create_invitation(self) -> Result[HouseholdInvitation, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                invitation_repo = HouseholdInvitationRepository(session)
                member_repo = HouseholdMemberRepository(session)

                membership = member_repo.get_active_membership(familia_id)

                if not membership:
                    raise AppError("No sos miembro de un hogar activo.")

                service = InvitationService(invitation_repo, member_repo)
                inv = service.create_invitation(membership.household_id, familia_id)
                session.commit()
                return Ok(inv)
        except Exception as e:
            logger.error(f"[HouseholdController] create_invitation error: {e}")
            return Err(e)

    def accept_invitation(self, token: str) -> Result[None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                invitation_repo = HouseholdInvitationRepository(session)
                member_repo = HouseholdMemberRepository(session)

                service = InvitationService(invitation_repo, member_repo)
                service.accept_invitation(token, familia_id)
                session.commit()

                # Emit event if needed later
                return Ok(None)
        except Exception as e:
            logger.error(f"[HouseholdController] accept_invitation error: {e}")
            return Err(e)

    @classmethod
    def is_invitation_valid(cls, token: str) -> Result[bool, Exception]:
        try:
            from datetime import datetime

            from core.sqlalchemy_session import get_db_session
            from repositories.household.invitation_repository import (
                HouseholdInvitationRepository,
            )

            with get_db_session() as session:
                repo = HouseholdInvitationRepository(session)
                invitation = repo.get_by_token(token)

                if not invitation:
                    return Ok(False)

                if (
                    invitation.status != "pending"
                    or invitation.expires_at < datetime.now()
                ):
                    return Ok(False)

                return Ok(True)
        except Exception as e:
            logging.error(f"[HouseholdController] is_invitation_valid error: {e}")
            return Err(e)

    def revoke_invitation(self, token: str) -> Result[None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                invitation_repo = HouseholdInvitationRepository(session)
                member_repo = HouseholdMemberRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    raise AppError("No sos miembro de un hogar activo.")

                service = InvitationService(invitation_repo, member_repo)
                service.revoke_invitation(membership.household_id, token, familia_id)
                session.commit()
                return Ok(None)
        except Exception as e:
            logger.error(f"[HouseholdController] revoke_invitation error: {e}")
            return Err(e)

    def share_expense(self, gasto_id: int) -> Result[SharedExpenseLink, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                audit_repo = HouseholdAuditLogRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    raise AppError("No sos miembro de un hogar activo.")

                service = ExpenseSharingService(
                    link_repo, member_repo, audit_repo, session
                )
                link = service.create_link(
                    membership.household_id, gasto_id, familia_id
                )
                session.commit()

                try:
                    self._event_system.fire_and_forget(
                        Event(
                            type=EventType.SHARED_EXPENSE_LINK_CREADO,
                            familia_id=familia_id,
                            data={
                                "household_id": membership.household_id,
                                "gasto_id": gasto_id,
                            },
                        )
                    )
                except Exception as ev_err:
                    logger.warning(
                        f"[HouseholdController] No se pudo emitir LINK_CREADO: {ev_err}"
                    )

                return Ok(link)
        except Exception as e:
            logger.error(f"[HouseholdController] share_expense error: {e}")
            return Err(e)

    def unshare_expense(self, gasto_id: int) -> Result[None, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                audit_repo = HouseholdAuditLogRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    raise AppError("No sos miembro de un hogar activo.")

                service = ExpenseSharingService(
                    link_repo, member_repo, audit_repo, session
                )
                service.delete_link(membership.household_id, gasto_id, familia_id)
                session.commit()

                try:
                    self._event_system.fire_and_forget(
                        Event(
                            type=EventType.SHARED_EXPENSE_LINK_ELIMINADO,
                            familia_id=familia_id,
                            data={
                                "household_id": membership.household_id,
                                "gasto_id": gasto_id,
                            },
                        )
                    )
                except Exception as ev_err:
                    logger.warning(
                        "[HouseholdController] No se pudo emitir LINK_ELIMINADO: %s",
                        ev_err,
                    )

                return Ok(None)
        except Exception as e:
            logger.error(f"[HouseholdController] unshare_expense error: {e}")
            return Err(e)

    def get_expense_feed(
        self, page: int = 1, page_size: int = 20, filter_familia_id: int | None = None
    ) -> Result[ExpenseFeedPage, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    return Ok(
                        ExpenseFeedPage(
                            items=[],
                            total_count=0,
                            page=page,
                            page_size=page_size,
                        )
                    )

                items, total_count = link_repo.get_feed(
                    household_id=membership.household_id,
                    page=page,
                    page_size=page_size,
                    familia_id=filter_familia_id,
                )
                return Ok(
                    ExpenseFeedPage(
                        items=items,
                        total_count=total_count,
                        page=page,
                        page_size=page_size,
                    )
                )

        except Exception as e:
            logger.error(f"[HouseholdController] get_expense_feed error: {e}")
            return Err(e)

    def get_balance(
        self, start_date: str | None = None, end_date: str | None = None
    ) -> Result[list[MemberBalance], Exception]:
        try:
            familia_id = self._ensure_familia_id()
            # Property 14: validar el periodo ANTES de cualquier consulta
            # (design.md:1090); el servicio repite la validación como defensa.
            HouseholdBalanceService.validate_period(start_date, end_date)
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    return Ok([])

                service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                balances = service.compute_balance(
                    membership.household_id, familia_id, start_date, end_date
                )
                return Ok(balances)
        except Exception as e:
            logger.error(f"[HouseholdController] get_balance error: {e}")
            return Err(e)

    def get_uyu_equivalent(self) -> Result[Decimal | None, Exception]:
        """Equivalente total del hogar en UYU (línea informativa del dashboard).

        Usa la ÚLTIMA cotización diaria almacenada
        (ExchangeRateRepository.get_latest) y el tipo medio
        mid = (compra + venta) / 2 (S2 / decisión "híbrido": los balances
        siguen siendo por moneda; esta línea es solo informativa).

        Si no hay ninguna fila de cotización devuelve Ok(None): la vista
        omite la línea entera en vez de mostrar un número inventado.
        """
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                link_repo = SharedExpenseLinkRepository(session)
                settlement_repo = HouseholdSettlementRepository(session)

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    return Ok(None)

                service = HouseholdBalanceService(
                    link_repo, settlement_repo, member_repo, session
                )
                balances = service.compute_balance(
                    membership.household_id, familia_id, None, None
                )
                rate = ExchangeRateRepository(session).get_latest()
                if rate is None:
                    return Ok(None)
                return Ok(
                    HouseholdBalanceService.uyu_equivalent_total(
                        balances, rate.compra, rate.venta
                    )
                )
        except Exception as e:
            logger.error(f"[HouseholdController] get_uyu_equivalent error: {e}")
            return Err(e)

    def record_settlement(
        self,
        recipient_familia_id: int,
        monto: Decimal,
        fecha: date,
        currency: str = "UYU",
    ) -> Result[HouseholdSettlement, Exception]:
        try:
            familia_id = self._ensure_familia_id()
            if currency not in ("UYU", "USD"):
                raise ValidationError(
                    f"Moneda inválida: {currency!r}. Usá UYU o USD."
                )
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                # SettlementService (fuera de la superficie de T4) llama a
                # repo.create() sin currency; el repo aplica este default,
                # así el pago nuevo registra la moneda elegida en la UI sin
                # romper el flujo de validaciones existente.
                settlement_repo = HouseholdSettlementRepository(
                    session, default_currency=currency
                )

                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    raise AppError("No sos miembro de un hogar activo.")

                service = SettlementService(settlement_repo, member_repo)
                settlement = service.record_settlement(
                    household_id=membership.household_id,
                    authenticated_familia_id=familia_id,
                    payer_familia_id=familia_id,
                    recipient_familia_id=recipient_familia_id,
                    monto=monto,
                    fecha=fecha,
                )
                session.commit()

                try:
                    self._event_system.fire_and_forget(
                        Event(
                            type=EventType.SETTLEMENT_CREADO,
                            familia_id=familia_id,
                            data={
                                "household_id": membership.household_id,
                                "payer_familia_id": familia_id,
                                "recipient_familia_id": recipient_familia_id,
                                "monto": float(monto),
                                "currency": currency,
                            },
                        )
                    )
                except Exception as ev_err:
                    logger.warning(
                        "[HouseholdController] No se pudo emitir SETTLEMENT_CREADO: %s",
                        ev_err,
                    )

                return Ok(settlement)
        except Exception as e:
            logger.error(f"[HouseholdController] record_settlement error: {e}")
            return Err(e)

    def get_members(self) -> Result[list[HouseholdMember], Exception]:
        try:
            familia_id = self._ensure_familia_id()
            with self._get_session() as session:
                member_repo = HouseholdMemberRepository(session)
                membership = member_repo.get_active_membership(familia_id)
                if not membership:
                    return Ok([])
                members = member_repo.get_members(membership.household_id)
                return Ok(members)
        except Exception as e:
            logger.error(f"[HouseholdController] get_members error: {e}")
            return Err(e)
