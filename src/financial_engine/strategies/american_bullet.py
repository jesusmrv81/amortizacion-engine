"""Estrategia del sistema americano (bullet): solo interes, capital al vencimiento (modalidad 5).

Cada periodo ``k < n`` paga unicamente el interes sobre el **principal
completo** (el saldo insoluto permanece constante e igual a ``principal``);
el capital no se amortiza hasta el ultimo periodo.

La ultima fila se genera como marcador (``payment = 0.00``,
``principal_component = 0.00``) y
:func:`financial_engine.rounding.reconcile_last_payment` la convierte en el
pago de liquidacion: ``principal_component = principal``, ``balance = 0.00``
y ``payment = principal + interes_n``.

Formula (``i`` = tasa periodica de ``periodic_rate``, ``n`` = ``periods``):

    - ``interes_k = money(principal * i)`` para ``k = 1..n``
    - cuotas ``1..n-1`` = ``interes_k`` (solo interes)
    - pago final = ``principal + interes_n``

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("10000.00"), annual_rate=Decimal("0.12"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = AmericanBulletStrategy().compute(request)
    >>> resultado.schedule[0].payment
    Decimal('100.00')
    >>> resultado.schedule[-1].payment
    Decimal('10100.00')
    >>> resultado.summary.total_interest
    Decimal('1200.00')
    >>> resultado.summary.total_paid
    Decimal('11200.00')
"""

from __future__ import annotations

from decimal import Decimal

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


class AmericanBulletStrategy(AmortizationStrategy):
    """Sistema americano: solo interes por periodo, capital al vencimiento.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.AMERICAN_BULLET

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion del sistema americano.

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
        principal = request.principal
        rows: list[PaymentRow] = []
        for period in range(1, request.periods + 1):
            interest = money(principal * periodic, rounding)
            is_final = period == request.periods
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    # La ultima fila es un marcador: la reconciliacion la
                    # convierte en el pago de liquidacion (principal + interes).
                    payment=Decimal("0.00") if is_final else interest,
                    principal_component=Decimal("0.00"),
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=principal,
                    extra_payment=Decimal("0.00"),
                    extra_data={},
                )
            )
        return _finalize(self.mode, request, rows, principal, periodic, rounding)
