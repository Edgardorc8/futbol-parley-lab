"""Esquemas Pydantic v2 para planes y reportes de pago /api/v1/billing/*."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ReportPaymentRequest(BaseModel):
    """Solicitud de reporte de pago manual por parte del usuario."""

    plan_code: str = Field(min_length=2, max_length=32)
    monto_usd: float = Field(gt=0.0, le=100_000.0)
    metodo: str = Field(min_length=2, max_length=40)
    referencia: str = Field(min_length=2, max_length=160)
    comprobante_nota: str = Field(default="", max_length=500)
    dias_solicitados: int = Field(default=30, ge=1, le=365)
    addons_solicitados: list[str] = Field(default_factory=list)
    usar_descuento_referidos: bool = True


class BillingPlansOut(BaseModel):
    """Listado de planes activos."""

    plans: list[dict[str, Any]]


class UserPaymentsOut(BaseModel):
    """Listado de reportes de pago del usuario."""

    payments: list[dict[str, Any]]
