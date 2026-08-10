"""Orquestador de la API publica del motor financiero.

Este modulo expone :func:`simulate`, la funcion unica de entrada de la
libreria (spec §3.2): construye la :class:`AmortizationRequest` a partir de
argumentos de alto nivel (con conversion de tipos amigable), resuelve la
estrategia de la modalidad pedida via
:func:`financial_engine.strategies.get_strategy` y devuelve un
:class:`AmortizationResult` inmutable.

Division de responsabilidades con el modelo:

- **Convertir, no validar**: este modulo solo traduce los valores recibidos
  a los tipos del modelo (``str``/``int``/``Decimal`` -> ``Decimal`` con
  rechazo explicito de ``float``, ``str`` ISO -> ``date``, etc.). La
  validacion de las invariantes del credito (principal negativo, ``periods
  < 1``, tasa fuera de rango, calendarios inconsistentes) vive en
  ``AmortizationRequest.__post_init__`` y en las estrategias; aqui se
  propaga **intacta**, sin capturarla ni renombrarla.
- **Fuente unica de la solicitud** (semantica XOR): el llamador pasa un
  :class:`AmortizationRequest` preconstruido **o** campos sueltos en
  ``**kwargs``, nunca ambos (fuente ambigua -> ``InvalidParametersError``).

Decisiones de conversion documentadas:

- Los montos/tasas aceptan ``str | int | Decimal``; el ``float`` se rechaza
  de forma explicita (precision decimal, spec §3.1). ``annual_rate`` es un
  campo OBLIGATORIO de toda solicitud (:class:`AmortizationRequest` lo
  declara ``Decimal`` sin default): las 13 modalidades consumen la tasa
  anual (ZERO_INTEREST exige exactamente ``0`` y CUSTOM_SCHEDULE la usa
  para repartir cada pago entre interes y capital), por lo que ``None`` se
  rechaza con ``InvalidParametersError``. ``None`` solo se admite en
  campos opcionales (``down_payment``, ``grace_periods`` y las listas).
- Los numeros de periodo aceptan ``int`` (se rechaza ``bool`` y ``float``)
  o ``str`` en formato entero (``"12"`` -> ``12``).
- Las listas de ``ExtraPayment``/``RateChange``/``Fee``/``CustomPayment``
  aceptan instancias ya tipadas **o** dicts planos con las mismas claves;
  cada dict se valida (claves desconocidas y obligatorias ausentes ->
  ``InvalidParametersError``) antes de construir la dataclass.
  ``inflation_index`` es una lista de montos (``str``/``int``/``Decimal``)
  que se convierte a ``Decimal``.
- ``periodicity`` y ``rounding`` tienen valor por defecto (``"monthly"`` y
  ``"ROUND_HALF_UP"``) cuando se omiten.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from financial_engine.exceptions import InvalidParametersError
from financial_engine.models import (
    AmortizationMode,
    AmortizationRequest,
    AmortizationResult,
    CustomPayment,
    ExtraPayment,
    Fee,
    RateChange,
)
from financial_engine.strategies import get_strategy

# --------------------------------------------------------------------------- #
# Conversores de tipos por campo
# --------------------------------------------------------------------------- #


def _coerce_amount(value: Any, name: str) -> Decimal:
    """Convierte un monto o tasa a ``Decimal`` rechazando ``float``.

    Args:
        value: Valor recibido (``str``, ``int`` o ``Decimal``).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        El monto como ``Decimal`` exacto.

    Raises:
        InvalidParametersError: Si ``value`` es ``float`` o no convertible.
    """
    if isinstance(value, float):
        raise InvalidParametersError(
            f"{name} debe ser str o Decimal (no float, para precision exacta), "
            f"recibido: {value!r}"
        ) from None
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise InvalidParametersError(
            f"{name} no es un monto valido; pasa un str o un Decimal, " f"recibido: {value!r}"
        ) from None


def _coerce_rate(value: Any, name: str) -> Decimal | None:
    """Convierte un monto o tasa OPCIONAL a ``Decimal``.

    ``None`` se devuelve tal cual (campos opcionales de la solicitud,
    p.ej. ``down_payment``). La tasa anual OBLIGATORIA usa
    :func:`_coerce_required_rate`, que rechaza ``None``.

    Args:
        value: Valor recibido (``str``, ``int``, ``Decimal`` o ``None``).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        El valor como ``Decimal``, o ``None``.
    """
    if value is None:
        return None
    return _coerce_amount(value, name)


def _coerce_required_rate(value: Any, name: str) -> Decimal:
    """Convierte la tasa anual obligatoria rechazando ``None``.

    ``annual_rate`` es un campo obligatorio de toda solicitud
    (:class:`AmortizationRequest` lo declara ``Decimal`` sin default):
    las 13 modalidades consumen la tasa anual (ZERO_INTEREST exige
    exactamente ``0`` y CUSTOM_SCHEDULE la usa para repartir cada pago
    entre interes y capital), por lo que ``None`` es siempre una violacion
    del contrato. Se traduce a :class:`InvalidParametersError` con un
    mensaje accionable en la conversion, en vez de dejar que ``None``
    llegue a la aritmetica ``Decimal`` de la estrategia (donde filtraria
    un ``TypeError`` crudo, spec §8: jerarquia propia de errores).

    Args:
        value: Valor recibido (``str``, ``int`` o ``Decimal``).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        La tasa anual como ``Decimal`` exacto.

    Raises:
        InvalidParametersError: Si ``value`` es ``None``, ``float`` o no
            convertible a ``Decimal``.
    """
    if value is None:
        raise InvalidParametersError(
            f"{name} es un campo obligatorio de la solicitud (todas las "
            f"modalidades usan tasa anual); recibido: None. Pasa un str o "
            f'un Decimal (p.ej. "0.24")'
        ) from None
    return _coerce_amount(value, name)


def _coerce_periods(value: Any, name: str) -> int:
    """Convierte un numero de periodos a ``int`` (entero exacto).

    Se rechaza ``bool`` y ``float``; los ``str`` deben estar en formato
    entero (``"12"`` -> ``12``, ``"12.0"`` -> error).

    Args:
        value: Valor recibido (``int`` o ``str`` numerico).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        El numero de periodos como ``int``.

    Raises:
        InvalidParametersError: Si ``value`` no es un entero valido.
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise InvalidParametersError(
            f"{name} debe ser un entero (str numerico o int), recibido: {value!r}"
        ) from None
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            raise InvalidParametersError(
                f"{name} debe ser un entero (str numerico o int), recibido: {value!r}"
            ) from None
    if not isinstance(value, int):
        raise InvalidParametersError(
            f"{name} debe ser un entero (str numerico o int), recibido: {value!r} "
            f"de tipo {type(value).__name__}"
        ) from None
    return value


