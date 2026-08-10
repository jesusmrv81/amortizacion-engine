"""Estrategia con pagos extraordinarios / abonos a capital (EXTRA_PAYMENTS, modalidad 7).

Acepta ``extra_payments`` (:class:`ExtraPayment`, abono ADICIONAL a la cuota
regular de un periodo) con dos submodalidades seleccionadas por el campo
``AmortizationRequest.extra_payment_behavior``:

- ``reduce_term`` (por defecto): la cuota regular ``C`` (sistema frances
  sobre ``principal``) permanece fija y el plazo se acorta. Si el abono
  liquida el saldo antes del vencimiento, la fila cierra con
  ``principal = saldo``, ``payment = saldo + interes`` (menor que ``C``) y
  ``extra_payment = 0.00``: la parte del abono realmente aplicada queda
  embebida en ``principal_component`` y el excedente NO se refleja
  (liquidacion anticipada).
- ``reduce_payment``: el plazo es el mismo y la cuota se recalcula sobre el
  capital efectivo descontando el valor presente de los abonos:
  ``P' = P - PV`` con ``PV = sum(X_k / (1 + i)^k)`` y
  ``C' = money(P' * i * (1 + i)^n / ((1 + i)^n - 1))``. En esta submodalidad
  NO hay liquidacion anticipada: si un abono supera el saldo restante se
  lanza :class:`InvalidParametersError` y la ultima fila se cuadra con
  :func:`financial_engine.rounding.reconcile_last_payment`.

El campo ``extra_payment`` de la fila refleja el abono aplicado en ese
periodo y ``principal_component`` lo INCLUYE (``principal = (C - interes) +
X_k``); por eso ``payment == principal + interes`` (el abono no se suma dos
veces). La metadata expone ``extra_payment_behavior`` y
``total_extra_payments``.

Reglas de entrada: ``extra_payments`` ``None`` o vacio lanza
:class:`InvalidParametersError`; los periodos deben estar en ``[1, periods]``
y los montos ser positivos; los abonos duplicados en el mismo periodo se
SUMAN.

Example (reduce_term):
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest, ExtraPayment
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     extra_payments=[ExtraPayment(period=6, amount=Decimal("2000.00"))],
    ... )
    >>> resultado = ExtraPaymentsStrategy().compute(request)
    >>> resultado.schedule[5].principal_component
    Decimal('3234.79')
    >>> resultado.schedule[5].interest_component
    Decimal('183.60')
    >>> resultado.schedule[5].extra_payment
    Decimal('2000.00')
    >>> resultado.schedule[5].balance
    Decimal('5945.07')
    >>> resultado.summary.periods_count
    11
    >>> resultado.summary.total_interest
    Decimal('1784.76')

Example (reduce_payment):
    >>> request_b = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     extra_payments=[ExtraPayment(period=6, amount=Decimal("2000.00"))],
    ...     extra_payment_behavior="reduce_payment",
    ... )
    >>> resultado_b = ExtraPaymentsStrategy().compute(request_b)
    >>> resultado_b.schedule[0].principal_component
    Decimal('950.46')
    >>> resultado_b.schedule[5].principal_component
    Decimal('3049.38')
    >>> resultado_b.summary.total_interest
    Decimal('2005.54')
    >>> resultado_b.summary.total_paid
    Decimal('17005.54')
"""

from __future__ import annotations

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
    _preflight,
    next_period_date,
    periodic_rate,
)


def _french_cuota(
    principal: Decimal, periods: int, periodic_rate: Decimal, rounding: str
) -> Decimal:
    """Cuota fija del sistema frances (rama ``i == 0`` incluida).

    Args:
        principal: Capital a amortizar.
        periods: Numero de periodos.
        periodic_rate: Tasa del periodo.
        rounding: Modo de redondeo.

    Returns:
        La cuota fija cuantizada a centavos.
    """
    if periodic_rate == Decimal("0"):
        return money(principal / Decimal(periods), rounding)
    factor = (Decimal("1") + periodic_rate) ** periods
    return money(principal * periodic_rate * factor / (factor - Decimal("1")), rounding)


