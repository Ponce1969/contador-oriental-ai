"""
Regresión T3 / spec S3: clasificación de conceptos de ingreso en el Aguinaldo.

Invariante (Ley 12.840): el SAC se computa sobre TODA remuneración excepto
salario vacacional y aguinaldo previo. Por lo tanto:

- `bonus` (bonificaciones / gratificaciones) ES computable y suma a la base.
- Un concepto que no es ni computable ni explícitamente no computable
  (`other`, `prize`, desconocidos/futuros) NO suma, pero activa REQUIRES_REVIEW:
  el cálculo jamás puede afirmar "Cálculo exacto" ignorando un ingreso registrado.
- Conceptos explícitamente no computables (`aguinaldo`, `vacation_pay`) siguen
  excluidos sin marcar revisión.
"""

from datetime import date
from decimal import Decimal

from services.labor.calculations.aguinaldo import AguinaldoCalculator
from services.labor.domain.enums import CalculationStatus
from services.labor.domain.models import CalculationRequest

# Semestre 1 (junio): meses diciembre 2025 .. mayo 2026, todos pasados con
# today=date(2026, 6, 1) -> sin proyecciones, estado solo depende de conceptos.
_SALARY_MONTHS = [
    {
        "id": 1,
        "monto": Decimal("45000.00"),
        "fecha": date(2025, 12, 5),
        "concept": "salary",
    },
    {
        "id": 2,
        "monto": Decimal("45000.00"),
        "fecha": date(2026, 1, 5),
        "concept": "salary",
    },
    {
        "id": 3,
        "monto": Decimal("45000.00"),
        "fecha": date(2026, 2, 5),
        "concept": "salary",
    },
    {
        "id": 4,
        "monto": Decimal("45000.00"),
        "fecha": date(2026, 3, 5),
        "concept": "salary",
    },
    {
        "id": 5,
        "monto": Decimal("45000.00"),
        "fecha": date(2026, 4, 5),
        "concept": "salary",
    },
    {
        "id": 6,
        "monto": Decimal("45000.00"),
        "fecha": date(2026, 5, 5),
        "concept": "salary",
    },
]


def _request(registered_incomes: list[dict]) -> CalculationRequest:
    return CalculationRequest(
        familia_id=1,
        family_member_id=10,
        economic_activity_id=100,
        calculation_type="AGUINALDO_JUNIO",
        period_year=2026,
        period_semester=1,
        accrual_start=date(2025, 12, 1),
        accrual_end=date(2026, 5, 31),
        activity_start_date=date(2020, 1, 1),
        registered_incomes=registered_incomes,
    )


def _calculate(registered_incomes: list[dict]):
    return AguinaldoCalculator.calculate(
        _request(registered_incomes), today=date(2026, 6, 1)
    )


def test_bonus_is_computable_and_summed_into_aguinaldo_base():
    """(a) Un bono registrado suma a la base: (270.000 + 6.000) / 12 = 23.000."""
    incomes = [
        *_SALARY_MONTHS,
        {
            "id": 7,
            "monto": Decimal("6000.00"),
            "fecha": date(2026, 1, 15),
            "concept": "bonus",
        },
    ]

    result = _calculate(incomes)

    assert result.status == CalculationStatus.CALCULATED
    assert result.total_computable == Decimal("276000.00")
    assert result.final_amount == Decimal("23000.00")
    assert 7 in result.input_income_ids  # El bono fue efectivamente computado


def test_unknown_concept_flags_review_and_is_not_claimed_exact():
    """(b) `other` no suma, pero obliga a revisión: nunca "Cálculo exacto"."""
    incomes = [
        *_SALARY_MONTHS,
        {
            "id": 7,
            "monto": Decimal("15000.00"),
            "fecha": date(2026, 2, 15),
            "concept": "other",
        },
    ]

    result = _calculate(incomes)

    # El ingreso desconocido NO se suma silenciosamente a la base
    assert result.total_computable == Decimal("270000.00")
    assert result.final_amount == Decimal("22500.00")
    assert 7 not in result.input_income_ids
    # ... pero el resultado queda marcado para revisión, no como cálculo exacto
    assert result.status == CalculationStatus.REQUIRES_REVIEW
    assert not any("Cálculo exacto" in note for note in result.explanation_notes)


def test_salary_overtime_commission_still_compute_as_before():
    """(c) Los conceptos ya computables siguen sumando igual que hoy."""
    incomes = [
        *_SALARY_MONTHS,
        {
            "id": 7,
            "monto": Decimal("12000.00"),
            "fecha": date(2026, 3, 20),
            "concept": "overtime",
        },
        {
            "id": 8,
            "monto": Decimal("6000.00"),
            "fecha": date(2026, 4, 20),
            "concept": "commission",
        },
    ]

    result = _calculate(incomes)

    # (270.000 + 12.000 + 6.000) / 12 = 24.000
    assert result.status == CalculationStatus.CALCULATED
    assert result.total_computable == Decimal("288000.00")
    assert result.final_amount == Decimal("24000.00")
    assert 7 in result.input_income_ids
    assert 8 in result.input_income_ids


def test_non_computable_concepts_excluded_without_review_flag():
    """(d) vacacional y aguinaldo previo se excluyen SIN marcar revisión."""
    incomes = [
        *_SALARY_MONTHS,
        {
            "id": 7,
            "monto": Decimal("20000.00"),
            "fecha": date(2026, 3, 25),
            "concept": "vacation_pay",
        },
        {
            "id": 8,
            "monto": Decimal("25000.00"),
            "fecha": date(2026, 4, 25),
            "concept": "aguinaldo",
        },
    ]

    result = _calculate(incomes)

    assert result.status == CalculationStatus.CALCULATED
    assert result.total_computable == Decimal("270000.00")
    assert result.final_amount == Decimal("22500.00")
    assert 7 not in result.input_income_ids
    assert 8 not in result.input_income_ids
