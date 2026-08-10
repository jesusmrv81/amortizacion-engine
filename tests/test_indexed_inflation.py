"""Tests de la modalidad 13: indexado a inflacion (INDEXED_INFLATION).

Modelado: el saldo se ajusta por el factor compuesto del indice y el capital
efectivo se amortiza en sistema frances. ``F_total = prod(factor_k)``,
``principal_effective = money(P * F_total)``; cada fila expone en
``extra_data`` el ``index_factor`` y el ``accumulated_factor`` del periodo.

Casos de referencia:
- P=1000, tasa 0, n=3, index=[1.01]*3 -> F_total=1.030301,
  principal_effective=1030.30; filas 343.43, 343.43, 343.44;
  total_interest=0; total_paid=1030.30; sum(pc)=1030.30.
- P=1000, 12 % (i=0.01), n=12, index=[1.004]*12 -> principal_effective
  1049.07; cuota 93.21; total_interest=69.45; total_paid=1118.52;
  sum(pc)=1049.07.
"""

import json
from decimal import Decimal

import pytest

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationResult
from financial_engine.strategies import get_strategy
from financial_engine.strategies.french_fixed import FrenchFixedPaymentStrategy
from financial_engine.strategies.indexed_inflation import IndexedInflationStrategy


def test_reference_case_zero_rate(make_request) -> None:
    """P=1000, tasa 0, n=3, index=[1.01]*3 -> sin intereses sobre 1030.30."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        periods=3,
        inflation_index=[Decimal("1.01")] * 3,
    )
    result = IndexedInflationStrategy().compute(request)

    assert isinstance(result, AmortizationResult)
    assert result.mode is AmortizationMode.INDEXED_INFLATION
    assert len(result.schedule) == 3
    assert result.metadata["total_index_factor"] == "1.030301"
    assert result.metadata["principal_effective"] == "1030.30"

    assert [row.principal_component for row in result.schedule] == [
        Decimal("343.43"),
        Decimal("343.43"),
        Decimal("343.44"),
    ]
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_paid == Decimal("1030.30")
    assert result.schedule[-1].balance == Decimal("0.00")

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("1030.30")


def test_reference_case_12pct_12m(make_request) -> None:
    """P=1000, 12 %, n=12, index=[1.004]*12 -> frances sobre 1049.07."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        inflation_index=[Decimal("1.004")] * 12,
    )
    result = IndexedInflationStrategy().compute(request)

    assert result.metadata["principal_effective"] == "1049.07"
    assert result.metadata["index_mode"] == "balance_indexed_french"
    assert result.schedule[0].payment == Decimal("93.21")
    assert result.summary.total_interest == Decimal("69.45")
    assert result.summary.total_paid == Decimal("1118.52")
    assert result.schedule[-1].balance == Decimal("0.00")

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("1049.07")


def test_quadre_and_invariants(make_request) -> None:
    """Cuadre contra principal_effective y balance final en cero."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        inflation_index=[Decimal("1.004")] * 12,
    )
    result = IndexedInflationStrategy().compute(request)

    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal("1049.07")
    assert result.schedule[-1].balance == Decimal("0.00")
    for row in result.schedule:
        assert row.payment == (
            row.principal_component
            + row.interest_component
            + row.fees_component
            + row.extra_payment
        )


def test_extra_data_tracks_factors(make_request) -> None:
    """Cada fila expone index_factor y accumulated_factor en extra_data."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=3,
        inflation_index=[Decimal("1.01"), Decimal("1.02"), Decimal("1.01")],
    )
    result = IndexedInflationStrategy().compute(request)

    assert result.schedule[0].extra_data == {
        "index_factor": Decimal("1.01"),
        "accumulated_factor": Decimal("1.01"),
    }
    assert result.schedule[1].extra_data == {
        "index_factor": Decimal("1.02"),
        "accumulated_factor": Decimal("1.0302"),
    }
    assert result.schedule[2].extra_data == {
        "index_factor": Decimal("1.01"),
        "accumulated_factor": Decimal("1.040502"),
    }


