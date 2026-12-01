"""
Servicio de lógica de negocio para ingresos familiares
"""

from __future__ import annotations

from decimal import Decimal

from result import Err, Result

from constants.messages import ValidationMessages
from models.errors import DatabaseError, ValidationError
from models.income_model import Income
from repositories.income_repository import IncomeRepository
from services.domain.validators import (
    validate_descripcion_requerida,
    validate_id_requerido,
    validate_monto_positivo,
    validate_recurrente_con_frecuencia,
)


class IncomeService:
    """Servicio para gestión de ingresos con validaciones de negocio"""

    def __init__(self, repo: IncomeRepository) -> None:
        self._repo = repo

    def create_income(
        self, income: Income
    ) -> Result[Income, ValidationError | DatabaseError]:
        """Crear un nuevo ingreso con validaciones"""
        for check in (
            validate_monto_positivo(income.monto),
            validate_descripcion_requerida(income.descripcion),
            validate_recurrente_con_frecuencia(
                income.es_recurrente,
                income.frecuencia,
                ValidationMessages.RECURRENTE_SIN_FRECUENCIA_INGRESO,
            ),
        ):
            if check.is_err():
                return check  # type: ignore[return-value]
        if income.family_member_id <= 0:
            return Err(ValidationError(message=ValidationMessages.MIEMBRO_REQUERIDO))
        return self._repo.add(income)

    def list_incomes(self) -> list[Income]:
        """Listar todos los ingresos"""
        incomes = self._repo.get_all()
        return list(incomes)

    def get_income(self, income_id: int) -> Result[Income, DatabaseError]:
        """Obtener un ingreso por ID"""
        return self._repo.get_by_id(income_id)

    def list_by_member(self, member_id: int) -> list[Income]:
        """Listar ingresos de un miembro específico"""
        incomes = self._repo.get_by_member(member_id)
        return list(incomes)

    def list_by_month(self, year: int, month: int) -> list[Income]:
        """Listar ingresos de un mes específico (solo los registrados ese mes)"""
        incomes = self._repo.get_by_month(year, month)
        return list(incomes)

    def list_for_month(
        self, year: int, month: int, entorno: str | None = None
    ) -> list[Income]:
        """
        Ingresos relevantes para un mes dado:
        - Recurrentes: solo si su fecha ya comenzó (fecha fin del mes
          consultado >= fecha del ingreso). Meses anteriores a la fecha nunca
          los incluyen (historial inmutable); meses iguales o posteriores sí
          (proyección).
        - No recurrentes: solo los registrados en ese mes específico
        """
        todos = self.list_incomes()
        resultado = []
        for inc in todos:
            if entorno and entorno != "consolidado" and inc.entorno != entorno:
                continue
            if inc.es_recurrente:
                if (inc.fecha.year, inc.fecha.month) <= (year, month):
                    resultado.append(inc)
            elif inc.fecha.year == year and inc.fecha.month == month:
                resultado.append(inc)
        return resultado

    def delete_income(self, income_id: int) -> Result[None, DatabaseError]:
        """Eliminar un ingreso"""
        return self._repo.delete(income_id)

    def update_income(
        self, income: Income
    ) -> Result[Income, ValidationError | DatabaseError]:
        """Actualizar un ingreso existente con validaciones"""
        for check in (
            validate_id_requerido(income.id, ValidationMessages.ID_REQUERIDO_INGRESO),
            validate_monto_positivo(income.monto),
            validate_descripcion_requerida(income.descripcion),
        ):
            if check.is_err():
                return check  # type: ignore[return-value]
        return self._repo.update(income)

    def get_total_by_month(
        self,
        year: int,
        month: int,
        currency: str | None = None,
        entorno: str | None = None,
    ) -> dict[str, Decimal]:
        """Total de ingresos del mes, agrupado por moneda."""
        incomes = self.list_for_month(year, month, entorno=entorno)
        totals: dict[str, Decimal] = {}
        for income in incomes:
            if currency is not None and income.currency != currency:
                continue
            totals[income.currency] = (
                totals.get(income.currency, Decimal("0")) + income.monto
            )
        return totals

    def get_total_by_member(self, member_id: int) -> Decimal:
        """Calcular total de ingresos de un miembro"""
        incomes = self.list_by_member(member_id)
        return sum((income.monto for income in incomes), Decimal("0"))

    def get_summary_by_categories(
        self,
        year: int | None = None,
        month: int | None = None,
        currency: str | None = None,
        entorno: str | None = None,
    ) -> dict[tuple[str, str], Decimal]:
        """Resumen de ingresos por (categoría, moneda), opcionalmente
        filtrado por mes.
        """
        if year is not None and month is not None:
            incomes = self.list_for_month(year, month, entorno=entorno)
        else:
            incomes = self.list_incomes()
            if entorno and entorno != "consolidado":
                incomes = [inc for inc in incomes if inc.entorno == entorno]
        summary: dict[tuple[str, str], Decimal] = {}
        for income in incomes:
            if currency is not None and income.currency != currency:
                continue
            key = (income.categoria.value, income.currency)
            summary[key] = summary.get(key, Decimal("0")) + income.monto
        return summary
