from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class Household(BaseModel, frozen=True):
    id: int | None = None
    nombre: str = Field(min_length=1, max_length=100)
    status: str = "active"
    created_at: datetime | None = None


class HouseholdMember(BaseModel, frozen=True):
    id: int | None = None
    household_id: int
    familia_id: int
    role: str  # "admin" | "member"
    joined_at: datetime | None = None


class HouseholdInvitation(BaseModel, frozen=True):
    id: int | None = None
    household_id: int
    token: str
    status: str = "pending"  # "pending" | "accepted" | "revoked" | "expired"
    expires_at: datetime
    created_at: datetime | None = None


class HouseholdJoinResult(BaseModel, frozen=True):
    household_id: int
    nombre: str
    active_member_count: int


class SharedExpenseLink(BaseModel, frozen=True):
    id: int | None = None
    household_id: int
    gasto_id: int
    familia_id: int
    linked_at: datetime | None = None


class SharedExpenseFeedItem(BaseModel, frozen=True):
    gasto_id: int
    household_id: int
    familia_id: int
    familia_nombre: str
    monto: Decimal
    currency: str
    fecha: date
    descripcion: str
    categoria: str


class CurrencyBalance(BaseModel, frozen=True):
    """Balance de UN miembro en UNA moneda (S2): las monedas nunca se suman."""

    currency: str
    total_contributed: Decimal
    equal_share: Decimal
    # positivo = le debe al hogar; negativo = el hogar le debe
    # (misma convención que MemberBalance.net_balance en el código)
    net_balance: Decimal


class MemberBalance(BaseModel, frozen=True):
    familia_id: int
    familia_nombre: str
    # Cifras "legacy" = moneda principal del miembro (la de mayor |net|;
    # ver HouseholdBalanceService._primary_currency). JAMÁS mezclan monedas:
    # la verdad completa por moneda vive en balances_by_currency.
    total_contributed: Decimal
    equal_share: Decimal
    net_balance: Decimal  # positivo = le debe al hogar; negativo = el hogar le debe
    # S2: net / aportes / equal share DESGLOSADOS POR MONEDA (UYU y USD
    # nunca se suman). Dict vacío = el hogar no tiene movimientos.
    balances_by_currency: dict[str, CurrencyBalance] = Field(default_factory=dict)


class HouseholdSettlement(BaseModel, frozen=True):
    id: int | None = None
    household_id: int
    payer_familia_id: int
    recipient_familia_id: int
    monto: Decimal = Field(gt=Decimal("0"))
    fecha: date
    # S2: moneda del pago (UYU por defecto; filas legacy pre-030 quedan UYU)
    currency: str = "UYU"
    created_at: datetime | None = None


class ExpenseFeedPage(BaseModel, frozen=True):
    items: list[SharedExpenseFeedItem]
    total_count: int
    page: int
    page_size: int
