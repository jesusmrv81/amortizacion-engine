"""Smoke tests del hito ``package-structure``.

Verifican el contrato de datos base (models/exceptions/rounding) y la
estructura empaquetable. La suite completa por modalidad llega en el hito
``tests``; esto es la semilla.
"""

import json
from dataclasses import fields
from datetime import date
from decimal import Decimal

import pytest

from financial_engine import __version__
from financial_engine.exceptions import (
    FinancialEngineError,
    InvalidParametersError,
    NegativePrincipalError,
    RateOutOfRangeError,
    ScheduleMismatchError,
)
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    AmortizationSummary,
    PaymentRow,
)
from financial_engine.rounding import get_rounding_mode, money, reconcile_last_payment

# --------------------------------------------------------------------------- #
# Estructura del paquete
# --------------------------------------------------------------------------- #


def test_version() -> None:
    assert __version__ == "0.1.0"


def test_amortization_mode_has_exactly_13_members() -> None:
    expected = [
        "SIMPLE_INTEREST",
        "COMPOUND_INTEREST",
        "FRENCH_FIXED_PAYMENT",
        "GERMAN_CONSTANT_AMORTIZATION",
        "AMERICAN_BULLET",
        "DOWN_PAYMENT_ADJUSTED",
        "EXTRA_PAYMENTS",
        "ZERO_INTEREST",
        "VARIABLE_RATE",
        "CUSTOM_SCHEDULE",
        "GRACE_PERIOD_DEFERRED",
        "FEES_AND_INSURANCE",
        "INDEXED_INFLATION",
    ]
    assert [member.name for member in AmortizationMode] == expected
    assert len(AmortizationMode) == 13
    for name in expected:
        assert AmortizationMode[name].value == name


def test_exception_hierarchy() -> None:
    subclasses = [
        InvalidParametersError,
        NegativePrincipalError,
        RateOutOfRangeError,
        ScheduleMismatchError,
    ]
    for subclass in subclasses:
        assert issubclass(subclass, FinancialEngineError)
        assert issubclass(subclass, Exception)


# --------------------------------------------------------------------------- #
# AmortizationRequest: construccion y validacion
# --------------------------------------------------------------------------- #


def _request(**overrides) -> AmortizationRequest:
    params = dict(
        principal=Decimal("15000.00"),
        annual_rate=Decimal("0.24"),
        periods=12,
        periodicity="monthly",
        start_date=date(2026, 8, 9),
    )
    params.update(overrides)
    return AmortizationRequest(**params)


def test_request_constructs_with_defaults() -> None:
    request = _request()
    assert request.principal == Decimal("15000.00")
    assert request.annual_rate == Decimal("0.24")
    assert request.periods == 12
    assert request.rounding == "ROUND_HALF_UP"
    assert request.down_payment is None
    assert request.extra_payments is None
    assert request.rate_schedule is None
    assert request.fees is None
    assert request.grace_periods is None
    assert request.inflation_index is None
    assert request.extra_payment_behavior == "reduce_term"
    assert request.grace_period_behavior == "deferred"
    assert request.custom_payments is None


def test_request_rejects_negative_principal() -> None:
    with pytest.raises(NegativePrincipalError):
        _request(principal=Decimal("-0.01"))


def test_request_rejects_periods_less_than_one() -> None:
    with pytest.raises(InvalidParametersError):
        _request(periods=0)
    with pytest.raises(InvalidParametersError):
        _request(periods=-3)


def test_request_accepts_zero_principal() -> None:
    request = _request(principal=Decimal("0.00"))
    assert request.principal == Decimal("0.00")
    assert request.periods == 12


# --------------------------------------------------------------------------- #
# Schema fijo de salida
# --------------------------------------------------------------------------- #


