"""Estrategia con enganche/anticipo (DOWN_PAYMENT_ADJUSTED, modalidad 6).

Decision de modelado documentada: el enganche se paga **fuera de la tabla**
(no existe la fila ``period 0``; ``PaymentRow.period`` es 1-indexado). El
motor amortiza con el sistema frances el capital efectivo
``principal' = principal - down_payment`` y el enganche queda reflejado
unicamente en ``metadata`` (claves ``down_payment``, ``principal_effective``
y ``base_strategy = "french"``) para trazabilidad.

- Si ``down_payment`` es ``None`` se trata como ``Decimal("0.00")``.
- ``down_payment < 0`` o ``down_payment > principal`` lanza
  :class:`InvalidParametersError`.
- ``down_payment == principal``: no queda capital a amortizar, por lo que el
  calendario es vacio y el ``summary`` queda en ceros.
- El cuadre final (``reconcile_last_payment``) se hace contra
  ``principal'``, no contra el principal original: la suma de
  ``principal_component`` es exactamente ``principal - down_payment``.

Formula:

    - ``principal' = principal - down_payment``
    - calendario = sistema frances sobre ``principal'`` (cuota fija).

Nota sobre numeros de referencia: la cuota se calcula aplicando la formula
francesa directamente sobre ``principal'`` (12 000 -> cuota 1 134.72). El
escalado lineal de la cuota del principal completo (``1418.39 * 0.8 =
1134.71``) es incorrecto: la cuota es una funcion no lineal del principal y
el escalado de una cuota ya redondeada introduce doble redondeo
(la cuota exacta de 12 000 es 1 134.7151..., que redondea a 1 134.72).

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     down_payment=Decimal("3000.00"),
    ... )
    >>> resultado = DownPaymentStrategy().compute(request)
    >>> resultado.schedule[0].interest_component
    Decimal('240.00')
    >>> resultado.schedule[0].principal_component
    Decimal('894.72')
    >>> resultado.schedule[0].balance
    Decimal('11105.28')
    >>> sum(fila.principal_component for fila in resultado.schedule)
    Decimal('12000.00')
    >>> resultado.metadata["base_strategy"]
    'french'
"""

from __future__ import annotations

from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    AmortizationSummary,
)
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _build_metadata,
    _finalize,
    _french_schedule,
    _preflight,
    periodic_rate,
)


class DownPaymentStrategy(AmortizationStrategy):
    """Enganche/anticipo: descuenta el enganche y amortiza con el sistema frances.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.DOWN_PAYMENT_ADJUSTED

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con enganche descontado.

        Args:
            request: Parametros de entrada del credito (``down_payment``
                opcional, ``None`` equivale a cero).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``down_payment < 0`` o
                ``down_payment > principal``.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        down_payment = request.down_payment if request.down_payment is not None else Decimal("0.00")
        if down_payment < Decimal("0.00") or down_payment > request.principal:
            raise InvalidParametersError(
                f"down_payment debe estar entre 0 y principal "
                f"({request.principal}), recibido: {down_payment}"
            )
        principal_effective = request.principal - down_payment
        extra_metadata = {
            "down_payment": str(down_payment),
            "principal_effective": str(principal_effective),
            "base_strategy": "french",
        }
        preflight = _preflight(request, self.mode, extra_metadata)
        if preflight is not None:
            return preflight
        if principal_effective == Decimal("0.00"):
            # Enganche del 100 %: no queda capital a amortizar.
            return AmortizationResult(
                mode=self.mode,
                schedule=[],
                summary=AmortizationSummary(periods_count=0),
                metadata={**_build_metadata(request, self.mode), **extra_metadata},
            )
        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        rows = _french_schedule(
            principal_effective,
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
            principal_effective,
            periodic,
            rounding,
            extra_metadata=extra_metadata,
        )
