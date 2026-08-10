"""Tests de la modalidad 5: sistema americano (bullet).

Caso numerico validado a mano: principal 10 000, 12 % anual, 12 meses ->
las 11 primeras cuotas pagan solo interes (100.00) sobre el principal
completo y la fila 12 liquida principal mas interes (10 100.00); total de
intereses 1 200.00 y total pagado 11 200.00. Verificacion independiente:
``12 * 100.00 = 1 200.00`` de intereses sobre 10 000 sin amortizar.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.american_bullet import AmericanBulletStrategy


def test_reference_case_10000_12pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=10000, 12 % anual, 12 meses."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = AmericanBulletStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.AMERICAN_BULLET
    assert len(result.schedule) == 12

    # Filas 1..11: solo interes, principal intacto.
    for row in result.schedule[:11]:
        assert row.payment == Decimal("100.00")
        assert row.principal_component == Decimal("0.00")
        assert row.interest_component == Decimal("100.00")
        assert row.balance == Decimal("10000.00")

    # Fila 12: liquidacion de principal + interes.
    final = result.schedule[-1]
    assert final.payment == Decimal("10100.00")
    assert final.principal_component == Decimal("10000.00")
    assert final.interest_component == Decimal("100.00")
    assert final.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("1200.00")
    assert result.summary.total_paid == Decimal("11200.00")
    assert result.summary.periods_count == 12


def test_quadre_principal_and_zero_balance(make_request) -> None:
    """Cuadre critico: suma de capital == principal y saldo final en cero."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = AmericanBulletStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("10000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    assert result.summary.total_interest == 12 * Decimal("100.00")
    assert result.schedule[-1].payment == Decimal("10000.00") + Decimal("100.00")


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = AmericanBulletStrategy().compute(make_request(principal=Decimal("0.00")))

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1: unica fila que liquida principal mas interes."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = AmericanBulletStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("10100.00")
    assert row.principal_component == Decimal("10000.00")
    assert row.interest_component == Decimal("100.00")
    assert row.balance == Decimal("0.00")


def test_zero_rate_pays_only_principal_at_end(make_request) -> None:
    """annual_rate == 0: filas intermedias en cero y pago final = principal."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.00"),
    )
    result = AmericanBulletStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("10000.00")
    for row in result.schedule[:11]:
        assert row.payment == Decimal("0.00")
        assert row.interest_component == Decimal("0.00")
    assert result.schedule[-1].payment == Decimal("10000.00")
    assert result.schedule[-1].principal_component == Decimal("10000.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        AmericanBulletStrategy().compute(make_request(annual_rate=Decimal("-0.01")))
    with pytest.raises(RateOutOfRangeError):
        AmericanBulletStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
    )
    first = AmericanBulletStrategy().compute(request)
    second = AmericanBulletStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = AmericanBulletStrategy().compute(request)

    data = result.to_dict()
    assert data["mode"] == "AMERICAN_BULLET"
    assert data["summary"]["total_paid"] == "11200.00"
    assert data["schedule"][0]["payment"] == "100.00"
    assert data["schedule"][-1]["payment"] == "10100.00"
    assert json.loads(result.to_json()) == data


def test_get_strategy_returns_american_bullet() -> None:
    """get_strategy(AMERICAN_BULLET) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.AMERICAN_BULLET)
    assert isinstance(strategy, AmericanBulletStrategy)
