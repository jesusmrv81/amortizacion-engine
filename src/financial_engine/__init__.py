"""financial_engine: motor puro y stateless de tablas de amortizacion.

Libreria matematica que genera calendarios de pago (tablas de amortizacion)
bajo 13 modalidades de credito: interes simple, interes compuesto, sistema
frances, sistema aleman, sistema americano, con enganche, con abonos
extraordinarios, sin intereses, tasa variable, pagos personalizados,
periodo de gracia, con cargos/seguros e indexado a inflacion.

La API publica es minima y ergonomica: :func:`simulate` orquesta todo el
calculo a partir de la modalidad y los parametros del credito, y devuelve
un :class:`AmortizationResult` inmutable:

    >>> from financial_engine import simulate, AmortizationMode
    >>> result = simulate(
    ...     mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
    ...     principal="15000.00",
    ...     annual_rate="0.24",
    ...     periods=12,
    ...     start_date="2026-08-09",
    ... )
    >>> result.summary.total_interest
    Decimal('2020.68')

Principios de diseno (spec §3):

- **Stateless y determinista**: cada calculo recibe toda su entrada como
  parametro (las fechas siempre como ``datetime.date`` o ``str`` ISO,
  nunca ``datetime.now()`` implicito) y devuelve un resultado inmutable.
- **Precision decimal**: todo monto y tasa usa ``decimal.Decimal`` con
  redondeo explicito ``ROUND_HALF_UP`` (configurable); nunca ``float``.
- **Serializable**: todo resultado expone ``to_dict()`` y ``to_json()``.
- **Extensible**: cada modalidad se implementa como una estrategia del
  patron Strategy con la interfaz comun ``AmortizationStrategy``.
- **Errores propios**: jerarquia ``FinancialEngineError`` con subclases
  accionables (``InvalidParametersError``, ``NegativePrincipalError``,
  ``RateOutOfRangeError``, ``ScheduleMismatchError``).

Documentacion completa, las 13 formulas y ejemplos por modalidad: ver
``README.md`` (raiz del repositorio) o el metadata del paquete.
"""

__version__ = "0.1.0"

from financial_engine.engine import simulate
from financial_engine.exceptions import (
    FinancialEngineError,
    InvalidParametersError,
    NegativePrincipalError,
    RateOutOfRangeError,
    ScheduleMismatchError,
)
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    AmortizationSummary,
    CustomPayment,
    ExtraPayment,
    Fee,
    PaymentRow,
    RateChange,
)

__all__ = [
    "__version__",
    "simulate",
    "AmortizationMode",
    "AmortizationRequest",
    "AmortizationResult",
    "AmortizationSummary",
    "CustomPayment",
    "ExtraPayment",
    "Fee",
    "PaymentRow",
    "RateChange",
    "FinancialEngineError",
    "InvalidParametersError",
    "NegativePrincipalError",
    "RateOutOfRangeError",
    "ScheduleMismatchError",
]
