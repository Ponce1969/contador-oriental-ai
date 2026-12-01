"""
Regression tests S3 — recurring income date bound in list_for_month.

Semántica "Desde fecha + proyección" (decisión de usuario, 2026-11-30):
un ingreso recurrente solo aparece en los meses cuyo fin es igual o posterior
a su fecha. Los meses anteriores a la fecha nunca lo incluyen (historial
inmutable); los meses posteriores sí (proyección). No recurrentes y el filtro
de entorno no cambian.
"""

from datetime import date
from decimal import Decimal

import pytest

from models.income_model import Income, IncomeCategory, RecurrenceFrequency
from services.domain.income_service import IncomeService

# Prefijo único para no confundirnos con datos reales de la BD de desarrollo
PREFIX = "RECBOUND"


@pytest.fixture
def service(db_session):
    """IncomeService apuntando a la familia de test (patrón de test_income_service)."""
    from repositories.income_repository import IncomeRepository

    repo = IncomeRepository(db_session, familia_id=1)
    return IncomeService(repo)


def _recurring(family_member_id: int, fecha: date, descripcion: str,
               entorno: str = "hogar") -> Income:
    return Income(
        family_member_id=family_member_id,
        monto=Decimal("90000.00"),
        fecha=fecha,
        descripcion=descripcion,
        categoria=IncomeCategory.SUELDO,
        es_recurrente=True,
        frecuencia=RecurrenceFrequency.MENSUAL,
        entorno=entorno,
    )


def _one_off(family_member_id: int, fecha: date, descripcion: str) -> Income:
    return Income(
        family_member_id=family_member_id,
        monto=Decimal("1500.00"),
        fecha=fecha,
        descripcion=descripcion,
        categoria=IncomeCategory.EXTRA,
        es_recurrente=False,
    )


def _snapshot(incomes: list[Income]) -> list[tuple]:
    """Identidad estable de la lista para comparar antes/después."""
    return sorted(
        (i.descripcion, i.fecha.isoformat(), str(i.monto)) for i in incomes
    )


class TestRecurringIncomeBound:
    """S3: list_for_month acota ingresos recurrentes por su fecha."""

    def test_recurring_excluded_before_fecha_included_from_fecha(
        self, service, family_member_id
    ):
        """(a) fecha en mayo: marzo excluido, mayo incluido (borde: último
        día del mes cuenta para ese mes), julio incluido."""
        desc = f"{PREFIX}-sueldo-recurrente-mayo"
        result = service.create_income(
            _recurring(family_member_id, date(2026, 5, 31), desc)
        )
        assert result.is_ok()

        marzo = service.list_for_month(2026, 3)
        mayo = service.list_for_month(2026, 5)
        julio = service.list_for_month(2026, 7)

        assert not any(i.descripcion == desc for i in marzo), (
            "recurring income dated 2026-05-31 must NOT appear in March 2026"
        )
        assert any(i.descripcion == desc for i in mayo), (
            "recurring income dated last day of May must appear in May 2026"
        )
        assert any(i.descripcion == desc for i in julio), (
            "recurring income dated 2026-05-31 must appear in July 2026 (projection)"
        )

        # get_total_by_month consume list_for_month: mayo sí lo suma
        mayo_totales = service.get_total_by_month(2026, 5)
        assert mayo_totales.get("UYU", Decimal("0")) >= Decimal("90000.00")

    def test_creating_recurring_does_not_rewrite_past_month(
        self, service, family_member_id
    ):
        """(b) el mes pasado calculado antes de crear el recurrente no cambia."""
        marzo_desc = f"{PREFIX}-oneoff-marzo"
        assert service.create_income(
            _one_off(family_member_id, date(2026, 3, 15), marzo_desc)
        ).is_ok()

        antes = _snapshot(service.list_for_month(2026, 3))
        assert any(d == marzo_desc for d, _, _ in antes)
        totales_antes = service.get_total_by_month(2026, 3)

        # Crear el recurrente (fecha mayo) después de tener el historial de marzo
        assert service.create_income(
            _recurring(family_member_id, date(2026, 5, 31),
                       f"{PREFIX}-sueldo-recurrente-mayo")
        ).is_ok()

        despues = _snapshot(service.list_for_month(2026, 3))
        totales_despues = service.get_total_by_month(2026, 3)
        assert antes == despues, (
            "creating a recurring income must not mutate a previously "
            f"computed past month: antes={antes} despues={despues}"
        )
        assert totales_antes == totales_despues, (
            "get_total_by_month for a past month must not change after "
            "creating a recurring income"
        )

    def test_non_recurring_month_bound_unchanged(self, service, family_member_id):
        """(c) no recurrentes: solo su propio mes."""
        desc = f"{PREFIX}-oneoff-marzo"
        assert service.create_income(
            _one_off(family_member_id, date(2026, 3, 15), desc)
        ).is_ok()

        assert any(
            i.descripcion == desc for i in service.list_for_month(2026, 3)
        ), "non-recurring income must appear in its own month"
        assert not any(
            i.descripcion == desc for i in service.list_for_month(2026, 4)
        ), "non-recurring income must not leak into the next month"
        assert not any(
            i.descripcion == desc for i in service.list_for_month(2026, 2)
        ), "non-recurring income must not leak into the previous month"

    def test_entorno_filter_still_applies_with_bound(self, service, family_member_id):
        """(d) el filtro de entorno sigue aplicándose, con la misma cota."""
        hogar_desc = f"{PREFIX}-hogar-recurrente"
        campo_desc = f"{PREFIX}-campo-recurrente"
        assert service.create_income(
            _recurring(family_member_id, date(2026, 5, 31), hogar_desc,
                       entorno="hogar")
        ).is_ok()
        assert service.create_income(
            _recurring(family_member_id, date(2026, 5, 31), campo_desc,
                       entorno="campo")
        ).is_ok()

        junio_hogar = service.list_for_month(2026, 6, entorno="hogar")
        assert any(i.descripcion == hogar_desc for i in junio_hogar)
        assert not any(i.descripcion == campo_desc for i in junio_hogar)

        junio_campo = service.list_for_month(2026, 6, entorno="campo")
        assert any(i.descripcion == campo_desc for i in junio_campo)
        assert not any(i.descripcion == hogar_desc for i in junio_campo)

        junio_consolidado = service.list_for_month(2026, 6, entorno="consolidado")
        assert any(i.descripcion == hogar_desc for i in junio_consolidado)
        assert any(i.descripcion == campo_desc for i in junio_consolidado)

        # Antes de la fecha, ni con entorno aparecen (cota + entorno juntos)
        abril_hogar = service.list_for_month(2026, 4, entorno="hogar")
        assert not any(i.descripcion == hogar_desc for i in abril_hogar)
