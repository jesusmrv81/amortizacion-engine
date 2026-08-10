"""Estrategia del sistema aleman: amortizacion constante, cuota decreciente (modalidad 4).

El capital a amortizar es constante ``A = principal / periods`` en cada
periodo y la cuota decrece porque el interes se calcula sobre el saldo
insoluto previo, que se reduce linealmente.

Formula (``i`` = tasa periodica de ``periodic_rate``, ``n`` = ``periods``):

    - ``A = money(principal / n)``
    - ``interes_k = money(saldo_{k-1} * i)``
    - ``cuota_k = A + interes_k``
    - ``saldo_k = saldo_{k-1} - A``

La matematica es identica a la de :class:`SimpleInterestStrategy` (misma
amortizacion constante e interes sobre saldo); esta estrategia se diferencia
solo en ``mode`` y en la ``metadata`` (``amortization_system = "german"``).

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = GermanConstantAmortizationStrategy().compute(request)
    >>> resultado.schedule[0].interest_component
    Decimal('300.00')
    >>> resultado.schedule[-1].interest_component
    Decimal('25.00')
    >>> resultado.summary.total_interest
    Decimal('1950.00')
    >>> resultado.summary.total_paid
    Decimal('16950.00')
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


class GermanConstantAmortizationStrategy(AmortizationStrategy):
    """Sistema aleman: amortizacion de capital constante, cuota decreciente.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.GERMAN_CONSTANT_AMORTIZATION

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion del sistema aleman.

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
        return _finalize(
            self.mode,
            request,
            rows,
            request.principal,
            periodic,
            rounding,
            extra_metadata={"amortization_system": "german"},
        )
