"""
Regression test S5 — el contexto de mes actual del AI debe consultar (year, month).

controllers/ai_controller.py:196 (rama else, mes actual) llamaba
`income_service.list_for_month(mes_actual, anio_actual)` pero la firma es
`list_for_month(year, month, ...)` (services/domain/income_service.py:67):
los argumentos estaban intercambiados.

Antes de S3 la regla de recurrentes sin cota lo enmascaraba (todos los
recurrentes se agregaban igual); con la cota de S3 la comparación
`(fecha.year, fecha.month) <= (year, month)` recibía (mes, año), así que
TODO quedaba fuera y la rama de mes actual del AI recibía CERO ingresos.

La familia de test (999901) está aislada: los totales del contexto deben ser
exactamente la suma de los ingresos sembrados, lo que prueba a la vez que el
ingreso del mes posterior NO entra.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from controllers.ai_controller import AIController
from models.income_model import Income, IncomeCategory, RecurrenceFrequency
from repositories.income_repository import IncomeRepository
from services.domain.income_service import IncomeService

FAMILIA_TEST = 999901

# Montos únicos: en una familia aislada los totales del contexto son exactos.
MONTO_ANTERIOR = Decimal("210000.00")
MONTO_ACTUAL = Decimal("220000.00")
MONTO_POSTERIOR = Decimal("230000.00")

DESC_ANTERIOR = "T3B-recurrente-antes-del-mes"
DESC_ACTUAL = "T3B-recurrente-del-mes-actual"
DESC_POSTERIOR = "T3B-recurrente-mes-posterior"


def _fechas() -> tuple[date, date, date]:
    """(mes anterior, mes actual, mes posterior) como primeros días."""
    hoy = date.today()
    actual = date(hoy.year, hoy.month, 1)
    if hoy.month == 1:
        anterior = date(hoy.year - 1, 12, 1)
    else:
        anterior = date(hoy.year, hoy.month - 1, 1)
    if hoy.month == 12:
        posterior = date(hoy.year + 1, 1, 1)
    else:
        posterior = date(hoy.year, hoy.month + 1, 1)
    return anterior, actual, posterior


@pytest.fixture
def seeded_family(db_session, setup_test_data):
    """Familia aislada con 3 ingresos recurrentes: anterior, actual, posterior."""
    member_id = db_session.execute(
        text(
            "INSERT INTO family_members (familia_id, nombre, parentesco) "
            "VALUES (:fid, 'T3b Member', 'otro') RETURNING id"
        ),
        {"fid": FAMILIA_TEST},
    ).scalar()
    db_session.flush()

    service = IncomeService(IncomeRepository(db_session, familia_id=FAMILIA_TEST))
    anterior, actual, posterior = _fechas()
    for fecha, monto, desc in (
        (anterior, MONTO_ANTERIOR, DESC_ANTERIOR),
        (actual, MONTO_ACTUAL, DESC_ACTUAL),
        (posterior, MONTO_POSTERIOR, DESC_POSTERIOR),
    ):
        result = service.create_income(
            Income(
                family_member_id=member_id,
                monto=monto,
                fecha=fecha,
                descripcion=desc,
                categoria=IncomeCategory.SUELDO,
                es_recurrente=True,
                frecuencia=RecurrenceFrequency.MENSUAL,
            )
        )
        assert result.is_ok(), result
    return member_id


@pytest.fixture
def ai_controller(db_session, setup_test_data):
    """AIController usando la sesión de la transacción de test (rollback al final)."""
    controller = AIController(familia_id=FAMILIA_TEST)
    controller._session = db_session
    return controller


async def test_current_month_income_context_queries_year_then_month(
    ai_controller, seeded_family, monkeypatch
):
    """S5: la rama de mes actual llama list_for_month(anio, mes) y su
    resultado contiene los ingresos del mes según S3 (anterior/actual sí,
    posterior no)."""
    calls: list[tuple[int, int, list]] = []
    original = IncomeService.list_for_month

    def spy(self, year, month, entorno=None):
        incomes = original(self, year, month, entorno=entorno)
        calls.append((year, month, list(incomes)))
        return incomes

    monkeypatch.setattr(IncomeService, "list_for_month", spy)

    # Pregunta sin rango/categorías/gasto: dispara exactamente la rama else
    # (mes actual) sin llamadas a embeddings ni a la API del modelo.
    ctx = await ai_controller._construir_contexto("¿Cómo viene la plata?")

    hoy = date.today()
    assert calls, "list_for_month nunca fue llamado"
    assert any((y, m) == (hoy.year, hoy.month) for y, m, _ in calls), (
        "la rama de mes actual debe llamar list_for_month(year, month) con "
        f"(anio_actual, mes_actual)=({hoy.year}, {hoy.month}); "
        f"llamadas observadas: {[(y, m) for y, m, _ in calls]}"
    )

    _, _, cargados = next(
        (y, m, r) for y, m, r in calls if (y, m) == (hoy.year, hoy.month)
    )
    descs = {i.descripcion for i in cargados}
    assert DESC_ACTUAL in descs, (
        "el ingreso recurrente fechado en el mes actual debe aparecer"
    )
    assert DESC_ANTERIOR in descs, (
        "el ingreso recurrente fechado antes del mes actual debe aparecer "
        "(proyección S3)"
    )
    assert DESC_POSTERIOR not in descs, (
        "el ingreso recurrente fechado en un mes POSTERIOR no debe aparecer "
        f"(cota S3); cargados: {sorted(descs)}"
    )

    # Familia aislada: totales exactos — prueban también que el mes
    # posterior no infla el contexto.
    esperado = MONTO_ANTERIOR + MONTO_ACTUAL
    assert ctx.ingresos_por_moneda == {"UYU": esperado}
    assert ctx.ingresos_total == esperado
