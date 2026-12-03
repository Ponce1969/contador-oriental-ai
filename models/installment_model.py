"""
Modelos para compras en cuotas con tarjeta de crédito
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from models.categories import ExpenseCategory


def add_months(source_date: date, months: int) -> date:
    """Agregar meses a una fecha manteniendo un día válido (máx 28)."""
    month = source_date.month + months - 1
    year = source_date.year + month // 12
    month = month % 12 + 1
    day = min(source_date.day, 28)
    return date(year, month, day)


class InstallmentPurchase(BaseModel):
    """Compra en cuotas con tarjeta de crédito"""

    id: int | None = None
    expense_id: int | None = None
    familia_id: int

    # Datos de la compra
    nombre_tarjeta: str = Field(
        min_length=1,
        max_length=50,
        description="Nombre de la tarjeta (OCA, Scotia, etc.)",
    )
    monto_total: Decimal = Field(default=Decimal("0"), gt=0)
    currency: str = Field(
        default="UYU", min_length=3, max_length=3, description="Moneda de la compra"
    )
    numero_cuotas: int = Field(ge=1, le=48, description="Cantidad de cuotas (1 a 48)")
    cuotas_pagadas: int = Field(default=0, ge=0)
    numeros_cuotas_declaradas: set[int] = Field(default_factory=set, exclude=True)
    monto_por_cuota: Decimal = Field(default=Decimal("0"), ge=0)

    # Fechas
    fecha_compra: date = Field(default_factory=date.today)
    mes_inicio_pago: date | None = Field(
        default=None,
        description="Mes en que se paga la primera cuota (según cierre de tarjeta)",
    )
    fecha_ultima_cuota: date | None = None

    # Estado
    activo: bool = True
    completado: bool = False
    vectorizado: bool = False

    # Metadatos
    descripcion: str = Field(max_length=200)
    categoria: ExpenseCategory = Field(default=ExpenseCategory.OTROS)
    subcategoria: str | None = None
    entorno: str = Field(default="hogar")
    notas: str | None = None
    ticket_image_path: str | None = None
    ocr_texto_crudo: str | None = None
    ocr_confianza: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        value = value.upper()
        if value not in {"UYU", "USD"}:
            raise ValueError(f"Moneda no soportada: {value}")
        return value

    def base_mes_inicio(self) -> date:
        """Retorna el mes base de inicio de pago."""
        if self.mes_inicio_pago is not None:
            return self.mes_inicio_pago
        return add_months(self.fecha_compra, 1).replace(day=1)

    def fecha_cuota(self, numero_cuota: int) -> date:
        """Fecha de vencimiento para la cuota N (1-indexed)."""
        if numero_cuota < 1 or numero_cuota > self.numero_cuotas:
            raise ValueError(f"Número de cuota fuera de rango: {numero_cuota}")
        return add_months(self.base_mes_inicio(), numero_cuota - 1)

    def monto_cuota(self, numero_cuota: int) -> Decimal:
        """Monto exacto de la cuota N (la última absorbe residuo de redondeo)."""
        if numero_cuota < 1 or numero_cuota > self.numero_cuotas:
            raise ValueError(f"Número de cuota fuera de rango: {numero_cuota}")
        if numero_cuota == self.numero_cuotas:
            residuo = self.monto_total - (
                self.monto_por_cuota * (self.numero_cuotas - 1)
            )
            if residuo > Decimal("0"):
                return residuo
        return self.monto_por_cuota

    def cuotas_pagadas_a_fecha(self, ref_date: date | None = None) -> int:
        """Cuenta cuántas cuotas vencieron en o antes de ref_date."""
        hoy = ref_date or date.today()
        return sum(
            1 for n in range(1, self.numero_cuotas + 1) if self.fecha_cuota(n) <= hoy
        )

    def esta_completado(self, ref_date: date | None = None) -> bool:
        """Indica si todas las cuotas tienen una declaración de pago."""
        return self.cuotas_pagadas_calculada >= self.numero_cuotas

    def cuota_en_mes(self, year: int, month: int) -> tuple[int, Decimal, date] | None:
        """Retorna (numero_cuota, monto, fecha_vencimiento) si hay cuota en ese mes."""
        for n in range(1, self.numero_cuotas + 1):
            due = self.fecha_cuota(n)
            if due.year == year and due.month == month:
                return n, self.monto_cuota(n), due
        return None

    @property
    def cuotas_restantes(self) -> int:
        return max(0, self.numero_cuotas - self.cuotas_pagadas_calculada)

    @property
    def cuotas_pagadas_calculada(self) -> int:
        """Cantidad de declaraciones explícitas, no inferida por vencimientos."""
        return len(self.numeros_cuotas_declaradas)

    @property
    def monto_restante(self) -> Decimal:
        """Suma los importes de las cuotas que no tienen declaración de pago."""
        numeros_pagadas = self.numeros_cuotas_declaradas
        return sum(
            (
                self.monto_cuota(numero)
                for numero in range(1, self.numero_cuotas + 1)
                if numero not in numeros_pagadas
            ),
            Decimal("0"),
        )


class InstallmentPayment(BaseModel):
    """Pago individual de una cuota"""

    id: int | None = None
    installment_purchase_id: int
    expense_id: int | None = None
    familia_id: int

    # Datos del pago
    numero_cuota: int = Field(ge=1, description="Número de cuota (1, 2, 3...)")
    monto_pagado: Decimal = Field(gt=0)
    fecha_pago: date = Field(default_factory=date.today)

    # Metadatos
    created_at: datetime | None = None


class InstallmentCuotaEstado(BaseModel):
    """Estado de una cuota, calculado a partir de su declaración explícita."""

    numero_cuota: int
    monto_cuota: Decimal
    fecha_vencimiento: date
    estado: Literal["PAGADA", "VENCIDA_SIN_CONFIRMAR", "PENDIENTE"]
    fecha_pago: date | None = None


class InstallmentSummary(BaseModel):
    """Resumen de cuotas pendientes para el dashboard"""

    total_mes: Decimal = Field(
        default=Decimal("0"), description="Total a pagar este mes"
    )
    compras_pendientes: int = Field(
        default=0, description="Cantidad de compras con cuotas pendientes"
    )
    detalle: list[InstallmentPurchase] = Field(default_factory=list)
