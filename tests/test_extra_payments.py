"""Tests de la modalidad 7: pagos extraordinarios (EXTRA_PAYMENTS).

Modelado: abonos ADICIONALES a la cuota regular francesa, con dos
submodalidades: ``reduce_term`` (misma cuota, plazo mas corto; el abono que
liquida el saldo cierra la fila antes del vencimiento) y ``reduce_payment``
(mismo plazo, cuota recalculada sobre ``P - PV``; nunca liquida antes). En
la fila, ``principal_component`` INCLUYE el abono y ``extra_payment`` lo
refleja: la invariante es ``payment == pc + ic`` (el abono no se suma dos
veces).

Caso de referencia (P=15000, 24 % -> i=0.02, n=12, abono 2000 en periodo 6):
- reduce_term: fila 6 pc=3234.79 ic=183.60 ep=2000 payment=3418.39
  balance=5945.07; LIQUIDA en periodo 11 (payment 600.86, pc=589.08,
  ic=11.78); periods_count=11; total_interest=1784.76; total_paid=16784.76.
- reduce_payment: C'=1250.46; fila 1 pc=950.46 ic=300.00; fila 6 pc=3049.38
  ic=201.08 payment=3250.46; ultima fila pc=1225.96 ic=24.52 payment=1250.48;
  total_interest=2005.54; total_paid=17005.54.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationResult, ExtraPayment
from financial_engine.strategies import get_strategy
from financial_engine.strategies.extra_payments import ExtraPaymentsStrategy

ABONO = [ExtraPayment(period=6, amount=Decimal("2000.00"))]


def test_reference_case_reduce_term(make_request) -> None:
    """reduce_term: el abono acorta el plazo y liquida en el periodo 11."""
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=ABONO, extra_payment_behavior="reduce_term")
    )

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.EXTRA_PAYMENTS
    assert result.summary.periods_count == 11

    sixth = result.schedule[5]
    assert sixth.period == 6
    assert sixth.principal_component == Decimal("3234.79")
    assert sixth.interest_component == Decimal("183.60")
    assert sixth.extra_payment == Decimal("2000.00")
    assert sixth.payment == Decimal("3418.39")
    assert sixth.balance == Decimal("5945.07")

    last = result.schedule[-1]
    assert last.period == 11
    assert last.payment == Decimal("600.86")
    assert last.principal_component == Decimal("589.08")
    assert last.interest_component == Decimal("11.78")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("1784.76")
    assert result.summary.total_paid == Decimal("16784.76")


def test_reference_case_reduce_payment(make_request) -> None:
    """reduce_payment: mismo plazo (12 filas) con cuota recalculada."""
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=ABONO, extra_payment_behavior="reduce_payment")
    )

    assert result.summary.periods_count == 12
    first, sixth, last = result.schedule[0], result.schedule[5], result.schedule[-1]

    assert first.payment == Decimal("1250.46")
    assert first.principal_component == Decimal("950.46")
    assert first.interest_component == Decimal("300.00")

    assert sixth.payment == Decimal("3250.46")
    assert sixth.principal_component == Decimal("3049.38")
    assert sixth.interest_component == Decimal("201.08")

    assert last.payment == Decimal("1250.48")
    assert last.principal_component == Decimal("1225.96")
    assert last.interest_component == Decimal("24.52")
    assert last.balance == Decimal("0.00")

    assert result.summary.total_interest == Decimal("2005.54")
    assert result.summary.total_paid == Decimal("17005.54")


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre critico contra P original en ambas submodalidades."""
    for behavior in ("reduce_term", "reduce_payment"):
        result = ExtraPaymentsStrategy().compute(
            make_request(extra_payments=ABONO, extra_payment_behavior=behavior)
        )

        sum_principal = sum(row.principal_component for row in result.schedule)
        assert sum_principal == Decimal("15000.00")
        assert result.schedule[-1].balance == Decimal("0.00")
        # Invariante documentada: payment == pc + ic (el abono va embebido
        # en principal_component, no se suma dos veces).
        for row in result.schedule:
            assert row.payment == (
                row.principal_component + row.interest_component + row.fees_component
            )


def test_extra_payment_in_last_period_liquidates(make_request) -> None:
    """Abono en el ultimo periodo: liquida en la fila 12 (sin ep extra)."""
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=[ExtraPayment(period=12, amount=Decimal("10.00"))])
    )

    assert result.summary.periods_count == 12
    last = result.schedule[-1]
    assert last.period == 12
    assert last.balance == Decimal("0.00")
    assert last.extra_payment == Decimal("0.00")
    assert last.payment == Decimal("1418.45")
    assert last.principal_component == Decimal("1390.64")
    assert last.interest_component == Decimal("27.81")


def test_duplicate_abonos_are_summed(make_request) -> None:
    """Abonos duplicados en el mismo periodo se suman."""
    duplicated = [
        ExtraPayment(period=6, amount=Decimal("1000.00")),
        ExtraPayment(period=6, amount=Decimal("1000.00")),
    ]
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=duplicated, extra_payment_behavior="reduce_term")
    )

    assert result.schedule[5].extra_payment == Decimal("2000.00")
    assert result.schedule[5].principal_component == Decimal("3234.79")
    assert result.metadata["total_extra_payments"] == "2000.00"


