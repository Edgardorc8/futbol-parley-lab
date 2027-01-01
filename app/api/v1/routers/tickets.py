"""Router de tickets /api/v1/tickets con paginación por cursor y aislamiento por usuario (§16)."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, status

import historial as H
from app.api.v1.schemas.tickets import TicketItemOut, TicketPatchRequest, TicketsPageOut
from app.core.pagination import (
    DEFAULT_PAGE_LIMIT,
    decode_cursor,
    encode_cursor,
    validate_iso_date,
    validate_limit,
)
from app.core.security import require_active_subscription_v1

router = APIRouter(prefix="/tickets", tags=["tickets"])

_TICKET_COLUMNS = (
    "id, fecha, stake, cuota_total, prob_conjunta, patas_json, piernas_estado_json, "
    "resultado, beneficio, importe_devuelto, notas, liquidado_at, idempotency_key, es_activo"
)


def _parse_json_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)]
        except Exception:
            return []
    return []


@router.get("", response_model=TicketsPageOut)
def list_tickets_v1(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT),
    fecha_desde: str | None = Query(default=None),
    fecha_hasta: str | None = Query(default=None),
    resultado: str | None = Query(default=None, max_length=24),
    solo_activos: bool = Query(default=True),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> TicketsPageOut:
    """Lista tickets del usuario autenticado con paginación keyset estable (fecha, id)."""
    lim = validate_limit(limit)
    f_desde = validate_iso_date(fecha_desde, "fecha_desde")
    f_hasta = validate_iso_date(fecha_hasta, "fecha_hasta")
    cur_tok = decode_cursor(cursor) if cursor else None

    clauses = ["user_id = ?"]
    params: list[Any] = [int(user["id"])]

    if solo_activos:
        clauses.append("es_activo = 1")
    if f_desde:
        clauses.append("fecha >= ?")
        params.append(f_desde)
    if f_hasta:
        clauses.append("fecha <= ?")
        params.append(f_hasta)
    if resultado and resultado.strip():
        clauses.append("resultado = ?")
        params.append(resultado.strip().upper())
    if cur_tok is not None:
        clauses.append("(fecha < ? OR (fecha = ? AND id < ?))")
        params.extend([cur_tok.fecha, cur_tok.fecha, cur_tok.row_id])

    sql = (
        f"SELECT {_TICKET_COLUMNS} FROM tickets "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY fecha DESC, id DESC "
        "LIMIT ?"
    )
    params.append(lim + 1)

    with H._conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    has_more = len(rows) > lim
    page_rows = rows[:lim]
    items: list[TicketItemOut] = []
    for row in page_rows:
        piernas_raw = row["piernas_estado_json"]
        piernas_parsed = _parse_json_list(piernas_raw) if piernas_raw is not None else None
        items.append(
            TicketItemOut(
                id=int(row["id"]),
                fecha=str(row["fecha"])[:10],
                stake=float(row["stake"] or 0.0),
                cuota_total=float(row["cuota_total"] or 1.0),
                prob_conjunta=float(row["prob_conjunta"] or 0.0),
                resultado=str(row["resultado"] or "PENDIENTE"),
                beneficio=float(row["beneficio"] or 0.0),
                importe_devuelto=float(row["importe_devuelto"] or 0.0),
                notas=str(row["notas"] or ""),
                liquidado_at=(str(row["liquidado_at"]) if row["liquidado_at"] else None),
                idempotency_key=(str(row["idempotency_key"]) if row["idempotency_key"] else None),
                es_activo=bool(row["es_activo"]),
                patas=_parse_json_list(row["patas_json"]),
                piernas_estado=piernas_parsed,
            )
        )

    next_cursor = (
        encode_cursor(items[-1].fecha, items[-1].id) if (has_more and items) else None
    )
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

    datos = payload.model_dump(exclude_none=True)
    return legacy_server.api_patch_ticket(tid=tid, datos=datos, user=user)


@router.delete("/{tid}")
def delete_ticket_v1(
    tid: int,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    """Elimina o desactiva un ticket del usuario autenticado."""
    import server as legacy_server

    return legacy_server.api_del_ticket(tid=tid, user=user)
