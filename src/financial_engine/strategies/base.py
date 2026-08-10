"""Interfaz comun del patron Strategy y helpers compartidos.

Este modulo define el contrato que toda modalidad de credito debe cumplir
(:class:`AmortizationStrategy`) y los helpers puros que comparten las
estrategias del paquete ``financial_engine.strategies``:

- :func:`periodic_rate`: convierte la tasa anual en la tasa del periodo
  (mensual ``/12``, quincenal ``/26``, semanal ``/52``, anual ``/1``).
- :func:`next_period_date`: fecha del k-esimo periodo (1-indexado) con
  aritmetica de calendario determinista (clamp a fin de mes y a 28-feb).
- Generadores de calendario reutilizados por varias modalidades:
  :func:`_french_schedule` (cuota fija) y
  :func:`_constant_principal_schedule` (amortizacion constante).
- Flujo comun de cierre (:func:`_preflight` y :func:`_finalize`) que
  garantiza la invariante de cuadre via ``reconcile_last_payment``:
  ``sum(principal_component) == principal`` y ``balance[-1] == 0.00``.

Todos los montos se manejan con ``decimal.Decimal`` y se redondean a
centavos con :func:`financial_engine.rounding.money`; el modo de redondeo es
determinista y configurable a traves de ``AmortizationRequest.rounding``.

Los nombres subrayados ``_periodic_rate`` y ``_period_date`` se proveen como
alias compatibles con el plan del hito ``strategies-1-6``.
"""

from __future__ import annotations

import calendar
from abc import ABC, abstractmethod
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from financial_engine.exceptions import InvalidParametersError, RateOutOfRangeError
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    AmortizationSummary,
    PaymentRow,
    Periodicity,
)
from financial_engine.rounding import get_rounding_mode, money, reconcile_last_payment

#: Divisor anual de cada periodicidad de pago.
#: ``biweekly`` = cada 14 dias, por lo que hay 52/2 = 26 periodos por anio,
#: consistente con la aritmetica de fechas de :func:`next_period_date`.
_PERIOD_DIVISOR: dict[str, Decimal] = {
    "monthly": Decimal("12"),
    "biweekly": Decimal("26"),
    "weekly": Decimal("52"),
    "annual": Decimal("1"),
}


def periodic_rate(annual_rate: Decimal, periodicity: Periodicity) -> Decimal:
    """Convierte la tasa anual en la tasa del periodo de pago.

    La division es Decimal exacta (hasta 28 digitos significativos) y no se
    cuantiza a centavos: mensual ``/12``, quincenal ``/26``, semanal ``/52``
    y anual ``/1``.

    Args:
        annual_rate: Tasa anual como fraccion (p.ej. ``0.24`` = 24 %).
        periodicity: Periodicidad de pago de la solicitud.

    Returns:
        La tasa periodica correspondiente.

    Raises:
        InvalidParametersError: Si ``periodicity`` no es una periodicidad
            soportada por el motor.

    Example:
        >>> periodic_rate(Decimal("0.24"), "monthly")
        Decimal('0.02')
        >>> periodic_rate(Decimal("0.24"), "biweekly")
        Decimal('0.009230769230769230769230769231')
    """
    try:
        divisor = _PERIOD_DIVISOR[periodicity]
    except KeyError:
        raise InvalidParametersError(
            f"periodicity desconocida: {periodicity!r}; "
            f"valores validos: {sorted(_PERIOD_DIVISOR)}"
        ) from None
    return annual_rate / divisor


#: Alias del plan del hito para :func:`periodic_rate`.
_periodic_rate = periodic_rate


