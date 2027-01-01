"""Puertos (interfaces Protocol) para inversión de dependencias entre servicios y repositorios."""
from app.domain.ports.repositories import (
    BillingRepositoryPort,
    OddsRepositoryPort,
    PickRepositoryPort,
    StatsRepositoryPort,
    TelemetryRepositoryPort,
    TicketRepositoryPort,
    UserRepositoryPort,
)

__all__ = [
    "BillingRepositoryPort",
    "OddsRepositoryPort",
    "PickRepositoryPort",
    "StatsRepositoryPort",
    "TelemetryRepositoryPort",
    "TicketRepositoryPort",
    "UserRepositoryPort",
]
