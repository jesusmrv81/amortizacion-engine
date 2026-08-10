"""Tests de la modalidad 10: pagos personalizados (CUSTOM_SCHEDULE).

Modelado: el usuario define el monto de cada pago y el motor lo reparte
entre interes y capital a la tasa FIJA de la solicitud; solo se emiten filas
para los periodos listados. El ultimo pago cuadra el residual via
reconciliacion.

Caso numerico validado a mano: P=10000, 12 % (i=0.01) y pagos
``[(1, 1100), (6, 2100), (12, 7000)]`` -> fila 1: ic=100.00 pc=1000.00
balance=9000.00; fila 6: ic=90.00 pc=2010.00 balance=6990.00; fila 12:
ic=69.90 pc=6990.00 payment=7059.90 balance=0.00; ``total_interest=259.90``,
``total_paid=10259.90``.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationResult, CustomPayment
from financial_engine.strategies import get_strategy
from financial_engine.strategies.custom_schedule import CustomScheduleStrategy

PAYMENTS = [
    CustomPayment(period=1, amount=Decimal("1100.00")),
    CustomPayment(period=6, amount=Decimal("2100.00")),
    CustomPayment(period=12, amount=Decimal("7000.00")),
]


def test_reference_case_10000_12pct(make_request) -> None:
    """Caso de referencia: tres pagos manuales, el ultimo cuadra el residual."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=PAYMENTS,
        )
    )

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.CUSTOM_SCHEDULE
    assert len(result.schedule) == 3

    first, sixth, last = result.schedule
    assert first.period == 1
    assert first.interest_component == Decimal("100.00")
    assert first.principal_component == Decimal("1000.00")
    assert first.balance == Decimal("9000.00")

    assert sixth.period == 6
    assert sixth.interest_component == Decimal("90.00")
    assert sixth.principal_component == Decimal("2010.00")
    assert sixth.balance == Decimal("6990.00")

    assert last.period == 12
    assert last.interest_component == Decimal("69.90")
    assert last.principal_component == Decimal("6990.00")
    assert last.payment == Decimal("7059.90")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("259.90")
    assert result.summary.total_paid == Decimal("10259.90")
    assert result.summary.periods_count == 3


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre critico: sum(pc) == principal y balance final en cero."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=PAYMENTS,
        )
    )

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("10000.00")
    assert result.schedule[-1].balance == Decimal("0.00")
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_single_payment_absorbs_full_residual(make_request) -> None:
    """Un solo pago menor al principal: el residual se imputa a esa fila."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("1000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=[CustomPayment(period=1, amount=Decimal("500.00"))],
        )
    )

    assert len(result.schedule) == 1
    row = result.schedule[0]
    assert row.interest_component == Decimal("10.00")
    assert row.principal_component == Decimal("1000.00")
    assert row.payment == Decimal("1010.00")
    assert row.balance == Decimal("0.00")
    assert sum(r.principal_component for r in result.schedule) == Decimal("1000.00")


def test_payments_processed_in_period_order(make_request) -> None:
    """Pagos desordenados: el calendario se ordena por periodo."""
    shuffled = [
        CustomPayment(period=12, amount=Decimal("7000.00")),
        CustomPayment(period=1, amount=Decimal("1100.00")),
        CustomPayment(period=6, amount=Decimal("2100.00")),
    ]
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=shuffled,
        )
    )

    assert [row.period for row in result.schedule] == [1, 6, 12]
    assert result.summary.total_interest == Decimal("259.90")


def test_payment_less_than_interest_raises(make_request) -> None:
    """Pago que no cubre el interes del periodo lanza InvalidParametersError."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        custom_payments=[CustomPayment(period=1, amount=Decimal("50.00"))],
    )
    with pytest.raises(InvalidParametersError):
        CustomScheduleStrategy().compute(request)


def test_overpayment_before_end_raises(make_request) -> None:
    """Pago NO final que supera el saldo restante lanza error (sobrepago)."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        custom_payments=[
            CustomPayment(period=1, amount=Decimal("11000.00")),
            CustomPayment(period=2, amount=Decimal("1000.00")),
        ],
    )
    with pytest.raises(InvalidParametersError):
        CustomScheduleStrategy().compute(request)


def test_duplicate_period_raises(make_request) -> None:
    """Periodo duplicado lanza InvalidParametersError."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        custom_payments=[
            CustomPayment(period=1, amount=Decimal("500.00")),
            CustomPayment(period=1, amount=Decimal("600.00")),
        ],
    )
    with pytest.raises(InvalidParametersError):
        CustomScheduleStrategy().compute(request)


def test_period_out_of_range_raises(make_request) -> None:
    """Periodo fuera de [1, periods] lanza InvalidParametersError."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        custom_payments=[CustomPayment(period=13, amount=Decimal("500.00"))],
    )
    with pytest.raises(InvalidParametersError):
        CustomScheduleStrategy().compute(request)


def test_non_positive_amount_raises(make_request) -> None:
    """Monto no positivo lanza InvalidParametersError."""
    for bad in (Decimal("0.00"), Decimal("-1.00")):
        request = make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=[CustomPayment(period=1, amount=bad)],
        )
        with pytest.raises(InvalidParametersError):
            CustomScheduleStrategy().compute(request)


def test_empty_payments_raise(make_request) -> None:
    """custom_payments None o vacio lanza InvalidParametersError."""
    for payments in (None, []):
        request = make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=payments,
        )
        with pytest.raises(InvalidParametersError):
            CustomScheduleStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("0.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=[CustomPayment(period=1, amount=Decimal("500.00"))],
        )
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(
        principal=Decimal("10000.00"),
        annual_rate=Decimal("0.12"),
        custom_payments=PAYMENTS,
    )
    first = CustomScheduleStrategy().compute(request)
    second = CustomScheduleStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=PAYMENTS,
        )
    )

    data = result.to_dict()
    assert data["mode"] == "CUSTOM_SCHEDULE"
    assert data["schedule"][-1]["payment"] == "7059.90"
    assert data["metadata"]["custom_payments"] == [
        {"period": 1, "amount": "1100.00"},
        {"period": 6, "amount": "2100.00"},
        {"period": 12, "amount": "7000.00"},
    ]
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_custom_payments(make_request) -> None:
    """metadata expone los pagos personalizados serializados."""
    result = CustomScheduleStrategy().compute(
        make_request(
            principal=Decimal("10000.00"),
            annual_rate=Decimal("0.12"),
            custom_payments=PAYMENTS,
        )
    )

    assert result.metadata["custom_payments"][2] == {"period": 12, "amount": "7000.00"}


def test_get_strategy_returns_custom_schedule() -> None:
    """get_strategy(CUSTOM_SCHEDULE) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.CUSTOM_SCHEDULE)
    assert isinstance(strategy, CustomScheduleStrategy)
