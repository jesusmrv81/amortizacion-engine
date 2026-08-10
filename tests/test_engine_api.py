"""Tests de la API publica del hito ``engine-api`` (spec §2/§3.2, §8).

Cubre el orquestador :func:`simulate` de ``financial_engine.engine`` y los
re-exports publicos de ``financial_engine.__init__``:

- Quickstart exacto de la spec §2 (caso numerico validado a mano).
- ``mode`` como enum, como ``str`` y rechazo de valores invalidos.
- Semantica ``request`` XOR ``**kwargs``.
- Conversion de tipos amigable (``str``/``int``/``Decimal``/``date``) y
  rechazo explicito de ``float`` en montos y tasas.
- Conversion de dicts planos a dataclasses (``ExtraPayment``, ``RateChange``,
  ``Fee``, ``CustomPayment``, ``inflation_index``).
- Propagacion intacta de errores propios (``NegativePrincipalError``,
  ``RateOutOfRangeError``, ``InvalidParametersError``).
- Las 13 modalidades invocables via ``simulate`` con cuadre de capital.
- Determinismo y roundtrip ``to_json`` == ``to_dict``.
"""

import json
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

import pytest

from financial_engine import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    AmortizationSummary,
    CustomPayment,
    ExtraPayment,
    Fee,
    FinancialEngineError,
    InvalidParametersError,
    NegativePrincipalError,
    PaymentRow,
    RateChange,
    RateOutOfRangeError,
    ScheduleMismatchError,
    __version__,
    simulate,
)
from financial_engine.strategies import get_strategy

# --------------------------------------------------------------------------- #
# Quickstart de la spec §2
# --------------------------------------------------------------------------- #


def test_quickstart_spec_returns_exact_numbers() -> None:
    """Quickstart literal de la spec §2: numeros validados a mano."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )

    assert result.summary.total_interest == Decimal("2020.68")
    assert result.summary.total_paid == Decimal("17020.68")
    assert result.summary.periods_count == 12
    assert len(result.schedule) == 12
    first = result.schedule[0]
    assert first.principal_component == Decimal("1118.39")
    assert first.interest_component == Decimal("300.00")
    assert first.balance == Decimal("13881.61")
    assert first.payment == Decimal("1418.39")
    assert result.mode is AmortizationMode.FRENCH_FIXED_PAYMENT
    # Cuadre de capital y saldo final en cero.
    assert sum(row.principal_component for row in result.schedule) == Decimal("15000.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_quickstart_periodicity_defaults_to_monthly() -> None:
    """Omision de periodicity aplica el default monthly (metadata lo refleja)."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert result.metadata["periodicity"] == "monthly"
    assert result.schedule[0].date == date(2026, 9, 9)


# --------------------------------------------------------------------------- #
# mode: enum, str, invalidos
# --------------------------------------------------------------------------- #