def next_period_date(start: date, periodicity: Periodicity, k: int) -> date:
    """Calcula la fecha del k-esimo periodo (1-indexado) desde ``start``.

    Aritmetica de calendario determinista, sin ``datetime.now()`` implicito:

    - ``monthly``: suma ``k`` meses con clamp al ultimo dia del mes
      (p.ej. 31-ene + 1 mes -> 28/29-feb, segun el anio).
    - ``annual``: suma ``k`` anios con clamp de 29-feb a 28-feb en anios no
      bisiestos.
    - ``weekly`` / ``biweekly``: suma exacta de ``7 * k`` / ``14 * k`` dias.

    Args:
        start: Fecha base del calendario (el periodo 1 cae en ``k = 1``).
        periodicity: Periodicidad de pago de la solicitud.
        k: Indice del periodo, 1-indexado (``k >= 1``).

    Returns:
        La fecha de calendario del periodo ``k``.

    Raises:
        InvalidParametersError: Si ``k < 1`` o la periodicidad es
            desconocida.

    Example:
        >>> next_period_date(date(2026, 1, 31), "monthly", 1)
        datetime.date(2026, 2, 28)
        >>> next_period_date(date(2024, 2, 29), "annual", 1)
        datetime.date(2025, 2, 28)
        >>> next_period_date(date(2026, 8, 9), "biweekly", 1)
        datetime.date(2026, 8, 23)
    """
    if k < 1:
        raise InvalidParametersError(f"k debe ser >= 1 (indice 1-indexado), recibido: {k}")
    if periodicity == "monthly":
        return _add_months(start, k)
    if periodicity == "annual":
        return _add_years(start, k)
    if periodicity == "weekly":
        return start + timedelta(days=7 * k)
    if periodicity == "biweekly":
        return start + timedelta(days=14 * k)
    raise InvalidParametersError(
        f"periodicity desconocida: {periodicity!r}; "
        "valores validos: monthly, biweekly, weekly, annual"
    )


def _period_date(start_date: date, period: int, periodicity: Periodicity) -> date:
    """Alias del plan del hito para :func:`next_period_date`.

    Args:
        start_date: Fecha base del calendario.
        period: Indice del periodo, 1-indexado.
        periodicity: Periodicidad de pago.

    Returns:
        La fecha del periodo ``period``.
    """
    return next_period_date(start_date, periodicity, period)


def _add_months(base: date, months: int) -> date:
    """Suma meses con clamp al ultimo dia del mes de destino."""
    month_index = base.month - 1 + months
    year = base.year + month_index // 12
    month = month_index % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _add_years(base: date, years: int) -> date:
    """Suma anios con clamp de 29-feb a 28-feb en anios no bisiestos."""
    year = base.year + years
    day = min(base.day, calendar.monthrange(year, base.month)[1])
    return date(year, base.month, day)


def _validate_rate(annual_rate: Decimal) -> None:
    """Valida el tipo y el rango de la tasa anual de la solicitud.

    Red de seguridad del contrato de entrada (spec §8): valida el TIPO antes
    de la aritmetica, de modo que ``None`` (campo obligatorio) y cualquier
    valor no ``Decimal`` se rechacen con :class:`InvalidParametersError` en
    vez de filtrar un ``TypeError`` crudo de las comparaciones ``Decimal``.
    Protege cualquier llamada directa a una estrategia
    (``get_strategy(mode).compute(request)``) que no pase por el orquestador
    :func:`financial_engine.engine.simulate`.

    Args:
        annual_rate: Tasa anual como fraccion.

    Raises:
        InvalidParametersError: Si ``annual_rate`` es ``None`` o no es
            ``Decimal``.
        RateOutOfRangeError: Si ``annual_rate < 0`` o ``annual_rate > 1``
            (la tasa 0 y la tasa 1 son validas).
    """
    if annual_rate is None:
        raise InvalidParametersError(
            "annual_rate es un campo obligatorio de la solicitud (todas "
            "las modalidades usan tasa anual); recibido: None. Pasa un str "
            'o un Decimal (p.ej. "0.24")'
        )
    if not isinstance(annual_rate, Decimal):
        raise InvalidParametersError(
            f"annual_rate debe ser Decimal, recibido: {annual_rate!r} de "
            f"tipo {type(annual_rate).__name__}"
        )
    if annual_rate < Decimal("0") or annual_rate > Decimal("1"):
        raise RateOutOfRangeError(
            f"annual_rate debe estar entre 0 y 1 (inclusive), recibido: {annual_rate}"
        )


