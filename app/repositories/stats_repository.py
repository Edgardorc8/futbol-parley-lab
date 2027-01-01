"""Repositorio OOP de estadísticas reales post-partido (evento_estadisticas_reales)."""
from __future__ import annotations

from typing import Any

import historial as H


class StatsRepository:
    """Provee acceso encapsulado a los perfiles reales de córners, tarjetas y remates."""

    def get_team_real_stats_profile(
        self,
        equipos: list[str] | set[str] | None = None,
        *,
        fecha_corte: str | None = None,
        limite_partidos: int = 15,
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = H.obtener_perfil_stats_reales_equipos(
            equipos=equipos,
            fecha_corte=fecha_corte,
            limite_partidos=limite_partidos,
        )
        return result
