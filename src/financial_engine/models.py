"""Modelos de datos de entrada y salida de ``financial_engine``.

Este modulo define el **contrato de datos** del motor:

- **Inmutabilidad matematica** (spec §3): todas las estructuras son
  ``@dataclass(frozen=True)``. Cada funcion pura recibe una solicitud y
  devuelve un resultado inmutable; nunca se muta un objeto recibido.
  Todo monto o tasa se representa con ``decimal.Decimal`` (nunca ``float``)
  para garantizar precision exacta en dinero.

- **Schema de salida fijo** (spec §6.1): ``AmortizationResult`` siempre
  expone los mismos campos — ``mode``, ``schedule``, ``summary`` y
  ``metadata`` — y cada ``PaymentRow`` los mismos atributos. Los montos no
  aplicables se emiten como ``Decimal("0.00")`` (neutro), nunca omitiendo
  campos. Cualquier dato especifico de una modalidad (índice UDI aplicado,
  submodalidad de abonos, etc.) se entrega via ``extra_data``, de modo que
  el schema no cambia entre modalidades.

La serializacion (``to_dict`` / ``to_json``) convierte los ``Decimal`` a
``str`` (para un roundtrip JSON exacto, sin perdida de precision) y las
fechas a ISO 8601 via ``date.isoformat()``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Literal

from financial_engine.exceptions import InvalidParametersError, NegativePrincipalError

#: Periodicidad de pago de una solicitud de amortizacion.
Periodicity = Literal["monthly", "biweekly", "weekly", "annual"]

#: Periodicidad de cobro de una tarifa/cargo adicional.
FeePeriodicity = Literal["monthly", "biweekly", "weekly", "annual", "one_time"]


def _json_safe(value: Any) -> Any:
    """Convierte de forma recursiva valores no serializables a JSON.

    Los ``Decimal`` se convierten a ``str`` (mantienen el valor exacto) y
    las ``date`` a ISO 8601. Las estructuras anidadas (dict, list, tuple)
    se recorren de forma recursiva; el resto de valores se devuelven tal
    cual.

    Args:
        value: Valor arbitrario proveniente de un modelo.

    Returns:
        El mismo valor con ``Decimal`` y ``date`` serializados.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


@dataclass(frozen=True)
class ExtraPayment:
    """Abono extraordinario a capital en un periodo concreto.

    Se aplica ademas de la cuota regular del periodo indicado y reduce el
    saldo insoluto (y, por tanto, los intereses futuros).

    Attributes:
        period: Numero de periodo (1-indexado) en el que se aplica el abono.
        amount: Monto del abono, en la misma moneda que ``principal``.

    Example:
        >>> abono = ExtraPayment(period=6, amount=Decimal("500.00"))
        >>> abono.period
        6
        >>> abono.amount
        Decimal('500.00')
    """

    period: int
    amount: Decimal


@dataclass(frozen=True)
class RateChange:
    """Cambio de tasa anual vigente durante un rango de periodos.

    Permite modelar creditos a tasa variable: la tasa de ``period_from`` a
    ``period_to`` (ambos inclusive) reemplaza a la tasa base de la
    solicitud. Si ``period_to`` es ``None``, la tasa rige desde
    ``period_from`` hasta el final del calendario.

    Attributes:
        period_from: Primer periodo (1-indexado) en el que rige la nueva tasa.
        period_to: Ultimo periodo (inclusive) de vigencia; ``None`` = hasta
            el final del calendario.
        annual_rate: Nueva tasa anual como fraccion (p.ej. ``0.30`` = 30 %).

    Example:
        >>> cambio = RateChange(period_from=7, period_to=12, annual_rate=Decimal("0.30"))
        >>> cambio.period_from
        7
        >>> cambio.annual_rate
        Decimal('0.30')
    """

    period_from: int
    period_to: int | None
    annual_rate: Decimal


