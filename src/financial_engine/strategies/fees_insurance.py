"""Estrategia con cargos adicionales (FEES_AND_INSURANCE, modalidad 12).

Base = sistema frances sobre ``principal`` (cuota fija); los cargos de
``fees`` se SUMAN aparte en ``fees_component`` y NO alteran los componentes
de capital e interes. La fila queda ``payment = cuota + fees_k`` y el resumen
reporta ``total_fees = sum(fees_component)``.

Cada :class:`Fee` se expresa de forma mutuamente excluyente:

- **Fijo** (``amount``): ``fee_k = amount`` en cada periodo de cobro.
- **Porcentual** (``rate``): ``fee_k = money(balance_{k-1} * (rate / divisor))``
  donde ``divisor`` son los periodos anuales de la periodicidad del REQUEST
  (12 mensual, 26 quincenal, 52 semanal, 1 anual): la tasa del cargo es ANUAL
  y se aplica sobre el saldo insoluto previo del periodo.

Periodicidad de cobro: ``step = anual_periodos(request.periodicity) //
anual_periodos(fee.periodicity)``; el cargo se cobra en el periodo ``k`` si
``(k - 1) % step == 0``. Si la division no es exacta o ``step < 1``
(periodicidad de cargo mas fina que la del credito, p.ej. cargo mensual en
credito anual) se lanza :class:`InvalidParametersError``. ``"one_time"`` se
cobra una sola vez en el periodo 1.

Reglas de entrada: ``fees`` ``None`` o vacio lanza
:class:`InvalidParametersError`; cada cargo debe definir exactamente uno de
``amount``/``rate`` (ambos o ninguno lanzan error); ``amount <= 0`` lanza
:class:`InvalidParametersError`; ``rate`` fuera de ``[0, 1]`` lanza
:class:`RateOutOfRangeError`.

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest, Fee
    >>> request = AmortizationRequest(
    ...     principal=Decimal("15000.00"), annual_rate=Decimal("0.24"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     fees=[Fee(name="seguro", rate=Decimal("0.02"))],
    ... )
    >>> resultado = FeesAndInsuranceStrategy().compute(request)
    >>> resultado.schedule[0].fees_component
    Decimal('25.00')
    >>> resultado.schedule[5].fees_component
    Decimal('15.30')
    >>> resultado.schedule[-1].fees_component
    Decimal('2.32')
    >>> resultado.summary.total_fees
    Decimal('168.40')
    >>> resultado.summary.total_paid
    Decimal('17189.08')
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    Fee,
    PaymentRow,
)
from financial_engine.rounding import money
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _finalize,
    _french_schedule,
    _preflight,
    _validate_rate,
    periodic_rate,
)

#: Numero de periodos anuales de cada periodicidad de cobro/pago.
_ANNUAL_PERIODS: dict[str, int] = {
    "monthly": 12,
    "biweekly": 26,
    "weekly": 52,
    "annual": 1,
}


class FeesAndInsuranceStrategy(AmortizationStrategy):
    """Cargos adicionales (fijos o porcentuales) sobre cuotas francesas.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.FEES_AND_INSURANCE

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion con cargos adicionales.

        Args:
            request: Parametros de entrada del credito (requiere ``fees``
                no vacio).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``fees`` es ``None`` o vacio, un
                cargo no define exactamente uno de ``amount``/``rate``,
                ``amount <= 0``, la periodicidad de cobro es desconocida o
                mas fina que la del credito.
            RateOutOfRangeError: Si ``annual_rate`` o alguna tasa de cargo
                esta fuera de ``[0, 1]``.
        """
        fees = request.fees
        if not fees:
            raise InvalidParametersError("FEES_AND_INSURANCE requiere fees no vacio (lista de Fee)")
        steps = [self._charge_step(request, fee) for fee in fees]
        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        base_rows = _french_schedule(
            request.principal,
            request.periods,
            periodic,
            request.start_date,
            request.periodicity,
            rounding,
        )
        rows: list[PaymentRow] = []
        for base in base_rows:
            balance_before = base.balance + base.principal_component
            fee_total = Decimal("0.00")
            for fee, step in zip(fees, steps, strict=True):
                if not self._charged_at(fee, step, base.period):
                    continue
                if fee.amount is not None:
                    fee_total += fee.amount
                else:
                    # _charge_step (arriba) valida que cada cargo defina exactamente
                    # uno de amount/rate, por lo que aqui fee.rate es Decimal
                    # garantizado (narrowing por contrato de flujo). El raise
                    # defensivo solo protege la invariante frente a una regresion
                    # del modulo y es inalcanzable en el flujo actual.
                    rate = fee.rate
                    if rate is None:  # pragma: no cover -- invariante rota
                        raise InvalidParametersError(
                            f"cargo {fee.name!r}: sin amount ni rate (invariante rota)"
                        ) from None
                    fee_total += money(
                        balance_before * periodic_rate(rate, request.periodicity),
                        rounding,
                    )
            rows.append(
                dataclasses.replace(
                    base,
                    fees_component=fee_total,
                    payment=base.payment + fee_total,
                )
            )
        extra_metadata = {
            "fees": [
                {
                    "name": fee.name,
                    "amount": str(fee.amount) if fee.amount is not None else None,
                    "rate": str(fee.rate) if fee.rate is not None else None,
                    "periodicity": fee.periodicity,
                }
                for fee in fees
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

    def _charge_step(self, request: AmortizationRequest, fee: Fee) -> int | None:
        """Valida un cargo y devuelve su periodo de cobro (step).

        Args:
            request: Solicitud original del credito.
            fee: Cargo a validar.

        Returns:
            ``None`` si el cargo es ``one_time``; en otro caso el ``step``
            de cobro (periodos entre cobros).

        Raises:
            InvalidParametersError: Si el cargo no define exactamente uno
                de ``amount``/``rate``, ``amount <= 0``, o la periodicidad
                de cobro es desconocida o mas fina que la del credito.
            RateOutOfRangeError: Si ``rate`` esta fuera de ``[0, 1]``.
        """
        if (fee.amount is None) == (fee.rate is None):
            raise InvalidParametersError(
                f"cargo {fee.name!r}: debe definirse exactamente uno de " "amount o rate"
            )
        if fee.amount is not None and fee.amount <= Decimal("0.00"):
            raise InvalidParametersError(
                f"cargo {fee.name!r}: amount debe ser positivo, recibido: {fee.amount}"
            )
        if fee.rate is not None:
            _validate_rate(fee.rate)
        if fee.periodicity == "one_time":
            return None
        if fee.periodicity not in _ANNUAL_PERIODS:
            raise InvalidParametersError(
                f"cargo {fee.name!r}: periodicidad de cobro desconocida: " f"{fee.periodicity!r}"
            )
        request_annual = _ANNUAL_PERIODS[request.periodicity]
        fee_annual = _ANNUAL_PERIODS[fee.periodicity]
        if request_annual % fee_annual != 0:
            raise InvalidParametersError(
                f"cargo {fee.name!r}: periodicidad {fee.periodicity!r} no divide "
                f"de forma exacta la periodicidad del credito "
                f"({request.periodicity!r})"
            )
        step = request_annual // fee_annual
        if step < 1:  # pragma: no cover -- inalcanzable: request_annual % fee_annual == 0
            # garantizado en :214 con ambos enteros positivos, luego
            # request_annual >= fee_annual y step = request_annual // fee_annual >= 1.
            raise InvalidParametersError(
                f"cargo {fee.name!r}: periodicidad {fee.periodicity!r} mas fina "
                f"que la del credito ({request.periodicity!r})"
            )
        return step

    def _charged_at(self, fee: Fee, step: int | None, period: int) -> bool:
        """Indica si un cargo se cobra en el periodo dado.

        Args:
            fee: Cargo a evaluar.
            step: Periodo de cobro devuelto por :meth:`_charge_step`.
            period: Periodo (1-indexado) a evaluar.

        Returns:
            ``True`` si el cargo aplica en ``period``.
        """
        if step is None:  # one_time
            return period == 1
        return (period - 1) % step == 0
