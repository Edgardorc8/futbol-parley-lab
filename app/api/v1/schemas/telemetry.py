"""Esquemas Pydantic v2 para observabilidad frontend POST /api/v1/errors/client (§19)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ClientErrorIn(BaseModel):
    """Reporte estructurado de error JS no capturado desde el navegador."""

    codigo: str = Field(default="ERR_FRONTEND_UNHANDLED", max_length=64)
    mensaje: str = Field(min_length=1, max_length=1200)
    stack: str = Field(default="", max_length=4000)
    endpoint_o_vista: str = Field(default="", max_length=180)
    severidad: str = Field(default="ERROR", max_length=16)
    ruta: str = Field(default="", max_length=240)
    build_hash: str = Field(default="", max_length=64)
    contexto: dict[str, Any] = Field(default_factory=dict)


class ClientErrorOut(BaseModel):
    """Confirmación de recepción del error frontend."""

    accepted: bool = True
    id: int | None = None
    throttled: bool = False
    filtered: bool = False
    request_id: str
