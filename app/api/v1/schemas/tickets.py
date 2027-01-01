"""Esquemas Pydantic v2 para tickets paginados /api/v1/tickets (AGENTS.md §16)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TicketItemOut(BaseModel):
    """Boleta/combinada del usuario con sus patas y estado de liquidación."""

    id: int
    fecha: str
    stake: float
    cuota_total: float
    prob_conjunta: float
    resultado: str
    beneficio: float
    importe_devuelto: float
    notas: str = ""
    liquidado_at: str | None = None
    idempotency_key: str | None = None
    es_activo: bool = True
    patas: list[dict[str, Any]] = Field(default_factory=list)
    piernas_estado: list[dict[str, Any]] | None = None


class TicketsPageOut(BaseModel):
    """Página cursor-based de tickets del usuario autenticado."""

    items: list[TicketItemOut]
    next_cursor: str | None = None
    has_more: bool
    limit: int


class TicketPatchRequest(BaseModel):
    """Actualización parcial de un ticket del usuario."""

    resultado: str | None = Field(default=None, max_length=24)
    notas: str | None = Field(default=None, max_length=500)
    stake: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
