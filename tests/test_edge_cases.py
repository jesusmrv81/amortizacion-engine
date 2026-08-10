"""Edge cases transversales de 1 solo periodo (spec §8).

Cierra la brecha del hito ``tests``: un calendario de **1 solo periodo**
para las 5 modalidades que no lo cubrian directamente en su archivo de
tests (``EXTRA_PAYMENTS``, ``VARIABLE_RATE``, ``CUSTOM_SCHEDULE``,
``FEES_AND_INSURANCE`` e ``INDEXED_INFLATION``). Las otras 8 modalidades
ya tienen su ``test_single_period`` en el archivo de su modalidad.

En cada caso se verifica la invariante critica del motor:

- ``sum(principal_component) == principal`` (cuadre de capital).
- ``schedule[-1].balance == Decimal("0.00")`` (saldo final en cero).
- ``len(schedule) == 1`` y la invariante de fila ``payment == pc + ic + fc + ep``.

Cada modalidad necesita sus inputs especificos incluso en 1 periodo:
``extra_payments`` para EXTRA_PAYMENTS (obligatorio, no vacio),
``rate_schedule`` para VARIABLE_RATE, ``custom_payments`` con
:class:`CustomPayment` para CUSTOM_SCHEDULE, ``fees`` para
FEES_AND_INSURANCE (obligatorio, no vacio) e ``inflation_index`` con
exactamente 1 factor para INDEXED_INFLATION.
"""

from decimal import Decimal

import pytest

from financial_engine.models import (
    AmortizationMode,
    CustomPayment,
    ExtraPayment,
    Fee,
    RateChange,
)
from financial_engine.strategies import get_strategy

#: Casos de 1 periodo: (mode, overrides, principal a cuadrar).
#: Para INDEXED_INFLATION el cuadre es contra ``principal_effective``
#: (saldo indexado), igual que en el test transversal de test_engine.py.
SINGLE_PERIOD_CASES: list[tuple[AmortizationMode, dict[str, object], str]] = [
    (
        AmortizationMode.EXTRA_PAYMENTS,
        {"extra_payments": [ExtraPayment(1, Decimal("100.00"))]},
        "1000.00",
    ),
    (
        AmortizationMode.VARIABLE_RATE,
        {"rate_schedule": [RateChange(1, 1, Decimal("0.24"))]},
        "1000.00",
    ),
    (
        AmortizationMode.CUSTOM_SCHEDULE,
        {"custom_payments": [CustomPayment(1, Decimal("1000.00"))]},
        "1000.00",
    ),
    (
        AmortizationMode.FEES_AND_INSURANCE,
        {"fees": [Fee(name="seguro", amount=Decimal("10.00"))]},
        "1000.00",
    ),
    (
        AmortizationMode.INDEXED_INFLATION,
        {"inflation_index": [Decimal("1.01")]},
        "1010.00",
    ),
]


@pytest.mark.parametrize("mode,overrides,quadre", SINGLE_PERIOD_CASES)
def test_single_period_quadre_and_zero_balance(
    mode: AmortizationMode,
    overrides: dict[str, object],
    quadre: str,
    make_request,
) -> None:
    """1 solo periodo: cuadre de capital, saldo final 0.00 y 1 fila."""
    request = make_request(
        principal=Decimal("1000.00"),
        annual_rate=Decimal("0.12"),
        periods=1,
        **overrides,
    )
    result = get_strategy(mode).compute(request)

    assert len(result.schedule) == 1
    sum_principal = sum(row.principal_component for row in result.schedule)
    assert sum_principal == Decimal(quadre)
    assert result.schedule[-1].balance == Decimal("0.00")
    row = result.schedule[0]
    assert row.payment == (
        row.principal_component + row.interest_component + row.fees_component + row.extra_payment
    )
