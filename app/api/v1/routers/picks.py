"""Router de picks con paginación por cursor opaco y filtros tipados (AGENTS.md §16)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

import historial as H
from app.api.v1.schemas.picks import PickItemOut, PicksPageOut
from app.core.pagination import (
    DEFAULT_PAGE_LIMIT,
    decode_cursor,
    encode_cursor,
    validate_iso_date,
    validate_limit,
)
from app.core.security import require_active_subscription_v1

router = APIRouter(prefix="/picks", tags=["picks"])

_PICKS_COLUMNS = (
    "id, fecha, game_id, liga, partido, hora, mercado, mercado_canonico, seleccion, "
    "linea_canonica, cuota, cuota_ejecutable, prob_real, prob_mercado_novig, ev_real, "
    "categoria, es_recomendado, resultado, marcador, clv_cuota_pct, clv_estado, "
    "bookmaker_cuota, fuente_cuota, prediccion_at"
)


def _to_float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    txt = str(value).strip()
    return txt or None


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
) -> PicksPageOut:
    """Lista picks paginados por cursor (fecha, id) sin duplicados ni saltos (§16)."""
    lim = validate_limit(limit)
    f_desde = validate_iso_date(fecha_desde, "fecha_desde")
    f_hasta = validate_iso_date(fecha_hasta, "fecha_hasta")
    cur_tok = decode_cursor(cursor) if cursor else None

    clauses: list[str] = []
    params: list[Any] = []

    if f_desde:
        clauses.append("fecha >= ?")
        params.append(f_desde)
    if f_hasta:
        clauses.append("fecha <= ?")
        params.append(f_hasta)
    if liga and liga.strip():
        clauses.append("liga = ?")
        params.append(liga.strip())
    if mercado and mercado.strip():
        mkt = mercado.strip()
        clauses.append("(mercado_canonico = ? OR mercado = ?)")
        params.extend([mkt, mkt])
    if estado and estado.strip():
        clauses.append("resultado = ?")
        params.append(estado.strip().upper())
    if categoria and categoria.strip():
        clauses.append("categoria = ?")
        params.append(categoria.strip().upper())
    if solo_recomendados:
        clauses.append("es_recomendado = 1")

    # Respeto estricto de ligas permitidas por plan (excepto admin)
    if user.get("role") != "admin":
        allowed = [str(x) for x in (user.get("ligas_permitidas") or []) if x]
        if not allowed:
            return PicksPageOut(items=[], next_cursor=None, has_more=False, limit=lim)
        placeholders = ",".join("?" for _ in allowed)
        clauses.append(f"liga IN ({placeholders})")
        params.extend(allowed)

    if cur_tok is not None:
        clauses.append("(fecha < ? OR (fecha = ? AND id < ?))")
        params.extend([cur_tok.fecha, cur_tok.fecha, cur_tok.row_id])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = (
        f"SELECT {_PICKS_COLUMNS} FROM picks "
        f"{where_sql} "
        "ORDER BY fecha DESC, id DESC "
        "LIMIT ?"
    )
    params.append(lim + 1)

    with H._conn() as conn:
        rows = conn.execute(sql, params).fetchall()

    has_more = len(rows) > lim
    page_rows = rows[:lim]
    items: list[PickItemOut] = []
    for row in page_rows:
        items.append(
            PickItemOut(
                id=int(row["id"]),
                fecha=str(row["fecha"])[:10],
                game_id=str(row["game_id"] or ""),
                liga=_to_str_or_none(row["liga"]),
                partido=_to_str_or_none(row["partido"]),
                hora=_to_str_or_none(row["hora"]),
                mercado=str(row["mercado"] or ""),
                mercado_canonico=_to_str_or_none(row["mercado_canonico"]),
                seleccion=str(row["seleccion"] or ""),
                linea_canonica=_to_float_or_none(row["linea_canonica"]),
                cuota=_to_float_or_none(row["cuota"]),
                cuota_ejecutable=_to_float_or_none(row["cuota_ejecutable"]),
                prob_real=_to_float_or_none(row["prob_real"]),
                prob_mercado_novig=_to_float_or_none(row["prob_mercado_novig"]),
                ev_real=_to_float_or_none(row["ev_real"]),
                categoria=str(row["categoria"] or "OBSERVADO"),
                es_recomendado=bool(row["es_recomendado"]),
                resultado=str(row["resultado"] or "PENDIENTE"),
                marcador=str(row["marcador"] or ""),
                clv_cuota_pct=_to_float_or_none(row["clv_cuota_pct"]),
                clv_estado=_to_str_or_none(row["clv_estado"]),
                bookmaker_cuota=_to_str_or_none(row["bookmaker_cuota"]),
                fuente_cuota=_to_str_or_none(row["fuente_cuota"]),
                prediccion_at=_to_str_or_none(row["prediccion_at"]),
            )
        )

    next_cursor = (
        encode_cursor(items[-1].fecha, items[-1].id) if (has_more and items) else None
    )
    return PicksPageOut(
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
        limit=lim,
    )
