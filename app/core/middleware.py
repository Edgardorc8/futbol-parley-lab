"""Middleware de trazabilidad (request_id) y cabeceras Deprecation para /api/* legacy (§15, §20)."""
from __future__ import annotations

import re

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.core.config import AppSettings, get_settings
from app.core.errors import generate_request_id, is_v1_path

_RE_SAFE_REQ_ID = re.compile(r"^[A-Za-z0-9_\-]{6,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Inyecta request_id en cada petición y marca rutas legacy /api/* con Deprecation."""

    def __init__(self, app: ASGIApp, settings: AppSettings | None = None) -> None:
        super().__init__(app)
        self._settings = settings or get_settings()

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        incoming = (request.headers.get("x-request-id") or "").strip()
        req_id = incoming if _RE_SAFE_REQ_ID.match(incoming) else generate_request_id()
        request.state.request_id = req_id

        response = await call_next(request)
        response.headers["X-Request-Id"] = req_id

        path = request.url.path
        if path.startswith("/api/") and not is_v1_path(path):
            successor = "/api/v1/" + path[len("/api/") :]
            response.headers["Deprecation"] = "true"
            response.headers["Sunset"] = self._settings.legacy_sunset_http_date
            response.headers["Link"] = f'<{successor}>; rel="successor-version"'
        return response
