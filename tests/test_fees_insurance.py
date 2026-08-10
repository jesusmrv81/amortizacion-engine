"""Tests de la modalidad 12: cargos adicionales (FEES_AND_INSURANCE).

Modelado: base = sistema frances sobre ``principal``; los cargos de ``fees``
se suman aparte en ``fees_component`` sin alterar capital e interes. Cargo
fijo (``amount``) o porcentual anual sobre saldo insoluto (``rate``).

Casos de referencia (P=15000, i=0.02, n=12, cuota 1418.39):
- fee fija ``[Fee("admin", amount=50.00)]`` -> payment 1468.39 por fila;
  total_fees=600.00; total_paid=17620.68.
- fee % ``[Fee("seguro", rate=0.02)]`` -> fees 25.00, 15.30 y 2.32 en las
  filas 1, 6 y 12; total_fees=168.40; total_paid=17189.08.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult, Fee
from financial_engine.strategies import get_strategy
from financial_engine.strategies.fees_insurance import FeesAndInsuranceStrategy


def test_reference_case_fixed_fee(make_request) -> None:
    """Fee fija de 50.00 mensual: payment 1468.39 en todas las filas."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="admin", amount=Decimal("50.00"))])
    )

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.FEES_AND_INSURANCE
    assert len(result.schedule) == 12
    for row in result.schedule:
        assert row.fees_component == Decimal("50.00")
        assert row.payment == Decimal("1468.39")

    assert result.summary.total_fees == Decimal("600.00")
    assert result.summary.total_paid == Decimal("17620.68")
    assert result.summary.total_interest == Decimal("2020.68")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_reference_case_percentage_fee(make_request) -> None:
    """Fee porcentual anual 2 % sobre saldo insoluto."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="seguro", rate=Decimal("0.02"))])
    )

    assert result.schedule[0].fees_component == Decimal("25.00")
    assert result.schedule[5].fees_component == Decimal("15.30")
    assert result.schedule[11].fees_component == Decimal("2.32")
    # La cuota francesa base no cambia: fees_component se suma aparte.
    assert result.schedule[0].principal_component == Decimal("1118.39")
    assert result.schedule[0].interest_component == Decimal("300.00")
    assert result.schedule[0].payment == Decimal("1443.39")

    assert result.summary.total_fees == Decimal("168.40")
    assert result.summary.total_paid == Decimal("17189.08")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre critico: sum(pc) == principal, balance final cero y filas con fee."""
    for fee in (Fee(name="admin", amount=Decimal("50.00")),):
        result = FeesAndInsuranceStrategy().compute(make_request(fees=[fee]))

        sum_principal = sum(row.principal_component for row in result.schedule)
        assert sum_principal == Decimal("15000.00")
        assert result.schedule[-1].balance == Decimal("0.00")
        assert result.summary.total_fees == sum(row.fees_component for row in result.schedule)
        for row in result.schedule:
            assert row.payment == (
                row.principal_component
                + row.interest_component
                + row.fees_component
                + row.extra_payment
            )


def test_cuota_unchanged_by_fees(make_request) -> None:
    """Los cargos no alteran capital ni interes del frances base."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="seguro", rate=Decimal("0.02"))])
    )

    assert result.schedule[0].principal_component == Decimal("1118.39")
    assert result.schedule[0].interest_component == Decimal("300.00")
    assert result.schedule[-1].principal_component == Decimal("1390.64")
    assert result.schedule[-1].interest_component == Decimal("27.75")


def test_one_time_fee_charged_once_in_period_one(make_request) -> None:
    """Cargo one_time se cobra una sola vez en el periodo 1."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="apertura", amount=Decimal("100.00"), periodicity="one_time")])
    )

    charged = [
        (row.period, row.fees_component) for row in result.schedule if row.fees_component != 0
    ]
    assert charged == [(1, Decimal("100.00"))]
    assert result.summary.total_fees == Decimal("100.00")


