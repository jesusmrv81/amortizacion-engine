"""Jerarquia de excepciones propia de la libreria ``financial_engine``.

Todas las condiciones de error del motor derivan de
:class:`FinancialEngineError`, de modo que quien consuma la libreria pueda
capturar la raiz comun (``except FinancialEngineError``) o una subclase
concreta (p.ej. ``NegativePrincipalError``) segun necesite.

Las excepciones nunca deben emitirse con ``assert`` (que se desactiva con
``python -O``); siempre se lanzan de forma explicita.
"""


class FinancialEngineError(Exception):
    """Excepcion base de ``financial_engine``.

    Es la raiz de la jerarquia de errores de la libreria. Todas las
    condiciones de error especificas (parametros invalidos, principal
    negativo, tasa fuera de rango, calendario inconsistente) heredan de aqui.

    Example:
        >>> raise FinancialEngineError("error generico")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.FinancialEngineError
    """


class InvalidParametersError(FinancialEngineError):
    """Se recibieron parametros invalidos en una solicitud.

    Cubre cualquier combinacion de parametros que no cumpla las
    invariantes del contrato de entrada: numero de periodos menor que uno,
    calendario de tasas con rangos solapados, pagos en periodos fuera del
    horizonte, etc.

    Example:
        >>> raise InvalidParametersError("periods < 1")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.InvalidParametersError
    """


class NegativePrincipalError(FinancialEngineError):
    """El principal de la solicitud es negativo.

    Un monto de credito nunca puede ser menor que cero. Si el principal es
    cero (credito de monto nulo) no se lanza esta excepcion: se trata como
    un caso limite valido y se devuelve un calendario sin filas de pago.

    Example:
        >>> raise NegativePrincipalError("principal negativo")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.NegativePrincipalError
    """


class RateOutOfRangeError(FinancialEngineError):
    """La tasa anual esta fuera del rango admisible.

    Se lanza cuando una tasa anual (inicial, de un cambio de tasa o de una
    tarifa porcentual) cae fuera del intervalo admitido por el motor
    (tipicamente ``0 <= annual_rate <= 1``, es decir, entre 0 % y 100 %
    anual).

    Example:
        >>> raise RateOutOfRangeError("tasa fuera de rango")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.RateOutOfRangeError
    """


class ScheduleMismatchError(FinancialEngineError):
    """El calendario de pagos no cuadra con los parametros de la solicitud.

    Indica una inconsistencia entre la tabla de amortizacion generada y las
    condiciones de entrada: por ejemplo, que la suma de los componentes de
    capital no reproduzca el principal original, o que el saldo final no
    llegue a cero.

    Example:
        >>> raise ScheduleMismatchError("no cuadra")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        financial_engine.exceptions.ScheduleMismatchError
    """
