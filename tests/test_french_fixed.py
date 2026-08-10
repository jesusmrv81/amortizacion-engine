"""Tests de la modalidad 3: sistema frances (cuota fija).

Caso numerico validado a mano: principal 15 000, 24 % anual, 12 meses ->
cuota fija 1 418.39, interes del periodo 1 = 300.00, capital del periodo 1
= 1 118.39 y saldo 13 881.61. Verificacion independiente con la formula:
``cuota = P * i * (1+i)^n / ((1+i)^n - 1)`` = 1 418.3939... -> 1 418.39;
``total_interest = 12 * 1 418.39 - 15 000 = 2 020.68``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.french_fixed import FrenchFixedPaymentStrategy


def test_reference_case_15000_24pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=15000, 24 % anual, 12 meses."""
    request = make_request()
    result = FrenchFixedPaymentStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.FRENCH_FIXED_PAYMENT
    assert len(result.schedule) == 12

    first, last = result.schedule[0], result.schedule[-1]
    assert first.payment == Decimal("1418.39")
    assert first.principal_component == Decimal("1118.39")
    assert first.interest_component == Decimal("300.00")
    assert first.balance == Decimal("13881.61")

    assert last.payment == Decimal("1418.39")
    assert last.principal_component == Decimal("1390.64")
    assert last.interest_component == Decimal("27.75")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("2020.68")
    assert result.summary.total_paid == Decimal("17020.68")
    assert result.summary.effective_rate == Decimal("0.02")
    assert result.summary.periods_count == 12


def test_all_payments_are_fixed_cuota(make_request) -> None:
    """La cuota es identica en las 12 filas (cuota fija)."""
    result = FrenchFixedPaymentStrategy().compute(make_request())

    assert {row.payment for row in result.schedule} == {Decimal("1418.39")}


def test_amortization_grows_and_interest_decreases(make_request) -> None:
    """Amortizacion creciente e interes decreciente (sistema frances)."""
    result = FrenchFixedPaymentStrategy().compute(make_request())

    principal_components = [row.principal_component for row in result.schedule]
    interest_components = [row.interest_component for row in result.schedule]
    assert principal_components == sorted(principal_components)
    assert principal_components[0] < principal_components[-1]
    assert interest_components == sorted(interest_components, reverse=True)
    assert interest_components[0] > interest_components[-1]


def test_quadre_principal_and_zero_balance(make_request) -> None:
    """Cuadre critico: suma de capital == principal y saldo final en cero."""
    result = FrenchFixedPaymentStrategy().compute(make_request())

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("15000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    # total_interest == n * cuota - principal (sin drift de centavos).
    assert result.summary.total_interest == (12 * Decimal("1418.39") - Decimal("15000.00"))
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = FrenchFixedPaymentStrategy().compute(make_request(principal=Decimal("0.00")))

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1: una sola cuota de principal mas interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = FrenchFixedPaymentStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("1010.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.interest_component == Decimal("10.00")
    assert row.balance == Decimal("0.00")


def test_zero_rate_ramas_evita_cero_cero(make_request) -> None:
    """annual_rate == 0: cuota = P/n sin intereses (rama i == 0)."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.00"),
    )
    result = FrenchFixedPaymentStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1200.00")
    assert {row.payment for row in result.schedule} == {Decimal("100.00")}
    assert {row.interest_component for row in result.schedule} == {Decimal("0.00")}
    assert result.schedule[-1].balance == Decimal("0.00")


def test_zero_rate_with_cent_fraction_drift(make_request) -> None:
    """P/n con fraccion de centavo: 1000/3 con tasa 0 %, drift absorbido."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        periods=3,
    )
    result = FrenchFixedPaymentStrategy().compute(request)

    assert sum(row.principal_component for row in result.schedule) == Decimal("1000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        FrenchFixedPaymentStrategy().compute(make_request(annual_rate=Decimal("-0.01")))
    with pytest.raises(RateOutOfRangeError):
        FrenchFixedPaymentStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request()
    first = FrenchFixedPaymentStrategy().compute(request)
    second = FrenchFixedPaymentStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = FrenchFixedPaymentStrategy().compute(make_request())

    data = result.to_dict()
    assert data["mode"] == "FRENCH_FIXED_PAYMENT"
    assert data["summary"]["total_paid"] == "17020.68"
    assert data["schedule"][0]["payment"] == "1418.39"
    assert json.loads(result.to_json()) == data


def test_get_strategy_returns_french() -> None:
    """get_strategy(FRENCH_FIXED_PAYMENT) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.FRENCH_FIXED_PAYMENT)
    assert isinstance(strategy, FrenchFixedPaymentStrategy)
