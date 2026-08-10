"""Tests de la modalidad 1: interes simple sobre saldo insoluto.

Caso numerico validado a mano: principal 1 200, 12 % anual, 12 meses ->
amortizacion constante A = 100.00, interes de 12.00 (periodo 1) a 1.00
(periodo 12), total de intereses 78.00 y total pagado 1 278.00
(1200 + 78). Verificado de forma independiente:
``sum(ic) = 0.01 * sum(saldo_{k-1}) = 0.01 * (12+11+...+1) * 100 = 78``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.simple_interest import SimpleInterestStrategy


def test_reference_case_1200_12pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=1200, 12 % anual, 12 meses."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.12"),
    )
    result = SimpleInterestStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.SIMPLE_INTEREST
    assert len(result.schedule) == 12

    first, last = result.schedule[0], result.schedule[-1]
    assert first.payment == Decimal("112.00")
    assert first.principal_component == Decimal("100.00")
    assert first.interest_component == Decimal("12.00")
    assert first.balance == Decimal("1100.00")

    assert last.payment == Decimal("101.00")
    assert last.principal_component == Decimal("100.00")
    assert last.interest_component == Decimal("1.00")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("78.00")
    assert result.summary.total_paid == Decimal("1278.00")
    assert result.summary.total_fees == Decimal("0.00")
    assert result.summary.effective_rate == Decimal("0.01")
    assert result.summary.periods_count == 12


def test_quadre_principal_and_zero_balance(make_request) -> None:
    """Cuadre critico: suma de capital == principal y saldo final en cero."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.12"),
    )
    result = SimpleInterestStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("1200.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    # Invariante por fila: payment == pc + ic + fees + extra.
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    request = make_request(principal=Decimal("0.00"))
    result = SimpleInterestStrategy().compute(request)

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")
    assert result.summary.total_interest == Decimal("0.00")


def test_single_period_pays_principal_plus_interest(make_request) -> None:
    """periods == 1: una sola fila que liquida capital mas interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = SimpleInterestStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("1010.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.interest_component == Decimal("10.00")
    assert row.balance == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1010.00")
    assert result.summary.total_interest == Decimal("10.00")


def test_zero_rate_no_interest(make_request) -> None:
    """annual_rate == 0: todo el pago va a capital, sin intereses."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.00"),
    )
    result = SimpleInterestStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1200.00")
    for row in result.schedule:
        assert row.interest_component == Decimal("0.00")
        assert row.payment == row.principal_component


def test_drift_of_centavo_absorbed_by_last_payment(make_request) -> None:
    """P/n con fraccion de centavo (1000/3): el drift lo absorbe la ultima fila."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        periods=3,
    )
    result = SimpleInterestStrategy().compute(request)

    payments = [row.principal_component for row in result.schedule]
    assert payments == [
        Decimal("333.33"),
        Decimal("333.33"),
        Decimal("333.34"),
    ]
    assert sum(payments) == Decimal("1000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        SimpleInterestStrategy().compute(make_request(annual_rate=Decimal("-0.01")))
    with pytest.raises(RateOutOfRangeError):
        SimpleInterestStrategy().compute(make_request(annual_rate=Decimal("1.01")))
    # Tasa == 1 es valida (100 % anual).
    result = SimpleInterestStrategy().compute(
        make_request(
            principal=Decimal("1200.00"),
            annual_rate=Decimal("1.00"),
        )
    )
    assert result.schedule[-1].balance == Decimal("0.00")


def test_invalid_periodicity_raises(make_request) -> None:
    """Periodicidad desconocida lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError):
        SimpleInterestStrategy().compute(make_request(periodicity="quincenal"))  # type: ignore[arg-type]


def test_invalid_rounding_mode_raises(make_request) -> None:
    """Modo de redondeo desconocido lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError):
        SimpleInterestStrategy().compute(make_request(rounding="ROUND_A_MEDIA"))


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.12"),
    )
    first = SimpleInterestStrategy().compute(request)
    second = SimpleInterestStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.12"),
    )
    result = SimpleInterestStrategy().compute(request)

    data = result.to_dict()
    assert data["mode"] == "SIMPLE_INTEREST"
    assert data["summary"]["total_interest"] == "78.00"
    assert data["schedule"][0]["date"] == "2026-09-09"
    assert data["schedule"][0]["interest_component"] == "12.00"
    assert json.loads(result.to_json()) == data


def test_metadata_contains_input_parameters(make_request) -> None:
    """metadata conserva los parametros originales de entrada."""
    request = make_request(
        principal=Decimal("1200.00"),
        annual_rate=Decimal("0.12"),
    )
    result = SimpleInterestStrategy().compute(request)

    assert result.metadata["mode"] == "SIMPLE_INTEREST"
    assert result.metadata["principal"] == "1200.00"
    assert result.metadata["annual_rate"] == "0.12"
    assert result.metadata["periods"] == 12
    assert result.metadata["periodicity"] == "monthly"
    assert result.metadata["start_date"] == "2026-08-09"
    assert result.metadata["rounding"] == "ROUND_HALF_UP"


def test_get_strategy_returns_simple_interest() -> None:
    """get_strategy(SIMPLE_INTEREST) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.SIMPLE_INTEREST)
    assert isinstance(strategy, SimpleInterestStrategy)
    assert strategy.mode is AmortizationMode.SIMPLE_INTEREST