def _coerce_optional_periods(value: Any, name: str) -> int | None:
    """Convierte un numero de periodos opcional a ``int``.

    Args:
        value: Valor recibido (``int``, ``str`` numerico o ``None``).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        El numero de periodos como ``int``, o ``None``.
    """
    if value is None:
        return None
    return _coerce_periods(value, name)


def _coerce_date(value: Any, name: str) -> date:
    """Convierte una fecha a ``datetime.date``.

    Un ``datetime`` (con hora) se rechaza para preservar el ISO 8601 de
    fecha pura en ``metadata`` (determinismo, spec §3.5).

    Args:
        value: Valor recibido (``date`` o ``str`` ISO ``YYYY-MM-DD``).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        La fecha de calendario.

    Raises:
        InvalidParametersError: Si ``value`` no es una fecha valida.
    """
    if isinstance(value, datetime):
        raise InvalidParametersError(
            f"{name} debe ser datetime.date o str ISO (YYYY-MM-DD), no datetime "
            f"con hora; recibido: {value!r}"
        ) from None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise InvalidParametersError(
                f"{name} debe ser una fecha ISO valida (YYYY-MM-DD), " f"recibido: {value!r}"
            ) from None
    raise InvalidParametersError(
        f"{name} debe ser datetime.date o str ISO (YYYY-MM-DD), recibido: {value!r}"
    ) from None


