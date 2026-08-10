# financial-engine

Motor **puro y stateless** de tablas de amortización en Python: 13 modalidades
de crédito con precisión `decimal.Decimal` exacta, API mínima (`simulate()`),
sin dependencias fuera de la librería estándar y resultados serializables
(`to_dict()` / `to_json()`).

## Instalación

Requiere **Python >= 3.10** y no tiene dependencias duras (solo librería
estándar; el extra `pydantic` es opcional).

```bash
pip install financial-engine
```

Para desarrollo (instalación editable dentro del proyecto):

```bash
pip install -e .
```

## Quickstart

```python
from financial_engine import simulate, AmortizationMode

result = simulate(
    mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
    principal="15000.00",
    annual_rate="0.24",
    periods=12,
    start_date="2026-08-09",
)
print(result.summary.total_interest)
for row in result.schedule:
    print(row.period, row.payment, row.principal_component, row.interest_component, row.balance)
```

Salida (interés total del crédito francés 15 000 a 24 % anual en 12 meses):

```
2020.68

1 1418.39 1118.39 300.00 13881.61
2 1418.39 1140.76 277.63 12740.85
3 1418.39 1163.57 254.82 11577.28
4 1418.39 1186.84 231.55 10390.44
5 1418.39 1210.58 207.81 9179.86
6 1418.39 1234.79 183.60 7945.07
7 1418.39 1259.49 158.90 6685.58
8 1418.39 1284.68 133.71 5400.90
9 1418.39 1310.37 108.02 4090.53
10 1418.39 1336.58 81.81 2753.95
11 1418.39 1363.31 55.08 1390.64
12 1418.39 1390.64 27.75 0.00
```

## Las 13 modalidades

Cada modalidad corresponde a un miembro del enum `AmortizationMode` y se
implementa como una estrategia del patrón Strategy.

| Modalidad (`AmortizationMode`) | Sistema | Descripción |
| --- | --- | --- |
| `SIMPLE_INTEREST` | Interés simple | Interés simple sobre saldo insoluto, sin capitalización. |
| `COMPOUND_INTEREST` | Interés compuesto | Interés compuesto con capitalización periódica configurable (mensual, quincenal o anual). |
| `FRENCH_FIXED_PAYMENT` | Sistema francés | Cuota fija, amortización creciente, interés decreciente. |
| `GERMAN_CONSTANT_AMORTIZATION` | Sistema alemán | Amortización de capital constante, cuota decreciente. |
| `AMERICAN_BULLET` | Sistema americano | Solo interés en cada periodo, capital al vencimiento. |
| `DOWN_PAYMENT_ADJUSTED` | Con enganche/anticipo | Igual que francés/alemán pero descontando un enganche inicial del principal. |
| `EXTRA_PAYMENTS` | Pagos extraordinarios | Abonos a capital con dos submodalidades: reducir plazo o reducir cuota. |
| `ZERO_INTEREST` | Sin intereses | Tasa 0 %, divide el principal entre el número de periodos. |
| `VARIABLE_RATE` | Tasa variable | Acepta un calendario de tasas distintas por periodo o rango de periodos. |
| `CUSTOM_SCHEDULE` | Pagos personalizados | El usuario define manualmente el monto de cada pago. |
| `GRACE_PERIOD_DEFERRED` | Periodo de gracia | N periodos iniciales sin pago de capital (solo interés, o totalmente diferido con capitalización). |
| `FEES_AND_INSURANCE` | Con cargos/seguro | Igual que francés/alemán sumando cargos periódicos fijos o porcentuales a cada cuota. |
| `INDEXED_INFLATION` | Indexado a inflación | Ajusta el saldo o la cuota periodo a periodo según un índice externo (UDI, INPC, etc.). |

## Ejemplos por modalidad

Todos los ejemplos usan la API pública `simulate()` con los mismos datos de
partida (`start_date="2026-08-09"`) y están verificados contra la librería.

### 1. `SIMPLE_INTEREST` — interés simple

