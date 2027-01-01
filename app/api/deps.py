"""Contenedor de inyección de dependencias FastAPI (MVC / Clean Architecture)."""
from __future__ import annotations

from app.core.config import get_settings
from app.repositories import (
    BillingRepository,
    OddsRepository,
    PickRepository,
    TelemetryRepository,
    TicketRepository,
    UserRepository,
)
from app.services import (
    AuthApplicationService,
    BillingApplicationService,
    OddsStreamService,
    PickQueryService,
    TelemetryApplicationService,
    TicketApplicationService,
    get_odds_stream_broker,
)


def get_auth_service() -> AuthApplicationService:
    """Inyecta AuthApplicationService con UserRepository."""
    return AuthApplicationService(user_repo=UserRepository(), settings=get_settings())


def get_pick_service() -> PickQueryService:
    """Inyecta PickQueryService con PickRepository."""
    return PickQueryService(pick_repo=PickRepository())


def get_ticket_service() -> TicketApplicationService:
    """Inyecta TicketApplicationService con TicketRepository."""
    return TicketApplicationService(ticket_repo=TicketRepository())


def get_odds_stream_service() -> OddsStreamService:
    """Inyecta OddsStreamService con OddsRepository y el broker SSE compartido."""
    return OddsStreamService(
        odds_repo=OddsRepository(),
        broker=get_odds_stream_broker(),
    )


def get_telemetry_service() -> TelemetryApplicationService:
    """Inyecta TelemetryApplicationService con TelemetryRepository."""
    return TelemetryApplicationService(
        telemetry_repo=TelemetryRepository(),
        settings=get_settings(),
    )


def get_billing_service() -> BillingApplicationService:
    """Inyecta BillingApplicationService con BillingRepository."""
    return BillingApplicationService(billing_repo=BillingRepository())