@dataclass(frozen=True)
class Fee:
    """Cargo adicional a la cuota: fijo (``amount``) o porcentual (``rate``).

    Un cargo puede expresarse de dos formas mutuamente excluyentes:

    - **Fijo**: ``amount`` es un monto en la misma moneda que ``principal``
      que se suma tal cual a cada cuota del periodo de cobro.
    - **Porcentual**: ``rate`` es una fraccion que se aplica sobre el saldo
      insoluto del periodo para calcular el cargo (tipico de seguros sobre
      saldo o comisiones por administracion).

    ``periodicity`` indica cada cuanto se cobra el cargo; ``"one_time"``
    corresponde a un cargo unico (gastos de apertura, comision inicial).

    Attributes:
        name: Identificador legible del cargo (p.ej. ``"seguro"``).
        amount: Monto fijo del cargo; ``None`` si es porcentual.
        rate: Tasa anual del cargo porcentual; ``None`` si es fijo.
        periodicity: Frecuencia de cobro del cargo.

    Example:
        >>> cargo = Fee(name="seguro", rate=Decimal("0.02"))
        >>> cargo.name
        'seguro'
        >>> cargo.amount is None
        True
        >>> cargo.periodicity
        'monthly'
    """

    name: str
    amount: Decimal | None = None
    rate: Decimal | None = None
    periodicity: FeePeriodicity = "monthly"


@dataclass(frozen=True)
class CustomPayment:
    """Pago manual definido por el usuario en un periodo concreto.

    Se usa en la modalidad ``CUSTOM_SCHEDULE``: el usuario declara el monto
    que pagara en cada periodo y el motor distribuye ese pago entre interes
    y capital. A diferencia de :class:`ExtraPayment` (abono ADICIONAL a una
    cuota regular), ``CustomPayment`` ES el pago del periodo.

    Attributes:
        period: Numero de periodo (1-indexado) en el que se paga.
        amount: Monto total del pago del periodo, en la misma moneda que
            ``principal``.

    Example:
        >>> pago = CustomPayment(period=6, amount=Decimal("2100.00"))
        >>> pago.period
        6
        >>> pago.amount
        Decimal('2100.00')
    """

    period: int
    amount: Decimal


@dataclass(frozen=True)
class AmortizationRequest:
    """Parametros de entrada de cualquier solicitud de amortizacion.

    Es la estructura base comun a las 13 modalidades. Los campos opcionales
    (enganche, abonos, calendario de tasas, cargos, periodo de gracia,
    indice de inflacion y pagos personalizados) son ``None`` cuando no
    aplican; cada modalidad lee solo los que necesita.

    Los campos ``extra_payment_behavior`` y ``grace_period_behavior`` son
    propiedades del CREDITO (no de cada abono) y seleccionan la submodalidad
    de su estrategia; su valor se refleja en ``metadata`` para trazabilidad.

    La validacion constructiva es agresiva y siempre via excepciones
    propias (nunca ``assert``): un principal negativo lanza
    :class:`NegativePrincipalError` y un numero de periodos menor que uno
    lanza :class:`InvalidParametersError`.

    Attributes:
        principal: Monto del credito en la moneda base.
        annual_rate: Tasa anual como fraccion (p.ej. ``0.24`` = 24 %).
        periods: Numero de periodos del calendario.
        periodicity: Frecuencia de pago.
        start_date: Fecha del primer periodo (base del calendario).
        rounding: Nombre del modo de redondeo de ``decimal`` (por defecto
            ``"ROUND_HALF_UP"``).
        down_payment: Enganche/anticipo descontado del principal.
        extra_payments: Abonos extraordinarios a capital.
        rate_schedule: Calendario de cambios de tasa.
        fees: Cargos adicionales a la cuota.
        grace_periods: Periodos iniciales con diferimiento.
        inflation_index: Factores de ajuste por periodo (UDI, INPC, etc.).
        extra_payment_behavior: Submodalidad de abonos: ``"reduce_term"``
            (misma cuota, plazo mas corto; por defecto) o
            ``"reduce_payment"`` (mismo plazo, cuota menor).
        grace_period_behavior: Submodalidad de gracia: ``"deferred"``
            (sin pagos, el interes se capitaliza en el saldo; por defecto)
            o ``"interest_only"`` (se paga solo interes).
        custom_payments: Pagos manuales por periodo (modalidad
            ``CUSTOM_SCHEDULE``); ``None`` si no aplica.

    Example:
        >>> request = AmortizationRequest(
        ...     principal=Decimal("15000.00"),
        ...     annual_rate=Decimal("0.24"),
        ...     periods=12,
        ...     periodicity="monthly",
        ...     start_date=date(2026, 8, 9),
        ... )
        >>> request.periods
        12
        >>> request.rounding
        'ROUND_HALF_UP'
    """

    principal: Decimal
    annual_rate: Decimal
    periods: int
    periodicity: Periodicity
    start_date: date
    rounding: str = "ROUND_HALF_UP"
    down_payment: Decimal | None = None
    extra_payments: list[ExtraPayment] | None = None
    rate_schedule: list[RateChange] | None = None
    fees: list[Fee] | None = None
    grace_periods: int | None = None
    inflation_index: list[Decimal] | None = None
    extra_payment_behavior: Literal["reduce_term", "reduce_payment"] = "reduce_term"
    grace_period_behavior: Literal["deferred", "interest_only"] = "deferred"
    custom_payments: list[CustomPayment] | None = None

    def __post_init__(self) -> None:
        """Valida las invariantes constructivas basicas de la solicitud.

        Raises:
            NegativePrincipalError: Si ``principal < 0``.
            InvalidParametersError: Si ``periods < 1``.
        """
        if self.principal < Decimal("0.00"):
            raise NegativePrincipalError(f"principal no puede ser negativo: {self.principal}")
        if self.periods < 1:
            raise InvalidParametersError(f"periods debe ser >= 1, recibido: {self.periods}")


