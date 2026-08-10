"""Tests de la modalidad 9: tasa variable (VARIABLE_RATE).

Modelado: amortizacion de capital constante (sistema aleman) con el interes
de cada periodo a la tasa vigente (base hasta que un ``RateChange`` la
reemplace; ``period_to`` se clampea a ``periods``; los huecos usan la tasa
base).

Caso numerico validado a mano: P=15000, base 24 % (i=0.02), n=12 y
``[RateChange(7, None, 0.30)]`` -> A=1250.00; interes de las filas 1, 6, 7 y
12: 300.00, 175.00, 187.50 y 31.25; ``total_interest = 2081.25``,
``total_paid = 17081.25``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult, RateChange
from financial_engine.strategies import get_strategy
from financial_engine.strategies.variable_rate import VariableRateStrategy


def test_reference_case_15000_24pct_12m_rate_change(make_request) -> None:
    """Caso de referencia: cambio de tasa del 30 % anual desde el periodo 7."""
    request = make_request(rate_schedule=[RateChange(7, None, Decimal("0.30"))])
    result = VariableRateStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.VARIABLE_RATE
    assert len(result.schedule) == 12
    # Amortizacion constante: A = 1250.00 en cada fila.
    assert {row.principal_component for row in result.schedule} == {Decimal("1250.00")}
    # Interes a la tasa vigente: 0.02 para k=1..6 y 0.025 para k=7..12.
    assert result.schedule[0].interest_component == Decimal("300.00")
    assert result.schedule[5].interest_component == Decimal("175.00")
    assert result.schedule[6].interest_component == Decimal("187.50")
    assert result.schedule[11].interest_component == Decimal("31.25")

    assert result.summary.total_interest == Decimal("2081.25")
    assert result.summary.total_paid == Decimal("17081.25")
    assert result.summary.effective_rate == Decimal("0.02")
    assert result.summary.periods_count == 12
    assert result.schedule[-1].balance == Decimal("0.00")


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre critico: sum(pc) == principal y balance final en cero."""
    request = make_request(rate_schedule=[RateChange(7, None, Decimal("0.30"))])
    result = VariableRateStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("15000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_gap_uses_base_rate(make_request) -> None:
    """Huecos sin cambio -> tasa base (solo rige el periodo cubierto)."""
    request = make_request(rate_schedule=[RateChange(2, 2, Decimal("0.12"))])
    result = VariableRateStrategy().compute(request)

    # Balance previo fila 2 = 15000 - 1250 = 13750; tasa 0.12/12 = 0.01.
    assert result.schedule[0].interest_component == Decimal("300.00")
    assert result.schedule[1].interest_component == Decimal("137.50")
    assert result.schedule[2].interest_component == Decimal("250.00")
    assert result.schedule[0].extra_data == {"annual_rate": "0.24"}
    assert result.schedule[1].extra_data == {"annual_rate": "0.12"}
    assert result.schedule[2].extra_data == {"annual_rate": "0.24"}


def test_period_to_greater_than_periods_is_clamped(make_request) -> None:
    """period_to > periods se clampea a periods (rige hasta el final)."""
    request = make_request(rate_schedule=[RateChange(10, 20, Decimal("0.30"))])
    result = VariableRateStrategy().compute(request)

    # Filas 10..12 a 0.025 sobre balances 3750, 2500 y 1250.
    assert result.schedule[9].interest_component == Decimal("93.75")
    assert result.schedule[10].interest_component == Decimal("62.50")
    assert result.schedule[11].interest_component == Decimal("31.25")
    # Fila 9 todavia a la tasa base (balance previo 5000 * 0.02).
    assert result.schedule[8].interest_component == Decimal("100.00")


def test_zero_rate_in_a_tramo(make_request) -> None:
    """Tasa 0 en un tramo: sin interes en ese rango."""
    request = make_request(rate_schedule=[RateChange(7, None, Decimal("0.00"))])
    result = VariableRateStrategy().compute(request)

    assert result.schedule[5].interest_component == Decimal("175.00")
    assert result.schedule[6].interest_component == Decimal("0.00")
    assert result.schedule[11].interest_component == Decimal("0.00")


def test_overlapping_ranges_raise(make_request) -> None:
    """Rangos solapados lanzan InvalidParametersError."""
    request = make_request(
        rate_schedule=[
            RateChange(3, 8, Decimal("0.30")),
            RateChange(6, 10, Decimal("0.24")),
        ]
    )
    with pytest.raises(InvalidParametersError):
        VariableRateStrategy().compute(request)


def test_non_overlapping_ranges_inverse_order(make_request) -> None:
    """2 cambios no solapados en orden inverso no alzan solape falso.

    El segundo rango ([1, 2]) empieza ANTES que el primero ([5, 6]) en la
    lista: en la comprobacion de solape ``a_to < b_from`` es falso pero
    ``b_to < a_from`` es verdadero (6 < 1 falso, 2 < 5 verdadero), por lo
    que NO hay solape y cada tasa rige solo en su rango. Cubre la rama
    ``191->188`` (ruta de no solape) de ``_normalize_schedule``.
    """
    request = make_request(
        rate_schedule=[
            RateChange(5, 6, Decimal("0.30")),
            RateChange(1, 2, Decimal("0.12")),
        ]
    )
    result = VariableRateStrategy().compute(request)

    # Tasa vigente por periodo: 0.12 en 1-2, base 0.24 en 3-4 y 7-12,
    # 0.30 en 5-6.
    assert [row.extra_data["annual_rate"] for row in result.schedule] == [
        "0.12",
        "0.12",
        "0.24",
        "0.24",
        "0.30",
        "0.30",
        "0.24",
        "0.24",
        "0.24",
        "0.24",
        "0.24",
        "0.24",
    ]
    # Interes sobre saldo insoluto a la tasa vigente: k=1 -> 15000*0.01,
    # k=2 -> 13750*0.01, k=5 -> 10000*0.025, k=6 -> 8750*0.025.
    assert result.schedule[0].interest_component == Decimal("150.00")
    assert result.schedule[1].interest_component == Decimal("137.50")
    assert result.schedule[4].interest_component == Decimal("250.00")
    assert result.schedule[5].interest_component == Decimal("218.75")
    # Cuadre y saldo final en cero.
    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("15000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_period_from_out_of_range_raises(make_request) -> None:
    """period_from fuera de [1, periods] lanza InvalidParametersError."""
    for bad in (0, 13):
        request = make_request(rate_schedule=[RateChange(bad, None, Decimal("0.30"))])
        with pytest.raises(InvalidParametersError):
            VariableRateStrategy().compute(request)


def test_period_to_less_than_from_raises(make_request) -> None:
    """period_to < period_from lanza InvalidParametersError."""
    request = make_request(rate_schedule=[RateChange(5, 2, Decimal("0.30"))])
    with pytest.raises(InvalidParametersError):
        VariableRateStrategy().compute(request)


def test_rate_out_of_range_in_schedule_raises(make_request) -> None:
    """Tasa del calendario fuera de [0, 1] lanza RateOutOfRangeError."""
    request = make_request(rate_schedule=[RateChange(1, 2, Decimal("1.50"))])
    with pytest.raises(RateOutOfRangeError):
        VariableRateStrategy().compute(request)


def test_base_rate_out_of_range_raises(make_request) -> None:
    """Tasa base fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        VariableRateStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_empty_schedule_equals_base_rate(make_request) -> None:
    """rate_schedule None o vacio equivale a tasa base constante."""
    without = VariableRateStrategy().compute(make_request(rate_schedule=None))
    with_empty = VariableRateStrategy().compute(make_request(rate_schedule=[]))
    assert without.to_dict() == with_empty.to_dict()
    assert without.schedule[0].interest_component == Decimal("300.00")


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = VariableRateStrategy().compute(
        make_request(
            principal=Decimal("0.00"),
            rate_schedule=[RateChange(7, None, Decimal("0.30"))],
        )
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(rate_schedule=[RateChange(7, None, Decimal("0.30"))])
    first = VariableRateStrategy().compute(request)
    second = VariableRateStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = VariableRateStrategy().compute(
        make_request(rate_schedule=[RateChange(7, None, Decimal("0.30"))])
    )

    data = result.to_dict()
    assert data["mode"] == "VARIABLE_RATE"
    assert data["summary"]["total_interest"] == "2081.25"
    assert data["metadata"]["rate_schedule"] == [
        {"period_from": 7, "period_to": None, "annual_rate": "0.30"}
    ]
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_rate_schedule(make_request) -> None:
    """metadata expone el rate_schedule serializado."""
    result = VariableRateStrategy().compute(
        make_request(rate_schedule=[RateChange(7, None, Decimal("0.30"))])
    )

    assert result.metadata["rate_schedule"] == [
        {"period_from": 7, "period_to": None, "annual_rate": "0.30"}
    ]


def test_get_strategy_returns_variable_rate() -> None:
    """get_strategy(VARIABLE_RATE) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.VARIABLE_RATE)
    assert isinstance(strategy, VariableRateStrategy)
