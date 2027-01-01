"""Repositorios OOP de acceso a datos dual SQLite / PostgreSQL 16 con columnas explícitas."""
from app.repositories.base import BaseRepository
from app.repositories.billing_repository import BillingRepository
from app.repositories.odds_repository import OddsRepository
from app.repositories.pick_repository import PickRepository
from app.repositories.stats_repository import StatsRepository
from app.repositories.telemetry_repository import TelemetryRepository
from app.repositories.ticket_repository import TicketRepository
from app.repositories.user_repository import UserRepository

__all__ = [
    "BaseRepository",
    "BillingRepository",
    "OddsRepository",
    "PickRepository",
    "StatsRepository",
    "TelemetryRepository",
    "TicketRepository",
    "UserRepository",
]