def test_factors_equal_one_degenerate_to_french(make_request) -> None:
    """Factores todos 1: degenera al sistema frances sobre P."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        inflation_index=[Decimal("1")] * 12,
    )
    result = IndexedInflationStrategy().compute(request)
    plain = FrenchFixedPaymentStrategy().compute(
        make_request(principal=Decimal("1000.00"), annual_rate=Decimal("0.12"))
    )

    assert result.metadata["principal_effective"] == "1000.00"
    assert result.metadata["total_index_factor"] == "1"
    assert [row.payment for row in result.schedule] == [row.payment for row in plain.schedule]
    assert result.summary.total_interest == plain.summary.total_interest


def test_index_none_raises(make_request) -> None:
    """inflation_index None lanza InvalidParametersError."""
    request = make_request(inflation_index=None)
    with pytest.raises(InvalidParametersError):
        IndexedInflationStrategy().compute(request)


def test_index_length_mismatch_raises(make_request) -> None:
    """len(inflation_index) != periods lanza InvalidParametersError."""
    for factors in ([Decimal("1.004")] * 11, [Decimal("1.004")] * 13):
        request = make_request(inflation_index=factors)
        with pytest.raises(InvalidParametersError):
            IndexedInflationStrategy().compute(request)


def test_non_positive_factor_raises(make_request) -> None:
    """Factor <= 0 lanza InvalidParametersError."""
    for bad in (Decimal("0"), Decimal("-0.01")):
        factors = [Decimal("1.00")] * 12
        factors[3] = bad
        request = make_request(inflation_index=factors)
        with pytest.raises(InvalidParametersError):
            IndexedInflationStrategy().compute(request)


def test_principal_zero_returns_empty_schedule(make_request) -> None:
    """principal == 0 -> calendario vacio."""
    result = IndexedInflationStrategy().compute(
        make_request(
            principal=Decimal("0.00"),
            annual_rate=Decimal("0.12"),
            inflation_index=[Decimal("1.004")] * 12,
        )
    )

    assert result.schedule == []
    assert result.summary.periods_count == 0


def test_determinism_same_input_same_output(make_request) -> None:
    """Misma entrada -> mismo resultado exacto."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        inflation_index=[Decimal("1.004")] * 12,
    )
    first = IndexedInflationStrategy().compute(request)
    second = IndexedInflationStrategy().compute(request)
    assert first.to_dict() == second.to_dict()


def test_serialization_roundtrip_with_extra_data(make_request) -> None:
    """to_dict()/to_json() roundtrip con extra_data no vacia y metadata."""
    result = IndexedInflationStrategy().compute(
        make_request(
            principal=Decimal("1000.00"),
            annual_rate=Decimal("0.12"),
            inflation_index=[Decimal("1.004")] * 12,
        )
    )

    data = result.to_dict()
    assert data["mode"] == "INDEXED_INFLATION"
    assert data["schedule"][0]["extra_data"] == {
        "index_factor": "1.004",
        "accumulated_factor": "1.004",
    }
    assert data["metadata"]["principal_effective"] == "1049.07"
    assert data["metadata"]["index_mode"] == "balance_indexed_french"
    assert data["summary"]["total_paid"] == "1118.52"
    assert json.loads(result.to_json()) == data


def test_metadata_tracks_index(make_request) -> None:
    """metadata expone capital efectivo, factor total y modo del indice."""
    result = IndexedInflationStrategy().compute(
        make_request(
            principal=Decimal("1000.00"),
            annual_rate=Decimal("0.00"),
            periods=3,
            inflation_index=[Decimal("1.01")] * 3,
        )
    )

    assert result.metadata["principal_effective"] == "1030.30"
    assert result.metadata["total_index_factor"] == "1.030301"
    assert result.metadata["index_mode"] == "balance_indexed_french"


def test_get_strategy_returns_indexed_inflation() -> None:
    """get_strategy(INDEXED_INFLATION) devuelve la clase correcta."""
    strategy = get_strategy(AmortizationMode.INDEXED_INFLATION)
    assert isinstance(strategy, IndexedInflationStrategy)