def test_mode_as_string_matches_enum() -> None:
    """mode como str ("FRENCH_FIXED_PAYMENT") produce el mismo resultado."""
    as_enum = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    as_str = simulate(
        mode="FRENCH_FIXED_PAYMENT",
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert as_str.to_dict() == as_enum.to_dict()
    assert as_str.mode is AmortizationMode.FRENCH_FIXED_PAYMENT


def test_mode_as_unknown_string_rejected() -> None:
    """mode str desconocido lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError, match="modalidad desconocida"):
        simulate(
            mode="FRENCH_FIXED",  # no es el nombre exacto de ninguna modalidad
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )


def test_mode_non_string_non_enum_rejected() -> None:
    """mode de tipo inesperado (int) lanza InvalidParametersError."""
    with pytest.raises(InvalidParametersError, match="mode debe ser AmortizationMode o str"):
        simulate(
            mode=3,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )


def test_mode_omission_raises_type_error() -> None:
    """Omitir mode (parametro requerido) lanza TypeError de Python."""
    with pytest.raises(TypeError):
        simulate(  # type: ignore[call-arg]
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )
    with pytest.raises(TypeError):
        simulate()  # type: ignore[call-arg]


# --------------------------------------------------------------------------- #
# request XOR kwargs
# --------------------------------------------------------------------------- #


def _french_request() -> AmortizationRequest:
    """Solicitud francesa equivalente al quickstart de la spec §2."""
    return AmortizationRequest(
        principal=Decimal("15000.00"),
        annual_rate=Decimal("0.24"),
        periods=12,
        periodicity="monthly",
        start_date=date(2026, 8, 9),
    )


def test_prebuilt_request_matches_kwargs() -> None:
    """request preconstruido produce el mismo resultado que kwargs equivalentes."""
    via_request = simulate(mode=AmortizationMode.FRENCH_FIXED_PAYMENT, request=_french_request())
    via_kwargs = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert via_request.to_dict() == via_kwargs.to_dict()


def test_request_plus_kwargs_rejected() -> None:
    """request y kwargs a la vez es una fuente ambigua -> InvalidParametersError."""
    with pytest.raises(InvalidParametersError, match="request.*kwargs"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            request=_french_request(),
            periods=12,
        )


def test_request_without_mode_fields_still_needs_mode() -> None:
    """AmortizationRequest no lleva campo mode: mode sigue siendo obligatorio."""
    result = simulate(mode=AmortizationMode.FRENCH_FIXED_PAYMENT, request=_french_request())
    assert result.mode is AmortizationMode.FRENCH_FIXED_PAYMENT


# --------------------------------------------------------------------------- #
# Conversion de tipos amigable
# --------------------------------------------------------------------------- #

QUICKSTART = {
    "mode": AmortizationMode.FRENCH_FIXED_PAYMENT,
    "principal": "15000.00",
    "annual_rate": "0.24",
    "periods": 12,
    "start_date": "2026-08-09",
}


def test_principal_str_and_decimal_equivalent() -> None:
    """principal como str y como Decimal producen el mismo resultado."""
    as_decimal = simulate(
        mode=QUICKSTART["mode"],
        principal=Decimal("15000.00"),
        annual_rate=QUICKSTART["annual_rate"],
        periods=QUICKSTART["periods"],
        start_date=QUICKSTART["start_date"],
    )
    as_str = simulate(**QUICKSTART)
    assert as_decimal.to_dict() == as_str.to_dict()


def test_principal_as_int_accepted() -> None:
    """principal como int entero se convierte a Decimal."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal=15000,
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert result.summary.total_interest == Decimal("2020.68")


def test_start_date_as_date_and_str_equivalent() -> None:
    """start_date como date y como str ISO producen el mismo resultado."""
    as_date = simulate(
        mode=QUICKSTART["mode"],
        principal=QUICKSTART["principal"],
        annual_rate=QUICKSTART["annual_rate"],
        periods=QUICKSTART["periods"],
        start_date=date(2026, 8, 9),
    )
    as_str = simulate(**QUICKSTART)
    assert as_date.to_dict() == as_str.to_dict()


def test_periods_as_string_integer_equivalent() -> None:
    """periods como str en formato entero ("12") se convierte a int."""
    as_str = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods="12",
        start_date="2026-08-09",
    )
    as_int = simulate(**QUICKSTART)
    assert as_str.to_dict() == as_int.to_dict()


