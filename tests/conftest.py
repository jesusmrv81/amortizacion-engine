"""Fixtures compartidas de la suite de tests.

Provee un factory de :class:`AmortizationRequest` con parametros por
defecto (principal 15 000, 24 % anual, 12 meses) que cada test puede
sobrescribir por keyword.
"""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from financial_engine.models import AmortizationRequest


@pytest.fixture
def make_request() -> Any:
    """Devuelve un factory de solicitudes con parametros por defecto."""

    def _make(**overrides: Any) -> AmortizationRequest:
        params: dict[str, Any] = dict(
            principal=Decimal("15000.00"),
            annual_rate=Decimal("0.24"),
            periods=12,
            periodicity="monthly",
            start_date=date(2026, 8, 9),
        )
        params.update(overrides)
        return AmortizationRequest(**params)

    return _make