class AmortizationMode(Enum):
    """Las 13 modalidades de amortizacion soportadas por el motor.

    Cada miembro identifica una estrategia de calculo; el docstring de cada
    uno resume la formula matematica y un ejemplo numerico de referencia.

    Example:
        >>> AmortizationMode.FRENCH_FIXED_PAYMENT.value
        'FRENCH_FIXED_PAYMENT'
    """

    SIMPLE_INTEREST = "SIMPLE_INTEREST"
    """Interes simple sobre saldo insoluto, sin capitalizacion.

    Interes por periodo = saldo * tasa_periodo; el capital se amortiza en
    partes iguales y el interes decrece linealmente. Ejemplo: principal
    1 200, 12 periodos, 12 % anual -> capital por periodo 100.00 e intereses
    que van de 12.00 a 1.00.
    """

    COMPOUND_INTEREST = "COMPOUND_INTEREST"
    """Interes compuesto, con capitalizacion periodica configurable.

    El saldo capitaliza el interes acumulado en cada periodo (mensual,
    quincenal o anual segun ``periodicity``). Ejemplo: principal 1 000,
    12 % anual capitalizado mensual -> saldo final 1 000 * (1.01)^12.
    """

    FRENCH_FIXED_PAYMENT = "FRENCH_FIXED_PAYMENT"
    """Sistema frances: cuota fija, amortizacion creciente.

    Cuota = principal * i / (1 - (1 + i)^-n) con i = tasa_periodo;
    el componente de capital crece periodo a periodo y el interes decrece.
    Ejemplo: principal 15 000, 24 % anual, 12 meses -> cuota 1 418.39.
    """

    GERMAN_CONSTANT_AMORTIZATION = "GERMAN_CONSTANT_AMORTIZATION"
    """Sistema aleman: amortizacion de capital constante, cuota decreciente.

    Capital por periodo = principal / n fijo; cuota = capital + interes
    sobre saldo, por lo que la cuota decrece. Ejemplo: principal 1 200,
    12 periodos -> capital 100.00 por periodo y cuotas decrecientes.
    """

    AMERICAN_BULLET = "AMERICAN_BULLET"
    """Sistema americano: solo interes por periodo, capital al vencimiento.

    Cada cuota paga unicamente el interes del periodo y el principal
    completo se abona en el ultimo periodo. Ejemplo: principal 10 000,
    12 % anual -> cuotas de 100.00 y un pago final de 10 100.00.
    """

    DOWN_PAYMENT_ADJUSTED = "DOWN_PAYMENT_ADJUSTED"
    """Enganche/anticipo: descuenta el enganche antes de amortizar.

    Funciona igual que el frances o el aleman, pero el capital a amortizar
    es ``principal - down_payment``. Ejemplo: principal 15 000 con enganche
    de 3 000 amortiza 12 000 en el calendario.
    """

    EXTRA_PAYMENTS = "EXTRA_PAYMENTS"
    """Pagos extraordinarios / abonos a capital.

    Acepta ``extra_payments`` con dos submodalidades: reducir plazo (misma
    cuota, menos periodos) o reducir cuota (mismo plazo, cuota menor).
    Ejemplo: abono de 500.00 en el periodo 6 acorta el plazo o reduce la
    cuota restante.
    """

    ZERO_INTEREST = "ZERO_INTEREST"
    """Sin intereses (meses sin intereses): tasa 0 %.

    Divide el principal entre el numero de periodos: cada cuota es
    ``principal / n`` y todo el pago va a capital. Ejemplo: principal
    1 200 en 12 periodos -> cuota 100.00 sin intereses.
    """

    VARIABLE_RATE = "VARIABLE_RATE"
    """Tasa variable/ajustable por rango de periodos.

    Usa ``rate_schedule`` para aplicar tasas distintas por periodo o rango.
    Ejemplo: 18 % anual los primeros 6 periodos y 24 % del 7 en adelante.
    """

    CUSTOM_SCHEDULE = "CUSTOM_SCHEDULE"
    """Pagos irregulares/personalizados definidos por el usuario.

    El usuario define el monto de cada pago (o cada fecha) y el motor
    distribuye cada pago entre interes y capital. Ejemplo: pagos de
    1 000.00, 800.00 y 950.00 en fechas arbitrarias.
    """

    GRACE_PERIOD_DEFERRED = "GRACE_PERIOD_DEFERRED"
    """Periodo de gracia/diferimiento inicial.

    Los primeros ``grace_periods`` periodos no pagan capital (solo interes,
    o totalmente diferido con capitalizacion); luego amortizacion normal.
    Ejemplo: 3 periodos de gracia sobre un credito de 12.
    """

    FEES_AND_INSURANCE = "FEES_AND_INSURANCE"
    """Cargos adicionales (seguro, comision) sobre cuotas regulares.

    Igual que el frances o el aleman, sumando a cada cuota los cargos de
    ``fees`` (fijos o porcentuales), calculados aparte de capital e interes.
    Ejemplo: cuota de 1 418.39 mas seguro de 2 % anual sobre saldo.
    """

    INDEXED_INFLATION = "INDEXED_INFLATION"
    """Indexado a inflacion (UDI/INPC): ajuste periodico de saldo o cuota.

    El saldo o la cuota se ajustan periodo a periodo con ``inflation_index``.
    Ejemplo: saldo ajustado por factores 1.005, 1.004, ... entregados por el
    usuario.
    """


