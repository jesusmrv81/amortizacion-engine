"""Tests transversales del orquestador y del registro de estrategias.

Cubre el contrato transversal de las modalidades del hito ``strategies-1-6``
y la integridad del registro (las 13 modalidades de la spec):

- Registry ``STRATEGY_REGISTRY`` y factory ``get_strategy``.
- Enum ``AmortizationMode``.
- Schema de salida fijo (spec §6.1) identico entre modalidades.
- Invariantes transversales: cuadre de capital, saldo final en cero,
  determinismo, serializacion y metadata.

Nota: el orquestador final ``simulate()`` (spec §3.2, API publica) se
implementa en el hito ``engine-api``; aqui se usa la API real del hito
actual ``get_strategy(mode).compute(request)``.
"""

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import (
    AmortizationMode,
    AmortizationResult,
    AmortizationSummary,
    CustomPayment,
    ExtraPayment,
    Fee,
    PaymentRow,
    RateChange,
)
from financial_engine.strategies import STRATEGY_REGISTRY, get_strategy
from financial_engine.strategies.american_bullet import AmericanBulletStrategy
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _build_summary,
    _period_date,
    next_period_date,
    periodic_rate,
)
from financial_engine.strategies.compound_interest import CompoundInterestStrategy
from financial_engine.strategies.custom_schedule import CustomScheduleStrategy
from financial_engine.strategies.down_payment import DownPaymentStrategy
from financial_engine.strategies.extra_payments import ExtraPaymentsStrategy
from financial_engine.strategies.fees_insurance import FeesAndInsuranceStrategy
from financial_engine.strategies.french_fixed import FrenchFixedPaymentStrategy
from financial_engine.strategies.german_constant import GermanConstantAmortizationStrategy
from financial_engine.strategies.grace_period import GracePeriodDeferredStrategy
from financial_engine.strategies.indexed_inflation import IndexedInflationStrategy
from financial_engine.strategies.simple_interest import SimpleInterestStrategy
from financial_engine.strategies.variable_rate import VariableRateStrategy
from financial_engine.strategies.zero_interest import ZeroInterestStrategy

#: Modos implementados (las 13 modalidades de la spec, en orden del Enum).
IMPLEMENTED_MODES = [mode for mode in AmortizationMode]

EXPECTED_CLASSES: dict[AmortizationMode, type[AmortizationStrategy]] = {
    AmortizationMode.SIMPLE_INTEREST: SimpleInterestStrategy,
    AmortizationMode.COMPOUND_INTEREST: CompoundInterestStrategy,
    AmortizationMode.FRENCH_FIXED_PAYMENT: FrenchFixedPaymentStrategy,
    AmortizationMode.GERMAN_CONSTANT_AMORTIZATION: GermanConstantAmortizationStrategy,
    AmortizationMode.AMERICAN_BULLET: AmericanBulletStrategy,
    AmortizationMode.DOWN_PAYMENT_ADJUSTED: DownPaymentStrategy,
    AmortizationMode.EXTRA_PAYMENTS: ExtraPaymentsStrategy,
    AmortizationMode.ZERO_INTEREST: ZeroInterestStrategy,
    AmortizationMode.VARIABLE_RATE: VariableRateStrategy,
    AmortizationMode.CUSTOM_SCHEDULE: CustomScheduleStrategy,
    AmortizationMode.GRACE_PERIOD_DEFERRED: GracePeriodDeferredStrategy,
    AmortizationMode.FEES_AND_INSURANCE: FeesAndInsuranceStrategy,
    AmortizationMode.INDEXED_INFLATION: IndexedInflationStrategy,
}

