"""Tests de la modalidad 4: sistema aleman (amortizacion de capital constante).

Caso numerico validado a mano: principal 15 000, 24 % anual, 12 meses ->
amortizacion A = 1 250.00, interes del periodo 1 = 300.00 y del periodo 12
= 25.00, total de intereses 1 950.00 y total pagado 16 950.00. Verificacion
independiente: ``sum(ic) = 0.02 * sum(saldo_{k-1})`` con saldos que van de
15 000 a 1 250 en pasos de 1 250: ``0.02 * 97 500 = 1 950``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.german_constant import GermanConstantAmortizationStrategy


def test_reference_case_15000_24pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=15000, 24 % anual, 12 meses."""
    request = make_request()
    result = GermanConstantAmortizationStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.GERMAN_CONSTANT_AMORTIZATION
    assert len(result.schedule) == 12

    first, last = result.schedule[0], result.schedule[-1]
    assert first.payment == Decimal("1550.00")
    assert first.principal_component == Decimal("1250.00")
    assert first.interest_component == Decimal("300.00")
    assert first.balance == Decimal("13750.00")

    assert last.payment == Decimal("1275.00")
    assert last.principal_component == Decimal("1250.00")
    assert last.interest_component == Decimal("25.00")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("1950.00")
    assert result.summary.total_paid == Decimal("16950.00")
    assert result.summary.periods_count == 12


def test_amortization_constant_in_all_rows(make_request) -> None:
    """La amortizacion de capital es constante en todas las filas."""
    request = make_request()
    result = GermanConstantAmortizationStrategy().compute(request)

    assert {row.principal_component for row in result.schedule} == {Decimal("1250.00")}


def test_quadre_principal_and_zero_balance(make_request) -> None:
    """Cuadre critico: suma de capital == principal y saldo final en cero."""
    request = make_request()
    result = GermanConstantAmortizationStrategy().compute(request)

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


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = GermanConstantAmortizationStrategy().compute(make_request(principal=Decimal("0.00")))

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1: una sola fila con capital completo mas interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = GermanConstantAmortizationStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("1010.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.interest_component == Decimal("10.00")
    assert row.balance == Decimal("0.00")


def test_zero_rate_no_interest(make_request) -> None:
    """annual_rate == 0: cada cuota es solo capital (A = P/n)."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.00"),
    )
    result = GermanConstantAmortizationStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1200.00")
    assert {row.interest_component for row in result.schedule} == {Decimal("0.00")}
    assert result.schedule[0].payment == Decimal("100.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        GermanConstantAmortizationStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_invalid_periodicity_raises(make_request) -> None:
    """Periodicidad desconocida lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError):
        GermanConstantAmortizationStrategy().compute(make_request(periodicity="quincenal"))  # type: ignore[arg-type]


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request()
    first = GermanConstantAmortizationStrategy().compute(request)
    second = GermanConstantAmortizationStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = GermanConstantAmortizationStrategy().compute(make_request())

    data = result.to_dict()
    assert data["mode"] == "GERMAN_CONSTANT_AMORTIZATION"
    assert data["summary"]["total_interest"] == "1950.00"
    assert json.loads(result.to_json()) == data


def test_metadata_marks_german_system(make_request) -> None:
    """metadata identifica el sistema de amortizacion aleman."""
    result = GermanConstantAmortizationStrategy().compute(make_request())

    assert result.metadata["amortization_system"] == "german"
    assert result.metadata["mode"] == "GERMAN_CONSTANT_AMORTIZATION"


def test_get_strategy_returns_german() -> None:
    """get_strategy(GERMAN_CONSTANT_AMORTIZATION) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.GERMAN_CONSTANT_AMORTIZATION)
    assert isinstance(strategy, GermanConstantAmortizationStrategy)
