"""
Repository para gestión de gastos familiares
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy.orm import Session

from database.tables import ExpenseTable
from models.expense_model import Expense
from repositories.base_table_repository import BaseTableRepository
from repositories.mappers import to_domain, to_table


class ExpenseRepository(BaseTableRepository[Expense, ExpenseTable]):
    """Repository para operaciones CRUD de gastos"""

    def __init__(self, session: Session, familia_id: int | None = None) -> None:
        super().__init__(session, ExpenseTable, familia_id)

    def _to_domain(self, table_row: ExpenseTable) -> Expense:
        """Convertir tabla ExpenseTable a dominio Expense"""
        return to_domain(table_row)

    def _to_table(self, entity: Expense) -> ExpenseTable:
        """Convertir dominio Expense a tabla ExpenseTable"""
        return to_table(entity)

    def _update_specific_fields(self, table_row: ExpenseTable, entity: Expense) -> None:
        """Actualizar campos específicos de gastos."""
        table_row.categoria = entity.categoria.value
        table_row.subcategoria = entity.subcategoria
        table_row.metodo_pago = entity.metodo_pago.value
        table_row.es_recurrente = entity.es_recurrente
        table_row.frecuencia = entity.frecuencia.value if entity.frecuencia else None
        table_row.currency = entity.currency
        table_row.entorno = entity.entorno
        table_row.pendiente = entity.pendiente
        table_row.installment_purchase_id = entity.installment_purchase_id
        table_row.installment_number = entity.installment_number

    def get_by_category(
        self, categoria: str, entorno: str | None = None
    ) -> Sequence[Expense]:
        """Obtener gastos por categoría de la familia"""
        query = self.session.query(ExpenseTable).filter(
            ExpenseTable.categoria == categoria
        )
        if entorno and entorno != "consolidado":
            query = query.filter(ExpenseTable.entorno == entorno)
        query = self._filter_by_family(query)
        rows = query.all()
        return [to_domain(row) for row in rows]

    def get_by_month(
        self, year: int, month: int, entorno: str | None = None
    ) -> Sequence[Expense]:
        """Obtener gastos de un mes específico de la familia"""
        from sqlalchemy import extract

        query = self.session.query(ExpenseTable).filter(
            extract("year", ExpenseTable.fecha) == year,
            extract("month", ExpenseTable.fecha) == month,
        )
        if entorno and entorno != "consolidado":
            query = query.filter(ExpenseTable.entorno == entorno)
        query = self._filter_by_family(query)
        rows = query.all()
        return [to_domain(row) for row in rows]

    def get_by_installment_purchase(self, purchase_id: int) -> list[Expense]:
        """Obtener todas las cuotas asociadas a un plan en orden de vencimiento."""
        query = self.session.query(ExpenseTable).filter(
            ExpenseTable.installment_purchase_id == purchase_id
        )
        query = self._filter_by_family(query)
        rows = query.order_by(
            ExpenseTable.installment_number.asc(),
            ExpenseTable.fecha.asc(),
            ExpenseTable.id.asc(),
        ).all()
        return [to_domain(row) for row in rows]

    def delete_by_installment_purchase(self, purchase_id: int) -> list[tuple[int, int]]:
        """Eliminar todas las cuotas de un plan y retornar (año, mes) afectados."""
        query = self.session.query(ExpenseTable).filter(
            ExpenseTable.installment_purchase_id == purchase_id
        )
        query = self._filter_by_family(query)
        rows = query.all()
        affected: set[tuple[int, int]] = set()
        for row in rows:
            affected.add((row.fecha.year, row.fecha.month))
            self.session.delete(row)
        self.session.flush()
        return sorted(affected)

    def guardar_embedding(self, expense_id: int, embedding: list[float]) -> None:
        """Persistir el embedding vectorial en el registro del gasto."""
        self.session.query(ExpenseTable).filter(
            ExpenseTable.id == expense_id,
            ExpenseTable.familia_id == self.familia_id,
        ).update({"embedding": embedding})
        self.session.commit()

    def buscar_por_similitud(
        self,
        embedding: list[float],
        umbral_cosine: float = 0.25,
        limite: int = 20,
        fecha_min: date | None = None,
        fecha_max: date | None = None,
    ) -> list[tuple[Expense, float]]:
        """
        Buscar gastos semánticamente similares usando distancia cosine pgvector.
        Retorna lista de (Expense, distancia) ordenada por similitud ascendente.
        Solo retorna gastos con embedding != NULL y distancia <= umbral.

        Args:
            embedding: Vector de embedding para buscar
            umbral_cosine: Distancia máxima (0=exacta, 0.5=moderada, 0.8=baja)
            limite: Cantidad máxima de resultados
            fecha_min: Filtrar solo gastos desde esta fecha (inclusive)
            fecha_max: Filtrar solo gastos hasta esta fecha (inclusive)
        """
        from sqlalchemy import text

        # Construir SQL con cláusulas opcionales de forma segura
        sql_parts = [
            """
            SELECT id, (embedding <=> CAST(:emb AS vector)) AS distancia
            FROM expenses
            WHERE familia_id = :fid
              AND embedding IS NOT NULL
              AND (embedding <=> CAST(:emb AS vector)) <= :umbral
            """
        ]
        params: dict = {
            "emb": str(embedding),
            "fid": self.familia_id,
            "umbral": umbral_cosine,
        }

        if fecha_min is not None:
            sql_parts.append("AND fecha >= :fecha_min")
            params["fecha_min"] = fecha_min

        if fecha_max is not None:
            sql_parts.append("AND fecha <= :fecha_max")
            params["fecha_max"] = fecha_max

        sql_parts.append("ORDER BY distancia ASC LIMIT :limite")
        params["limite"] = limite

        # Unir todas las partes en un solo text() con binding seguro
        sql_string = " ".join(sql_parts)
        sql = text(sql_string)

        rows = self.session.execute(sql, params).fetchall()

        if not rows:
            return []

        ids = [r[0] for r in rows]
        distancias = {r[0]: r[1] for r in rows}

        gastos = self.session.query(ExpenseTable).filter(ExpenseTable.id.in_(ids)).all()

        result = [(to_domain(g), distancias[g.id]) for g in gastos]
        result.sort(key=lambda x: x[1])
        return result