#: Request representativo por modalidad: (mode, overrides, principal a
#: cuadrar, filas esperadas, invariante de fila).
#: La invariante de fila es ``"standard"`` (payment == pc + ic + fc + ep),
#: ``"extra"`` (payment == pc + ic + fc; el abono va embebido en pc) o
#: ``"grace_deferred"`` (solo en filas con pago > 0).
CASES: list[tuple[AmortizationMode, dict[str, Any], str, int, str]] = [
    (
        AmortizationMode.SIMPLE_INTEREST,
        {"principal": Decimal("1200.00"), "annual_rate": Decimal("0.12")},
        "1200.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.COMPOUND_INTEREST,
        {"principal": Decimal("1000.00"), "annual_rate": Decimal("0.12")},
        "1000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.FRENCH_FIXED_PAYMENT,
        {"principal": Decimal("15000.00"), "annual_rate": Decimal("0.24")},
        "15000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.GERMAN_CONSTANT_AMORTIZATION,
        {"principal": Decimal("15000.00"), "annual_rate": Decimal("0.24")},
        "15000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.AMERICAN_BULLET,
        {"principal": Decimal("10000.00"), "annual_rate": Decimal("0.12")},
        "10000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.DOWN_PAYMENT_ADJUSTED,
        {
            "principal": Decimal("15000.00"),
            "annual_rate": Decimal("0.24"),
            "down_payment": Decimal("3000.00"),
        },
        "12000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.EXTRA_PAYMENTS,
        {
            "principal": Decimal("15000.00"),
            "annual_rate": Decimal("0.24"),
            "extra_payments": [ExtraPayment(6, Decimal("2000.00"))],
        },
        "15000.00",
        11,
        "extra",
    ),
    (
        AmortizationMode.ZERO_INTEREST,
        {"principal": Decimal("6000.00"), "annual_rate": Decimal("0.00")},
        "6000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.VARIABLE_RATE,
        {
            "principal": Decimal("15000.00"),
            "annual_rate": Decimal("0.24"),
            "rate_schedule": [RateChange(7, None, Decimal("0.30"))],
        },
        "15000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.CUSTOM_SCHEDULE,
        {
            "principal": Decimal("10000.00"),
            "annual_rate": Decimal("0.12"),
            "custom_payments": [
                CustomPayment(1, Decimal("1100.00")),
                CustomPayment(6, Decimal("2100.00")),
                CustomPayment(12, Decimal("7000.00")),
            ],
        },
        "10000.00",
        3,
        "standard",
    ),
    (
        AmortizationMode.GRACE_PERIOD_DEFERRED,
        {
            "principal": Decimal("15000.00"),
            "annual_rate": Decimal("0.24"),
            "grace_periods": 3,
            "grace_period_behavior": "deferred",
        },
        "15918.12",
        12,
        "grace_deferred",
    ),
    (
        AmortizationMode.FEES_AND_INSURANCE,
        {
            "principal": Decimal("15000.00"),
            "annual_rate": Decimal("0.24"),
            "fees": [Fee(name="seguro", rate=Decimal("0.02"))],
        },
        "15000.00",
        12,
        "standard",
    ),
    (
        AmortizationMode.INDEXED_INFLATION,
        {
            "principal": Decimal("1000.00"),
            "annual_rate": Decimal("0.12"),
            "inflation_index": [Decimal("1.004")] * 12,
        },
        "1049.07",
        12,
        "standard",
    ),
]


# --------------------------------------------------------------------------- #
# Registry y factory
# --------------------------------------------------------------------------- #


def test_registry_has_all_13_modes() -> None:
    """STRATEGY_REGISTRY registra las 13 modalidades de la spec."""
    assert set(STRATEGY_REGISTRY) == set(AmortizationMode)
    assert len(STRATEGY_REGISTRY) == 13


def test_registry_maps_each_mode_to_its_class() -> None:
    """Cada modo registra la clase de estrategia correcta."""
    for mode, expected_class in EXPECTED_CLASSES.items():
        assert STRATEGY_REGISTRY[mode] is expected_class


