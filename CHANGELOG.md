# Changelog

Todos los cambios notables de `amortizacion-engine` se documentan en este
archivo. El formato sigue [Keep a Changelog](https://keepachangelog.com/es/1.1.0/)
y el versionado [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-08-10

Primera versión publicable del motor financiero: paquete Python puro y
stateless que genera tablas de amortización bajo 13 modalidades de crédito
con precisión decimal exacta.

### Added

- Paquete `amortizacion-engine` 0.1.0 con estructura `src layout` y metadata
  PEP 621 (`pyproject.toml`, backend `hatchling`), Python >= 3.10 y cero
  dependencias duras (extra opcional `pydantic`).
- Motor `simulate()` como API pública única: semántica *request XOR kwargs*,
  conversión de tipos amigable (`str`/`Decimal`, fechas ISO, listas de
  dataclasses o dicts planos) y rechazo explícito de `float` en montos y
  tasas.
- 13 modalidades de amortización implementadas con el patrón Strategy
  (`AmortizationStrategy` + registro `STRATEGY_REGISTRY`):
  `SIMPLE_INTEREST`, `COMPOUND_INTEREST`, `FRENCH_FIXED_PAYMENT`,
  `GERMAN_CONSTANT_AMORTIZATION`, `AMERICAN_BULLET`, `DOWN_PAYMENT_ADJUSTED`,
  `EXTRA_PAYMENTS` (submodalidades `reduce_term`/`reduce_payment`),
  `ZERO_INTEREST`, `VARIABLE_RATE`, `CUSTOM_SCHEDULE`,
  `GRACE_PERIOD_DEFERRED` (submodalidades `interest_only`/`deferred`),
  `FEES_AND_INSURANCE` e `INDEXED_INFLATION`.
- Modelos de datos inmutables (`@dataclass(frozen=True)`):
  `AmortizationRequest`, `AmortizationResult`, `AmortizationSummary`,
  `PaymentRow` (schema de salida fijo para las 13 modalidades), y las
  dataclasses auxiliares `ExtraPayment`, `RateChange`, `Fee` y
  `CustomPayment`.
- Precisión decimal exacta: todo monto y tasa se calcula con
  `decimal.Decimal`, redondeo explícito `ROUND_HALF_UP` (configurable) y
  cuadre garantizado de capital (`reconcile_last_payment`:
  `sum(principal_component) == principal` y saldo final en cero).
- Jerarquía propia de excepciones: `FinancialEngineError` como base y las
  subclases `InvalidParametersError`, `NegativePrincipalError`,
  `RateOutOfRangeError` y `ScheduleMismatchError`.
- Serialización sin dependencias externas: `to_dict()` y `to_json()` en
  `AmortizationResult`, `AmortizationSummary` y `PaymentRow` (Decimal como
  `str` para roundtrip JSON exacto, fechas como ISO 8601) y `metadata` con
  los parámetros originales del cálculo para trazabilidad.
- Suite de 415 tests con `pytest` y cobertura del 100% (casos numéricos
  validados a mano por modalidad, edge cases y test de cuadre de capital).
- Documentación: `README.md` (instalación, quickstart, tabla y ejemplos de
  las 13 modalidades, API pública), `CHANGELOG.md`, docstring de módulo en
  `__init__.py` y docstrings estilo Google/NumPy con ejemplos verificables
  por doctest en todo el API público.
- Licencia MIT (`LICENSE`).

[0.1.0]: https://github.com/jesusmrv81/amortizacion-engine/releases/tag/v0.1.0