class ExtraPaymentsStrategy(AmortizationStrategy):
    """Pagos extraordinarios: reducir plazo o reducir cuota.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.EXTRA_PAYMENTS

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con abonos extraordinarios.

        Args:
            request: Parametros de entrada del credito (requiere
                ``extra_payments`` no vacio).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``extra_payments`` es ``None`` o
                vacio, un periodo esta fuera de ``[1, periods]``, un monto
                no es positivo, la submodalidad es desconocida, o (en
                ``reduce_payment``) un abono supera el saldo restante.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        if not request.extra_payments:
            raise InvalidParametersError(
                "EXTRA_PAYMENTS requiere extra_payments no vacio (lista de ExtraPayment)"
            )
        behavior = request.extra_payment_behavior
        if behavior not in ("reduce_term", "reduce_payment"):
            raise InvalidParametersError(
                f"extra_payment_behavior desconocido: {behavior!r}; "
                "valores validos: reduce_term, reduce_payment"
            )
        periods = request.periods
        extras: dict[int, Decimal] = {}
        for abono in request.extra_payments:
            if abono.period < 1 or abono.period > periods:
                raise InvalidParametersError(
                    f"periodo de abono fuera de [1, {periods}]: {abono.period}"
                )
            if abono.amount <= Decimal("0.00"):
                raise InvalidParametersError(
                    f"monto de abono debe ser positivo, recibido: {abono.amount}"
                )
            extras[abono.period] = extras.get(abono.period, Decimal("0.00")) + abono.amount
        total_extra = sum(extras.values(), Decimal("0.00"))

        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        principal = request.principal

        if behavior == "reduce_term":
            cuota = _french_cuota(principal, periods, periodic, rounding)
            rows = self._build_rows(
                request, principal, periods, cuota, periodic, extras, rounding, False
            )
        else:
            cuota = self._build_reduce_payment(
                request, principal, periods, periodic, extras, rounding
            )
            rows = self._build_rows(
                request, principal, periods, cuota, periodic, extras, rounding, True
            )

        extra_metadata = {
            "extra_payment_behavior": behavior,
            "total_extra_payments": str(total_extra),
        }
        return _finalize(
            self.mode,
            request,
            rows,
            principal,
            periodic,
            rounding,
            extra_metadata=extra_metadata,
        )

    def _build_rows(
        self,
        request: AmortizationRequest,
        principal: Decimal,
        periods: int,
        cuota: Decimal,
        periodic: Decimal,
        extras: dict[int, Decimal],
        rounding: str,
        reduce_payment: bool,
    ) -> list[PaymentRow]:
        """Genera el calendario fila por fila para cualquiera de las submodalidades.

        Con ``reduce_payment=False`` (submodalidad ``reduce_term``) el
        calendario puede terminar antes de ``periods`` filas si un abono
        liquida el saldo (liquidacion anticipada). Con
        ``reduce_payment=True`` el calendario SIEMPRE tiene ``periods``
        filas: no hay liquidacion anticipada y un abono que supere el saldo
        restante lanza :class:`InvalidParametersError`.

        Args:
            request: Solicitud original (fechas y periodicidad).
            principal: Capital inicial a amortizar.
            periods: Horizonte del credito.
            cuota: Cuota regular a aplicar (``C`` o ``C'``).
            periodic: Tasa del periodo.
            extras: Abonos agregados por periodo.
            rounding: Modo de redondeo.
            reduce_payment: ``True`` si es la submodalidad ``reduce_payment``.

        Returns:
            Calendario de pagos.

        Raises:
            InvalidParametersError: Si en ``reduce_payment`` un abono supera
                el saldo restante.
        """
        balance = principal
        rows: list[PaymentRow] = []
        for period in range(1, periods + 1):
            extra = extras.get(period, Decimal("0.00"))
            interest = money(balance * periodic, rounding)
            planned = (cuota - interest) + extra
            if reduce_payment:
                if extra > Decimal("0.00") and planned > balance:
                    raise InvalidParametersError(
                        f"abono del periodo {period} ({extra}) supera el saldo "
                        f"restante ({balance}); reduce_payment no liquida antes"
                    )
            elif planned >= balance:
                # Liquidacion anticipada: el abono cubre el saldo restante.
                rows.append(
                    PaymentRow(
                        period=period,
                        date=next_period_date(request.start_date, request.periodicity, period),
                        payment=balance + interest,
                        principal_component=balance,
                        interest_component=interest,
                        fees_component=Decimal("0.00"),
                        balance=Decimal("0.00"),
                        extra_payment=Decimal("0.00"),
                        extra_data={},
                    )
                )
                break
            balance = balance - planned
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    payment=cuota + extra,
                    principal_component=planned,
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=balance,
                    extra_payment=extra,
                    extra_data={},
                )
            )
        return rows

    def _build_reduce_payment(
        self,
        request: AmortizationRequest,
        principal: Decimal,
        periods: int,
        periodic: Decimal,
        extras: dict[int, Decimal],
        rounding: str,
    ) -> Decimal:
        """Recalcula la cuota para ``reduce_payment`` (mismo plazo, cuota menor).

        ``P' = P - sum(X_k / (1 + i)^k)``; si ``PV >= P`` el credito quedaria
        liquidado por los abonos y se lanza :class:`InvalidParametersError`.

        Args:
            request: Solicitud original (no usado en el calculo).
            principal: Capital inicial a amortizar.
            periods: Horizonte original del credito.
            periodic: Tasa del periodo.
            extras: Abonos agregados por periodo.
            rounding: Modo de redondeo.

        Returns:
            La cuota recalculada ``C'``.

        Raises:
            InvalidParametersError: Si ``PV >= principal``.
        """
        if periodic == Decimal("0"):
            pv = sum(extras.values(), Decimal("0.00"))
        else:
            factor = Decimal("1") + periodic
            pv = sum(
                (amount / (factor ** Decimal(period)) for period, amount in extras.items()),
                Decimal("0.00"),
            )
        if pv >= principal:
            raise InvalidParametersError(
                f"valor presente de los abonos ({pv}) >= principal ({principal}); "
                "reduce_payment no puede liquidar el credito"
            )
        principal_effective = principal - pv
        return _french_cuota(principal_effective, periods, periodic, rounding)