def test_annual_fee_on_monthly_credit_charged_in_period_one(make_request) -> None:
    """Cargo anual en credito mensual: step=12 -> solo periodo 1."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="anual", amount=Decimal("120.00"), periodicity="annual")])
    )

    charged = [
        (row.period, row.fees_component) for row in result.schedule if row.fees_component != 0
    ]
    assert charged == [(1, Decimal("120.00"))]
    assert result.summary.total_fees == Decimal("120.00")


def test_biweekly_fee_on_monthly_credit_raises(make_request) -> None:
    """Periodicidad de cargo mas fina que la del credito -> error."""
    request = make_request(fees=[Fee(name="b", amount=Decimal("10.00"), periodicity="biweekly")])
    with pytest.raises(InvalidParametersError):
        FeesAndInsuranceStrategy().compute(request)


def test_monthly_fee_on_annual_credit_raises(make_request) -> None:
    """Cargo mensual en credito anual no divide -> error."""
    request = make_request(
        periodicity="annual",
        fees=[Fee(name="m", amount=Decimal("10.00"), periodicity="monthly")],
    )
    with pytest.raises(InvalidParametersError):
        FeesAndInsuranceStrategy().compute(request)


def test_empty_fees_raise(make_request) -> None:
    """fees None o vacio lanza InvalidParametersError."""
    for fees in (None, []):
        request = make_request(fees=fees)  # type: ignore[arg-type]
        with pytest.raises(InvalidParametersError):
            FeesAndInsuranceStrategy().compute(request)


def test_fee_with_both_amount_and_rate_raises(make_request) -> None:
    """Fee con amount y rate a la vez lanza InvalidParametersError."""
    request = make_request(fees=[Fee(name="x", amount=Decimal("10.00"), rate=Decimal("0.02"))])
    with pytest.raises(InvalidParametersError):
        FeesAndInsuranceStrategy().compute(request)


def test_fee_without_amount_nor_rate_raises(make_request) -> None:
    """Fee sin amount ni rate lanza InvalidParametersError."""
    request = make_request(fees=[Fee(name="x")])
    with pytest.raises(InvalidParametersError):
        FeesAndInsuranceStrategy().compute(request)


def test_fee_non_positive_amount_raises(make_request) -> None:
    """Fee fijo con amount <= 0 lanza InvalidParametersError."""
    for bad in (Decimal("0.00"), Decimal("-1.00")):
        request = make_request(fees=[Fee(name="x", amount=bad)])
        with pytest.raises(InvalidParametersError):
            FeesAndInsuranceStrategy().compute(request)


def test_fee_rate_out_of_range_raises(make_request) -> None:
    """Fee porcentual con rate fuera de [0, 1] lanza RateOutOfRangeError."""
    request = make_request(fees=[Fee(name="x", rate=Decimal("1.50"))])
    with pytest.raises(RateOutOfRangeError):
        FeesAndInsuranceStrategy().compute(request)


def test_unknown_fee_periodicity_raises(make_request) -> None:
    """Periodicidad de cobro desconocida lanza InvalidParametersError."""
    request = make_request(
        fees=[Fee(name="x", amount=Decimal("10.00"), periodicity="diario")]  # type: ignore[arg-type]
    )
    with pytest.raises(InvalidParametersError):
        FeesAndInsuranceStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(principal=Decimal("0.00"), fees=[Fee(name="x", amount=Decimal("10.00"))])
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(fees=[Fee(name="seguro", rate=Decimal("0.02"))])
    first = FeesAndInsuranceStrategy().compute(request)
    second = FeesAndInsuranceStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="seguro", rate=Decimal("0.02"))])
    )

    data = result.to_dict()
    assert data["mode"] == "FEES_AND_INSURANCE"
    assert data["summary"]["total_fees"] == "168.40"
    assert data["metadata"]["fees"] == [
        {"name": "seguro", "amount": None, "rate": "0.02", "periodicity": "monthly"}
    ]
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_fees(make_request) -> None:
    """metadata expone los cargos serializados."""
    result = FeesAndInsuranceStrategy().compute(
        make_request(fees=[Fee(name="admin", amount=Decimal("50.00"))])
    )

    assert result.metadata["fees"] == [
        {"name": "admin", "amount": "50.00", "rate": None, "periodicity": "monthly"}
    ]


def test_get_strategy_returns_fees_and_insurance() -> None:
    """get_strategy(FEES_AND_INSURANCE) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.FEES_AND_INSURANCE)
    assert isinstance(strategy, FeesAndInsuranceStrategy)
