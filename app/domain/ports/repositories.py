"""Contratos Protocol de repositorios para desacoplar servicios del motor BD."""
from __future__ import annotations

from typing import Any, Protocol

from app.core.pagination import CursorToken
from app.domain.entities.models import (
    OddsSnapshotEntity,
    PickEntity,
    PlanEntity,
    TicketEntity,
)


class PickRepositoryPort(Protocol):
    """Puerto de lectura paginada y consulta de picks."""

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
    ) -> tuple[list[PickEntity], str | None, bool]: ...


class TicketRepositoryPort(Protocol):
    """Puerto de lectura paginada de tickets y exposiciones por usuario."""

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
    ) -> tuple[list[TicketEntity], str | None, bool]: ...

    def list_exposures_by_user(self, user_id: int, *, limit: int = 200) -> list[dict[str, Any]]: ...


class OddsRepositoryPort(Protocol):
    """Puerto de lectura de capturas recientes de cuotas por partido."""

    def list_latest_by_game(self, game_id: str, *, limit: int = 100) -> list[OddsSnapshotEntity]: ...


class UserRepositoryPort(Protocol):
    """Puerto de acceso a identidad y sesiones de usuarios."""

    def find_first_active_admin_id(self) -> int | None: ...

    def count_admins(self) -> int: ...


class BillingRepositoryPort(Protocol):
    """Puerto de consulta de planes y pagos del usuario."""

    def list_active_plans(self) -> list[PlanEntity]: ...

    def list_user_payments(self, user_id: int, *, limit: int = 50) -> list[dict[str, Any]]: ...


class TelemetryRepositoryPort(Protocol):
    """Puerto de persistencia y consulta de telemetría de errores."""

    def allow_client_report(self, rate_key: str, *, max_per_minute: int = 20) -> bool: ...

    def is_browser_extension_noise(
        self,
        *,
        stack: str,
        contexto: dict[str, Any],
        mensaje: str,
    ) -> bool: ...

    def record_error(
        self,
        *,
        origen: str,
        codigo: str,
        mensaje: str,
        stack: str,
        endpoint_o_vista: str,
        severidad: str,
        user_id: int | None,
        contexto: dict[str, Any],
    ) -> dict[str, Any] | None: ...


class StatsRepositoryPort(Protocol):
    """Puerto de lectura de perfiles de estadísticas reales post-partido."""

    def get_team_real_stats_profile(
        self,
        equipos: list[str] | set[str] | None = None,
        *,
        fecha_corte: str | None = None,
        limite_partidos: int = 15,
    ) -> dict[str, dict[str, Any]]: ...
