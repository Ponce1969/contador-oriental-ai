"""
Modelo de dominio para gastos familiares
Evolución de ShoppingItem a un sistema completo de gastos
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from models.categories import ExpenseCategory, PaymentMethod, RecurrenceFrequency


class Expense(BaseModel):
    """
    Gasto familiar - modelo completo para cualquier tipo de gasto
    """

    id: int | None = None

    # Datos básicos del gasto
    monto: Decimal = Field(gt=0, description="Monto del gasto")
    currency: str = Field(
        default="UYU", min_length=3, max_length=3, description="Moneda del gasto"
    )
    fecha: date = Field(default_factory=date.today, description="Fecha del gasto")
    descripcion: str = Field(
        min_length=1, max_length=200, description="Descripción del gasto"
    )

    # Categorización y Entorno
    categoria: ExpenseCategory = Field(description="Categoría principal del gasto")
    subcategoria: str | None = Field(
        default=None, description="Subcategoría específica"
    )
    entorno: str = Field(
        default="hogar", description="Entorno o centro de costo: hogar | campo"
    )

    # Información de pago
    metodo_pago: PaymentMethod = Field(
        default=PaymentMethod.EFECTIVO, description="Método de pago utilizado"
    )

    # Recurrencia
    es_recurrente: bool = Field(
        default=False, description="Indica si es un gasto recurrente"
    )
    frecuencia: RecurrenceFrequency | None = Field(
        default=None, description="Frecuencia de recurrencia"
    )

    # Información adicional
    notas: str | None = Field(
        default=None, max_length=500, description="Notas adicionales sobre el gasto"
    )

    # Cuotas
    installment_purchase_id: int | None = Field(
        default=None, description="ID de compra en cuotas asociada"
    )
    installment_number: int | None = Field(
        default=None, ge=1, description="Número de cuota (1..N)"
    )
    pendiente: bool = Field(
        default=False, description="Gasto pendiente de pago (ej: cuota futura)"
    )

    # Campos heredados de ShoppingItem (para compatibilidad temporal)
    # TODO: Migrar datos existentes y eliminar estos campos
    name: str | None = None
    price: Decimal | None = None
    category: str | None = None
    purchased: bool = False
    purchase_date: date | None = None

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        value = value.upper()
        if value not in {"UYU", "USD"}:
            raise ValueError(f"Moneda no soportada: {value}")
        return value

    @field_validator("subcategoria")
    @classmethod
    def _validate_subcategoria(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    def __str__(self) -> str:
        if self.currency == "USD":
            return f"{self.categoria.value} - {self.descripcion}: USD {self.monto:.2f}"
        return f"{self.categoria.value} - {self.descripcion}: ${self.monto:.2f}"

    @property
    def categoria_nombre(self) -> str:
        """Nombre de la categoría sin emoji"""
        return (
            self.categoria.value.split(" ", 1)[1]
            if " " in self.categoria.value
            else self.categoria.value
        )

    @property
    def es_cuota(self) -> bool:
        """Indica si este gasto corresponde a una cuota de tarjeta."""
        return self.installment_purchase_id is not None

    @property
    def esta_pendiente(self) -> bool:
        """Para cuotas, el estado deriva automáticamente de la fecha de vencimiento."""
        if self.es_cuota:
            return self.fecha > date.today()
        return self.pendiente

    @property
    def esta_pagada(self) -> bool:
        """Indica si el gasto o cuota está pagado a la fecha actual."""
        return not self.esta_pendiente

    @property
    def estado_pago_label(self) -> str:
        """Etiqueta legible del estado automático de pago."""
        return "Pendiente" if self.esta_pendiente else "Pagada"
