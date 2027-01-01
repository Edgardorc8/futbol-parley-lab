"""Esquemas Pydantic v2 para stream SSE de cuotas por partido (§17)."""
from __future__ import annotations

from pydantic import BaseModel


class OddsSnapshotItem(BaseModel):
    """Captura puntual de cuota en odds_snapshots."""

    id: int
    fecha: str
    game_id: str
    mercado: str
    seleccion: str
    linea: float | None = None
    bookmaker: str | None = None
    fuente: str | None = None
    cuota: float | None = None
    captured_at_utc: str
    estado_mercado: str | None = None
    es_valida_clv: bool = True