@dataclass(frozen=True)
class PaymentRow:
    """Fila del calendario de pagos (schema de salida fijo, spec §6.1).

    El schema es **fijo e identico para las 13 modalidades**: todos los
    montos no aplicables se emiten como ``Decimal("0.00")`` y cualquier
    dato especifico de modalidad viaja en ``extra_data``. Nada de campos
    extra por modalidad.

    Attributes:
        period: Numero de periodo (1-indexado).
        date: Fecha del periodo (isoformat en ``to_dict``).
        payment: Monto total pagado en el periodo.
        principal_component: Porcion de la cuota que amortiza capital.
        interest_component: Porcion de la cuota que paga interes.
        fees_component: Porcion de la cuota que paga cargos adicionales.
        balance: Saldo insoluto despues del pago del periodo.
        extra_payment: Abono extraordinario aplicado en el periodo
            (``Decimal("0.00")`` si no hubo).
        extra_data: Datos especificos de modalidad (dict opcional).

    Example:
        >>> fila = PaymentRow(
        ...     period=1,
        ...     date=date(2026, 9, 9),
        ...     payment=Decimal("1418.39"),
        ...     principal_component=Decimal("1118.39"),
        ...     interest_component=Decimal("300.00"),
        ...     balance=Decimal("13881.61"),
        ... )
        >>> fila.period
        1
        >>> fila.balance
        Decimal('13881.61')
        >>> fila.extra_data
        {}
    """

    period: int
    date: date
    payment: Decimal = Decimal("0.00")
    principal_component: Decimal = Decimal("0.00")
    interest_component: Decimal = Decimal("0.00")
    fees_component: Decimal = Decimal("0.00")
    balance: Decimal = Decimal("0.00")
    extra_payment: Decimal = Decimal("0.00")
    extra_data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convierte la fila a dict listo para JSON.

        Los ``Decimal`` se emiten como ``str`` (roundtrip exacto) y la
        fecha como ISO 8601.

        Returns:
            Dict plano con los campos de la fila.
        """
        return {
            "period": self.period,
            "date": self.date.isoformat(),
            "payment": str(self.payment),
            "principal_component": str(self.principal_component),
            "interest_component": str(self.interest_component),
            "fees_component": str(self.fees_component),
            "balance": str(self.balance),
            "extra_payment": str(self.extra_payment),
            "extra_data": _json_safe(self.extra_data),
        }

    def to_json(self) -> str:
        """Serializa la fila a JSON con indentacion de 2 espacios.

        Returns:
            Cadena JSON (UTF-8, ``ensure_ascii=False``).
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class AmortizationSummary:
    """Resumen agregado del calendario de amortizacion.

    Attributes:
        total_paid: Suma de todos los pagos del calendario (incluye
            intereses, cargos y abonos).
        total_interest: Suma de los componentes de interes.
        total_fees: Suma de los componentes de cargos adicionales.
        effective_rate: Tasa efectiva (o TIR) del credito como fraccion.
        periods_count: Numero de filas del calendario.

    Example:
        >>> resumen = AmortizationSummary(periods_count=12)
        >>> resumen.total_paid
        Decimal('0.00')
        >>> resumen.periods_count
        12
    """

    total_paid: Decimal = Decimal("0.00")
    total_interest: Decimal = Decimal("0.00")
    total_fees: Decimal = Decimal("0.00")
    effective_rate: Decimal = Decimal("0.00")
    periods_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Convierte el resumen a dict listo para JSON.

        Los ``Decimal`` se emiten como ``str``; ``periods_count`` como
        entero.

        Returns:
            Dict plano con los campos del resumen.
        """
        return {
            "total_paid": str(self.total_paid),
            "total_interest": str(self.total_interest),
            "total_fees": str(self.total_fees),
            "effective_rate": str(self.effective_rate),
            "periods_count": self.periods_count,
        }

    def to_json(self) -> str:
        """Serializa el resumen a JSON con indentacion de 2 espacios.

        Returns:
            Cadena JSON (UTF-8, ``ensure_ascii=False``).
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class AmortizationResult:
    """Resultado completo de un calculo de amortizacion.

    Attributes:
        mode: Modalidad aplicada (miembro de :class:`AmortizationMode`).
        schedule: Calendario de pagos fila por fila.
        summary: Resumen agregado del calendario.
        metadata: Parametros originales de entrada (trazabilidad) y datos
            de contexto del calculo.

    Example:
        >>> resultado = AmortizationResult(
        ...     mode=AmortizationMode.ZERO_INTEREST,
        ...     schedule=[],
        ...     summary=AmortizationSummary(periods_count=0),
        ...     metadata={"principal": Decimal("100.00")},
        ... )
        >>> resultado.mode
        <AmortizationMode.ZERO_INTEREST: 'ZERO_INTEREST'>
        >>> resultado.metadata["principal"]
        Decimal('100.00')
    """

    mode: AmortizationMode
    schedule: list[PaymentRow]
    summary: AmortizationSummary
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convierte el resultado completo a dict listo para JSON.

        ``mode`` se emite como su nombre (``str``); el calendario y el
        resumen se delegan en sus propios ``to_dict``; ``metadata`` se
        serializa de forma recursiva (``Decimal`` -> ``str``, ``date`` ->
        ISO 8601).

        Returns:
            Dict con ``mode``, ``schedule``, ``summary`` y ``metadata``.
        """
        return {
            "mode": self.mode.value,
            "schedule": [row.to_dict() for row in self.schedule],
            "summary": self.summary.to_dict(),
            "metadata": _json_safe(self.metadata),
        }

    def to_json(self) -> str:
        """Serializa el resultado a JSON con indentacion de 2 espacios.

        Returns:
            Cadena JSON (UTF-8, ``ensure_ascii=False``).
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
