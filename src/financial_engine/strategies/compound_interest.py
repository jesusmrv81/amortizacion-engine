"""Estrategia de interes compuesto con capitalizacion periodica (modalidad 2).

Decision de modelado documentada: **zero-coupon capitalizado**. El credito no
genera pagos intermedios durante el plazo: en cada periodo el interes se
calcula sobre el capital mas el interes ya capitalizado
(``(principal + accrued) * i``) y se acumula en
``extra_data["accrued_interest"]``. El capital insoluto mostrado en
``balance`` permanece constante e igual a ``principal`` hasta el vencimiento
(el interes capitalizado NO se suma al balance para que el cuadre de capital
de :func:`financial_engine.rounding.reconcile_last_payment` siga siendo
``sum(principal_component) == principal``).

Las filas intermedias tienen ``payment = 0.00`` e ``interest_component =
0.00`` (no se paga nada durante el plazo); el detalle de la capitalizacion
viaja en ``extra_data`` con dos claves:

- ``capitalized_interest``: interes capitalizado **en ese periodo**.
- ``accrued_interest``: interes total acumulado hasta ese periodo.

La ultima fila liquida el total: ``principal_component = principal`` y
``interest_component = accrued`` (todo el interes acumulado se paga al
vencimiento), de modo que ``payment = principal + accrued`` y
``total_interest = accrued``. El redondeo a centavos se aplica periodo a
periodo, por lo que ``principal + accrued`` puede diferir en centavos de la
formula teorica sin redondeo ``principal * (1 + i)^n`` (p.ej. 1 126.84 vs
1 126.83 para el ejemplo de abajo); esa diferencia es esperada y queda
documentada.

Formula (``i`` = tasa periodica de ``periodic_rate``):

    - ``accrued_0 = 0``
    - ``capitalized_k = money((principal + accrued_{k-1}) * i)``
    - ``accrued_k = accrued_{k-1} + capitalized_k``
    - pago final = ``principal + accrued_n``

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("1000.00"), annual_rate=Decimal("0.12"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ... )
    >>> resultado = CompoundInterestStrategy().compute(request)
    >>> resultado.summary.total_interest
    Decimal('126.84')
    >>> resultado.schedule[-1].payment
    Decimal('1126.84')
    >>> resultado.schedule[-1].principal_component
    Decimal('1000.00')
    >>> resultado.schedule[-1].extra_data["accrued_interest"]
    Decimal('126.84')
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


class CompoundInterestStrategy(AmortizationStrategy):
    """Interes compuesto con capitalizacion periodica (zero-coupon).

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.COMPOUND_INTEREST

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion de interes compuesto.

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
        accrued = Decimal("0.00")
        rows: list[PaymentRow] = []
        for period in range(1, request.periods + 1):
            capitalized = money((principal + accrued) * periodic, rounding)
            accrued += capitalized
            is_final = period == request.periods
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    payment=Decimal("0.00"),
                    principal_component=Decimal("0.00"),
                    interest_component=accrued if is_final else Decimal("0.00"),
                    fees_component=Decimal("0.00"),
                    balance=principal,
                    extra_payment=Decimal("0.00"),
                    extra_data={
                        "capitalized_interest": capitalized,
                        "accrued_interest": accrued,
                    },
                )
            )
        return _finalize(self.mode, request, rows, principal, periodic, rounding)
