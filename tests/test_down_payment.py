"""Tests de la modalidad 6: con enganche/anticipo (DOWN_PAYMENT_ADJUSTED).

Decision de modelado documentada: el enganche se paga fuera de la tabla; el
motor amortiza con el sistema frances el capital efectivo
``principal' = principal - down_payment`` y lo expone en ``metadata``.

Caso numerico validado a mano: principal 15 000, enganche 3 000, 24 %
anual, 12 meses -> capital efectivo 12 000, cuota fija 1 134.72 (la cuota
exacta es 1 134.7151..., que redondea a 1 134.72; el escalado lineal
``1418.39 * 0.8 = 1 134.71`` es incorrecto por doble redondeo), interes del
periodo 1 = 240.00, capital del periodo 1 = 894.72 y saldo 11 105.28;
``total_interest = 12 * 1134.72 - 12000 = 1 616.64``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.down_payment import DownPaymentStrategy


def test_reference_case_15000_dp_3000_24pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=15000, dp=3000, 24 % anual, 12 meses."""
    request = make_request(down_payment=Decimal("3000.00"))
    result = DownPaymentStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.DOWN_PAYMENT_ADJUSTED
    assert len(result.schedule) == 12

    first, last = result.schedule[0], result.schedule[-1]
    assert first.payment == Decimal("1134.72")
    assert first.principal_component == Decimal("894.72")
    assert first.interest_component == Decimal("240.00")
    assert first.balance == Decimal("11105.28")

    assert last.payment == Decimal("1134.72")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("1616.64")
    assert result.summary.total_paid == Decimal("13616.64")
    assert result.summary.effective_rate == Decimal("0.02")
    assert result.summary.periods_count == 12


def test_all_payments_are_fixed_cuota(make_request) -> None:
    """Todas las cuotas son la cuota fija francesa sobre el capital efectivo."""
    result = DownPaymentStrategy().compute(make_request(down_payment=Decimal("3000.00")))

    assert {row.payment for row in result.schedule} == {Decimal("1134.72")}


def test_quadre_against_effective_principal(make_request) -> None:
    """Cuadre critico: suma de capital == principal - down_payment."""
    request = make_request(down_payment=Decimal("3000.00"))
    result = DownPaymentStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("12000.00")
    assert sum_principal == Decimal("15000.00") - Decimal("3000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    # total_interest == n * cuota - principal_effective.
    assert result.summary.total_interest == (12 * Decimal("1134.72") - Decimal("12000.00"))
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_down_payment_none_equals_zero(make_request) -> None:
    """down_payment == None equivale a 0: cuota francesa sobre el principal."""
    result = DownPaymentStrategy().compute(make_request())

    assert result.schedule[0].payment == Decimal("1418.39")
    assert sum(row.principal_component for row in result.schedule) == Decimal("15000.00")
    assert result.metadata["down_payment"] == "0.00"


def test_down_payment_equals_principal_empty_schedule(make_request) -> None:
    """Enganche del 100 %: no queda capital a amortizar (calendario vacio)."""
    request = make_request(
        principal=Decimal("10000.00"),
        down_payment=Decimal("10000.00"),
    )
    result = DownPaymentStrategy().compute(request)

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")
    assert result.summary.total_interest == Decimal("0.00")
    assert result.metadata["principal_effective"] == "0.00"


def test_down_payment_greater_than_principal_raises(make_request) -> None:
    """Enganche mayor que el principal lanza InvalidParametersError."""
    request = make_request(
        principal=Decimal("10000.00"),
        down_payment=Decimal("10000.01"),
    )
    with pytest.raises(InvalidParametersError):
        DownPaymentStrategy().compute(request)


def test_negative_down_payment_raises(make_request) -> None:
    """Enganche negativo lanza InvalidParametersError."""
    request = make_request(down_payment=Decimal("-0.01"))
    with pytest.raises(InvalidParametersError):
        DownPaymentStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = DownPaymentStrategy().compute(
        make_request(principal=Decimal("0.00"), down_payment=Decimal("0.00"))
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1 sobre el capital efectivo."""
    request = make_request(
        principal=Decimal("1000.00"),
        down_payment=Decimal("200.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = DownPaymentStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("808.00")
    assert row.principal_component == Decimal("800.00")
    assert row.interest_component == Decimal("8.00")
    assert row.balance == Decimal("0.00")


def test_zero_rate_no_interest(make_request) -> None:
    """annual_rate == 0: cuota = principal_effective / n sin intereses."""
    request = make_request(
        principal=Decimal("12000.00"),
        down_payment=Decimal("2000.00"),
        annual_rate=Decimal("0.00"),
    )
    result = DownPaymentStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("10000.00")
    # 11 filas de 833.33 y la ultima absorbe el drift (833.37).
    assert {row.payment for row in result.schedule} == {
        Decimal("833.33"),
        Decimal("833.37"),
    }
    assert sum(row.principal_component for row in result.schedule) == Decimal("10000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        DownPaymentStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request(down_payment=Decimal("3000.00"))
    first = DownPaymentStrategy().compute(request)
    second = DownPaymentStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    request = make_request(down_payment=Decimal("3000.00"))
    result = DownPaymentStrategy().compute(request)

    data = result.to_dict()
    assert data["mode"] == "DOWN_PAYMENT_ADJUSTED"
    assert data["summary"]["total_paid"] == "13616.64"
    assert data["metadata"]["down_payment"] == "3000.00"
    assert data["metadata"]["principal_effective"] == "12000.00"
    assert data["metadata"]["base_strategy"] == "french"
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_down_payment(make_request) -> None:
    """metadata conserva enganche, capital efectivo y estrategia base."""
    result = DownPaymentStrategy().compute(make_request(down_payment=Decimal("3000.00")))

    assert result.metadata["mode"] == "DOWN_PAYMENT_ADJUSTED"
    assert result.metadata["down_payment"] == "3000.00"
    assert result.metadata["principal_effective"] == "12000.00"
    assert result.metadata["base_strategy"] == "french"


def test_get_strategy_returns_down_payment() -> None:
    """get_strategy(DOWN_PAYMENT_ADJUSTED) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.DOWN_PAYMENT_ADJUSTED)
    assert isinstance(strategy, DownPaymentStrategy)