def test_payment_row_schema_fixed() -> None:
    row = PaymentRow(period=1, date=date(2026, 9, 9))
    expected_fields = [
        "period",
        "date",
        "payment",
        "principal_component",
        "interest_component",
        "fees_component",
        "balance",
        "extra_payment",
        "extra_data",
    ]
    assert [f.name for f in fields(PaymentRow)] == expected_fields
    # Montos neutros: Decimal("0.00"), nunca None.
    assert row.payment == Decimal("0.00")
    assert row.principal_component == Decimal("0.00")
    assert row.interest_component == Decimal("0.00")
    assert row.fees_component == Decimal("0.00")
    assert row.balance == Decimal("0.00")
    assert row.extra_payment == Decimal("0.00")
    assert row.extra_data == {}
    assert all(getattr(row, name) is not None for name in expected_fields if name != "extra_data")


def test_summary_schema_fixed() -> None:
    summary = AmortizationSummary()
    expected_fields = [
        "total_paid",
        "total_interest",
        "total_fees",
        "effective_rate",
        "periods_count",
    ]
    assert [f.name for f in fields(AmortizationSummary)] == expected_fields
    assert summary.total_paid == Decimal("0.00")
    assert summary.total_interest == Decimal("0.00")
    assert summary.total_fees == Decimal("0.00")
    assert summary.effective_rate == Decimal("0.00")
    assert summary.periods_count == 0


def test_result_schema_fixed() -> None:
    result = AmortizationResult(
        mode=AmortizationMode.ZERO_INTEREST,
        schedule=[],
        summary=AmortizationSummary(periods_count=0),
    )
    assert result.mode is AmortizationMode.ZERO_INTEREST
    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.metadata == {}


# --------------------------------------------------------------------------- #
# Serializacion
# --------------------------------------------------------------------------- #


def test_payment_row_roundtrip() -> None:
    row = PaymentRow(
        period=2,
        date=date(2026, 10, 9),
        payment=Decimal("1417.49"),
        principal_component=Decimal("1134.99"),
        interest_component=Decimal("282.50"),
        balance=Decimal("12747.52"),
        extra_payment=Decimal("0.00"),
        extra_data={"indice": Decimal("1.005")},
    )
    data = row.to_dict()
    assert data["date"] == "2026-10-09"
    assert data["payment"] == "1417.49"
    assert isinstance(data["payment"], str)
    assert data["extra_data"]["indice"] == "1.005"
    # Roundtrip JSON exacto.
    assert json.loads(row.to_json()) == data
    # Decimal -> str -> Decimal sin perdida.
    assert Decimal(data["balance"]) == Decimal("12747.52")


def test_summary_roundtrip() -> None:
    summary = AmortizationSummary(
        total_paid=Decimal("17009.88"),
        total_interest=Decimal("2009.88"),
        periods_count=12,
    )
    data = summary.to_dict()
    assert data["total_paid"] == "17009.88"
    assert data["periods_count"] == 12
    assert json.loads(summary.to_json()) == data


def test_result_roundtrip() -> None:
    row = PaymentRow(
        period=1,
        date=date(2026, 9, 9),
        payment=Decimal("100.00"),
        principal_component=Decimal("90.00"),
        interest_component=Decimal("10.00"),
        balance=Decimal("0.00"),
    )
    result = AmortizationResult(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        schedule=[row],
        summary=AmortizationSummary(total_paid=Decimal("100.00"), periods_count=1),
        metadata={"principal": Decimal("100.00"), "start_date": date(2026, 8, 9)},
    )
    data = result.to_dict()
    assert data["mode"] == "FRENCH_FIXED_PAYMENT"
    assert data["schedule"][0]["date"] == "2026-09-09"
    assert data["metadata"]["principal"] == "100.00"
    assert data["metadata"]["start_date"] == "2026-08-09"
    assert json.loads(result.to_json()) == data


# --------------------------------------------------------------------------- #
# rounding
# --------------------------------------------------------------------------- #


def test_money_rounds_half_up() -> None:
    assert money(Decimal("10.005")) == Decimal("10.01")
    assert money(Decimal("10.004")) == Decimal("10.00")
    assert money(Decimal("-10.005")) == Decimal("-10.01")