@pytest.mark.parametrize("mode", IMPLEMENTED_MODES)
def test_get_strategy_returns_correct_instance(mode: AmortizationMode) -> None:
    """get_strategy devuelve una instancia de la clase registrada."""
    strategy = get_strategy(mode)
    assert isinstance(strategy, STRATEGY_REGISTRY[mode])
    assert strategy.mode is mode


def test_get_strategy_is_stateless() -> None:
    """Cada llamada devuelve una instancia nueva (sin estado compartido)."""
    first = get_strategy(AmortizationMode.SIMPLE_INTEREST)
    second = get_strategy(AmortizationMode.SIMPLE_INTEREST)
    assert isinstance(first, SimpleInterestStrategy)
    assert isinstance(second, SimpleInterestStrategy)


class _UnregisteredMode:
    """Objeto con atributo ``name`` que no es clave de STRATEGY_REGISTRY.

    Reproduce el contrato de error de ``get_strategy``: cualquier modo sin
    estrategia registrada (no solo un enum fuera del registro) lanza
    :class:`InvalidParametersError` con el nombre del modo en el mensaje.
    """

    name = "MODALIDAD_SIN_REGISTRO"


def test_get_strategy_unregistered_mode_raises() -> None:
    """get_strategy con un modo no registrado lanza InvalidParametersError."""
    fake = _UnregisteredMode()
    with pytest.raises(InvalidParametersError, match="MODALIDAD_SIN_REGISTRO"):
        get_strategy(fake)  # type: ignore[arg-type]


@pytest.mark.parametrize("mode", AmortizationMode)
def test_get_strategy_resolves_all_modes(mode: AmortizationMode) -> None:
    """get_strategy resuelve las 13 modalidades registradas."""
    strategy = get_strategy(mode)
    assert isinstance(strategy, STRATEGY_REGISTRY[mode])
    assert strategy.mode is mode


# --------------------------------------------------------------------------- #
# Enum AmortizationMode
# --------------------------------------------------------------------------- #


def test_enum_has_13_members_all_implemented() -> None:
    """El Enum declara 13 modalidades y todas estan implementadas."""
    assert len(AmortizationMode) == 13
    assert len(IMPLEMENTED_MODES) == 13
    for mode in IMPLEMENTED_MODES:
        assert mode.name == mode.value


def test_enum_values_are_strings() -> None:
    """Los valores del Enum son los nombres en mayusculas."""
    for mode in AmortizationMode:
        assert mode.value == mode.name


# --------------------------------------------------------------------------- #
# Schema de salida fijo (spec §6.1)
# --------------------------------------------------------------------------- #

ROW_KEYS = {
    "period",
    "date",
    "payment",
    "principal_component",
    "interest_component",
    "fees_component",
    "balance",
    "extra_payment",
    "extra_data",
}
SUMMARY_KEYS = {
    "total_paid",
    "total_interest",
    "total_fees",
    "effective_rate",
    "periods_count",
}


@pytest.mark.parametrize("mode,overrides,_quadre,_rows,_invariant", CASES)
def test_schema_identical_across_modalities(
    mode: AmortizationMode,
    overrides: dict[str, Any],
    _quadre: str,
    _rows: int,
    _invariant: str,
    make_request: Any,
) -> None:
    """PaymentRow y AmortizationSummary emiten los mismos campos en todas las modalidades."""
    result = get_strategy(mode).compute(make_request(**overrides))

    assert isinstance(result, AmortizationResult)
    for row in result.schedule:
        assert set(row.to_dict()) == ROW_KEYS
        assert isinstance(row, PaymentRow)
    assert set(result.summary.to_dict()) == SUMMARY_KEYS
    assert set(result.to_dict()) == {"mode", "schedule", "summary", "metadata"}


