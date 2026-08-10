"""Estrategia de tasa variable por rango de periodos (VARIABLE_RATE, modalidad 9).

Decision de modelado documentada: la estructura base es la amortizacion de
capital CONSTANTE (sistema aleman), ``A = money(principal / periods)``, con
el interes de cada periodo calculado a la tasa vigente de ese periodo. La
amortizacion constante es simple, determinista y bien definida cuando la
tasa cambia a mitad de la vida del credito (a diferencia de una cuota
francesa, que depende de todas las tasas futuras).

La tasa vigente del periodo ``k`` empieza en ``request.annual_rate`` y es
reemplazada por un :class:`RateChange` cuando ``period_from <= k <=
period_to`` (``period_to = None`` significa hasta el final del calendario).
Reglas:

- ``period_from`` debe estar en ``[1, periods]``; ``period_to >= period_from``
  si no es ``None``; rangos solapados se rechazan con
  :class:`InvalidParametersError`.
- ``period_to > periods`` se CLAMPA a ``periods`` (el cambio rige hasta el
  final); los huecos sin cambio usan la tasa base.
- Cada tasa debe estar en ``[0, 1]`` (:class:`RateOutOfRangeError`).

Formula (``n`` = ``periods``, ``r_k`` = tasa periodica vigente del periodo):

    - ``A = money(principal / n)``
    - ``interes_k = money(saldo_{k-1} * r_k)``
    - ``principal_k = A``
    - ``saldo_k = saldo_{k-1} - A``
    - ``cuota_k = A + interes_k``

El drift de ``principal / n`` lo absorbe
:func:`financial_engine.rounding.reconcile_last_payment`. La metadata incluye
el ``rate_schedule`` serializado; ``effective_rate`` usa la tasa base.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest, RateChange
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     rate_schedule=[RateChange(7, None, Decimal("0.30"))],
    ... )
    >>> resultado = VariableRateStrategy().compute(request)
    >>> resultado.schedule[0].interest_component
    Decimal('300.00')
    >>> resultado.schedule[5].interest_component
    Decimal('175.00')
    >>> resultado.schedule[6].interest_component
    Decimal('187.50')
    >>> resultado.schedule[-1].interest_component
    Decimal('31.25')
    >>> resultado.summary.total_interest
    Decimal('2081.25')
    >>> resultado.summary.total_paid
    Decimal('17081.25')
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
    _validate_rate,
    next_period_date,
    periodic_rate,
)


class VariableRateStrategy(AmortizationStrategy):
    """Tasa variable por rango de periodos sobre amortizacion constante.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.VARIABLE_RATE

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con tasa variable.

        Args:
            request: Parametros de entrada del credito (``rate_schedule``
                opcional; ``None`` o vacio equivale a tasa base constante).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si el ``rate_schedule`` tiene periodos
                fuera de ``[1, periods]``, ``period_to < period_from`` o
                rangos solapados.
            RateOutOfRangeError: Si ``annual_rate`` o alguna tasa del
                ``rate_schedule`` esta fuera de ``[0, 1]``.
        """
        schedule = self._normalize_schedule(request)
        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        base_periodic = periodic_rate(request.annual_rate, request.periodicity)
        amortization = money(request.principal / Decimal(request.periods), rounding)
        balance = request.principal
        rows: list[PaymentRow] = []
        for period in range(1, request.periods + 1):
            annual = self._rate_for_period(period, schedule, request.annual_rate)
            r = periodic_rate(annual, request.periodicity)
            interest = money(balance * r, rounding)
            balance = balance - amortization
            rows.append(
                PaymentRow(
                    period=period,
                    date=next_period_date(request.start_date, request.periodicity, period),
                    payment=amortization + interest,
                    principal_component=amortization,
                    interest_component=interest,
                    fees_component=Decimal("0.00"),
                    balance=balance,
                    extra_payment=Decimal("0.00"),
                    extra_data={"annual_rate": str(annual)},
                )
            )
        extra_metadata = {
            "rate_schedule": [
                {
                    "period_from": change.period_from,
                    "period_to": change.period_to,
                    "annual_rate": str(change.annual_rate),
                }
                for change in (request.rate_schedule or [])
            ]
        }
        return _finalize(
            self.mode,
            request,
            rows,
            request.principal,
            base_periodic,
            rounding,
            extra_metadata=extra_metadata,
        )

    def _normalize_schedule(self, request: AmortizationRequest) -> list[tuple[int, int, Decimal]]:
        """Valida y normaliza el ``rate_schedule`` de la solicitud.

        Args:
            request: Solicitud original del credito.

        Returns:
            Lista de ``(period_from, period_to, annual_rate)`` con
            ``period_to`` ya clampeado a ``periods``.

        Raises:
            InvalidParametersError: Si un periodo esta fuera de rango,
                ``period_to < period_from`` o hay rangos solapados.
            RateOutOfRangeError: Si una tasa del calendario esta fuera de
                ``[0, 1]``.
        """
        periods = request.periods
        normalized: list[tuple[int, int, Decimal]] = []
        for change in request.rate_schedule or []:
            if change.period_from < 1 or change.period_from > periods:
                raise InvalidParametersError(
                    f"period_from fuera de [1, {periods}]: {change.period_from}"
                )
            if change.period_to is not None:
                if change.period_to < change.period_from:
                    raise InvalidParametersError(
                        f"period_to ({change.period_to}) no puede ser menor que "
                        f"period_from ({change.period_from})"
                    )
                period_to = min(change.period_to, periods)
            else:
                period_to = periods
            _validate_rate(change.annual_rate)
            normalized.append((change.period_from, period_to, change.annual_rate))
        for i in range(len(normalized)):
            for j in range(i + 1, len(normalized)):
                a_from, a_to, _ = normalized[i]
                b_from, b_to, _ = normalized[j]
                if not (a_to < b_from or b_to < a_from):
                    raise InvalidParametersError(
                        "rangos de tasa solapados en el rate_schedule: "
                        f"[{a_from}, {a_to}] y [{b_from}, {b_to}]"
                    )
        return normalized

    def _rate_for_period(
        self,
        period: int,
        schedule: list[tuple[int, int, Decimal]],
        base_annual: Decimal,
    ) -> Decimal:
        """Devuelve la tasa anual vigente para un periodo.

        Args:
            period: Periodo (1-indexado) a consultar.
            schedule: Calendario normalizado de cambios de tasa.
            base_annual: Tasa anual base de la solicitud.

        Returns:
            La tasa anual vigente (base si el periodo no esta cubierto).
        """
        for period_from, period_to, annual in schedule:
            if period_from <= period <= period_to:
                return annual
        return base_annual
