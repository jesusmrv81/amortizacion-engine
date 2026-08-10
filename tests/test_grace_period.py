"""Tests de la modalidad 11: periodo de gracia (GRACE_PERIOD_DEFERRED).

Modelado: los primeros ``grace_periods`` periodos no amortizan capital y
luego el credito se amortiza en sistema frances. Submodalidades:
``interest_only`` (paga solo el interes, saldo constante) y ``deferred``
(sin pagos, el interes se capitaliza en el saldo -> ``principal_effective``).

Casos de referencia (P=15000, i=0.02, grace=3, n=12, m=9):
- interest_only: 3 filas de 300.00 (pc=0, balance 15000); cuota fase
  1837.73; total_interest=2439.57; total_paid=17439.57; sum(pc)=15000.00.
- deferred: capitaliza 300.00 + 306.00 + 312.12 -> principal_effective
  15918.12 (capitalized_interest=918.12); cuota fase 1950.22;
  total_interest=2551.98; total_paid=17551.98; sum(pc)=15918.12.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.grace_period import GracePeriodDeferredStrategy


def test_reference_case_interest_only(make_request) -> None:
    """interest_only: solo interes durante la gracia, cuadre contra P."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(grace_periods=3, grace_period_behavior="interest_only")
    )

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.GRACE_PERIOD_DEFERRED
    assert len(result.schedule) == 12

    for period, row in enumerate(result.schedule[:3], start=1):
        assert row.period == period
        assert row.payment == Decimal("300.00")
        assert row.principal_component == Decimal("0.00")
        assert row.interest_component == Decimal("300.00")
        assert row.balance == Decimal("15000.00")

    assert result.schedule[3].payment == Decimal("1837.73")
    assert result.schedule[-1].balance == Decimal("0.00")
    assert result.summary.total_interest == Decimal("2439.57")
    assert result.summary.total_paid == Decimal("17439.57")
    assert result.summary.periods_count == 12

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("15000.00")


def test_reference_case_deferred(make_request) -> None:
    """deferred: interes capitalizado; cuadre contra principal_effective."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(grace_periods=3, grace_period_behavior="deferred")
    )

    assert len(result.schedule) == 12
    # Capitalizacion: 300.00 + 306.00 + 312.12.
    assert [row.interest_component for row in result.schedule[:3]] == [
        Decimal("300.00"),
        Decimal("306.00"),
        Decimal("312.12"),
    ]
    assert [row.balance for row in result.schedule[:3]] == [
        Decimal("15300.00"),
        Decimal("15606.00"),
        Decimal("15918.12"),
    ]
    # Filas de gracia sin pago (pero el interes se reporta para total_interest).
    assert all(row.payment == Decimal("0.00") for row in result.schedule[:3])

    assert result.metadata["principal_effective"] == "15918.12"
    assert result.metadata["capitalized_interest"] == "918.12"
    assert result.schedule[3].payment == Decimal("1950.22")
    assert result.schedule[-1].balance == Decimal("0.00")
    assert result.summary.total_interest == Decimal("2551.98")
    assert result.summary.total_paid == Decimal("17551.98")

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("15918.12")


def test_quadre_and_phase_invariants(make_request) -> None:
    """Invariante de fila con pago: payment == pc + ic + fc + ep."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(grace_periods=3, grace_period_behavior="deferred")
    )

    assert result.schedule[-1].balance == Decimal("0.00")
    for row in result.schedule:
        if row.payment > Decimal("0.00"):
            assert row.payment == (
                row.principal_component
                + row.interest_component
                + row.fees_component
                + row.extra_payment
            )


def test_grace_equals_periods_raises(make_request) -> None:
    """grace == periods no deja fase de amortizacion -> error."""
    request = make_request(grace_periods=12)
    with pytest.raises(InvalidParametersError):
        GracePeriodDeferredStrategy().compute(request)


def test_grace_none_zero_or_negative_raises(make_request) -> None:
    """grace_periods None, 0 o negativo lanza InvalidParametersError."""
    for grace in (None, 0, -1):
        request = make_request(grace_periods=grace)  # type: ignore[arg-type]
        with pytest.raises(InvalidParametersError):
            GracePeriodDeferredStrategy().compute(request)