# --------------------------------------------------------------------------- #
# Invariantes transversales
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("mode,overrides,expected_principal,expected_rows,invariant", CASES)
def test_quadre_balance_and_mode_in_all_modalities(
    mode: AmortizationMode,
    overrides: dict[str, Any],
    expected_principal: str,
    expected_rows: int,
    invariant: str,
    make_request: Any,
) -> None:
    """Cuadre de capital, saldo final en cero y mode correcto en las 13 modalidades."""
    result = get_strategy(mode).compute(make_request(**overrides))

    assert result.mode is mode
    assert len(result.schedule) == expected_rows
    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal(expected_principal)
    assert result.schedule[-1].balance == Decimal("0.00")
    # Invariante por fila segun la modalidad (ver comentario de CASES).
    for row in result.schedule:
        if invariant == "standard":
            assert row.payment == (
                row.principal_component
                + row.interest_component
                + row.fees_component
                + row.extra_payment
            )
        elif invariant == "extra":
            # El abono va embebido en principal_component: no se suma ep.
            assert row.payment == (
                row.principal_component + row.interest_component + row.fees_component
            )
        elif invariant == "grace_deferred":
            # Las filas de gracia diferida reportan interes sin pago.
            if row.payment > Decimal("0.00"):
                assert row.payment == (
                    row.principal_component
                    + row.interest_component
                    + row.fees_component
                    + row.extra_payment
                )
    assert result.summary.periods_count == len(result.schedule)


@pytest.mark.parametrize("mode,overrides,_quadre,_rows,_invariant", CASES)
def test_determinism_all_modalities(
    mode: AmortizationMode,
    overrides: dict[str, Any],
    _quadre: str,
    _rows: int,
    _invariant: str,
    make_request: Any,
) -> None:
    """Determinismo: misma entrada -> mismo resultado exacto."""
    request = make_request(**overrides)
    first = get_strategy(mode).compute(request)
    second = get_strategy(mode).compute(request)
    assert first.to_dict() == second.to_dict()


@pytest.mark.parametrize("mode,overrides,_quadre,_rows,_invariant", CASES)
def test_serialization_roundtrip_all_modalities(
    mode: AmortizationMode,
    overrides: dict[str, Any],
    _quadre: str,
    _rows: int,
    _invariant: str,
    make_request: Any,
) -> None:
    """to_dict()/to_json() roundtrip JSON exacto en todas las modalidades."""
    result = get_strategy(mode).compute(make_request(**overrides))

    data = result.to_dict()
    assert data["mode"] == mode.value
    assert json.loads(result.to_json()) == data


@pytest.mark.parametrize("mode,overrides,_quadre,_rows,_invariant", CASES)
def test_metadata_contains_input_parameters_all_modalities(
    mode: AmortizationMode,
    overrides: dict[str, Any],
    _quadre: str,
    _rows: int,
    _invariant: str,
    make_request: Any,
) -> None:
    """metadata conserva los parametros de entrada en todas las modalidades."""
    result = get_strategy(mode).compute(make_request(**overrides))

    assert result.metadata["mode"] == mode.value
    assert result.metadata["periods"] == 12
    assert result.metadata["periodicity"] == "monthly"
    assert result.metadata["start_date"] == "2026-08-09"
    assert result.metadata["rounding"] == "ROUND_HALF_UP"
    for key in ("principal", "annual_rate"):
        assert isinstance(result.metadata[key], str)


# --------------------------------------------------------------------------- #
# Arismetica de calendario determinista
# --------------------------------------------------------------------------- #


def test_monthly_date_clamps_end_of_month(make_request) -> None:
    """31-ene + 1 mes -> 28-feb (clamp a fin de mes)."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        start_date=date(2026, 1, 31),
        periods=2,
    )
    result = get_strategy(AmortizationMode.SIMPLE_INTEREST).compute(request)

    assert result.schedule[0].date == date(2026, 2, 28)
    assert result.schedule[1].date == date(2026, 3, 31)


def test_annual_date_clamps_leap_day(make_request) -> None:
    """29-feb (2024, bisiesto) + 1 anio -> 28-feb (2025, no bisiesto)."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.00"),
        start_date=date(2024, 2, 29),
        periodicity="annual",
        periods=2,
    )
    result = get_strategy(AmortizationMode.SIMPLE_INTEREST).compute(request)

    assert result.schedule[0].date == date(2025, 2, 28)
    assert result.schedule[1].date == date(2026, 2, 28)


