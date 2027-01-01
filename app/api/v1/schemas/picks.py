"""Esquemas Pydantic v2 para listado paginado de picks /api/v1/picks (AGENTS.md §16)."""
from __future__ import annotations

from pydantic import BaseModel


class PickItemOut(BaseModel):
    """Pronóstico del motor matemático con cuotas, EV y métricas CLV."""

    id: int
    fecha: str
    game_id: str
    liga: str | None = None
    partido: str | None = None
    hora: str | None = None
    mercado: str
    mercado_canonico: str | None = None
    seleccion: str
    linea_canonica: float | None = None
    cuota: float | None = None
    cuota_ejecutable: float | None = None
    prob_real: float | None = None
    prob_mercado_novig: float | None = None
    ev_real: float | None = None
    categoria: str = "OBSERVADO"
    es_recomendado: bool = False
    resultado: str = "PENDIENTE"
    marcador: str = ""
    clv_cuota_pct: float | None = None
    clv_estado: str | None = None
    bookmaker_cuota: str | None = None
    fuente_cuota: str | None = None
    prediccion_at: str | None = None


class PicksPageOut(BaseModel):
    """Página cursor-based de picks."""

    items: list[PickItemOut]
    next_cursor: str | None = None
    has_more: bool
    limit: int