#: Periodicidades de pago validas (Literal de ``models.Periodicity``).
_PERIODICITIES: frozenset[str] = frozenset({"monthly", "biweekly", "weekly", "annual"})

#: Submodalidades validas de abonos extraordinarios (modelo de la solicitud).
_EXTRA_PAYMENT_BEHAVIORS: frozenset[str] = frozenset({"reduce_term", "reduce_payment"})

#: Submodalidades validas de periodo de gracia (modelo de la solicitud).
_GRACE_PERIOD_BEHAVIORS: frozenset[str] = frozenset({"deferred", "interest_only"})


def _coerce_choice(value: Any, name: str, options: frozenset[str]) -> str:
    """Valida que un valor sea un ``str`` dentro de un conjunto cerrado.

    Args:
        value: Valor recibido.
        name: Nombre del campo (para el mensaje de error).
        options: Conjunto de valores validos.

    Returns:
        El ``str`` validado.

    Raises:
        InvalidParametersError: Si ``value`` no esta en ``options``.
    """
    if not isinstance(value, str) or value not in options:
        raise InvalidParametersError(
            f"{name} debe ser una de {sorted(options)}, recibido: {value!r}"
        ) from None
    return value


def _coerce_periodicity(value: Any, name: str) -> str:
    """Valida la periodicidad de pago contra el Literal del modelo."""
    return _coerce_choice(value, name, _PERIODICITIES)


def _coerce_extra_payment_behavior(value: Any, name: str) -> str:
    """Valida la submodalidad de abonos contra el Literal del modelo."""
    return _coerce_choice(value, name, _EXTRA_PAYMENT_BEHAVIORS)


def _coerce_grace_period_behavior(value: Any, name: str) -> str:
    """Valida la submodalidad de gracia contra el Literal del modelo."""
    return _coerce_choice(value, name, _GRACE_PERIOD_BEHAVIORS)


def _coerce_rounding(value: Any, name: str) -> str:
    """Valida que ``rounding`` sea ``str`` (el nombre lo valida el motor).

    El nombre del modo de redondeo se resuelve internamente con
    ``get_rounding_mode`` al computar; aqui solo se exige el tipo.

    Args:
        value: Valor recibido.
        name: Nombre del campo (para el mensaje de error).

    Returns:
        El ``str`` de redondeo.

    Raises:
        InvalidParametersError: Si ``value`` no es ``str``.
    """
    if not isinstance(value, str):
        raise InvalidParametersError(
            f"{name} debe ser un str (nombre de modo de redondeo de decimal), "
            f"recibido: {value!r}"
        ) from None
    return value


def _validate_keys(
    mapping: dict[str, Any],
    required: frozenset[str],
    allowed: frozenset[str],
    label: str,
) -> None:
    """Valida las claves de un dict antes de construir una dataclass.

    Args:
        mapping: Dict plano recibido.
        required: Claves obligatorias que deben estar presentes.
        allowed: Conjunto total de claves aceptadas.
        label: Referencia del dict (p.ej. ``extra_payments[2]``).

    Raises:
        InvalidParametersError: Si hay claves desconocidas o faltan
            obligatorias.
    """
    unknown = set(mapping) - allowed
    if unknown:
        raise InvalidParametersError(
            f"{label} tiene claves desconocidas: {sorted(unknown)}; "
            f"claves validas: {sorted(allowed)}"
        ) from None
    missing = required - set(mapping)
    if missing:
        raise InvalidParametersError(f"{label} requiere las claves: {sorted(missing)}") from None


