"""Estrategia del sistema frances: cuota fija, amortizacion creciente (modalidad 3).

Modela el credito de "precio fijo": la cuota es constante durante todo el
plazo, la amortizacion de capital crece periodo a periodo y el interes
decrece. El redondeo a centavos se aplica en cada periodo; la ultima fila se
construye de modo que **todas** las cuotas sean exactamente la cuota fija
(``principal_n = saldo_{n-1}`` e ``interes_n = cuota - principal_n``), con lo
que ``total_interest = n * cuota - principal`` sin drift de centavos y el
saldo final queda en cero.

Formula (``i`` = tasa periodica de ``periodic_rate``, ``n`` = ``periods``):

    - ``cuota = money(P * i * (1 + i)^n / ((1 + i)^n - 1))``
    - si ``i == 0``: ``cuota = money(P / n)`` (rama que evita ``0/0``)
    - ``interes_k = money(saldo_{k-1} * i)``
    - ``principal_k = cuota - interes_k``
    - ``saldo_k = saldo_{k-1} - principal_k``

Nota: el ejemplo del docstring de ``AmortizationMode.FRENCH_FIXED_PAYMENT``
en ``models.py`` (cuota 1 417.49) es incorrecto; el valor validado a mano es
``cuota = 1 418.39`` para principal 15 000, 24 % anual y 12 meses.

Si la cuota fuera menor que el interes del periodo (credito teoricamente no
rentable, ``principal_k < 0``), no se lanza error: el calendario se calcula
literalmente y el saldo creceria.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = FrenchFixedPaymentStrategy().compute(request)
    >>> resultado.schedule[0].payment
    Decimal('1418.39')
    >>> resultado.schedule[0].interest_component
    Decimal('300.00')
    >>> resultado.summary.total_interest
    Decimal('2020.68')
    >>> resultado.summary.total_paid
    Decimal('17020.68')
"""

from __future__ import annotations

from financial_engine.models import AmortizationMode, AmortizationRequest, AmortizationResult
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _finalize,
    _french_schedule,
    _preflight,
    periodic_rate,
)


class FrenchFixedPaymentStrategy(AmortizationStrategy):
    """Sistema frances: cuota fija, amortizacion creciente.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.FRENCH_FIXED_PAYMENT

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion del sistema frances.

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
        rows = _french_schedule(
            request.principal,
            request.periods,
            periodic,
            request.start_date,
            request.periodicity,
            rounding,
        )
        return _finalize(self.mode, request, rows, request.principal, periodic, rounding)
