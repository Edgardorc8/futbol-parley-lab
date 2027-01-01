"""Controlador MVC /api/v1/tickets inyectado con TicketApplicationService (§16)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, status

from app.api.deps import get_ticket_service
from app.api.v1.schemas.tickets import TicketItemOut, TicketPatchRequest, TicketsPageOut
from app.core.pagination import DEFAULT_PAGE_LIMIT
from app.core.security import require_active_subscription_v1
from app.services.ticket_service import TicketApplicationService

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("", response_model=TicketsPageOut)
def list_tickets_v1(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT),
    fecha_desde: str | None = Query(default=None),
    fecha_hasta: str | None = Query(default=None),
    resultado: str | None = Query(default=None, max_length=24),
    solo_activos: bool = Query(default=True),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
    service: TicketApplicationService = Depends(get_ticket_service),
) -> TicketsPageOut:
    """Lista tickets del usuario autenticado mediante TicketApplicationService."""
    entities, next_cursor, has_more, lim = service.list_page(
        user_id=int(user["id"]),
        cursor=cursor,
        limit=limit,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        resultado=resultado,
        solo_activos=solo_activos,
    )
    items = [
        TicketItemOut(
            id=tk.id,
            fecha=tk.fecha,
            stake=tk.stake,
            cuota_total=tk.cuota_total,
            prob_conjunta=tk.prob_conjunta,
            resultado=tk.resultado,
            beneficio=tk.beneficio,
            importe_devuelto=tk.importe_devuelto,
            notas=tk.notas,
            liquidado_at=tk.liquidado_at,
            idempotency_key=tk.idempotency_key,
            es_activo=tk.es_activo,
            patas=list(tk.patas),
            piernas_estado=list(tk.piernas_estado) if tk.piernas_estado is not None else None,
        )
        for tk in entities
    ]
    return TicketsPageOut(
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
        limit=lim,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_ticket_v1(
    datos: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    """Crea un ticket del usuario reutilizando la validación transaccional e idempotencia."""
    import server as legacy_server

    return legacy_server.api_post_ticket(datos=datos, user=user)


@router.post("/evaluar")
def evaluate_ticket_v1(
    datos: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    """Evalúa cuotas y probabilidad conjunta de una boleta antes de guardarla."""
    import server as legacy_server

    return legacy_server.api_evaluar_ticket(datos=datos, user=user)


@router.patch("/{tid}")
def patch_ticket_v1(
    tid: int,
    payload: TicketPatchRequest,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    """Actualiza notas, stake o resultado de un ticket del usuario."""
    import server as legacy_server

    return legacy_server.api_patch_ticket(
        tid=tid,
        datos=payload.model_dump(exclude_none=True),
        user=user,
    )


@router.delete("/{tid}")
def delete_ticket_v1(
    tid: int,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    """Elimina o desactiva un ticket del usuario autenticado."""
    import server as legacy_server

    return legacy_server.api_del_ticket(tid=tid, user=user)
