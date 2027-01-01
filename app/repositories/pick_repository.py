"""Repositorio OOP de picks con paginación keyset (fecha, id) y columnas explícitas."""
from __future__ import annotations

from typing import Any

from app.core.pagination import CursorToken, encode_cursor
from app.domain.entities.models import PickEntity
from app.repositories.base import BaseRepository

_PICKS_COLUMNS = (
    "id, fecha, game_id, liga, partido, hora, mercado, mercado_canonico, seleccion, "
    "linea_canonica, cuota, cuota_ejecutable, prob_real, prob_mercado_novig, ev_real, "
    "categoria, es_recomendado, resultado, marcador, clv_cuota_pct, clv_estado, "
    "bookmaker_cuota, fuente_cuota, prediccion_at"
)


class PickRepository(BaseRepository):
    """Implementa consultas duales (SQLite / PostgreSQL 16) sobre la tabla picks."""

    def list_cursor_page(
        self,
        *,
        limit: int,
        cursor: CursorToken | None = None,
        fecha_desde: str | None = None,
        fecha_hasta: str | None = None,
        liga: str | None = None,
        mercado: str | None = None,
        estado: str | None = None,
        categoria: str | None = None,
        solo_recomendados: bool = False,
        allowed_leagues: list[str] | None = None,
    ) -> tuple[list[PickEntity], str | None, bool]:
        """Retorna una página keyset ordenada por (fecha DESC, id DESC) sin duplicados."""
        clauses: list[str] = []
        params: list[Any] = []

        if fecha_desde:
            clauses.append("fecha >= ?")
            params.append(fecha_desde)
        if fecha_hasta:
            clauses.append("fecha <= ?")
            params.append(fecha_hasta)
        if liga:
            clauses.append("liga = ?")
            params.append(liga)
        if mercado:
            clauses.append("(mercado_canonico = ? OR mercado = ?)")
            params.extend([mercado, mercado])
        if estado:
            clauses.append("resultado = ?")
            params.append(estado)
        if categoria:
            clauses.append("categoria = ?")
            params.append(categoria)
        if solo_recomendados:
            clauses.append("es_recomendado = 1")
        if allowed_leagues is not None:
            if not allowed_leagues:
                return [], None, False
            placeholders = ",".join("?" for _ in allowed_leagues)
            clauses.append(f"liga IN ({placeholders})")
            params.extend(allowed_leagues)
        if cursor is not None:
            clauses.append("(fecha < ? OR (fecha = ? AND id < ?))")
            params.extend([cursor.fecha, cursor.fecha, cursor.row_id])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            f"SELECT {_PICKS_COLUMNS} FROM picks "
            f"{where_sql} "
            "ORDER BY fecha DESC, id DESC "
            "LIMIT ?"
        )
        params.append(limit + 1)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        has_more = len(rows) > limit
        items = [self._map_row(row) for row in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1].fecha, items[-1].id) if (has_more and items) else None
        )
        return items, next_cursor, has_more

    def _map_row(self, row: Any) -> PickEntity:
        return PickEntity(
            id=int(row["id"]),
            fecha=str(row["fecha"])[:10],
            game_id=str(row["game_id"] or ""),
            liga=self._to_str(row["liga"]),
            partido=self._to_str(row["partido"]),
            hora=self._to_str(row["hora"]),
            mercado=str(row["mercado"] or ""),
            mercado_canonico=self._to_str(row["mercado_canonico"]),
            seleccion=str(row["seleccion"] or ""),
            linea_canonica=self._to_float(row["linea_canonica"]),
            cuota=self._to_float(row["cuota"]),
            cuota_ejecutable=self._to_float(row["cuota_ejecutable"]),
            prob_real=self._to_float(row["prob_real"]),
            prob_mercado_novig=self._to_float(row["prob_mercado_novig"]),
            ev_real=self._to_float(row["ev_real"]),
            categoria=str(row["categoria"] or "OBSERVADO"),
            es_recomendado=bool(row["es_recomendado"]),
            resultado=str(row["resultado"] or "PENDIENTE"),
            marcador=str(row["marcador"] or ""),
            clv_cuota_pct=self._to_float(row["clv_cuota_pct"]),
            clv_estado=self._to_str(row["clv_estado"]),
            bookmaker_cuota=self._to_str(row["bookmaker_cuota"]),
            fuente_cuota=self._to_str(row["fuente_cuota"]),
            prediccion_at=self._to_str(row["prediccion_at"]),
        )