def test_zero_rate_reduce_term_shortens_term(make_request) -> None:
    """Tasa 0: el abono solo acorta el plazo, total_paid == principal."""
    result = ExtraPaymentsStrategy().compute(
        make_request(
            principal=Decimal("6000.00"),
            annual_rate=Decimal("0.00"),
            extra_payments=[ExtraPayment(period=3, amount=Decimal("1000.00"))],
        )
    )

    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("6000.00")
    assert result.summary.periods_count == 10
    assert result.schedule[2].extra_payment == Decimal("1000.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("6000.00")


def test_zero_rate_reduce_payment_same_plans(make_request) -> None:
    """Tasa 0 reduce_payment: cuota = (P - sum(X)) / n."""
    result = ExtraPaymentsStrategy().compute(
        make_request(
            principal=Decimal("6000.00"),
            annual_rate=Decimal("0.00"),
            extra_payments=[ExtraPayment(period=3, amount=Decimal("1000.00"))],
            extra_payment_behavior="reduce_payment",
        )
    )

    assert result.summary.periods_count == 12
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("6000.00")
    assert result.schedule[0].payment == Decimal("416.67")
    assert sum(row.principal_component for row in result.schedule) == Decimal("6000.00")


def test_reduce_payment_abono_exceeding_balance_raises(make_request) -> None:
    """reduce_payment no liquida antes: abono > saldo lanza error."""
    request = make_request(
        extra_payments=[ExtraPayment(period=12, amount=Decimal("14000.00"))],
        extra_payment_behavior="reduce_payment",
    )
    with pytest.raises(InvalidParametersError):
        ExtraPaymentsStrategy().compute(request)


def test_reduce_payment_pv_gte_principal_raises(make_request) -> None:
    """PV de los abonos >= principal lanza InvalidParametersError."""
    request = make_request(
        extra_payments=[ExtraPayment(period=1, amount=Decimal("20000.00"))],
        extra_payment_behavior="reduce_payment",
    )
    with pytest.raises(InvalidParametersError):
        ExtraPaymentsStrategy().compute(request)


def test_empty_extra_payments_raise(make_request) -> None:
    """extra_payments None o vacio lanza InvalidParametersError."""
    for payments in (None, []):
        request = make_request(extra_payments=payments)
        with pytest.raises(InvalidParametersError):
            ExtraPaymentsStrategy().compute(request)


def test_unknown_behavior_raises(make_request) -> None:
    """Submodalidad desconocida lanza InvalidParametersError."""
    request = make_request(extra_payments=ABONO, extra_payment_behavior="otra")  # type: ignore[arg-type]
    with pytest.raises(InvalidParametersError):
        ExtraPaymentsStrategy().compute(request)


def test_abono_period_out_of_range_raises(make_request) -> None:
    """Periodo de abono fuera de [1, periods] lanza InvalidParametersError."""
    for period in (0, 13):
        request = make_request(
            extra_payments=[ExtraPayment(period=period, amount=Decimal("100.00"))]
        )
        with pytest.raises(InvalidParametersError):
            ExtraPaymentsStrategy().compute(request)


def test_abono_non_positive_amount_raises(make_request) -> None:
    """Monto de abono no positivo lanza InvalidParametersError."""
    request = make_request(extra_payments=[ExtraPayment(period=6, amount=Decimal("0.00"))])
    with pytest.raises(InvalidParametersError):
        ExtraPaymentsStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = ExtraPaymentsStrategy().compute(
        make_request(
            principal=Decimal("0.00"),
            extra_payments=ABONO,
        )
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(extra_payments=ABONO, extra_payment_behavior="reduce_payment")
    first = ExtraPaymentsStrategy().compute(request)
    second = ExtraPaymentsStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip_with_extra_payment(make_request) -> None:
    """to_dict()/to_json() conserva extra_payment y metadata de la submodalidad."""
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=ABONO, extra_payment_behavior="reduce_term")
    )

    data = result.to_dict()
    assert data["mode"] == "EXTRA_PAYMENTS"
    assert data["schedule"][5]["extra_payment"] == "2000.00"
    assert data["schedule"][5]["payment"] == "3418.39"
    assert data["metadata"]["extra_payment_behavior"] == "reduce_term"
    assert data["metadata"]["total_extra_payments"] == "2000.00"
    assert data["summary"]["total_paid"] == "16784.76"
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_behavior_and_total(make_request) -> None:
    """metadata expone submodalidad y total de abonos."""
    result = ExtraPaymentsStrategy().compute(
        make_request(extra_payments=ABONO, extra_payment_behavior="reduce_payment")
    )

    assert result.metadata["extra_payment_behavior"] == "reduce_payment"
    assert result.metadata["total_extra_payments"] == "2000.00"


def test_get_strategy_returns_extra_payments() -> None:
    """get_strategy(EXTRA_PAYMENTS) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.EXTRA_PAYMENTS)
    assert isinstance(strategy, ExtraPaymentsStrategy)