def _coerce_item_list(
    value: Any,
    name: str,
    coerce_item: Callable[[Any, str], Any],
) -> list[Any] | None:
    """Convierte una lista de items (dataclass o dict) de un campo opcional.

    Args:
        value: Valor recibido (``None`` o lista/tupla de items).
        name: Nombre del campo (para el mensaje de error).
        coerce_item: Conversor aplicado a cada item.

    Returns:
        Lista convertida, o ``None``.
    """
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise InvalidParametersError(f"{name} debe ser una lista, recibido: {value!r}") from None
    return [coerce_item(item, f"{name}[{index}]") for index, item in enumerate(value)]


#: Claves del dict de ``ExtraPayment`` / ``CustomPayment`` (ambas son
#: pares periodo-monto).
_PERIOD_AMOUNT_KEYS: frozenset[str] = frozenset({"period", "amount"})


def _coerce_period_amount(item: Any, label: str, cls: type[Any]) -> Any:
    """Convierte un dict periodo-monto a ``ExtraPayment`` o ``CustomPayment``.

    Args:
        item: Valor recibido (dataclass ya tipada o dict plano).
        label: Referencia del item (p.ej. ``extra_payments[0]``).
        cls: Dataclass de destino (``ExtraPayment`` o ``CustomPayment``).

    Returns:
        La dataclass construida.

    Raises:
        InvalidParametersError: Si el dict tiene claves invalidas o los
            valores no se pueden convertir.
    """
    if isinstance(item, cls):
        return item
    if not isinstance(item, dict):
        raise InvalidParametersError(
            f"{label} debe ser {cls.__name__} o dict, recibido: {item!r}"
        ) from None
    _validate_keys(item, _PERIOD_AMOUNT_KEYS, _PERIOD_AMOUNT_KEYS, label)
    return cls(
        period=_coerce_periods(item["period"], f"{label}.period"),
        amount=_coerce_amount(item["amount"], f"{label}.amount"),
    )


def _coerce_extra_payments(value: Any, name: str) -> list[ExtraPayment] | None:
    """Convierte el campo ``extra_payments`` (ExtraPayment o dict)."""
    return _coerce_item_list(value, name, _coerce_extra_payment)


def _coerce_extra_payment(item: Any, label: str) -> ExtraPayment:
    """Convierte un item de ``extra_payments`` a :class:`ExtraPayment`."""
    return _coerce_period_amount(item, label, ExtraPayment)


def _coerce_custom_payments(value: Any, name: str) -> list[CustomPayment] | None:
    """Convierte el campo ``custom_payments`` (CustomPayment o dict)."""
    return _coerce_item_list(value, name, _coerce_custom_payment)


def _coerce_custom_payment(item: Any, label: str) -> CustomPayment:
    """Convierte un item de ``custom_payments`` a :class:`CustomPayment`."""
    return _coerce_period_amount(item, label, CustomPayment)


#: Claves del dict de ``RateChange`` (``period_to`` opcional).
_RATE_CHANGE_KEYS: frozenset[str] = frozenset({"period_from", "period_to", "annual_rate"})

#: Claves obligatorias de un dict de ``RateChange``.
_RATE_CHANGE_REQUIRED: frozenset[str] = frozenset({"period_from", "annual_rate"})


def _coerce_rate_schedule(value: Any, name: str) -> list[RateChange] | None:
    """Convierte el campo ``rate_schedule`` (RateChange o dict)."""
    return _coerce_item_list(value, name, _coerce_rate_change)


