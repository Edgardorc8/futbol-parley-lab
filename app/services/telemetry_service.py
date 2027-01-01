"""Servicio de aplicación OOP para ingestión de errores frontend (§19)."""
from __future__ import annotations

from typing import Any

from app.api.v1.schemas.telemetry import ClientErrorIn, ClientErrorOut
from app.core.config import AppSettings, get_settings
from app.domain.ports.repositories import TelemetryRepositoryPort


class TelemetryApplicationService:
    """Aplica rate-limit, filtro de extensiones de navegador y enriquecimiento contextual."""

    def __init__(
        self,
        telemetry_repo: TelemetryRepositoryPort,
        settings: AppSettings | None = None,
    ) -> None:
        self._repo = telemetry_repo
        self._settings = settings or get_settings()

    @staticmethod
    def _summarize_user_agent(raw_ua: str) -> str:
        return " ".join(str(raw_ua or "").split())[:160]

    def ingest_client_error(
        self,
        *,
        payload: ClientErrorIn,
        request_id: str,
        user_id: int | None,
        client_ip: str,
        user_agent: str,
    ) -> ClientErrorOut:
        """Registra un error JS del cliente con contexto enriquecido y sanitizado."""
        rate_key = f"u:{user_id}" if user_id is not None else f"ip:{client_ip or 'anon'}"
        if not self._repo.allow_client_report(rate_key, max_per_minute=20):
            return ClientErrorOut(accepted=True, throttled=True, request_id=request_id)

        ctx: dict[str, Any] = dict(payload.contexto or {})
        ctx["ruta"] = (payload.ruta or str(ctx.get("ruta") or "")).strip()[:240]
        ctx["user_agent_resumido"] = self._summarize_user_agent(user_agent)
        ctx["build_hash"] = (payload.build_hash or self._settings.build_hash).strip()[:64]
        ctx["request_id"] = request_id

        if self._repo.is_browser_extension_noise(
            stack=payload.stack,
            contexto=ctx,
            mensaje=payload.mensaje,
        ):
            return ClientErrorOut(accepted=True, filtered=True, request_id=request_id)

        rec = self._repo.record_error(
            origen="frontend",
            codigo=payload.codigo,
            mensaje=payload.mensaje,
            stack=payload.stack,
            endpoint_o_vista=payload.endpoint_o_vista or ctx["ruta"],
            severidad=payload.severidad,
            user_id=user_id,
            contexto=ctx,
        )
        err_id = int(rec["id"]) if (isinstance(rec, dict) and rec.get("id") is not None) else None
        return ClientErrorOut(accepted=True, id=err_id, request_id=request_id)