```python
r = simulate(
    mode=AmortizationMode.SIMPLE_INTEREST,
    principal="1200.00", annual_rate="0.12", periods=12,
    start_date="2026-08-09",
)
print(r.summary.total_interest)          # 78.00
print(r.summary.total_paid)              # 1278.00
print(r.schedule[0].interest_component)  # 12.00 (decrece hasta 1.00)
```

### 2. `COMPOUND_INTEREST` — interés compuesto (zero-coupon)

```python
r = simulate(
    mode=AmortizationMode.COMPOUND_INTEREST,
    principal="1000.00", annual_rate="0.12", periods=12,
    start_date="2026-08-09",
)
print(r.summary.total_interest)  # 126.84
print(r.schedule[-1].payment)    # 1126.84 (capital + interés al vencimiento)
```

### 3. `FRENCH_FIXED_PAYMENT` — sistema francés

```python
r = simulate(
    mode=AmortizationMode.FRENCH_FIXED_PAYMENT,
    principal="15000.00", annual_rate="0.24", periods=12,
    start_date="2026-08-09",
)
print(r.schedule[0].payment)     # 1418.39 (cuota fija)
print(r.summary.total_interest)  # 2020.68
print(r.summary.total_paid)      # 17020.68
```

### 4. `GERMAN_CONSTANT_AMORTIZATION` — sistema alemán

```python
r = simulate(
    mode=AmortizationMode.GERMAN_CONSTANT_AMORTIZATION,
    principal="15000.00", annual_rate="0.24", periods=12,
    start_date="2026-08-09",
)
print(r.schedule[0].interest_component)   # 300.00 (decrece linealmente)
print(r.schedule[-1].interest_component)  # 25.00
print(r.summary.total_interest)           # 1950.00
print(r.summary.total_paid)               # 16950.00
```

### 5. `AMERICAN_BULLET` — sistema americano

```python
r = simulate(
    mode=AmortizationMode.AMERICAN_BULLET,
    principal="10000.00", annual_rate="0.12", periods=12,
    start_date="2026-08-09",
)
print(r.schedule[0].payment)    # 100.00 (solo interés)
print(r.schedule[-1].payment)   # 10100.00 (capital + interés final)
print(r.summary.total_interest) # 1200.00
print(r.summary.total_paid)     # 11200.00
```

### 6. `DOWN_PAYMENT_ADJUSTED` — con enganche

El enganche se paga fuera de la tabla; el motor amortiza con sistema francés
el capital efectivo `principal - down_payment`.

```python
r = simulate(
    mode=AmortizationMode.DOWN_PAYMENT_ADJUSTED,
    principal="15000.00", annual_rate="0.24", periods=12,
    down_payment="3000.00", start_date="2026-08-09",
)
print(r.schedule[0].principal_component)   # 894.72
print(r.schedule[0].balance)               # 11105.28
print(r.summary.total_interest)            # 1616.64
print(sum(x.principal_component for x in r.schedule))  # 12000.00 (cuadre exacto)
```

### 7. `EXTRA_PAYMENTS` — pagos extraordinarios

Dos submodalidades vía `extra_payment_behavior`. Abono de 2 000 en el
periodo 6 sobre el crédito francés de 15 000:

```python
r = simulate(
    mode=AmortizationMode.EXTRA_PAYMENTS,
    principal="15000.00", annual_rate="0.24", periods=12,
    extra_payments=[{"period": 6, "amount": "2000.00"}],
    extra_payment_behavior="reduce_term",   # misma cuota, plazo más corto
    start_date="2026-08-09",
)
print(r.schedule[5].extra_payment)   # 2000.00
print(r.schedule[5].balance)         # 5945.07
print(r.summary.periods_count)       # 11 (el plazo se acortó)
print(r.summary.total_interest)      # 1784.76
```

Y con `reduce_payment` (mismo plazo, cuota menor):

