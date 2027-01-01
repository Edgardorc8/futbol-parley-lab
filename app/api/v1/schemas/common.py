"""Esquemas comunes del contrato /api/v1/ (AGENTS.md §15 y §16)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ErrorDetailOut(BaseModel):
    """Detalle estructurado de error API."""

    codigo: str
    mensaje: str
    accion: str | None = None
    detalles: dict[str, Any] | None = None


class ErrorEnvelopeOut(BaseModel):
    """Envelope obligatorio para respuestas 4xx y 5xx."""

    ok: bool = False
    error: ErrorDetailOut
    request_id: str
