"""Servicio de consulta paginada de picks desacoplado por PickRepositoryPort (§16)."""
from __future__ import annotations

from typing import Any

from app.core.pagination import decode_cursor, validate_iso_date, validate_limit
from app.domain.entities.models import PickEntity
from app.domain.ports.repositories import PickRepositoryPort


class PickQueryService:
    """Valida filtros, aplica permisos de liga por rol/plan y consulta páginas keyset."""

    def __init__(self, pick_repo: PickRepositoryPort) -> None:
        self._pick_repo = pick_repo

    def list_page(
        self,
        *,
        user: dict[str, Any],
        cursor: str | None = None,
        limit: int = 50,
        fecha_desde: str | None = None,
        fecha_hasta: str | None = None,
        liga: str | None = None,
        mercado: str | None = None,
        estado: str | None = None,
        categoria: str | None = None,
        solo_recomendados: bool = False,
    ) -> tuple[list[PickEntity], str | None, bool, int]:
        """Retorna (items, next_cursor, has_more, limit_validado)."""
        lim = validate_limit(limit)
        f_desde = validate_iso_date(fecha_desde, "fecha_desde")
        f_hasta = validate_iso_date(fecha_hasta, "fecha_hasta")
        cur_tok = decode_cursor(cursor) if cursor else None

        allowed_leagues: list[str] | None = None
        if user.get("role") != "admin":
            allowed_leagues = [str(x) for x in (user.get("ligas_permitidas") or []) if x]

        items, next_cursor, has_more = self._pick_repo.list_cursor_page(
            limit=lim,
            cursor=cur_tok,
            fecha_desde=f_desde,
            fecha_hasta=f_hasta,
            liga=liga.strip() if liga and liga.strip() else None,
            mercado=mercado.strip() if mercado and mercado.strip() else None,
            estado=estado.strip().upper() if estado and estado.strip() else None,
            categoria=categoria.strip().upper() if categoria and categoria.strip() else None,
            solo_recomendados=solo_recomendados,
            allowed_leagues=allowed_leagues,
        )
        return items, next_cursor, has_more, lim