def _coerce_rate_change(item: Any, label: str) -> RateChange:
    """Convierte un item de ``rate_schedule`` a :class:`RateChange`.

    Args:
        item: Valor recibido (``RateChange`` o dict plano).
        label: Referencia del item (p.ej. ``rate_schedule[2]``).

    Returns:
        La dataclass construida.

    Raises:
        InvalidParametersError: Si el dict tiene claves invalidas o los
            valores no se pueden convertir.
    """
    if isinstance(item, RateChange):
        return item
    if not isinstance(item, dict):
        raise InvalidParametersError(
            f"{label} debe ser RateChange o dict, recibido: {item!r}"
        ) from None
    _validate_keys(item, _RATE_CHANGE_REQUIRED, _RATE_CHANGE_KEYS, label)
    period_to = (
        None
        if item.get("period_to") is None
        else _coerce_periods(item["period_to"], f"{label}.period_to")
    )
    return RateChange(
        period_from=_coerce_periods(item["period_from"], f"{label}.period_from"),
        period_to=period_to,
        annual_rate=_coerce_amount(item["annual_rate"], f"{label}.annual_rate"),
    )


#: Claves del dict de ``Fee`` (``name`` obligatorio; el resto opcional).
_FEE_KEYS: frozenset[str] = frozenset({"name", "amount", "rate", "periodicity"})

#: Clave obligatoria de un dict de ``Fee``.
_FEE_REQUIRED: frozenset[str] = frozenset({"name"})

#: Periodicidades de cobro validas (Literal de ``models.FeePeriodicity``).
_FEE_PERIODICITIES: frozenset[str] = frozenset(
    {"monthly", "biweekly", "weekly", "annual", "one_time"}
)


def _coerce_fees(value: Any, name: str) -> list[Fee] | None:
    """Convierte el campo ``fees`` (Fee o dict)."""
    return _coerce_item_list(value, name, _coerce_fee)


def _coerce_fee(item: Any, label: str) -> Fee:
    """Convierte un item de ``fees`` a :class:`Fee`.

    Args:
        item: Valor recibido (``Fee`` o dict plano).
        label: Referencia del item (p.ej. ``fees[0]``).

    Returns:
        La dataclass construida.

    Raises:
        InvalidParametersError: Si el dict tiene claves invalidas o los
            valores no se pueden convertir.
    """
    if isinstance(item, Fee):
        return item
    if not isinstance(item, dict):
        raise InvalidParametersError(f"{label} debe ser Fee o dict, recibido: {item!r}") from None
    _validate_keys(item, _FEE_REQUIRED, _FEE_KEYS, label)
    amount = (
        None if item.get("amount") is None else _coerce_amount(item["amount"], f"{label}.amount")
    )
    rate = None if item.get("rate") is None else _coerce_amount(item["rate"], f"{label}.rate")
    periodicity = _coerce_choice(
        item.get("periodicity", "monthly"), f"{label}.periodicity", _FEE_PERIODICITIES
    )
    return Fee(name=item["name"], amount=amount, rate=rate, periodicity=periodicity)


def _coerce_inflation_index(value: Any, name: str) -> list[Decimal] | None:
    """Convierte el campo ``inflation_index`` (lista de montos a ``Decimal``).

    Args:
        value: Valor recibido (``None`` o lista/tupla de montos).
        name: Nombre del campo (para el mensaje de error).

    Returns:
        Lista de ``Decimal``, o ``None``.

    Raises:
        InvalidParametersError: Si ``value`` no es una lista de montos
            validos (se rechaza ``float``).
    """
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise InvalidParametersError(
            f"{name} debe ser una lista de montos, recibido: {value!r}"
        ) from None
    return [_coerce_amount(item, f"{name}[{index}]") for index, item in enumerate(value)]


def _coerce_mode(mode: AmortizationMode | str) -> AmortizationMode:
    """Resuelve la modalidad pedida a su miembro de :class:`AmortizationMode`.

    Acepta el miembro del enum o su nombre como ``str`` (el valor del enum
    es identico al nombre, p.ej. ``"FRENCH_FIXED_PAYMENT"``).

    Args:
        mode: Modalidad como enum o ``str``.

    Returns:
        El miembro del enum.

    Raises:
        InvalidParametersError: Si ``mode`` no es un enum ni un nombre de
            modalidad conocido.
    """
    if isinstance(mode, AmortizationMode):
        return mode
    if not isinstance(mode, str):
        raise InvalidParametersError(
            f"mode debe ser AmortizationMode o str, recibido: {mode!r} "
            f"de tipo {type(mode).__name__}"
        ) from None
    try:
        return AmortizationMode(mode)
    except ValueError:
        raise InvalidParametersError(
            f"modalidad desconocida: {mode!r}; modalidades disponibles: "
            f"{sorted(member.value for member in AmortizationMode)}"
        ) from None