def test_annual_rate_as_string_used_exactly() -> None:
    """annual_rate como str se convierte a Decimal exacto (sin float)."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert result.metadata["annual_rate"] == "0.24"
    assert result.summary.total_interest == Decimal("2020.68")


@pytest.mark.parametrize("periodicity", ["monthly", "biweekly", "weekly", "annual"])
def test_valid_periodicities_accepted(periodicity: str) -> None:
    """Las 4 periodicidades validas del Literal se aceptan."""
    result = simulate(
        mode=AmortizationMode.ZERO_INTEREST,
        principal="1200.00",
        annual_rate="0.00",
        periods=12,
        start_date="2026-08-09",
        periodicity=periodicity,
    )
    assert result.metadata["periodicity"] == periodicity
    assert len(result.schedule) == 12
    assert sum(row.principal_component for row in result.schedule) == Decimal("1200.00")
    assert result.schedule[-1].balance == Decimal("0.00")


def test_rounding_string_accepted() -> None:
    """rounding como str explicito se acepta y se propaga a metadata."""
    result = simulate(**QUICKSTART, rounding="ROUND_HALF_UP")
    assert result.metadata["rounding"] == "ROUND_HALF_UP"


# --------------------------------------------------------------------------- #
# Rechazo de float y conversiones invalidas
# --------------------------------------------------------------------------- #


def test_float_principal_rejected() -> None:
    """principal como float se rechaza (precision decimal, spec §3.1)."""
    with pytest.raises(InvalidParametersError, match="no float"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal=15000.0,
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )


def test_float_annual_rate_rejected() -> None:
    """annual_rate como float se rechaza."""
    with pytest.raises(InvalidParametersError, match="no float"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate=0.24,
            periods=12,
            start_date="2026-08-09",
        )


def test_float_down_payment_rejected() -> None:
    """down_payment como float se rechaza."""
    with pytest.raises(InvalidParametersError, match="no float"):
        simulate(
            mode=AmortizationMode.DOWN_PAYMENT_ADJUSTED,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            down_payment=3000.0,
        )


def test_float_periods_rejected() -> None:
    """periods como float se rechaza (numero de periodos entero)."""
    with pytest.raises(InvalidParametersError, match="entero"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12.0,
            start_date="2026-08-09",
        )


def test_bool_periods_rejected() -> None:
    """periods como bool se rechaza (bool es subclase de int)."""
    with pytest.raises(InvalidParametersError, match="entero"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=True,
            start_date="2026-08-09",
        )


def test_non_numeric_principal_rejected() -> None:
    """principal no convertible a Decimal se rechaza."""
    with pytest.raises(InvalidParametersError, match="monto"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="abc",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )


def test_invalid_periods_string_rejected() -> None:
    """periods como str no entero se rechaza."""
    with pytest.raises(InvalidParametersError, match="entero"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods="x",
            start_date="2026-08-09",
        )


def test_non_int_periods_rejected() -> None:
    """periods de tipo inesperado (None) se rechaza."""
    with pytest.raises(InvalidParametersError, match="entero"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=None,  # type: ignore[arg-type]
            start_date="2026-08-09",
        )


def test_invalid_start_date_string_rejected() -> None:
    """start_date ISO invalida se rechaza."""
    with pytest.raises(InvalidParametersError, match="ISO"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-13-99",
        )


def test_datetime_start_date_rejected() -> None:
    """start_date como datetime con hora se rechaza (ISO de fecha pura)."""
    with pytest.raises(InvalidParametersError, match="no datetime"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date=datetime(2026, 8, 9, 12, 30),
        )


def test_non_date_start_date_rejected() -> None:
    """start_date de tipo inesperado se rechaza."""
    with pytest.raises(InvalidParametersError, match="datetime.date o str ISO"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date=123,
        )


def test_invalid_periodicity_rejected() -> None:
    """periodicity fuera del Literal se rechaza en la conversion."""
    with pytest.raises(InvalidParametersError, match="periodicity"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            periodicity="quincenal",
        )


def test_non_string_rounding_rejected() -> None:
    """rounding no string se rechaza en la conversion."""
    with pytest.raises(InvalidParametersError, match="rounding"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            rounding=123,
        )


def test_unknown_kwarg_rejected() -> None:
    """Un campo que no existe en AmortizationRequest se rechaza."""
    with pytest.raises(InvalidParametersError, match="campo desconocido"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            quincena=True,
        )


def test_missing_required_fields_rejected() -> None:
    """Faltar principal/start_date -> InvalidParametersError con los campos."""
    with pytest.raises(InvalidParametersError, match="obligatorios"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            annual_rate="0.24",
            periods=12,
        )


# --------------------------------------------------------------------------- #
# Conversión de dicts -> dataclasses
# --------------------------------------------------------------------------- #


def test_extra_payments_dict_equals_dataclass_reduce_term() -> None:
    """extra_payments como dict equivale a ExtraPayment (reduce_term)."""
    via_dict = simulate(
        mode=AmortizationMode.EXTRA_PAYMENTS,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        extra_payments=[{"period": 6, "amount": "2000.00"}],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.EXTRA_PAYMENTS,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        extra_payments=[ExtraPayment(period=6, amount=Decimal("2000.00"))],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.summary.periods_count == 11  # reduce_term acorta el plazo
    assert sum(row.principal_component for row in via_dict.schedule) == Decimal("15000.00")


def test_extra_payments_dict_equals_dataclass_reduce_payment() -> None:
    """extra_payments como dict equivale a ExtraPayment (reduce_payment)."""
    via_dict = simulate(
        mode=AmortizationMode.EXTRA_PAYMENTS,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        extra_payments=[{"period": 6, "amount": "2000.00"}],
        extra_payment_behavior="reduce_payment",
    )
    via_dataclass = simulate(
        mode=AmortizationMode.EXTRA_PAYMENTS,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        extra_payments=[ExtraPayment(period=6, amount=Decimal("2000.00"))],
        extra_payment_behavior="reduce_payment",
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.metadata["extra_payment_behavior"] == "reduce_payment"
    assert len(via_dict.schedule) == 12  # reduce_payment mantiene el plazo
    assert sum(row.principal_component for row in via_dict.schedule) == Decimal("15000.00")


def test_extra_payments_invalid_behavior_rejected() -> None:
    """extra_payment_behavior fuera del Literal se rechaza."""
    with pytest.raises(InvalidParametersError, match="extra_payment_behavior"):
        simulate(
            mode=AmortizationMode.EXTRA_PAYMENTS,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            extra_payments=[{"period": 6, "amount": "2000.00"}],
            extra_payment_behavior="reduce_plazo",
        )


def test_extra_payments_missing_amount_rejected() -> None:
    """Dict sin la clave obligatoria amount se rechaza."""
    with pytest.raises(InvalidParametersError, match="amount"):
        simulate(
            mode=AmortizationMode.EXTRA_PAYMENTS,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            extra_payments=[{"period": 6}],
        )


def test_extra_payments_unknown_key_rejected() -> None:
    """Dict con claves desconocidas se rechaza."""
    with pytest.raises(InvalidParametersError, match="claves desconocidas"):
        simulate(
            mode=AmortizationMode.EXTRA_PAYMENTS,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            extra_payments=[{"period": 6, "amount": "2000.00", "extra": "x"}],
        )


def test_extra_payments_item_not_dict_rejected() -> None:
    """Item de extra_payments que no es dict ni ExtraPayment se rechaza."""
    with pytest.raises(InvalidParametersError, match="ExtraPayment o dict"):
        simulate(
            mode=AmortizationMode.EXTRA_PAYMENTS,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            extra_payments=[6],
        )


def test_extra_payments_not_list_rejected() -> None:
    """extra_payments que no es lista se rechaza."""
    with pytest.raises(InvalidParametersError, match="lista"):
        simulate(
            mode=AmortizationMode.EXTRA_PAYMENTS,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            extra_payments="no es lista",
        )


def test_rate_schedule_dict_period_to_none_equals_dataclass() -> None:
    """rate_schedule como dict sin period_to equivale a RateChange(7, None, ...)."""
    via_dict = simulate(
        mode=AmortizationMode.VARIABLE_RATE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        rate_schedule=[{"period_from": 7, "annual_rate": "0.30"}],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.VARIABLE_RATE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        rate_schedule=[RateChange(period_from=7, period_to=None, annual_rate=Decimal("0.30"))],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.schedule[6].extra_data["annual_rate"] == "0.30"
    assert sum(row.principal_component for row in via_dict.schedule) == Decimal("15000.00")


def test_rate_schedule_dict_with_period_to_equals_dataclass() -> None:
    """rate_schedule como dict con period_to equivale a RateChange(1, 6, ...)."""
    via_dict = simulate(
        mode=AmortizationMode.VARIABLE_RATE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        rate_schedule=[{"period_from": 1, "period_to": 6, "annual_rate": "0.24"}],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.VARIABLE_RATE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        rate_schedule=[RateChange(period_from=1, period_to=6, annual_rate=Decimal("0.24"))],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()


def test_rate_schedule_missing_required_rejected() -> None:
    """Dict de rate_schedule sin period_from se rechaza."""
    with pytest.raises(InvalidParametersError, match="period_from"):
        simulate(
            mode=AmortizationMode.VARIABLE_RATE,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            rate_schedule=[{"annual_rate": "0.30"}],
        )


def test_rate_schedule_item_not_dict_rejected() -> None:
    """Item de rate_schedule que no es dict ni RateChange se rechaza."""
    with pytest.raises(InvalidParametersError, match="RateChange o dict"):
        simulate(
            mode=AmortizationMode.VARIABLE_RATE,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            rate_schedule=[7],
        )


def test_fees_dict_amount_equals_dataclass() -> None:
    """fees como dict con amount fijo equivale a Fee(amount=...)."""
    via_dict = simulate(
        mode=AmortizationMode.FEES_AND_INSURANCE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        fees=[{"name": "seguro", "amount": "25.00"}],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.FEES_AND_INSURANCE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        fees=[Fee(name="seguro", amount=Decimal("25.00"))],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.schedule[0].fees_component == Decimal("25.00")
    assert via_dict.summary.total_fees == Decimal("300.00")


def test_fees_dict_rate_equals_dataclass() -> None:
    """fees como dict con rate porcentual equivale a Fee(rate=...)."""
    via_dict = simulate(
        mode=AmortizationMode.FEES_AND_INSURANCE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        fees=[{"name": "seguro", "rate": "0.02"}],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.FEES_AND_INSURANCE,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        fees=[Fee(name="seguro", rate=Decimal("0.02"))],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.schedule[0].fees_component == Decimal("25.00")


def test_fees_missing_name_rejected() -> None:
    """Dict de fee sin name (clave obligatoria) se rechaza."""
    with pytest.raises(InvalidParametersError, match="name"):
        simulate(
            mode=AmortizationMode.FEES_AND_INSURANCE,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            fees=[{"amount": "25.00"}],
        )


def test_fees_invalid_periodicity_rejected() -> None:
    """Dict de fee con periodicity fuera del Literal se rechaza."""
    with pytest.raises(InvalidParametersError, match="periodicity"):
        simulate(
            mode=AmortizationMode.FEES_AND_INSURANCE,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            fees=[{"name": "seguro", "amount": "25.00", "periodicity": "mensual"}],
        )


def test_fees_item_not_dict_rejected() -> None:
    """Item de fees que no es dict ni Fee se rechaza."""
    with pytest.raises(InvalidParametersError, match="Fee o dict"):
        simulate(
            mode=AmortizationMode.FEES_AND_INSURANCE,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            fees=[7],
        )


def test_custom_payments_dict_equals_dataclass() -> None:
    """custom_payments como dict equivale a CustomPayment."""
    via_dict = simulate(
        mode=AmortizationMode.CUSTOM_SCHEDULE,
        principal="10000.00",
        annual_rate="0.12",
        periods=12,
        start_date="2026-08-09",
        custom_payments=[
            {"period": 1, "amount": "1100.00"},
            {"period": 6, "amount": "2100.00"},
            {"period": 12, "amount": "7000.00"},
        ],
    )
    via_dataclass = simulate(
        mode=AmortizationMode.CUSTOM_SCHEDULE,
        principal="10000.00",
        annual_rate="0.12",
        periods=12,
        start_date="2026-08-09",
        custom_payments=[
            CustomPayment(period=1, amount=Decimal("1100.00")),
            CustomPayment(period=6, amount=Decimal("2100.00")),
            CustomPayment(period=12, amount=Decimal("7000.00")),
        ],
    )
    assert via_dict.to_dict() == via_dataclass.to_dict()
    assert via_dict.summary.periods_count == 3
    assert sum(row.principal_component for row in via_dict.schedule) == Decimal("10000.00")
    assert via_dict.schedule[-1].balance == Decimal("0.00")


def test_inflation_index_str_list_equals_decimal_list() -> None:
    """inflation_index como lista de str equivale a lista de Decimal."""
    via_str = simulate(
        mode=AmortizationMode.INDEXED_INFLATION,
        principal="1000.00",
        annual_rate="0.12",
        periods=2,
        start_date="2026-08-09",
        inflation_index=["1.02", "1.01"],
    )
    via_decimal = simulate(
        mode=AmortizationMode.INDEXED_INFLATION,
        principal="1000.00",
        annual_rate="0.12",
        periods=2,
        start_date="2026-08-09",
        inflation_index=[Decimal("1.02"), Decimal("1.01")],
    )
    assert via_str.to_dict() == via_decimal.to_dict()
    assert via_str.metadata["principal_effective"] == "1030.20"
    assert sum(row.principal_component for row in via_str.schedule) == Decimal("1030.20")


def test_inflation_index_not_list_rejected() -> None:
    """inflation_index que no es lista se rechaza."""
    with pytest.raises(InvalidParametersError, match="lista"):
        simulate(
            mode=AmortizationMode.INDEXED_INFLATION,
            principal="1000.00",
            annual_rate="0.12",
            periods=2,
            start_date="2026-08-09",
            inflation_index="1.02",
        )


def test_inflation_index_float_item_rejected() -> None:
    """Un factor float dentro de inflation_index se rechaza."""
    with pytest.raises(InvalidParametersError, match="no float"):
        simulate(
            mode=AmortizationMode.INDEXED_INFLATION,
            principal="1000.00",
            annual_rate="0.12",
            periods=2,
            start_date="2026-08-09",
            inflation_index=[1.02, "1.01"],
        )


def test_optional_none_kwargs_accepted() -> None:
    """Campos opcionales pasados como None explicitos se aceptan."""
    base = simulate(**QUICKSTART)
    with_none = simulate(
        mode=QUICKSTART["mode"],
        principal=QUICKSTART["principal"],
        annual_rate=QUICKSTART["annual_rate"],
        periods=QUICKSTART["periods"],
        start_date=QUICKSTART["start_date"],
        down_payment=None,
        extra_payments=None,
        rate_schedule=None,
        fees=None,
        grace_periods=None,
        inflation_index=None,
        custom_payments=None,
    )
    assert with_none.to_dict() == base.to_dict()


# --------------------------------------------------------------------------- #
# Propagacion intacta de errores propios
# --------------------------------------------------------------------------- #


def test_negative_principal_propagated() -> None:
    """principal negativo -> NegativePrincipalError (propagada del modelo)."""
    with pytest.raises(NegativePrincipalError):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="-100",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
        )


def test_rate_out_of_range_propagated() -> None:
    """annual_rate fuera de [0, 1] -> RateOutOfRangeError (propagada de la estrategia)."""
    with pytest.raises(RateOutOfRangeError):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="1.5",
            periods=12,
            start_date="2026-08-09",
        )


def test_zero_periods_rejected() -> None:
    """periods = 0 -> InvalidParametersError (desde __post_init__, sin duplicar)."""
    with pytest.raises(InvalidParametersError, match="periods"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate="0.24",
            periods=0,
            start_date="2026-08-09",
        )


def test_errors_are_financial_engine_errors() -> None:
    """Todos los errores de parametros derivan de FinancialEngineError."""
    base = {
        "mode": AmortizationMode.FRENCH_FIXED_PAYMENT,
        "principal": "15000.00",
        "annual_rate": "0.24",
        "periods": 12,
        "start_date": "2026-08-09",
    }
    for bad_kwargs in (
        {"principal": 15000.0},
        {"annual_rate": 0.24},
        {"periods": 0},
        {"principal": "-100"},
        {"start_date": "2026-13-99"},
        {"periodicity": "quincenal"},
    ):
        with pytest.raises(FinancialEngineError):
            simulate(**{**base, **bad_kwargs})


def test_annual_rate_none_in_french_raises_invalid_parameters() -> None:
    """Regresion del bug: annual_rate=None en FRENCH da error propio, no TypeError.

    ``annual_rate`` es un campo obligatorio de toda solicitud (spec §5 lo
    declara ``Decimal`` sin default en ``AmortizationRequest``): un ``None``
    explicito debe traducirse a :class:`InvalidParametersError` en la
    conversion del engine, nunca filtrar un ``TypeError`` crudo de la
    aritmetica ``Decimal`` de la estrategia (spec §8: jerarquia propia).
    """
    with pytest.raises(InvalidParametersError, match="obligatorio"):
        simulate(
            mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
            principal="15000.00",
            annual_rate=None,  # type: ignore[arg-type]
            periods=12,
            start_date="2026-08-09",
        )


def test_annual_rate_none_zero_interest_raises_invalid_parameters() -> None:
    """annual_rate=None con ZERO_INTEREST tambien da InvalidParametersError.

    ZERO_INTEREST exige ``annual_rate == 0`` (un ``Decimal``); ``None`` es
    una violacion del contrato igual que en cualquier otra modalidad y se
    rechaza en la conversion con el mismo error propio.
    """
    with pytest.raises(InvalidParametersError, match="obligatorio"):
        simulate(
            mode=AmortizationMode.ZERO_INTEREST,
            principal="6000.00",
            annual_rate=None,  # type: ignore[arg-type]
            periods=12,
            start_date="2026-08-09",
        )


def test_annual_rate_none_custom_schedule_raises_invalid_parameters() -> None:
    """annual_rate=None con CUSTOM_SCHEDULE da InvalidParametersError.

    CUSTOM_SCHEDULE usa ``annual_rate`` para repartir cada pago entre
    interes y capital; sin la red de seguridad del engine un ``None``
    llegaria a ``periodic_rate(None, ...)`` y filtraria un ``TypeError``
    crudo (la especificacion §5 lo declara campo obligatorio).
    """
    with pytest.raises(InvalidParametersError, match="obligatorio"):
        simulate(
            mode=AmortizationMode.CUSTOM_SCHEDULE,
            principal="10000.00",
            annual_rate=None,  # type: ignore[arg-type]
            periods=12,
            start_date="2026-08-09",
            custom_payments=[
                {"period": 1, "amount": "1100.00"},
                {"period": 6, "amount": "2100.00"},
                {"period": 12, "amount": "7000.00"},
            ],
        )


def test_direct_strategy_call_with_none_rate_raises_engine_error() -> None:
    """Red de seguridad: llamada directa a la estrategia con tasa None.

    Aunque se invoque ``get_strategy(...).compute(request)`` sin pasar por
    ``simulate``, un ``None`` en ``annual_rate`` debe dar
    :class:`InvalidParametersError` (de la jerarquia propia, via
    ``base._validate_rate`` dentro de ``_preflight``), nunca un
    ``TypeError`` crudo.
    """
    request = AmortizationRequest(
        principal=Decimal("15000.00"),
        annual_rate=None,  # type: ignore[arg-type]
        periods=12,
        periodicity="monthly",
        start_date=date(2026, 8, 9),
    )
    with pytest.raises(InvalidParametersError, match="obligatorio"):
        get_strategy(AmortizationMode.FRENCH_FIXED_PAYMENT).compute(request)


def test_direct_strategy_call_with_non_decimal_rate_raises_engine_error() -> None:
    """Red de seguridad: tasa no Decimal (p.ej. str) via llamada directa.

    ``base._validate_rate`` rechaza cualquier tipo no ``Decimal`` con
    :class:`InvalidParametersError` antes de comparar rangos, evitando un
    ``TypeError`` crudo de la aritmetica ``Decimal``.
    """
    request = AmortizationRequest(
        principal=Decimal("15000.00"),
        annual_rate="0.24",  # type: ignore[arg-type]
        periods=12,
        periodicity="monthly",
        start_date=date(2026, 8, 9),
    )
    with pytest.raises(InvalidParametersError, match="Decimal"):
        get_strategy(AmortizationMode.FRENCH_FIXED_PAYMENT).compute(request)


# --------------------------------------------------------------------------- #
# Edge cases de contrato
# --------------------------------------------------------------------------- #


def test_zero_principal_returns_empty_schedule() -> None:
    """principal 0 -> calendario vacio, resumen en ceros, periods_count 0."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="0.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
    )
    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")
    assert result.summary.total_interest == Decimal("0.00")
    assert result.summary.total_fees == Decimal("0.00")