def _build_metadata(request: AmortizationRequest, mode: AmortizationMode) -> dict[str, Any]:
    """Serializa los parametros de entrada de la solicitud para trazabilidad.

    Los ``Decimal`` se emiten como ``str`` y las fechas como ISO 8601, de
    modo que ``metadata`` es JSON-ready. ``down_payment`` solo se incluye
    cuando la solicitud lo define (no es un parametro de todas las
    modalidades).

    Args:
        request: Solicitud original del calculo.
        mode: Modalidad aplicada.

    Returns:
        Dict con los parametros relevantes de la solicitud y la modalidad.
    """
    metadata: dict[str, Any] = {
        "mode": mode.value,
        "principal": str(request.principal),
        "annual_rate": str(request.annual_rate),
        "periods": request.periods,
        "periodicity": request.periodicity,
        "start_date": request.start_date.isoformat(),
        "rounding": request.rounding,
    }
    if request.down_payment is not None:
        metadata["down_payment"] = str(request.down_payment)
    return metadata


def _build_summary(
    rows: list[PaymentRow], periodic_rate: Decimal, rounding: str
) -> AmortizationSummary:
    """Agrega el resumen monetario de un calendario de pagos.

    ``effective_rate`` es la tasa periodica cuantizada a 6 decimales. Con un
    calendario vacio (principal nulo o enganche igual al 100 % del principal)
    la tasa efectiva se reporta como ``Decimal("0.00")``.

    Args:
        rows: Calendario (ya reconciliado) de pagos.
        periodic_rate: Tasa periodica aplicada.
        rounding: Modo de redondeo de la solicitud.

    Returns:
        Resumen agregado del calendario.
    """
    if not rows:
        return AmortizationSummary(periods_count=0)
    return AmortizationSummary(
        total_paid=sum((row.payment for row in rows), Decimal("0.00")),
        total_interest=sum((row.interest_component for row in rows), Decimal("0.00")),
        total_fees=sum((row.fees_component for row in rows), Decimal("0.00")),
        effective_rate=periodic_rate.quantize(
            Decimal("0.000001"), rounding=get_rounding_mode(rounding)
        ),
        periods_count=len(rows),
    )


def _preflight(
    request: AmortizationRequest,
    mode: AmortizationMode,
    extra_metadata: dict[str, Any] | None = None,
) -> AmortizationResult | None:
    """Valida la tasa anual y corta el calculo si el principal es nulo.

    Args:
        request: Solicitud original del calculo.
        mode: Modalidad aplicada.
        extra_metadata: Campos adicionales de ``metadata`` (opcional).

    Returns:
        Resultado con calendario vacio y resumen en ceros si
        ``request.principal == 0``, o ``None`` si el calculo debe continuar.

    Raises:
        InvalidParametersError: Si ``request.annual_rate`` es ``None`` o no
            es ``Decimal`` (red de seguridad de :func:`_validate_rate`).
        RateOutOfRangeError: Si la tasa anual esta fuera de ``[0, 1]``.
    """
    _validate_rate(request.annual_rate)
    if request.principal == Decimal("0.00"):
        metadata = _build_metadata(request, mode)
        if extra_metadata:
            metadata.update(extra_metadata)
        return AmortizationResult(
            mode=mode,
            schedule=[],
            summary=AmortizationSummary(periods_count=0),
            metadata=metadata,
        )
    return None


