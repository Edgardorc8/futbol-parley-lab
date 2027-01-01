"""Servicio de aplicación OOP para tickets y exposiciones del usuario (§16)."""
from __future__ import annotations

from typing import Any

from app.core.pagination import decode_cursor, validate_iso_date, validate_limit
from app.domain.entities.models import TicketEntity
from app.domain.ports.repositories import TicketRepositoryPort


class TicketApplicationService:
    """Gestiona listados paginados y consultas aisladas por usuario sobre tickets."""

    def __init__(self, ticket_repo: TicketRepositoryPort) -> None:
        self._ticket_repo = ticket_repo

    def list_page(
        self,
        *,
        user_id: int,
        cursor: str | None = None,
        limit: int = 50,
        fecha_desde: str | None = None,
        fecha_hasta: str | None = None,
        resultado: str | None = None,
        solo_activos: bool = True,
    ) -> tuple[list[TicketEntity], str | None, bool, int]:
        """Retorna una página estable (fecha DESC, id DESC) de tickets del usuario."""
        lim = validate_limit(limit)
        f_desde = validate_iso_date(fecha_desde, "fecha_desde")
        f_hasta = validate_iso_date(fecha_hasta, "fecha_hasta")
        cur_tok = decode_cursor(cursor) if cursor else None

        items, next_cursor, has_more = self._ticket_repo.list_cursor_page(
            user_id=int(user_id),
            limit=lim,
            cursor=cur_tok,
            fecha_desde=f_desde,
            fecha_hasta=f_hasta,
            resultado=resultado.strip().upper() if resultado and resultado.strip() else None,
            solo_activos=solo_activos,
        )
        return items, next_cursor, has_more, lim

    def list_exposures(self, user_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
        """Lista reservas de exposición recientes del usuario."""
        return self._ticket_repo.list_exposures_by_user(int(user_id), limit=limit)