# --------------------------------------------------------------------------- #
# Construccion de la solicitud desde kwargs
# --------------------------------------------------------------------------- #

#: Valores por defecto aplicados por el orquestador cuando el llamador
#: omite el campo (coinciden con los del modelo; se explicitan aqui para
#: que ``periodicity`` —que no tiene default en el modelo— exista siempre).
_DEFAULTS: dict[str, Any] = {
    "periodicity": "monthly",
    "rounding": "ROUND_HALF_UP",
}

#: Campos obligatorios de la solicitud (sin default en el modelo).
_REQUIRED_FIELDS: frozenset[str] = frozenset(
    field_.name
    for field_ in dataclasses.fields(AmortizationRequest)
    if field_.default is dataclasses.MISSING and field_.default_factory is dataclasses.MISSING
)

#: Conversores por campo de ``AmortizationRequest`` (kwargs -> tipo del modelo).
_CONVERTERS: dict[str, Callable[[Any, str], Any]] = {
    "principal": _coerce_amount,
    "annual_rate": _coerce_required_rate,
    "periods": _coerce_periods,
    "periodicity": _coerce_periodicity,
    "start_date": _coerce_date,
    "rounding": _coerce_rounding,
    "down_payment": _coerce_rate,
    "extra_payments": _coerce_extra_payments,
    "rate_schedule": _coerce_rate_schedule,
    "fees": _coerce_fees,
    "grace_periods": _coerce_optional_periods,
    "inflation_index": _coerce_inflation_index,
    "extra_payment_behavior": _coerce_extra_payment_behavior,
    "grace_period_behavior": _coerce_grace_period_behavior,
    "custom_payments": _coerce_custom_payments,
}


def _build_request(kwargs: dict[str, Any]) -> AmortizationRequest:
    """Construye una solicitud a partir de campos sueltos ya convertidos.

    Solo convierte los tipos (nunca valida las invariantes del credito:
    eso lo hace ``AmortizationRequest.__post_init__`` y la estrategia).

    Args:
        kwargs: Campos de la solicitud en alto nivel.

    Returns:
        La solicitud construida.

    Raises:
        InvalidParametersError: Si hay campos desconocidos, valores no
            convertibles, o faltan campos obligatorios del credito.
    """
    converted: dict[str, Any] = {}
    for key, value in kwargs.items():
        converter = _CONVERTERS.get(key)
        if converter is None:
            raise InvalidParametersError(
                f"campo desconocido: {key!r}; campos validos: {sorted(_CONVERTERS)}"
            ) from None
        converted[key] = converter(value, key)
    for key, default in _DEFAULTS.items():
        converted.setdefault(key, default)
    try:
        return AmortizationRequest(**converted)
    except TypeError as exc:
        # Un TypeError del constructor es un error de programacion (claves
        # desconocidas o obligatorias ausentes), no parte de la jerarquia de
        # errores del modelo; se traduce a InvalidParametersError con un
        # mensaje accionable.
        missing = sorted(_REQUIRED_FIELDS - set(converted))
        if missing:
            raise InvalidParametersError(
                f"faltan campos obligatorios del credito: {', '.join(missing)}"
            ) from None
        raise InvalidParametersError(  # pragma: no cover -- inalcanzable: _CONVERTERS
            # rechaza claves desconocidas antes del constructor y _REQUIRED_FIELDS cubre
            # las obligatorias; el unico TypeError posible es una obligatoria ausente,
            # manejado arriba (una dataclass no valida tipos en la construccion).
            f"no se pudo construir la solicitud con los campos recibidos: {exc}"
        ) from None


