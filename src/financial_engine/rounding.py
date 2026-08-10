"""Utilidades de precision decimal y cuadre monetario.

Reglas de oro del motor:

- Todo monto y tasa se representa con ``decimal.Decimal``; nunca ``float``.
- Todo redondeo es explicito y configurable via nombre (p.ej.
  ``"ROUND_HALF_UP"``), resuelto con :func:`get_rounding_mode`.
- La funcion :func:`reconcile_last_payment` garantiza la invariante de
  cuadre critica en finanzas: la suma de los componentes de capital del
  calendario es exactamente igual al principal original y el saldo final
  queda en ``Decimal("0.00")``.
"""

from __future__ import annotations

import dataclasses
import decimal
from decimal import Decimal

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import PaymentRow

#: Unidad minima de representacion monetaria: un centavo.
MONEY_QUANTUM = Decimal("0.01")

#: Nombres validos de modos de redondeo expuestos por ``decimal``.
_ROUNDING_NAMES = frozenset(name for name in dir(decimal) if name.startswith("ROUND_"))


def get_rounding_mode(rounding: str = "ROUND_HALF_UP") -> decimal.Rounding:
    """Resuelve el nombre de un modo de redondeo al valor de ``decimal``.

    Acepta cualquiera de los modos de redondeo de la libreria estandar
    (``ROUND_HALF_UP``, ``ROUND_DOWN``, ``ROUND_CEILING``, etc.); un nombre
    desconocido lanza :class:`InvalidParametersError`.

    Args:
        rounding: Nombre del modo de redondeo de ``decimal``.

    Returns:
        El modo de redondeo listo para pasar a ``Decimal.quantize``.

    Raises:
        InvalidParametersError: Si el nombre no corresponde a un modo
            de redondeo valido.

    Example:
        >>> from decimal import ROUND_HALF_UP, ROUND_DOWN
        >>> get_rounding_mode("ROUND_HALF_UP") is ROUND_HALF_UP
        True
        >>> get_rounding_mode("ROUND_DOWN") is ROUND_DOWN
        True
        >>> get_rounding_mode("ROUND_A_MEDIA")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.InvalidParametersError
    """
    if rounding not in _ROUNDING_NAMES:
        raise InvalidParametersError(
            f"modo de redondeo desconocido: {rounding!r}; "
            f"valores validos: {sorted(_ROUNDING_NAMES)}"
        )
    return getattr(decimal, rounding)


def money(value: Decimal, rounding: str = "ROUND_HALF_UP") -> Decimal:
    """Redondea un monto a centavos (2 decimales) con el modo indicado.

    Args:
        value: Monto arbitrario, posiblemente con fracciones de centavo.
        rounding: Nombre del modo de redondeo (por defecto
            ``"ROUND_HALF_UP"``).

    Returns:
        El monto cuantizado a ``0.01``.

    Raises:
        InvalidParametersError: Si ``rounding`` es un nombre invalido.

    Example:
        >>> money(Decimal("10.005"))
        Decimal('10.01')
        >>> money(Decimal("10.004"), rounding="ROUND_DOWN")
        Decimal('10.00')
    """
    return value.quantize(MONEY_QUANTUM, rounding=get_rounding_mode(rounding))


def reconcile_last_payment(
    rows: list[PaymentRow], principal: Decimal, rounding: str = "ROUND_HALF_UP"
) -> list[PaymentRow]:
    """Cuadra la ultima fila para que el capital sume exactamente el principal.

    La acumulacion periodo a periodo puede introducir un drift de redondeo
    de centavos: la suma de ``principal_component`` queda a centavos del
    ``principal`` original y el saldo final no llega exactamente a cero.
    Esta funcion corrige la **ultima** fila absorbiendo el residual en su
    ``principal_component`` y ajusta su ``balance`` (a ``Decimal("0.00")``)
    y su ``payment`` (``principal_component + interest_component +
    ``fees_component + extra_payment``) en consecuencia.

    El ``interest_component``, ``fees_component`` y ``extra_payment`` de la
    ultima fila **no cambian**: el residual se imputa siempre a capital.

    Invariantes resultantes:

    - ``sum(fila.principal_component for fila in resultado) == principal``.
    - ``resultado[-1].balance == Decimal("0.00")``.

    La funcion es idempotente: si la suma ya cuadra, devuelve la lista tal
    cual. Una lista vacia se devuelve tal cual. El parametro ``rounding`` se
    acepta por compatibilidad de API (los valores ya son multiplos de 0.01
    por construccion y el residual lo absorbe ``principal_component``, que
    no se cuantiza).

    Args:
        rows: Calendario de pagos con al menos una fila.
        principal: Monto original del credito a cuadrar.
        rounding: Modo de redondeo (no usado; ver descripcion).

    Returns:
        El calendario con la ultima fila ajustada.

    Example:
        >>> from datetime import date
        >>> r1 = PaymentRow(
        ...     period=1, date=date(2026, 1, 1), payment=Decimal("60.00"),
        ...     principal_component=Decimal("50.00"), interest_component=Decimal("10.00"),
        ...     balance=Decimal("50.00"),
        ... )
        >>> r2 = PaymentRow(
        ...     period=2, date=date(2026, 2, 1), payment=Decimal("60.00"),
        ...     principal_component=Decimal("49.99"), interest_component=Decimal("10.01"),
        ...     balance=Decimal("0.01"),
        ... )
        >>> cuadradas = reconcile_last_payment([r1, r2], Decimal("100.00"))
        >>> cuadradas[-1].principal_component
        Decimal('50.00')
        >>> cuadradas[-1].balance
        Decimal('0.00')
        >>> sum(fila.principal_component for fila in cuadradas)
        Decimal('100.00')
    """
    if not rows:
        return rows

    previous = rows[:-1]
    last = rows[-1]
    delta = principal - sum((fila.principal_component for fila in previous), Decimal("0.00"))
    if delta == Decimal("0.00"):
        return rows

    prev_balance = previous[-1].balance if previous else principal
    new_last = dataclasses.replace(
        last,
        principal_component=delta,
        balance=prev_balance - delta,
        payment=delta + last.interest_component + last.fees_component + last.extra_payment,
    )
    return [*previous, new_last]
