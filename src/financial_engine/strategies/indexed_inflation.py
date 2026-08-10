"""Estrategia indexada a inflacion (INDEXED_INFLATION, modalidad 13).

Semantica DECIDIDA y documentada: "factor acumulado sobre saldo". El saldo se
ajusta por el factor compuesto del indice y el capital efectivo resultante se
amortiza con el sistema frances:

    - ``F_total = producto(factor_1 * ... * factor_n)`` (exacto, sin
      redondeo intermedio)
    - ``principal_effective = money(principal * F_total)``
    - calendario = sistema frances sobre ``principal_effective``

Cada fila expone en ``extra_data`` el factor del periodo
(``index_factor``) y el factor acumulado hasta ese periodo
(``accumulated_factor``). El cuadre de capital es contra
``principal_effective`` (igual que ``GRACE_PERIOD_DEFERRED`` en su fase
deferida); la metadata incluye ``principal_effective``,
``total_index_factor`` e ``index_mode = "balance_indexed_french"``.

Reglas de entrada: ``inflation_index`` ``None`` o con ``len != periods``
lanza :class:`InvalidParametersError` (un indice sin datos para algun
periodo es un error); un factor ``<= 0`` tambien. Con factores todos 1 la
estrategia degenera al sistema frances sobre ``principal``.

Formula (``n`` = ``periods``, ``F_k`` = factor acumulado hasta ``k``):

    - ``principal_effective = money(principal * F_total)``
    - filas = sistema frances sobre ``principal_effective``
    - ``extra_data = {"index_factor": factor_k, "accumulated_factor": F_k}``

Example:
    >>> from datetime import date
    >>> from decimal import Decimal
    >>> from financial_engine.models import AmortizationRequest
    >>> request = AmortizationRequest(
    ...     principal=Decimal("1000.00"), annual_rate=Decimal("0.12"),
    ...     periods=12, periodicity="monthly", start_date=date(2026, 8, 9),
    ...     inflation_index=[Decimal("1.004")] * 12,
    ... )
    >>> resultado = IndexedInflationStrategy().compute(request)
    >>> resultado.metadata["principal_effective"]
    '1049.07'
    >>> resultado.summary.total_interest
    Decimal('69.45')
    >>> resultado.summary.total_paid
    Decimal('1118.52')
    >>> sum(fila.principal_component for fila in resultado.schedule)
    Decimal('1049.07')
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import AmortizationMode, AmortizationRequest, AmortizationResult
from financial_engine.rounding import money
from financial_engine.strategies.base import (
    AmortizationStrategy,
    _finalize,
    _french_schedule,
    _preflight,
    periodic_rate,
)


class IndexedInflationStrategy(AmortizationStrategy):
    """Indexado a inflacion: saldo ajustado y amortizado en sistema frances.

    Ver la documentacion del modulo para el modelado y las formulas.
    """

    mode = AmortizationMode.INDEXED_INFLATION

    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion indexada a inflacion.

        Args:
            request: Parametros de entrada del credito (requiere
                ``inflation_index`` con exactamente ``periods`` factores).

        Returns:
            Resultado con calendario, resumen y metadata.

        Raises:
            InvalidParametersError: Si ``inflation_index`` es ``None``, su
                longitud no es ``periods``, o algun factor es ``<= 0``.
            RateOutOfRangeError: Si ``annual_rate`` esta fuera de ``[0, 1]``.
        """
        index = request.inflation_index
        if index is None:
            raise InvalidParametersError(
                "INDEXED_INFLATION requiere inflation_index con un factor por periodo"
            )
        if len(index) != request.periods:
            raise InvalidParametersError(
                f"inflation_index debe tener {request.periods} factores "
                f"(uno por periodo), recibidos: {len(index)}"
            )
        for factor in index:
            if factor <= Decimal("0"):
                raise InvalidParametersError(
                    f"factor de inflacion debe ser positivo, recibido: {factor}"
                )

        preflight = _preflight(request, self.mode)
        if preflight is not None:
            return preflight

        rounding = request.rounding
        periodic = periodic_rate(request.annual_rate, request.periodicity)
        total_factor = Decimal("1")
        for factor in index:
            total_factor *= factor
        principal_effective = money(request.principal * total_factor, rounding)
        base_rows = _french_schedule(
            principal_effective,
            request.periods,
            periodic,
            request.start_date,
            request.periodicity,
            rounding,
        )
        accumulated = Decimal("1")
        rows = []
        for period, base in enumerate(base_rows, start=1):
            accumulated *= index[period - 1]
            rows.append(
                dataclasses.replace(
                    base,
                    extra_data={
                        "index_factor": index[period - 1],
                        "accumulated_factor": accumulated,
                    },
                )
            )
        extra_metadata = {
            "principal_effective": str(principal_effective),
            "total_index_factor": str(total_factor),
            "index_mode": "balance_indexed_french",
        }
        return _finalize(
            self.mode,
            request,
            rows,
            principal_effective,
            periodic,
            rounding,
            extra_metadata=extra_metadata,
        )