```python
r = simulate(
    mode=AmortizationMode.EXTRA_PAYMENTS,
    principal="15000.00", annual_rate="0.24", periods=12,
    extra_payments=[{"period": 6, "amount": "2000.00"}],
    extra_payment_behavior="reduce_payment",
    start_date="2026-08-09",
)
print(r.schedule[0].principal_component)  # 950.46
print(r.summary.total_interest)           # 2005.54
print(r.summary.total_paid)               # 17005.54
```

### 8. `ZERO_INTEREST` — sin intereses

La tasa anual debe ser exactamente `0.00`; cada cuota es `principal / n`.

```python
r = simulate(
    mode=AmortizationMode.ZERO_INTEREST,
    principal="6000.00", annual_rate="0.00", periods=12,
    start_date="2026-08-09",
)
print(r.schedule[0].payment)      # 500.00
print(r.summary.total_interest)   # 0.00
print(r.summary.total_paid)       # 6000.00
```

### 9. `VARIABLE_RATE` — tasa variable

Base de amortización constante; `rate_schedule` cambia la tasa del periodo 7
en adelante al 30 % anual (la tasa vigente se expone en
`row.extra_data["annual_rate"]`):

```python
r = simulate(
    mode=AmortizationMode.VARIABLE_RATE,
    principal="15000.00", annual_rate="0.24", periods=12,
    rate_schedule=[{"period_from": 7, "period_to": None, "annual_rate": "0.30"}],
    start_date="2026-08-09",
)
print(r.schedule[0].interest_component)    # 300.00 (24 % anual)
print(r.schedule[6].interest_component)    # 187.50 (30 % anual)
print(r.summary.total_interest)            # 2081.25
print(r.summary.total_paid)                # 17081.25
```

### 10. `CUSTOM_SCHEDULE` — pagos personalizados

El usuario define el monto de cada pago (`custom_payments`); el motor
distribuye cada pago entre interés y capital. Solo se emiten filas para los
periodos pagados.

```python
r = simulate(
    mode=AmortizationMode.CUSTOM_SCHEDULE,
    principal="10000.00", annual_rate="0.12", periods=12,
    custom_payments=[
        {"period": 1, "amount": "1100.00"},
        {"period": 6, "amount": "2100.00"},
        {"period": 12, "amount": "7000.00"},
    ],
    start_date="2026-08-09",
)
print(r.schedule[0].principal_component)  # 1000.00
print(r.schedule[-1].payment)             # 7059.90 (última fila cuadrada)
print(r.summary.total_interest)           # 259.90
print(r.summary.total_paid)               # 10259.90
```

### 11. `GRACE_PERIOD_DEFERRED` — periodo de gracia

Submodalidad `interest_only` (se paga solo interés durante la gracia):

```python
r = simulate(
    mode=AmortizationMode.GRACE_PERIOD_DEFERRED,
    principal="15000.00", annual_rate="0.24", periods=12,
    grace_periods=3, grace_period_behavior="interest_only",
    start_date="2026-08-09",
)
print(r.schedule[0].interest_component)  # 300.00
print(r.summary.total_interest)          # 2439.57
print(r.summary.total_paid)              # 17439.57
```

Submodalidad `deferred` (sin pagos, el interés se capitaliza en el saldo):

```python
r = simulate(
    mode=AmortizationMode.GRACE_PERIOD_DEFERRED,
    principal="15000.00", annual_rate="0.24", periods=12,
    grace_periods=3, grace_period_behavior="deferred",
    start_date="2026-08-09",
)
print(r.metadata["principal_effective"])     # 15918.12 (saldo capitalizado)
print(r.metadata["capitalized_interest"])    # 918.12
print(r.summary.total_interest)              # 2551.98
print(r.summary.total_paid)                  # 17551.98
```

### 12. `FEES_AND_INSURANCE` — con cargos/seguro

Base francesa más un cargo porcentual sobre saldo (`seguro`, 2 % anual,
cobrado mensualmente) en `fees_component`:

