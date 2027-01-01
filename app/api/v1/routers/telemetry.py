"""Controlador MVC /api/v1/errors/client inyectado con TelemetryApplicationService (§19)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import get_telemetry_service
from app.api.v1.schemas.telemetry import ClientErrorIn, ClientErrorOut
from app.core.errors import get_request_id
from app.core.security import get_optional_user_id
from app.services.telemetry_service import TelemetryApplicationService

router = APIRouter(prefix="/errors", tags=["telemetry"])


@router.post("/client", response_model=ClientErrorOut, status_code=status.HTTP_202_ACCEPTED)
def report_client_error_v1(
    payload: ClientErrorIn,
    request: Request,
    service: TelemetryApplicationService = Depends(get_telemetry_service),
) -> ClientErrorOut:
    """Persiste errores JS del navegador en errores_sistema con origen='frontend' (§19)."""
    client_host = request.client.host if request.client else ""
    ip = (request.headers.get("x-forwarded-for") or client_host or "anon").split(",")[0].strip()
    return service.ingest_client_error(
        payload=payload,
        request_id=get_request_id(request),
        user_id=get_optional_user_id(request),
        client_ip=ip,
        user_agent=request.headers.get("user-agent") or "",
    )