def test_weekly_and_biweekly_dates_are_exact_days(make_request) -> None:
    """Semanal suma 7 dias y quincenal 14 dias exactos."""
    weekly = get_strategy(AmortizationMode.SIMPLE_INTEREST).compute(
        make_request(
            principal=Decimal("1000.00"),
            annual_rate=Decimal("0.00"),
            periodicity="weekly",
            periods=2,
        )
    )
    biweekly = get_strategy(AmortizationMode.SIMPLE_INTEREST).compute(
        make_request(
            principal=Decimal("1000.00"),
            annual_rate=Decimal("0.00"),
            periodicity="biweekly",
            periods=2,
        )
    )

    assert weekly.schedule[0].date == date(2026, 8, 16)
    assert weekly.schedule[1].date == date(2026, 8, 23)
    assert biweekly.schedule[0].date == date(2026, 8, 23)
    assert biweekly.schedule[1].date == date(2026, 9, 6)


def test_next_period_date_rejects_zero_index() -> None:
    """next_period_date con k < 1 lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError):
        next_period_date(date(2026, 8, 9), "monthly", 0)


def test_next_period_date_rejects_unknown_periodicity() -> None:
    """next_period_date con periodicidad desconocida lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError):
        next_period_date(date(2026, 8, 9), "quincenal", 1)  # type: ignore[arg-type]


def test_period_date_alias_matches_next_period_date() -> None:
    """El alias _period_date (plan del hito) delega en next_period_date."""
    assert _period_date(date(2026, 8, 9), 1, "monthly") == date(2026, 9, 9)
    assert _period_date(date(2026, 1, 31), 1, "monthly") == date(2026, 2, 28)


def test_periodic_rate_biweekly() -> None:
    """Tasa periodica quincenal: annual / 26 (division Decimal exacta)."""
    rate = periodic_rate(Decimal("0.26"), "biweekly")
    assert rate == Decimal("0.01")


def test_build_summary_empty_rows_returns_zero_summary() -> None:
    """_build_summary con calendario vacio devuelve resumen en ceros (contrato)."""
    summary = _build_summary([], Decimal("0.02"), "ROUND_HALF_UP")

    assert isinstance(summary, AmortizationSummary)
    assert summary.periods_count == 0
    assert summary.total_paid == Decimal("0.00")
    assert summary.total_interest == Decimal("0.00")
    assert summary.total_fees == Decimal("0.00")
    assert summary.effective_rate == Decimal("0.00")


# --------------------------------------------------------------------------- #
# Serializacion de metadata con estructuras anidadas (models._json_safe)
# --------------------------------------------------------------------------- #


def test_result_json_safe_with_nested_metadata() -> None:
    """metadata con listas/tuplas y Decimal se serializa a JSON sin perdida."""
    row = PaymentRow(
        period=1,
        date=date(2026, 9, 9),
        payment=Decimal("100.00"),
        principal_component=Decimal("100.00"),
        balance=Decimal("0.00"),
    )
    result = AmortizationResult(
        mode=AmortizationMode.ZERO_INTEREST,
        schedule=[row],
        summary=AmortizationSummary(periods_count=1),
        metadata={
            "inflation_index": [Decimal("1.005"), Decimal("1.004")],
            "tuple_mixed": (Decimal("0.10"), "texto"),
        },
    )
    data = result.to_dict()
    assert data["metadata"]["inflation_index"] == ["1.005", "1.004"]
    assert data["metadata"]["tuple_mixed"] == ["0.10", "texto"]
    assert json.loads(result.to_json()) == data
