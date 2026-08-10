"""Estrategia de pagos irregulares/personalizados (CUSTOM_SCHEDULE, modalidad 10).

El usuario define manualmente el monto de cada pago (:class:`CustomPayment`)
y el motor distribuye cada pago entre interes y capital a la tasa FIJA de la
solicitud: ``interes_k = money(saldo_{k-1} * i)`` y ``principal_k = monto_k -
interes_k``. Solo se emiten filas para los periodos listados
(``periods_count = len(custom_payments)``); el resto del horizonte no genera
filas.

Politicas decididas y documentadas:

- ``custom_payments`` ``None`` o vacio lanza
  :class:`InvalidParametersError`; los periodos deben estar en
  ``[1, periods]`` y ser unicos; los montos deben ser positivos.
- Si ``monto_k < interes_k`` se lanza :class:`InvalidParametersError`
  (nunca amortizacion negativa ni interes diferido).
- Si un pago NO final supera el saldo restante se lanza
  :class:`InvalidParametersError` (sobrepago). El pago final SI puede
  exceder el saldo: :func:`financial_engine.rounding.reconcile_last_payment`
  imputa el residual a ``principal_component`` de la ultima fila, de modo
  que el pago final REAL puede diferir del monto indicado ("el ultimo pago
  cuadra el residual").

Formula (``i`` = tasa periodica de ``periodic_rate``):

    - ``interes_k = money(saldo_{k-1} * i)``
    - ``principal_k = monto_k - interes_k``
    - ``saldo_k = saldo_{k-1} - principal_k``
    - pago final reconciliado: ``principal_final = saldo`` restante.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest, CustomPayment
    >>> request = AmortizationRequest(
    ...     principal=Decimal("10000.00"), annual_rate=Decimal("0.12"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     custom_payments=[
    ...         CustomPayment(period=1, amount=Decimal("1100.00")),
    ...         CustomPayment(period=6, amount=Decimal("2100.00")),
    ...         CustomPayment(period=12, amount=Decimal("7000.00")),
    ...     ],
    ... )
    >>> resultado = CustomScheduleStrategy().compute(request)
    >>> resultado.schedule[0].interest_component
    Decimal('100.00')
    >>> resultado.schedule[0].principal_component
    Decimal('1000.00')
    >>> resultado.schedule[-1].principal_component
    Decimal('6990.00')
    >>> resultado.schedule[-1].payment
    Decimal('7059.90')
    >>> resultado.summary.total_interest
    Decimal('259.90')
    >>> resultado.summary.total_paid
    Decimal('10259.90')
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


class CustomScheduleStrategy(AmortizationStrategy):
    """Pagos manuales por periodo: cada pago se reparte entre interes y capital.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.CUSTOM_SCHEDULE

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con pagos personalizados.

        Args:
            request: Parametros de entrada del credito (requiere
                ``custom_payments`` no vacio).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``custom_payments`` es ``None`` o
                vacio, un periodo esta fuera de ``[1, periods]`` o duplicado,
                un monto no es positivo, un pago no cubre el interes del
                periodo, o un pago no final supera el saldo restante.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        payments = request.custom_payments
        if not payments:
            raise InvalidParametersError(
                "CUSTOM_SCHEDULE requiere custom_payments no vacio (lista de CustomPayment)"
            )
        periods = request.periods
        seen: set[int] = set()
        for payment in payments:
            if payment.period < 1 or payment.period > periods:
                raise InvalidParametersError(
                    f"periodo de pago fuera de [1, {periods}]: {payment.period}"
                )
            if payment.period in seen:
                raise InvalidParametersError(
                    f"periodo duplicado en custom_payments: {payment.period}"
                )
            if payment.amount <= Decimal("0.00"):
                raise InvalidParametersError(
                    f"monto de pago debe ser positivo, recibido: {payment.amount}"
                )
            seen.add(payment.period)
        ordered = sorted(payments, key=lambda payment: payment.period)

        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        balance = request.principal
        rows: list[PaymentRow] = []
        for index, payment in enumerate(ordered):
            interest = money(balance * periodic, rounding)
            principal_component = payment.amount - interest
            if principal_component < Decimal("0.00"):
                raise InvalidParametersError(
                    f"pago del periodo {payment.period} ({payment.amount}) no cubre "
                    f"el interes del periodo ({interest})"
                )
            is_last = index == len(ordered) - 1
            balance = balance - principal_component
            if not is_last and balance < Decimal("0.00"):
                raise InvalidParametersError(
                    f"pago del periodo {payment.period} supera el saldo restante: "
                    f"{balance + principal_component}"
                )
            rows.append(
                PaymentRow(
                    period=payment.period,
                    date=next_period_date(request.start_date, request.periodicity, payment.period),
                    payment=payment.amount,
                    principal_component=principal_component,
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=balance,
                    extra_payment=Decimal("0.00"),
                    extra_data={},
                )
            )
        extra_metadata = {
            "custom_payments": [
                {"period": payment.period, "amount": str(payment.amount)} for payment in payments
            ]
        }
        return _finalize(
            self.mode,
            request,
            rows,
            request.principal,
            periodic,
            rounding,
            extra_metadata=extra_metadata,
        )