def _finalize(
    mode: AmortizationMode,
    request: AmortizationRequest,
    rows: list[PaymentRow],
    principal: Decimal,
    periodic_rate: Decimal,
    rounding: str,
    extra_metadata: dict[str, Any] | None = None,
) -> AmortizationResult:
    """Cierra el calculo: reconcilia, resume y empaqueta el resultado.

    Args:
        mode: Modalidad de la estrategia en curso.
        request: Solicitud original (trazabilidad en ``metadata``).
        rows: Calendario generado por la estrategia.
        principal: Monto de capital que debe cuadrar la suma de
            ``principal_component`` (``request.principal`` o
            ``principal - down_payment`` segun la modalidad).
        periodic_rate: Tasa periodica aplicada (para ``effective_rate``).
        rounding: Modo de redondeo de la solicitud.
        extra_metadata: Campos adicionales de ``metadata`` especificos de la
            modalidad.

    Returns:
        Resultado completo con calendario reconciliado y resumen.
    """
    reconciled = reconcile_last_payment(rows, principal, rounding)
    summary = _build_summary(reconciled, periodic_rate, rounding)
    metadata = _build_metadata(request, mode)
    if extra_metadata:
        metadata.update(extra_metadata)
    return AmortizationResult(mode=mode, schedule=reconciled, summary=summary, metadata=metadata)


def _constant_principal_schedule(
    principal: Decimal,
    periods: int,
    periodic_rate: Decimal,
    start_date: date,
    periodicity: Periodicity,
    rounding: str,
) -> list[PaymentRow]:
    """Genera el calendario de amortizacion constante (sistemas simple/aleman).

    El capital a amortizar por periodo es ``money(principal / periods)`` y el
    interes de cada fila se calcula sobre el saldo insoluto previo:
    ``interes_k = money(saldo_{k-1} * i)``. Cuando ``principal / periods``
    tiene fraccion de centavo, el drift lo absorbe
    :func:`reconcile_last_payment` al cierre del calculo.

    Args:
        principal: Capital a amortizar (positivo).
        periods: Numero de periodos del calendario.
        periodic_rate: Tasa del periodo.
        start_date: Fecha base del calendario.
        periodicity: Periodicidad de pago.
        rounding: Modo de redondeo de la solicitud.

    Returns:
        Calendario con amortizacion de capital constante.

    Example:
        >>> filas = _constant_principal_schedule(
        ...     Decimal("1200.00"), 12, Decimal("0.01"),
        ...     date(2026, 8, 9), "monthly", "ROUND_HALF_UP",
        ... )
        >>> filas[0].interest_component
        Decimal('12.00')
        >>> filas[-1].interest_component
        Decimal('1.00')
    """
    amortization = money(principal / Decimal(periods), rounding)
    balance = principal
    rows: list[PaymentRow] = []
    for period in range(1, periods + 1):
        interest = money(balance * periodic_rate, rounding)
        principal_component = amortization
        balance = balance - principal_component
        rows.append(
            PaymentRow(
                period=period,
                date=next_period_date(start_date, periodicity, period),
                payment=principal_component + interest,
                principal_component=principal_component,
                interest_component=interest,
                fees_component=Decimal("0.00"),
                balance=balance,
                extra_payment=Decimal("0.00"),
                extra_data={},
            )
        )
    return rows


