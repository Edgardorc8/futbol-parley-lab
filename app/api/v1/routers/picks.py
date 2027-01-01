"""Controlador MVC /api/v1/picks inyectado con PickQueryService (AGENTS.md §16)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_pick_service
from app.api.v1.schemas.picks import PickItemOut, PicksPageOut
from app.core.pagination import DEFAULT_PAGE_LIMIT
from app.core.security import require_active_subscription_v1
from app.services.pick_service import PickQueryService

router = APIRouter(prefix="/picks", tags=["picks"])


@router.get("", response_model=PicksPageOut)
def list_picks_v1(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT),
    fecha_desde: str | None = Query(default=None),
    fecha_hasta: str | None = Query(default=None),
    liga: str | None = Query(default=None, max_length=40),
    mercado: str | None = Query(default=None, max_length=80),
    estado: str | None = Query(default=None, max_length=24),
    categoria: str | None = Query(default=None, max_length=32),
    solo_recomendados: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
    service: PickQueryService = Depends(get_pick_service),
) -> PicksPageOut:
    """Lista picks paginados por cursor estable (fecha, id) sin SQL en el controlador."""
    entities, next_cursor, has_more, lim = service.list_page(
        user=user,
        cursor=cursor,
        limit=limit,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        liga=liga,
        mercado=mercado,
        estado=estado,
        categoria=categoria,
        solo_recomendados=solo_recomendados,
    )
    return PicksPageOut(
        items=[PickItemOut(**asdict(entity)) for entity in entities],
        next_cursor=next_cursor,
        has_more=has_more,
        limit=lim,
    )
