"""Tests de la modalidad 2: interes compuesto con capitalizacion periodica.

Decision de modelado documentada (zero-coupon capitalizado): las filas
intermedias no pagan nada (``payment = 0.00``); el interes se capitaliza
periodo a periodo sobre ``principal + accrued`` y viaja en ``extra_data``;
la ultima fila liquida ``principal + accrued``.

Caso numerico validado a mano: principal 1 000, 12 % anual, 12 meses ->
intereses capitalizados 10.00, 10.10, 10.20, ..., 11.16; accrued total
126.84; pago final 1 126.84. Verificacion independiente: la teoria sin
redondeo por periodo da ``1000 * 1.01^12 = 1 126.825... -> 1 126.83``; el
motor redondea a centavos en cada periodo y reporta 1 126.84 (diferencia
documentada en el modulo).
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.compound_interest import CompoundInterestStrategy


def test_reference_case_1000_12pct_12m(make_request) -> None:
    """Caso numerico de referencia: P=1000, 12 % anual, 12 meses."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = CompoundInterestStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.COMPOUND_INTEREST
    assert len(result.schedule) == 12

    # Filas intermedias: sin pago, capital insoluto constante.
    intermediate = result.schedule[0]
    assert intermediate.payment == Decimal("0.00")
    assert intermediate.principal_component == Decimal("0.00")
    assert intermediate.interest_component == Decimal("0.00")
    assert intermediate.balance == Decimal("1000.00")

    # Fila final: liquida principal + intereses capitalizados.
    final = result.schedule[-1]
    assert final.payment == Decimal("1126.84")
    assert final.principal_component == Decimal("1000.00")
    assert final.interest_component == Decimal("126.84")
    assert final.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("126.84")
    assert result.summary.total_paid == Decimal("1126.84")
    assert result.summary.periods_count == 12


def test_capitalization_grows_on_accrued(make_request) -> None:
    """El interes se capitaliza sobre principal + accrued (creciente)."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = CompoundInterestStrategy().compute(request)

    first_three = [row.extra_data["capitalized_interest"] for row in result.schedule[:3]]
    assert first_three == [Decimal("10.00"), Decimal("10.10"), Decimal("10.20")]

    last_cap = result.schedule[-1].extra_data["capitalized_interest"]
    assert last_cap == Decimal("11.16")
    assert result.schedule[-1].extra_data["accrued_interest"] == Decimal("126.84")

    # Accrued estrictamente creciente periodo a periodo.
    accruals = [row.extra_data["accrued_interest"] for row in result.schedule]
    assert accruals == sorted(accruals)
    assert len(set(accruals)) == 12


def test_quadre_principal_and_zero_balance(make_request) -> None:
    """Cuadre critico: suma de capital == principal y saldo final en cero."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = CompoundInterestStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("1000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    # El pago final cuadra: principal + total de intereses.
    assert result.schedule[-1].payment == (Decimal("1000.00") + result.summary.total_interest)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio y resumen en ceros."""
    result = CompoundInterestStrategy().compute(make_request(principal=Decimal("0.00")))

    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_single_period(make_request) -> None:
    """periods == 1: unica fila final que liquida principal mas interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
    )
    result = CompoundInterestStrategy().compute(request)

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.payment == Decimal("1010.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.interest_component == Decimal("10.00")
    assert row.balance == Decimal("0.00")


def test_zero_rate_pays_only_principal(make_request) -> None:
    """annual_rate == 0: sin capitalizacion, pago final = principal."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
    )
    result = CompoundInterestStrategy().compute(request)

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")
    assert result.schedule[-1].payment == Decimal("1000.00")
    assert result.schedule[-1].principal_component == Decimal("1000.00")
    assert all(row.extra_data["capitalized_interest"] == Decimal("0.00") for row in result.schedule)


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    with pytest.raises(RateOutOfRangeError):
        CompoundInterestStrategy().compute(make_request(annual_rate=Decimal("-0.01")))
    with pytest.raises(RateOutOfRangeError):
        CompoundInterestStrategy().compute(make_request(annual_rate=Decimal("1.01")))


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto (determinismo)."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
    )
    first = CompoundInterestStrategy().compute(request)
    second = CompoundInterestStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip_with_extra_data(make_request) -> None:
    """to_dict() / to_json() conserva extra_data (Decimal -> str)."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
    )
    result = CompoundInterestStrategy().compute(request)

    data = result.to_dict()
    assert data["mode"] == "COMPOUND_INTEREST"
    assert data["summary"]["total_interest"] == "126.84"
    assert data["schedule"][-1]["extra_data"]["accrued_interest"] == "126.84"
    assert json.loads(result.to_json()) == data
    # Roundtrip Decimal exacto desde el str serializado.
    assert Decimal(data["schedule"][-1]["payment"]) == Decimal("1126.84")


def test_get_strategy_returns_compound() -> None:
    """get_strategy(COMPOUND_INTEREST) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.COMPOUND_INTEREST)
    assert isinstance(strategy, CompoundInterestStrategy)