# --------------------------------------------------------------------------- #
# API publica
# --------------------------------------------------------------------------- #


def simulate(
    mode: AmortizationMode | str,
    request: AmortizationRequest | None = None,
    **kwargs: Any,
) -> AmortizationResult:
    """Orquesta un calculo de amortizacion de extremo a extremo (spec §3.2).

    Flujo: resolver ``mode`` -> convertir ``**kwargs`` -> construir la
    :class:`AmortizationRequest` -> resolver la estrategia con
    :func:`financial_engine.strategies.get_strategy` -> ``compute`` ->
    devolver el :class:`AmortizationResult` inmutable.

    **Semantica request XOR kwargs**: la solicitud se recibe de dos formas
    mutuamente excluyentes:

    - ``request`` preconstruido (se usa tal cual; ``**kwargs`` queda
      prohibido) — ``mode`` sigue siendo obligatorio porque el modelo no
      lleva campo ``mode``.
    - Campos sueltos en ``**kwargs``, con conversion de tipos amigable
      (montos/tasas como ``str`` o ``Decimal`` — nunca ``float`` —, fechas
      ISO como ``str``, listas de dataclasses o dicts planos, etc.).

    Si no se pasa ``request`` ni ``kwargs`` se construye la solicitud con
    los valores por defecto de los campos opcionales; la validacion de los
    campos obligatorios y de las invariantes la hace el propio modelo, que
    aqui se propaga intacta (``NegativePrincipalError``,
    ``InvalidParametersError``, ``RateOutOfRangeError``,
    ``ScheduleMismatchError``).

    Args:
        mode: Modalidad de credito, como miembro de :class:`AmortizationMode`
            o su nombre como ``str`` (p.ej. ``"FRENCH_FIXED_PAYMENT"``).
        request: Solicitud ya construida; alternativa excluyente a
            ``**kwargs``.
        **kwargs: Campos de :class:`AmortizationRequest` en alto nivel
            (``principal``, ``annual_rate``, ``periods``, ``periodicity``,
            ``start_date``, ``rounding``, ``down_payment``,
            ``extra_payments``, ``rate_schedule``, ``fees``,
            ``grace_periods``, ``inflation_index``,
            ``extra_payment_behavior``, ``grace_period_behavior`` y
            ``custom_payments``).

    Returns:
        Resultado inmutable con ``schedule``, ``summary`` y ``metadata``.

    Raises:
        InvalidParametersError: Si ``mode`` es desconocido, se pasan
            ``request`` y ``kwargs`` a la vez, un valor no es convertible a
            su tipo (p.ej. ``float`` en un monto, ``None`` en
            ``annual_rate`` — campo obligatorio —, fecha ISO invalida,
            campo desconocido) o la solicitud no cumple las invariantes.
        NegativePrincipalError: Si el principal es negativo (propagada del
            modelo).
        RateOutOfRangeError: Si la tasa anual esta fuera de ``[0, 1]``
            (propagada de la estrategia).
        ScheduleMismatchError: Si el calendario no cuadra (propagada de la
            estrategia).

    Example:
        Quickstart de la spec §2 (convertido a doctest):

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
        >>> result.schedule[0].principal_component
        Decimal('1118.39')
        >>> result.schedule[0].interest_component
        Decimal('300.00')
        >>> result.schedule[0].balance
        Decimal('13881.61')
        >>> len(result.schedule)
        12
    """
    if request is not None and kwargs:
        raise InvalidParametersError(
            "se recibieron `request` y campos sueltos a la vez; pasa una "
            "solicitud preconstruida O campos en **kwargs, no ambos"
        ) from None
    resolved_mode = _coerce_mode(mode)
    resolved_request = request if request is not None else _build_request(kwargs)
    return get_strategy(resolved_mode).compute(resolved_request)
