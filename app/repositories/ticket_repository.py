"""Repositorio OOP de tickets y reservas de exposición por usuario."""
from __future__ import annotations

from typing import Any

from app.core.pagination import CursorToken, encode_cursor
from app.domain.entities.models import TicketEntity
from app.repositories.base import BaseRepository

_TICKET_COLUMNS = (
    "id, user_id, fecha, stake, cuota_total, prob_conjunta, patas_json, piernas_estado_json, "
    "resultado, beneficio, importe_devuelto, notas, liquidado_at, idempotency_key, es_activo"
)

_EXPOSURE_COLUMNS = (
    "id, user_id, idempotency_key, fecha, partido_key, game_id, tipo_apuesta, "
    "ref_id, stake_reservado, estado_reserva, created_at, released_at"
)


class TicketRepository(BaseRepository):
    """Gestiona lecturas aisladas por user_id sobre tickets y reservas_exposicion."""

    def list_cursor_page(
        self,
        *,
        user_id: int,
        limit: int,
        cursor: CursorToken | None = None,
        fecha_desde: str | None = None,
        fecha_hasta: str | None = None,
        resultado: str | None = None,
        solo_activos: bool = True,
    ) -> tuple[list[TicketEntity], str | None, bool]:
        """Retorna una página keyset de tickets estrictamente del usuario indicado."""
        clauses = ["user_id = ?"]
        params: list[Any] = [int(user_id)]

        if solo_activos:
            clauses.append("es_activo = 1")
        if fecha_desde:
            clauses.append("fecha >= ?")
            params.append(fecha_desde)
        if fecha_hasta:
            clauses.append("fecha <= ?")
            params.append(fecha_hasta)
        if resultado:
            clauses.append("resultado = ?")
            params.append(resultado)
        if cursor is not None:
            clauses.append("(fecha < ? OR (fecha = ? AND id < ?))")
            params.extend([cursor.fecha, cursor.fecha, cursor.row_id])

        sql = (
            f"SELECT {_TICKET_COLUMNS} FROM tickets "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY fecha DESC, id DESC "
            "LIMIT ?"
        )
        params.append(limit + 1)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        has_more = len(rows) > limit
        items = [self._map_ticket(row) for row in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1].fecha, items[-1].id) if (has_more and items) else None
        )
        return items, next_cursor, has_more

    def list_exposures_by_user(self, user_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
        """Lista reservas de exposición recientes del usuario con columnas explícitas."""
        safe_lim = max(1, min(200, int(limit)))
        sql = (
            f"SELECT {_EXPOSURE_COLUMNS} FROM reservas_exposicion "
            "WHERE user_id = ? "
            "ORDER BY fecha DESC, id DESC "
            "LIMIT ?"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, (int(user_id), safe_lim)).fetchall()
        return [dict(row) for row in rows]

    def _map_ticket(self, row: Any) -> TicketEntity:
        piernas_raw = row["piernas_estado_json"]
        piernas = (
            tuple(self._parse_json_list(piernas_raw)) if piernas_raw is not None else None
        )
        return TicketEntity(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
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
            patas=tuple(self._parse_json_list(row["patas_json"])),
            piernas_estado=piernas,
        )
