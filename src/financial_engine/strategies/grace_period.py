"""Estrategia con periodo de gracia/diferimiento inicial (GRACE_PERIOD_DEFERRED, modalidad 11).

Los primeros ``grace_periods`` periodos no amortizan capital; despues el
credito se amortiza con el sistema frances sobre el capital que corresponda.
La submodalidad se selecciona con ``AmortizationRequest.grace_period_behavior``:

- ``interest_only``: cada periodo de gracia paga SOLO el interes
  (``payment = money(principal * i)``, ``principal_component = 0`` y el
  saldo permanece constante en ``principal``). Luego sistema frances sobre
  ``principal`` en ``m = periods - grace`` periodos. El cuadre de capital es
  contra ``principal``.
- ``deferred`` (por defecto): sin pagos durante la gracia; el interes se
  CAPITALIZA en el saldo (``interes_k = money(saldo_{k-1} * i)`` y
  ``saldo += interes_k``; ``payment = 0.00``, ``principal_component = 0.00``).
  Tras la gracia, ``principal_effective = saldo`` y el sistema frances opera
  sobre ese capital efectivo. El cuadre de capital es contra
  ``principal_effective`` (precedente de ``DOWN_PAYMENT_ADJUSTED``), y el
  interes capitalizado SI cuenta como interes en ``total_interest``.

Reglas: ``grace_periods`` ``None`` o ``<= 0`` lanza
:class:`InvalidParametersError`; ``grace_periods >= periods`` tambien
(una gracia que cubre todo el horizonte no deja fase de amortizacion).

Nota sobre la invariante ``payment == pc + ic``: en las filas de gracia de
``deferred`` NO se cobra el interes del periodo (``payment = 0.00``), pero
``interest_component`` lo reporta igualmente para que ``total_interest`` lo
incluya; la invariante aplica a las filas donde realmente hay pago.

Formula (``i`` = tasa periodica, ``m = periods - grace``):

    - ``interest_only``: filas de gracia ``payment = money(P * i)``;
      fase = sistema frances sobre ``P`` en ``m`` periodos.
    - ``deferred``: filas de gracia ``saldo_k = saldo_{k-1} + money(saldo_{k-1} * i)``;
      fase = sistema frances sobre ``saldo_grace`` en ``m`` periodos.

Example (interest_only):
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     grace_periods=3, grace_period_behavior="interest_only",
    ... )
    >>> resultado = GracePeriodDeferredStrategy().compute(request)
    >>> resultado.schedule[0].interest_component
    Decimal('300.00')
    >>> resultado.summary.total_interest
    Decimal('2439.57')
    >>> resultado.summary.total_paid
    Decimal('17439.57')

Example (deferred):
    >>> request_d = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     grace_periods=3, grace_period_behavior="deferred",
    ... )
    >>> resultado_d = GracePeriodDeferredStrategy().compute(request_d)
    >>> resultado_d.metadata["principal_effective"]
    '15918.12'
    >>> resultado_d.metadata["capitalized_interest"]
    '918.12'
    >>> resultado_d.summary.total_interest
    Decimal('2551.98')
    >>> resultado_d.summary.total_paid
    Decimal('17551.98')
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    PaymentRow,
)
from financial_engine.rounding import money
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _finalize,
    _french_schedule,
    _preflight,
    next_period_date,
    periodic_rate,
)


class GracePeriodDeferredStrategy(AmortizationStrategy):
    """Periodo de gracia inicial (solo interes o diferido con capitalizacion).

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.GRACE_PERIOD_DEFERRED

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con periodo de gracia.

        Args:
            request: Parametros de entrada del credito (requiere
                ``grace_periods`` en ``[1, periods - 1]``).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``grace_periods`` es ``None`` o
                ``<= 0``, ``grace_periods >= periods``, o la submodalidad
                es desconocida.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        grace = request.grace_periods
        if grace is None or grace <= 0:
            raise InvalidParametersError("GRACE_PERIOD_DEFERRED requiere grace_periods >= 1")
        if grace >= request.periods:
            raise InvalidParametersError(
                f"grace_periods ({grace}) debe ser menor que periods "
                f"({request.periods}); una gracia completa no deja fase de "
                "amortizacion"
            )
        behavior = request.grace_period_behavior
        if behavior not in ("deferred", "interest_only"):
            raise InvalidParametersError(
                f"grace_period_behavior desconocido: {behavior!r}; "
                "valores validos: deferred, interest_only"
            )

        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        phase_periods = request.periods - grace

        if behavior == "interest_only":
            rows = self._grace_interest_only(request, grace, periodic, rounding)
            principal_effective = request.principal
            capitalized = Decimal("0.00")
        else:
            rows, principal_effective, capitalized = self._grace_deferred(
                request, grace, periodic, rounding
            )

        phase = _french_schedule(
            principal_effective,
            phase_periods,
            periodic,
            next_period_date(request.start_date, request.periodicity, grace),
            request.periodicity,
            rounding,
        )
        rows.extend(dataclasses.replace(row, period=grace + row.period) for row in phase)

        extra_metadata: dict[str, object] = {
            "grace_period_behavior": behavior,
            "grace_periods": grace,
            "principal_effective": str(principal_effective),
        }
        if capitalized > Decimal("0.00"):
            extra_metadata["capitalized_interest"] = str(capitalized)
        return _finalize(
            self.mode,
            request,
            rows,
            principal_effective,
            periodic,
            rounding,
            extra_metadata=extra_metadata,
        )

    def _grace_interest_only(
        self,
        request: AmortizationRequest,
        grace: int,
        periodic: Decimal,
        rounding: str,
    ) -> list[PaymentRow]:
        """Genera las filas de gracia de la submodalidad ``interest_only``.

        Args:
            request: Solicitud original.
            grace: Numero de periodos de gracia.
            periodic: Tasa del periodo.
            rounding: Modo de redondeo.

        Returns:
            Filas de gracia (solo interes, saldo constante).
        """
        interest = money(request.principal * periodic, rounding)
        rows: list[PaymentRow] = []
        for period in range(1, grace + 1):
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    payment=interest,
                    principal_component=Decimal("0.00"),
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=request.principal,
                    extra_payment=Decimal("0.00"),
                    extra_data={},
                )
            )
        return rows

    def _grace_deferred(
        self,
        request: AmortizationRequest,
        grace: int,
        periodic: Decimal,
        rounding: str,
    ) -> tuple[list[PaymentRow], Decimal, Decimal]:
        """Genera las filas de gracia de la submodalidad ``deferred``.

        El interes se capitaliza en el saldo; devuelve tambien el capital
        efectivo tras la gracia y el interes capitalizado total.

        Args:
            request: Solicitud original.
            grace: Numero de periodos de gracia.
            periodic: Tasa del periodo.
            rounding: Modo de redondeo.

        Returns:
            Tupla con filas de gracia, ``principal_effective`` e interes
            capitalizado.
        """
        balance = request.principal
        capitalized = Decimal("0.00")
        rows: list[PaymentRow] = []
        for period in range(1, grace + 1):
            interest = money(balance * periodic, rounding)
            capitalized += interest
            balance = balance + interest
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    payment=Decimal("0.00"),
                    principal_component=Decimal("0.00"),
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=balance,
                    extra_payment=Decimal("0.00"),
                    extra_data={},
                )
            )
        return rows, balance, capitalized