def test_money_respects_other_modes() -> None:
    assert money(Decimal("10.005"), rounding="ROUND_DOWN") == Decimal("10.00")
    assert money(Decimal("10.005"), rounding="ROUND_CEILING") == Decimal("10.01")


def test_get_rounding_mode_valid() -> None:
    import decimal

    assert get_rounding_mode("ROUND_HALF_UP") is decimal.ROUND_HALF_UP


def test_get_rounding_mode_invalid() -> None:
    with pytest.raises(InvalidParametersError):
        get_rounding_mode("ROUND_A_MEDIA")


def _row(period, principal_component, balance, interest="0.00", fees="0.00", extra="0.00"):
    return PaymentRow(
        period=period,
        date=date(2026, period, 1),
        payment=Decimal(principal_component) + Decimal(interest) + Decimal(fees) + Decimal(extra),
        principal_component=Decimal(principal_component),
        interest_component=Decimal(interest),
        fees_component=Decimal(fees),
        extra_payment=Decimal(extra),
        balance=Decimal(balance),
    )


def test_reconcile_corrects_drift() -> None:
    # Drift de 1 centavo: la suma de capital previa es 99.99 y el saldo final
    # 0.01 (mismo escenario del ejemplo del docstring).
    rows = [
        _row(1, "50.00", "50.00", interest="10.00"),
        _row(2, "49.99", "0.01", interest="10.01"),
    ]
    fixed = reconcile_last_payment(rows, Decimal("100.00"))
    assert sum(fila.principal_component for fila in fixed) == Decimal("100.00")
    assert fixed[-1].balance == Decimal("0.00")
    assert fixed[-1].principal_component == Decimal("50.00")
    assert fixed[-1].interest_component == Decimal("10.01")
    # payment = 50.00 (capital) + 10.01 (interes) = 60.01.
    assert fixed[-1].payment == Decimal("60.01")


def test_reconcile_single_row() -> None:
    rows = [_row(1, "99.99", "0.01")]
    fixed = reconcile_last_payment(rows, Decimal("100.00"))
    assert sum(fila.principal_component for fila in fixed) == Decimal("100.00")
    assert fixed[-1].balance == Decimal("0.00")
    assert fixed[-1].principal_component == Decimal("100.00")


def test_reconcile_keeps_interest_fees_extra() -> None:
    rows = [
        _row(1, "50.00", "50.00", interest="5.00", fees="1.00", extra="10.00"),
        _row(2, "49.99", "0.01", interest="4.00", fees="1.00", extra="10.00"),
    ]
    fixed = reconcile_last_payment(rows, Decimal("100.00"))
    last = fixed[-1]
    assert last.interest_component == Decimal("4.00")
    assert last.fees_component == Decimal("1.00")
    assert last.extra_payment == Decimal("10.00")
    # payment = principal + interest + fees + extra = 50.00 + 4.00 + 1.00 + 10.00
    assert last.payment == Decimal("65.00")


def test_reconcile_is_value_idempotent() -> None:
    rows = [
        _row(1, "50.00", "50.00", interest="10.00"),
        _row(2, "49.99", "0.01", interest="10.01"),
    ]
    fixed = reconcile_last_payment(rows, Decimal("100.00"))
    # Una segunda pasada no cambia los valores (idempotente).
    assert reconcile_last_payment(fixed, Decimal("100.00")) == fixed


def test_reconcile_returns_same_list_when_delta_zero() -> None:
    # delta == 0 cuando la suma de capital de rows[:-1] ya == principal.
    rows = [
        _row(1, "100.00", "0.00"),
        _row(2, "0.00", "0.00"),
    ]
    assert reconcile_last_payment(rows, Decimal("100.00")) is rows


def test_reconcile_empty_list() -> None:
    assert reconcile_last_payment([], Decimal("100.00")) == []