def _french_schedule(
    principal: Decimal,
    periods: int,
    periodic_rate: Decimal,
    start_date: date,
    periodicity: Periodicity,
    rounding: str,
) -> list[PaymentRow]:
    """Genera el calendario del sistema frances (cuota fija) sobre un capital.

    Cuota fija ``cuota = P * i * (1 + i)^n / ((1 + i)^n - 1)``; con
    ``i == 0`` (rama que evita la division ``0/0``) se usa
    ``cuota = P / n``. Las filas ``1..n-1`` calculan
    ``interes_k = money(saldo_{k-1} * i)`` y ``principal_k = cuota - interes_k``.

    La ultima fila se construye de modo que **todas** las cuotas sean
    exactamente la cuota fija: ``principal_n = saldo_{n-1}`` e
    ``interes_n = cuota - principal_n``. Asi se cumple
    ``sum(interes) == n * cuota - principal`` (sin drift de centavos) y el
    saldo final queda en cero; ``reconcile_last_payment`` resulta una
    operacion identidad. Con ``i == 0`` todas las filas son solo capital
    (``interes = 0``) y el drift de ``P / n`` lo absorbe la reconciliacion.

    Si la cuota es menor que el interes del periodo (credito teoricamente no
    rentable, ``principal_k < 0``), no se lanza error: el calendario se
    calcula literalmente y el docstring de la modalidad lo documenta.

    Args:
        principal: Capital a amortizar (positivo).
        periods: Numero de periodos del calendario.
        periodic_rate: Tasa del periodo.
        start_date: Fecha base del calendario.
        periodicity: Periodicidad de pago.
        rounding: Modo de redondeo de la solicitud.

    Returns:
        Calendario con cuota fija del sistema frances.

    Example:
        >>> filas = _french_schedule(
        ...     Decimal("15000.00"), 12, Decimal("0.02"),
        ...     date(2026, 8, 9), "monthly", "ROUND_HALF_UP",
        ... )
        >>> filas[0].payment
        Decimal('1418.39')
        >>> filas[0].principal_component
        Decimal('1118.39')
        >>> filas[-1].balance
        Decimal('0.00')
    """
    if periodic_rate == Decimal("0"):
        cuota = money(principal / Decimal(periods), rounding)
    else:
        factor = (Decimal("1") + periodic_rate) ** periods
        cuota = money(principal * periodic_rate * factor / (factor - Decimal("1")), rounding)

    rows: list[PaymentRow] = []
    balance = principal
    for period in range(1, periods + 1):
        if period < periods:
            interest = money(balance * periodic_rate, rounding)
            principal_component = cuota - interest
            balance = balance - principal_component
            payment = cuota
        elif periodic_rate == Decimal("0"):
            # Ultima fila sin interes: el drift de P/n lo absorbe la
            # reconciliacion posterior.
            principal_component = cuota
            interest = Decimal("0.00")
            balance = balance - principal_component
            payment = principal_component
        else:
            # Ultima fila: cuota fija exacta; el residual de centavos se
            # imputa al interes para que todas las cuotas sean identicas.
            principal_component = balance
            interest = cuota - principal_component
            balance = Decimal("0.00")
            payment = cuota
        rows.append(
            PaymentRow(
                period=period,
                date=next_period_date(start_date, periodicity, period),
                payment=payment,
                principal_component=principal_component,
                interest_component=interest,
                fees_component=Decimal("0.00"),
                balance=balance,
                extra_payment=Decimal("0.00"),
                extra_data={},
            )
        )
    return rows


class AmortizationStrategy(ABC):
    """Interfaz comun de las modalidades de amortizacion (patron Strategy).

    Cada modalidad implementa :meth:`compute`, que recibe la solicitud y
    devuelve un :class:`AmortizationResult` con calendario reconciliado
    (``sum(principal_component) == principal`` y ``balance[-1] == 0.00``),
    resumen y metadata.

    Attributes:
        mode: Modalidad que implementa la estrategia.

    Example:
        >>> class EstrategiaDePrueba(AmortizationStrategy):
        ...     mode = AmortizationMode.ZERO_INTEREST
        ...     def compute(self, request):  # pragma: no cover
        ...         raise NotImplementedError
        >>> EstrategiaDePrueba.mode.value
        'ZERO_INTEREST'
    """

    mode: ClassVar[AmortizationMode]

    @abstractmethod
    def compute(self, request: AmortizationRequest) -> AmortizationResult:
        """Calcula la tabla de amortizacion de la solicitud.

        Args:
            request: Parametros de entrada del credito.

        Returns:
            Resultado con ``schedule``, ``summary`` y ``metadata``.
        """
