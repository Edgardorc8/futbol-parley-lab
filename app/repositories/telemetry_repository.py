"""Repositorio OOP de telemetría de errores sobre error_telemetry."""
from __future__ import annotations

from typing import Any

import error_telemetry as ERR


class TelemetryRepository:
    """Encapsula persistencia deduplicada, sanitización y rate-limit de errores."""

    def allow_client_report(self, rate_key: str, *, max_per_minute: int = 20) -> bool:
        return bool(ERR.permitir_reporte_frontend(rate_key, max_por_min=max_per_minute))

    def is_browser_extension_noise(
        self,
        *,
        stack: str,
        contexto: dict[str, Any],
        mensaje: str,
    ) -> bool:
        return bool(
            ERR.es_error_extension_navegador(
                stack=stack,
                contexto=contexto,
                mensaje=mensaje,
            )
        )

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
    ) -> dict[str, Any] | None:
        return ERR.registrar_error(
            origen,
            codigo,
            mensaje,
            stack=stack,
            endpoint_o_vista=endpoint_o_vista,
            severidad=severidad,
            user_id=user_id,
            contexto=contexto,
        )