def test_grace_greater_than_periods_raises(make_request) -> None:
    """grace > periods lanza InvalidParametersError."""
    request = make_request(grace_periods=13)
    with pytest.raises(InvalidParametersError):
        GracePeriodDeferredStrategy().compute(request)


def test_unknown_behavior_raises(make_request) -> None:
    """Submodalidad desconocida lanza InvalidParametersError."""
    request = make_request(grace_periods=3, grace_period_behavior="otra")  # type: ignore[arg-type]
    with pytest.raises(InvalidParametersError):
        GracePeriodDeferredStrategy().compute(request)


def test_grace_one_deferred(make_request) -> None:
    """grace == 1: una fila de capitalizacion y una de amortizacion."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=2,
        grace_periods=1,
        grace_period_behavior="deferred",
    )
    result = GracePeriodDeferredStrategy().compute(request)

    assert len(result.schedule) == 2
    grace, phase = result.schedule
    assert grace.payment == Decimal("0.00")
    assert grace.interest_component == Decimal("10.00")
    assert grace.balance == Decimal("1010.00")
    assert phase.payment == Decimal("1020.10")
    assert phase.interest_component == Decimal("10.10")
    assert phase.balance == Decimal("0.00")
    assert result.summary.total_interest == Decimal("20.10")
    assert result.summary.total_paid == Decimal("1020.10")
    assert sum(row.principal_component for row in result.schedule) == Decimal("1010.00")


def test_zero_rate_grace(make_request) -> None:
    """Tasa 0: la gracia no capitaliza ni cobra interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        periods=4,
        grace_periods=2,
        grace_period_behavior="deferred",
    )
    result = GracePeriodDeferredStrategy().compute(request)

    assert result.metadata["principal_effective"] == "1000.00"
    assert "capitalized_interest" not in result.metadata
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("1000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_zero_rate_grace_interest_only(make_request) -> None:
    """Tasa 0 en interest_only: filas de gracia sin pago ni interes."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        periods=4,
        grace_periods=2,
        grace_period_behavior="interest_only",
    )
    result = GracePeriodDeferredStrategy().compute(request)

    assert [row.payment for row in result.schedule[:2]] == [
        Decimal("0.00"),
        Decimal("0.00"),
    ]
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1000.00")


def test_rate_out_of_range_raises(make_request) -> None:
    """Tasa fuera de [0, 1] lanza RateOutOfRangeError."""
    request = make_request(grace_periods=3, annual_rate=Decimal("1.01"))
    with pytest.raises(RateOutOfRangeError):
        GracePeriodDeferredStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(principal=Decimal("0.00"), grace_periods=3)
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(grace_periods=3, grace_period_behavior="deferred")
    first = GracePeriodDeferredStrategy().compute(request)
    second = GracePeriodDeferredStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip(make_request) -> None:
    """to_dict() / to_json() con roundtrip JSON exacto."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(grace_periods=3, grace_period_behavior="deferred")
    )

    data = result.to_dict()
    assert data["mode"] == "GRACE_PERIOD_DEFERRED"
    assert data["metadata"]["principal_effective"] == "15918.12"
    assert data["metadata"]["capitalized_interest"] == "918.12"
    assert data["metadata"]["grace_period_behavior"] == "deferred"
    assert data["summary"]["total_paid"] == "17551.98"
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_grace(make_request) -> None:
    """metadata expone submodalidad, periodos y capital efectivo."""
    result = GracePeriodDeferredStrategy().compute(
        make_request(grace_periods=3, grace_period_behavior="interest_only")
    )

    assert result.metadata["grace_period_behavior"] == "interest_only"
    assert result.metadata["grace_periods"] == 3
    assert result.metadata["principal_effective"] == "15000.00"


def test_get_strategy_returns_grace_period() -> None:
    """get_strategy(GRACE_PERIOD_DEFERRED) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.GRACE_PERIOD_DEFERRED)
    assert isinstance(strategy, GracePeriodDeferredStrategy)