def test_single_period_schedule() -> None:
    """Un solo periodo: una fila, cuadre completo y saldo final en cero."""
    result = simulate(
        mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
        principal="15000.00",
        annual_rate="0.24",
        periods=1,
        start_date="2026-08-09",
    )
    assert len(result.schedule) == 1
    assert result.schedule[0].principal_component == Decimal("15000.00")
    assert result.schedule[0].balance == Decimal("0.00")


def test_zero_interest_mode() -> None:
    """Tasa 0%: cuotas de principal/n sin intereses."""
    result = simulate(
        mode=AmortizationMode.ZERO_INTEREST,
        principal="6000.00",
        annual_rate="0.00",
        periods=12,
        start_date="2026-08-09",
    )
    assert result.summary.total_interest == Decimal("0.00")
    assert all(row.interest_component == Decimal("0.00") for row in result.schedule)
    assert result.schedule[0].payment == Decimal("500.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("6000.00")


def test_full_down_payment_returns_empty_schedule() -> None:
    """Enganche == 100% del principal -> sin capital a amortizar."""
    result = simulate(
        mode=AmortizationMode.DOWN_PAYMENT_ADJUSTED,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        down_payment="15000.00",
    )
    assert result.schedule == []
    assert result.summary.periods_count == 0
    assert result.summary.total_paid == Decimal("0.00")


def test_extra_payments_liquidate_early() -> None:
    """Abono que cubre el saldo liquida el credito antes de tiempo."""
    result = simulate(
        mode=AmortizationMode.EXTRA_PAYMENTS,
        principal="1000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        extra_payments=[{"period": 1, "amount": "2000.00"}],
    )
    assert len(result.schedule) == 1
    assert result.schedule[0].balance == Decimal("0.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("1000.00")


def test_grace_period_interest_only_behavior() -> None:
    """Submodalidad de gracia interest_only via kwargs."""
    result = simulate(
        mode=AmortizationMode.GRACE_PERIOD_DEFERRED,
        principal="15000.00",
        annual_rate="0.24",
        periods=12,
        start_date="2026-08-09",
        grace_periods=3,
        grace_period_behavior="interest_only",
    )
    assert result.metadata["grace_period_behavior"] == "interest_only"
    assert len(result.schedule) == 12
    assert result.schedule[0].payment == Decimal("300.00")
    assert result.schedule[0].principal_component == Decimal("0.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal("15000.00")


def test_grace_period_invalid_behavior_rejected() -> None:
    """grace_period_behavior fuera del Literal se rechaza."""
    with pytest.raises(InvalidParametersError, match="grace_period_behavior"):
        simulate(
            mode=AmortizationMode.GRACE_PERIOD_DEFERRED,
            principal="15000.00",
            annual_rate="0.24",
            periods=12,
            start_date="2026-08-09",
            grace_periods=3,
            grace_period_behavior="raro",
        )


# --------------------------------------------------------------------------- #
# Las 13 modalidades via simulate
# --------------------------------------------------------------------------- #

#: (mode, kwargs minimos validos, principal a cuadrar como str)
ALL_MODES: list[tuple[AmortizationMode, dict[str, Any], str]] = [
    (
        AmortizationMode.SIMPLE_INTEREST,
        {"principal": "1200.00", "annual_rate": "0.12", "periods": 12},
        "1200.00",
    ),
    (
        AmortizationMode.COMPOUND_INTEREST,
        {"principal": "1000.00", "annual_rate": "0.12", "periods": 12},
        "1000.00",
    ),
    (
        AmortizationMode.FRENCH_FIXED_PAYMENT,
        {"principal": "15000.00", "annual_rate": "0.24", "periods": 12},
        "15000.00",
    ),
    (
        AmortizationMode.GERMAN_CONSTANT_AMORTIZATION,
        {"principal": "15000.00", "annual_rate": "0.24", "periods": 12},
        "15000.00",
    ),
    (
        AmortizationMode.AMERICAN_BULLET,
        {"principal": "10000.00", "annual_rate": "0.12", "periods": 12},
        "10000.00",
    ),
    (
        AmortizationMode.DOWN_PAYMENT_ADJUSTED,
        {
            "principal": "15000.00",
            "annual_rate": "0.24",
            "periods": 12,
            "down_payment": "3000.00",
        },
        "12000.00",
    ),
    (
        AmortizationMode.EXTRA_PAYMENTS,
        {
            "principal": "15000.00",
            "annual_rate": "0.24",
            "periods": 12,
            "extra_payments": [{"period": 6, "amount": "2000.00"}],
        },
        "15000.00",
    ),
    (
        AmortizationMode.ZERO_INTEREST,
        {"principal": "6000.00", "annual_rate": "0.00", "periods": 12},
        "6000.00",
    ),
    (
        AmortizationMode.VARIABLE_RATE,
        {
            "principal": "15000.00",
            "annual_rate": "0.24",
            "periods": 12,
            "rate_schedule": [{"period_from": 7, "annual_rate": "0.30"}],
        },
        "15000.00",
    ),
    (
        AmortizationMode.CUSTOM_SCHEDULE,
        {
            "principal": "10000.00",
            "annual_rate": "0.12",
            "periods": 12,
            "custom_payments": [
                {"period": 1, "amount": "1100.00"},
                {"period": 6, "amount": "2100.00"},
                {"period": 12, "amount": "7000.00"},
            ],
        },
        "10000.00",
    ),
    (
        AmortizationMode.GRACE_PERIOD_DEFERRED,
        {
            "principal": "15000.00",
            "annual_rate": "0.24",
            "periods": 12,
            "grace_periods": 3,
        },
        "15918.12",
    ),
    (
        AmortizationMode.FEES_AND_INSURANCE,
        {
            "principal": "15000.00",
            "annual_rate": "0.24",
            "periods": 12,
            "fees": [{"name": "seguro", "rate": "0.02"}],
        },
        "15000.00",
    ),
    (
        AmortizationMode.INDEXED_INFLATION,
        {
            "principal": "1000.00",
            "annual_rate": "0.12",
            "periods": 12,
            "inflation_index": ["1.004"] * 12,
        },
        "1049.07",
    ),
]


@pytest.mark.parametrize("mode,kwargs,expected_principal", ALL_MODES)
def test_all_modes_invocable_via_simulate(
    mode: AmortizationMode, kwargs: dict[str, Any], expected_principal: str
) -> None:
    """Las 13 modalidades son invocables via simulate con cuadre de capital."""
    result = simulate(mode=mode, start_date="2026-08-09", **kwargs)

    assert isinstance(result, AmortizationResult)
    assert result.mode is mode
    assert result.schedule
    assert result.schedule[-1].balance == Decimal("0.00")
    assert sum(row.principal_component for row in result.schedule) == Decimal(expected_principal)
    assert result.summary.periods_count == len(result.schedule)


@pytest.mark.parametrize("mode,kwargs", [(m, k) for m, k, _ in ALL_MODES])
def test_annual_rate_none_rejected_in_every_mode(
    mode: AmortizationMode, kwargs: dict[str, Any]
) -> None:
    """annual_rate=None es un error de contrato en las 13 modalidades.

    La tasa anual es un campo obligatorio de toda solicitud (el modelo la
    declara ``Decimal`` sin default y las 13 estrategias la consumen: ZERO
    exige ``0``, CUSTOM reparte cada pago con ella): ``None`` debe dar
    :class:`InvalidParametersError` en la conversion del engine en todas las
    modalidades, nunca un ``TypeError`` crudo de la aritmetica ``Decimal``.
    """
    no_rate_kwargs = {key: value for key, value in kwargs.items() if key != "annual_rate"}
    with pytest.raises(InvalidParametersError, match="annual_rate"):
        simulate(
            mode=mode,
            start_date="2026-08-09",
            annual_rate=None,  # type: ignore[arg-type]
            **no_rate_kwargs,
        )


# --------------------------------------------------------------------------- #
# Determinismo y serializacion
# --------------------------------------------------------------------------- #


def test_determinism_two_calls_identical() -> None:
    """Dos llamadas con la misma entrada producen to_dict() identico."""
    first = simulate(**QUICKSTART)
    second = simulate(**QUICKSTART)
    assert first.to_dict() == second.to_dict()


def test_json_roundtrip_matches_dict() -> None:
    """json.loads(to_json()) == to_dict() (roundtrip JSON exacto)."""
    result = simulate(**QUICKSTART)
    assert json.loads(result.to_json()) == result.to_dict()


def test_to_dict_schema_shape() -> None:
    """El schema de to_dict() es mode/schedule/summary/metadata."""
    data = simulate(**QUICKSTART).to_dict()
    assert set(data) == {"mode", "schedule", "summary", "metadata"}
    assert data["mode"] == "FRENCH_FIXED_PAYMENT"
    assert len(data["schedule"]) == 12
    assert data["summary"]["periods_count"] == 12
    assert data["metadata"]["principal"] == "15000.00"
    assert data["metadata"]["start_date"] == "2026-08-09"


# --------------------------------------------------------------------------- #
# API publica
# --------------------------------------------------------------------------- #


def test_public_api_exports_are_correct_types() -> None:
    """Los re-exports de financial_engine tienen el tipo correcto."""
    assert callable(simulate)
    assert isinstance(AmortizationMode, type) and issubclass(AmortizationMode, Enum)
    assert len(AmortizationMode) == 13
    for cls in (AmortizationRequest, PaymentRow, AmortizationSummary, AmortizationResult):
        assert isinstance(cls, type)
    for exc in (
        InvalidParametersError,
        NegativePrincipalError,
        RateOutOfRangeError,
        ScheduleMismatchError,
    ):
        assert issubclass(exc, FinancialEngineError)
    for cls in (ExtraPayment, RateChange, Fee, CustomPayment):
        assert isinstance(cls, type)
    assert __version__ == "0.1.0"


def test_public_api_all_names_exported() -> None:
    """Todos los nombres publicos son importables desde el paquete raiz."""
    import financial_engine as fe

    for name in (
        "simulate",
        "AmortizationMode",
        "AmortizationRequest",
        "PaymentRow",
        "AmortizationSummary",
        "AmortizationResult",
        "ExtraPayment",
        "RateChange",
        "Fee",
        "CustomPayment",
        "FinancialEngineError",
        "InvalidParametersError",
        "NegativePrincipalError",
        "RateOutOfRangeError",
        "ScheduleMismatchError",
        "__version__",
    ):
        assert hasattr(fe, name)
        assert name in fe.__all__
