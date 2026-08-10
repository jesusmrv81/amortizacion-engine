"""Paquete de estrategias de amortizacion (patron Strategy).

Cada modalidad de credito se implementa como una clase que cumple la interfaz
comun :class:`AmortizationStrategy` (definida en
``financial_engine.strategies.base``) y expone un metodo ``compute`` que
recibe una :class:`AmortizationRequest` y devuelve un
:class:`AmortizationResult`.

El registro :data:`STRATEGY_REGISTRY` mapea cada :class:`AmortizationMode` a
su clase de estrategia; :func:`get_strategy` devuelve una instancia lista
para ``compute``. Las 13 modalidades de la spec estan registradas:
interes simple, interes compuesto, sistema frances, sistema aleman, sistema
americano, con enganche, con abonos extraordinarios, sin intereses, tasa
variable, pagos personalizados, periodo de gracia, con cargos/seguros e
indexado a inflacion.

Example:
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationMode, AmortizationRequest
    >>> from datetime import date
    >>> estrategia = get_strategy(AmortizationMode.SIMPLE_INTEREST)
    >>> estrategia.mode
    <AmortizationMode.SIMPLE_INTEREST: 'SIMPLE_INTEREST'>
    >>> len(STRATEGY_REGISTRY)
    13
    >>> AmortizationMode.FEES_AND_INSURANCE in STRATEGY_REGISTRY
    True
"""

from __future__ import annotations

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode
from financial_engine.strategies.american_bullet import AmericanBulletStrategy
from financial_engine.strategies.base import AmortizationStrategy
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

#: Registro de estrategias disponibles: cada modalidad -> su clase.
STRATEGY_REGISTRY: dict[AmortizationMode, type[AmortizationStrategy]] = {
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


def get_strategy(mode: AmortizationMode) -> AmortizationStrategy:
    """Devuelve una instancia de la estrategia registrada para una modalidad.

    Args:
        mode: Modalidad de amortizacion solicitada.

    Returns:
        Instancia (stateless) de la estrategia correspondiente.

    Raises:
        InvalidParametersError: Si la modalidad no tiene una estrategia
            registrada.
    """
    try:
        strategy_class = STRATEGY_REGISTRY[mode]
    except KeyError:
        raise InvalidParametersError(
            f"no hay estrategia registrada para {mode.name}; modalidades "
            f"disponibles: {sorted(mode.name for mode in STRATEGY_REGISTRY)}"
        ) from None
    return strategy_class()
