"""Estrategia de interes simple sobre saldo insoluto (modalidad 1).

Decision de modelado documentada: el capital se amortiza en **partes
iguales** ``A = principal / periods`` y cada periodo paga el interes simple
sobre el saldo insoluto previo. No es bullet ni solo-interes: cada cuota
combina amortizacion de capital mas interes, y el interes decrece
linealmente sin capitalizar en ningun momento. Esta matematica es identica a
la del sistema aleman (:class:`GermanConstantAmortizationStrategy`); ambas
modalidades se diferencian solo en ``mode`` y en la ``metadata``.

Formula (``i`` = tasa periodica de ``periodic_rate``):

    - ``A = money(principal / periods)``
    - ``interes_k = money(saldo_{k-1} * i)``
    - ``principal_k = A``
    - ``saldo_k = saldo_{k-1} - A``
    - ``cuota_k = A + interes_k``

El drift de centavos de ``principal / periods`` lo absorbe
:func:`financial_engine.rounding.reconcile_last_payment` al cierre.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("1200.00"), annual_rate=Decimal("0.12"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = SimpleInterestStrategy().compute(request)
    >>> resultado.summary.total_interest
    Decimal('78.00')
    >>> resultado.summary.total_paid
    Decimal('1278.00')
    >>> resultado.schedule[0].interest_component
    Decimal('12.00')
"""

from __future__ import annotations

from financial_engine.models import AmortizationMode, AmortizationRequest, AmortizationResult
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _constant_principal_schedule,
    _finalize,
    _preflight,
    periodic_rate,
)


class SimpleInterestStrategy(AmortizationStrategy):
    """Interes simple sobre saldo insoluto con amortizacion de capital igual.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.SIMPLE_INTEREST

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion de interes simple.

        Args:
            request: Parametros de entrada del credito.

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight
        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        rows = _constant_principal_schedule(
            request.principal,
            request.periods,
            periodic,
            request.start_date,
            request.periodicity,
            rounding,
        )
        return _finalize(self.mode, request, rows, request.principal, periodic, rounding)