```python
r = simulate(
    mode=AmortizationMode.FEES_AND_INSURANCE,
    principal="15000.00", annual_rate="0.24", periods=12,
    fees=[{"name": "seguro", "rate": "0.02"}],
    start_date="2026-08-09",
)
print(r.schedule[0].fees_component)   # 25.00 (decrece con el saldo)
print(r.schedule[-1].fees_component)  # 2.32
print(r.summary.total_fees)           # 168.40
print(r.summary.total_paid)           # 17189.08
```

### 13. `INDEXED_INFLATION` — indexado a inflación

El saldo se ajusta por el factor compuesto del índice (un factor por
periodo) y el capital efectivo se amortiza en sistema francés:

```python
r = simulate(
    mode=AmortizationMode.INDEXED_INFLATION,
    principal="1000.00", annual_rate="0.12", periods=12,
    inflation_index=["1.004"] * 12,
    start_date="2026-08-09",
)
print(r.metadata["principal_effective"])  # 1049.07
print(r.summary.total_interest)           # 69.45
print(r.summary.total_paid)               # 1118.52
```

## Principios de diseño

- **Precisión decimal exacta**: todo monto y tasa se calcula con
  `decimal.Decimal`, nunca `float`. El redondeo es explícito y configurable
  (`rounding="ROUND_HALF_UP"` por defecto) y el cuadre de capital está
  garantizado: `sum(principal_component) == principal` y saldo final en
  `0.00`.
- **Sin estado (stateless)**: funciones puras y `dataclasses(frozen=True)`
  para entradas y salidas. Cada cálculo recibe todo como parámetro y
  devuelve un resultado inmutable; no hay persistencia ni efectos
  secundarios.
- **Determinista**: las fechas siempre llegan como parámetro
  (`date` o `str` ISO), nunca `datetime.now()` implícito. Misma entrada,
  mismo resultado exacto.
- **Inmutabilidad matemática**: una vez publicada, una modalidad no se
  modifica. Si hay que cambiar una fórmula se crea una nueva modalidad
  (p.ej. `..._V2`), nunca se altera la existente.
- **Schema de salida fijo**: `AmortizationResult` y `PaymentRow` exponen
  siempre los mismos campos en las 13 modalidades; los montos no aplicables
  se emiten como `0.00` y los datos específicos de modalidad viajan en
  `extra_data` / `metadata`.
- **Extensible**: cada modalidad es una estrategia de la interfaz
  `AmortizationStrategy`; añadir la modalidad 14 no rompe nada existente.
- **Serializable**: `to_dict()` y `to_json()` en todos los resultados, sin
  dependencias externas (los `Decimal` se serializan como `str` para un
  roundtrip JSON exacto; las fechas como ISO 8601).
- **Errores propios**: jerarquía `FinancialEngineError` con subclases
  accionables; validación agresiva, nunca `assert`.

## API pública

### `simulate(mode, request=None, **kwargs) -> AmortizationResult`

Única función de entrada de la librería. Resuelve la modalidad, construye la
`AmortizationRequest`, ejecuta la estrategia y devuelve el resultado
inmutable.

- **Semántica request XOR kwargs**: se pasa un `AmortizationRequest`
  preconstruido **o** campos sueltos en `**kwargs`, nunca ambos (pasa ambos
  lanza `InvalidParametersError`). `mode` es obligatorio en ambos casos.
- **Conversión de tipos amigable** en `**kwargs`: montos y tasas como
  `str`/`int`/`Decimal` (el `float` se rechaza explícitamente); fechas ISO
  como `str`; listas de `ExtraPayment`/`RateChange`/`Fee`/`CustomPayment`
  como dataclasses o dicts planos; `annual_rate` es obligatorio.
- Los campos opcionales con valor por defecto son `periodicity="monthly"` y
  `rounding="ROUND_HALF_UP"`.

### `AmortizationMode`

