"""Entidades de dominio tipadas e inmutables (AGENTS.md §9 y §12)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PickEntity:
    """Pronóstico del motor matemático sobre un mercado concreto."""

    id: int
    fecha: str
    game_id: str
    mercado: str
    seleccion: str
    liga: str | None = None
    partido: str | None = None
    hora: str | None = None
    mercado_canonico: str | None = None
    linea_canonica: float | None = None
    cuota: float | None = None
    cuota_ejecutable: float | None = None
    prob_real: float | None = None
    prob_mercado_novig: float | None = None
    ev_real: float | None = None
    categoria: str = "OBSERVADO"
    es_recomendado: bool = False
    resultado: str = "PENDIENTE"
    marcador: str = ""
    clv_cuota_pct: float | None = None
    clv_estado: str | None = None
    bookmaker_cuota: str | None = None
    fuente_cuota: str | None = None
    prediccion_at: str | None = None

    def expected_value(self) -> float | None:
        """Calcula el valor esperado (prob_modelo * cuota - 1) si hay datos completos."""
        if self.ev_real is not None:
            return self.ev_real
        odds = self.cuota_ejecutable or self.cuota
        if self.prob_real is None or odds is None or odds <= 1.0:
            return None
        return round(self.prob_real * odds - 1.0, 6)

    def is_actionable(self) -> bool:
        """Indica si el pick está recomendado y todavía pendiente de resolución."""
        return self.es_recomendado and self.resultado == "PENDIENTE"


@dataclass(frozen=True)
class TicketLegEntity:
    """Pata individual dentro de un ticket o combinada."""

    partido: str
    mercado: str
    seleccion: str
    cuota: float
    fecha: str = ""
    game_id: str = ""
    prob_real: float | None = None
    estado: str = "PENDIENTE"


@dataclass(frozen=True)
class TicketEntity:
    """Boleta/combinada de un usuario con sus patas y estado de liquidación."""

    id: int
    user_id: int
    fecha: str
    stake: float
    cuota_total: float
    prob_conjunta: float
    resultado: str = "PENDIENTE"
    beneficio: float = 0.0
    importe_devuelto: float = 0.0
    notas: str = ""
    liquidado_at: str | None = None
    idempotency_key: str | None = None
    es_activo: bool = True
    patas: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    piernas_estado: tuple[dict[str, Any], ...] | None = None

    def potential_payout(self) -> float:
        """Retorno bruto estimado (stake * cuota_total)."""
        return round(max(0.0, self.stake) * max(1.0, self.cuota_total), 2)

    def is_settled(self) -> bool:
        """Indica si el ticket ya fue liquidado."""
        return self.resultado != "PENDIENTE"


@dataclass(frozen=True)
class OddsSnapshotEntity:
    """Captura puntual de cuota en odds_snapshots."""

    id: int
    fecha: str
    game_id: str
    mercado: str
    seleccion: str
    captured_at_utc: str
    linea: float | None = None
    bookmaker: str | None = None
    fuente: str | None = None
    cuota: float | None = None
    estado_mercado: str | None = None
    es_valida_clv: bool = True

    def to_stream_dict(self) -> dict[str, Any]:
        """Serializa el snapshot al contrato de evento SSE."""
        return {
            "id": self.id,
            "fecha": self.fecha,
            "game_id": self.game_id,
            "mercado": self.mercado,
            "seleccion": self.seleccion,
            "linea": self.linea,
            "bookmaker": self.bookmaker,
            "fuente": self.fuente,
            "cuota": self.cuota,
            "captured_at_utc": self.captured_at_utc,
            "estado_mercado": self.estado_mercado,
            "es_valida_clv": self.es_valida_clv,
        }


@dataclass(frozen=True)
class PlanEntity:
    """Plan comercial configurable en la tabla plans."""

    code: str
    nombre: str
    precio_mensual_usd: float
    ai_monthly_limit: int
    max_tickets_diarios: int
    features: dict[str, Any] = field(default_factory=dict)
    activo: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Serializa el plan para el contrato API."""
        return {
            "code": self.code,
            "nombre": self.nombre,
            "precio_mensual_usd": self.precio_mensual_usd,
            "ai_monthly_limit": self.ai_monthly_limit,
            "max_tickets_diarios": self.max_tickets_diarios,
            "features": dict(self.features),
            "activo": self.activo,
        }


@dataclass(frozen=True)
class UserAccountEntity:
    """Identidad mínima de cuenta para validación de permisos y sesiones."""

    id: int
    email: str
    nombre: str
    role: str
    status: str
    acceso_activo: bool
    ligas_permitidas: tuple[str, ...] = field(default_factory=tuple)

    def is_admin(self) -> bool:
        """Indica si el usuario posee rol administrativo."""
        return self.role == "admin"

    def has_active_access(self) -> bool:
        """Indica si el usuario puede operar en rutas protegidas."""
        return self.is_admin() or (self.status == "ACTIVE" and self.acceso_activo)
