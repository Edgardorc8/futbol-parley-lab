"""Repositorio OOP de snapshots de cuotas por partido (odds_snapshots)."""
from __future__ import annotations

from app.domain.entities.models import OddsSnapshotEntity
from app.repositories.base import BaseRepository

_ODDS_COLUMNS = (
    "id, fecha, game_id, mercado, seleccion, linea, bookmaker, fuente, "
    "cuota, captured_at_utc, estado_mercado, es_valida_clv"
)


class OddsRepository(BaseRepository):
    """Consulta capturas recientes de cuotas sobre tabla particionada (PG16) o SQLite."""

    def list_latest_by_game(self, game_id: str, *, limit: int = 100) -> list[OddsSnapshotEntity]:
        """Obtiene las últimas capturas de cuotas para un partido específico."""
        safe_lim = max(1, min(200, int(limit)))
        sql = (
            f"SELECT {_ODDS_COLUMNS} FROM odds_snapshots "
            "WHERE game_id = ? "
            "ORDER BY captured_at_utc DESC, id DESC "
            "LIMIT ?"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, (game_id, safe_lim)).fetchall()

        return [
            OddsSnapshotEntity(
                id=int(row["id"]),
                fecha=str(row["fecha"])[:10] if row["fecha"] else "",
                game_id=str(row["game_id"] or game_id),
                mercado=str(row["mercado"] or ""),
                seleccion=str(row["seleccion"] or ""),
                linea=self._to_float(row["linea"]),
                bookmaker=self._to_str(row["bookmaker"]),
                fuente=self._to_str(row["fuente"]),
                cuota=self._to_float(row["cuota"]),
                captured_at_utc=str(row["captured_at_utc"] or ""),
                estado_mercado=self._to_str(row["estado_mercado"]),
                es_valida_clv=bool(row["es_valida_clv"]),
            )
            for row in rows
        ]
