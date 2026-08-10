"""Estrategia sin intereses (ZERO_INTEREST, modalidad 8).

Modela el credito de "meses sin intereses": la tasa anual debe ser
exactamente cero y cada cuota es ``principal / periods``, todo a capital.
Decision de validacion documentada: si ``annual_rate != 0`` se lanza
:class:`InvalidParametersError`; la tasa no se ignora ni se "cuadra" a cero
(validacion agresiva, no se silencia un error de entrada).

Formula (``n`` = ``periods``):

    - ``cuota = money(principal / n)``
    - ``interes_k = 0`` para todo ``k``
    - ``principal_k = cuota``
    - la ultima fila absorbe el drift de ``principal / n`` via
      :func:`financial_engine.rounding.reconcile_last_payment` (cuando
      ``principal`` no es divisible entre ``n``).

La implementacion reutiliza :func:`_french_schedule` con tasa periodica
``Decimal("0")``, cuya rama ``i == 0`` produce exactamente ``principal / n``.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("1000.00"), annual_rate=Decimal("0.00"),
    ...     periods=3, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = ZeroInterestStrategy().compute(request)
    >>> [fila.principal_component for fila in resultado.schedule]
    [Decimal('333.33'), Decimal('333.33'), Decimal('333.34')]
    >>> resultado.summary.total_interest
    Decimal('0.00')
    >>> resultado.summary.total_paid
    Decimal('1000.00')
    >>> resultado.schedule[-1].balance
    Decimal('0.00')
"""

from __future__ import annotations

from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationRequest, AmortizationResult
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _finalize,
    _french_schedule,
    _preflight,
)


class ZeroInterestStrategy(AmortizationStrategy):
    """Sin intereses: cuota fija ``principal / n``, todo a capital.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.ZERO_INTEREST

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion sin intereses.

        Args:
            request: Parametros de entrada del credito (``annual_rate``
                debe ser exactamente ``Decimal("0.00")``).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``annual_rate != 0``.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        if request.annual_rate != Decimal("0.00"):
            raise InvalidParametersError(
                "la modalidad ZERO_INTEREST exige annual_rate == 0, "
                f"recibido: {request.annual_rate}"
            )
        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight
        rounding = request.rounding
        periodic = Decimal("0")
        rows = _french_schedule(
            request.principal,
            request.periods,
            periodic,
            request.start_date,
            request.periodicity,
            rounding,
        )
        return _finalize(self.mode, request, rows, request.principal, periodic, rounding)
