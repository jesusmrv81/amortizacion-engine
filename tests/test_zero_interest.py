"""Tests de la modalidad 8: sin intereses (ZERO_INTEREST).

Modelado: la tasa anual debe ser exactamente cero y cada cuota es
``principal / periods``, todo a capital; el drift de ``principal / n``
(cuando no es divisible) lo absorbe la ultima fila via reconciliacion.

Caso numerico validado a mano: P=6000, n=12 -> cuota 500.00 por fila,
``total_interest = 0.00``, ``total_paid = 6000.00``. P=1000, n=3 ->
filas 333.33, 333.33, 333.34 (la ultima absorbe el residual de 0.01).
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.zero_interest import ZeroInterestStrategy


def test_reference_case_6000_12(make_request) -> None:
    """Caso de referencia: P=6000, n=12 -> cuota 500.00 y sin intereses."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("6000.00"), annual_rate=Decimal("0.00"))
    )

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.ZERO_INTEREST
    assert len(result.schedule) == 12
    for row in result.schedule:
        assert row.payment == Decimal("500.00")
        assert row.principal_component == Decimal("500.00")
        assert row.interest_component == Decimal("0.00")

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("6000.00")
    assert result.summary.effective_rate == Decimal("0.00")
    assert result.summary.periods_count == 12
    assert result.schedule[-1].balance == Decimal("0.00")


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre critico: sum(pc) == principal y balance final en cero."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("6000.00"), annual_rate=Decimal("0.00"))
    )

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("6000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_drift_absorbed_by_last_payment(make_request) -> None:
    """P no divisible por n: la ultima fila absorbe el drift de 0.01."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("1000.00"), annual_rate=Decimal("0.00"), periods=3)
    )

    assert [row.principal_component for row in result.schedule] == [
        Decimal("333.33"),
        Decimal("333.33"),
        Decimal("333.34"),
    ]
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("1000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1: una sola cuota igual al principal."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("1000.00"), annual_rate=Decimal("0.00"), periods=1)
    )

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("1000.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.interest_component == Decimal("0.00")
    assert row.balance == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")


def test_annual_rate_nonzero_raises(make_request) -> None:
    """annual_rate != 0 lanza InvalidParametersError (validacion agresiva)."""
    with pytest.raises(InvalidParametersError):
        ZeroInterestStrategy().compute(make_request(annual_rate=Decimal("0.24")))

    with pytest.raises(InvalidParametersError):
        ZeroInterestStrategy().compute(make_request(annual_rate=Decimal("-0.01")))


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("0.00"), annual_rate=Decimal("0.00"))
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(principal=Decimal("6000.00"), annual_rate=Decimal("0.00"))
    first = ZeroInterestStrategy().compute(request)
    second = ZeroInterestStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("6000.00"), annual_rate=Decimal("0.00"))
    )

    data = result.to_dict()
    assert data["mode"] == "ZERO_INTEREST"
    assert data["summary"]["total_paid"] == "6000.00"
    assert data["schedule"][0]["payment"] == "500.00"
    assert json.loads(result.to_json()) == data


def test_metadata_contains_inputs(make_request) -> None:
    """metadata conserva los parametros de entrada."""
    result = ZeroInterestStrategy().compute(
        make_request(principal=Decimal("6000.00"), annual_rate=Decimal("0.00"))
    )

    assert result.metadata["mode"] == "ZERO_INTEREST"
    assert result.metadata["principal"] == "6000.00"
    assert result.metadata["annual_rate"] == "0.00"
    assert result.metadata["periods"] == 12


def test_get_strategy_returns_zero_interest() -> None:
    """get_strategy(ZERO_INTEREST) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.ZERO_INTEREST)
    assert isinstance(strategy, ZeroInterestStrategy)
    assert strategy.mode is AmortizationMode.ZERO_INTEREST