Enum con los 13 miembros listados en la tabla anterior. También acepta el
nombre como `str` (el valor del enum es idéntico al nombre, p.ej.
`"FRENCH_FIXED_PAYMENT"`).

### `AmortizationRequest`

Dataclass `frozen=True` con los campos de entrada (los opcionales son
`None` cuando no aplican):

- `principal: Decimal` — monto del crédito (obligatorio, no negativo).
- `annual_rate: Decimal` — tasa anual como fracción, p.ej. `0.24` = 24 %
  (obligatorio en todas las modalidades; `ZERO_INTEREST` exige `0.00`).
- `periods: int` — número de periodos (>= 1).
- `periodicity: Literal["monthly","biweekly","weekly","annual"]`.
- `start_date: date` — base del calendario (el periodo 1 cae en
  `start_date + un periodo`).
- `rounding: str = "ROUND_HALF_UP"` — modo de redondeo de `decimal`.
- `down_payment: Decimal | None` — enganche descontado del principal.
- `extra_payments: list[ExtraPayment] | None` — abonos a capital.
- `rate_schedule: list[RateChange] | None` — cambios de tasa por rango.
- `fees: list[Fee] | None` — cargos fijos o porcentuales.
- `grace_periods: int | None` — periodos iniciales con diferimiento.
- `inflation_index: list[Decimal] | None` — factores de ajuste por periodo.
- `extra_payment_behavior: Literal["reduce_term","reduce_payment"] =
  "reduce_term"`.
- `grace_period_behavior: Literal["deferred","interest_only"] =
  "deferred"`.
- `custom_payments: list[CustomPayment] | None` — pagos manuales por
  periodo.

Dataclasses auxiliares (todas `frozen=True`): `ExtraPayment(period,
amount)`, `RateChange(period_from, period_to, annual_rate)`, `Fee(name,
amount=None, rate=None, periodicity="monthly")` y `CustomPayment(period,
amount)`.

### Resultado: `AmortizationResult`

- `mode: AmortizationMode` — modalidad aplicada.
- `schedule: list[PaymentRow]` — calendario de pagos.
- `summary: AmortizationSummary` — totales agregados.
- `metadata: dict` — parámetros originales del cálculo (trazabilidad) y
  datos de contexto de la modalidad.
- `to_dict() -> dict` y `to_json() -> str`.

`PaymentRow` (schema fijo): `period`, `date`, `payment`,
`principal_component`, `interest_component`, `fees_component`, `balance`,
`extra_payment` y `extra_data` (dict opcional con datos específicos de la
modalidad, p.ej. `index_factor`, `capitalized_interest`).

`AmortizationSummary`: `total_paid`, `total_interest`, `total_fees`,
`effective_rate` (tasa periódica) y `periods_count`; con `to_dict()` /
`to_json()`.

### Excepciones

Jerarquía propia que hereda de `FinancialEngineError`:

- `InvalidParametersError` — parámetros que violan el contrato de entrada
  (periodos < 1, calendarios inconsistentes, `request` + `kwargs` a la vez,
  `float` en un monto, `annual_rate=None`, etc.).
- `NegativePrincipalError` — principal negativo.
- `RateOutOfRangeError` — tasa anual fuera de `[0, 1]` (inclusive).
- `ScheduleMismatchError` — el calendario no cuadra con la solicitud.

Captura la raíz `except FinancialEngineError` o la subclase concreta según
lo que necesites.

## Desarrollo

Clonar el repo, crear el venv e instalar en modo editable:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/pip install -r requirements-dev.txt
```

Ejecutar la suite completa con cobertura (objetivo >= 90 %):

```bash
.venv/bin/pytest --cov=financial_engine --cov-report=term-missing
```

Lint y formato:

```bash
.venv/bin/ruff check .
.venv/bin/black --check .
```

Los docstrings del API público incluyen ejemplos verificables; se pueden
ejecutar con doctest:

```bash
.venv/bin/python -m doctest src/financial_engine -v
```

## Licencia

MIT — ver [LICENSE](LICENSE).
