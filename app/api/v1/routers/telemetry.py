"""Router de observabilidad frontend POST /api/v1/errors/client (AGENTS.md §19)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, status

import error_telemetry as ERR
from app.api.v1.schemas.telemetry import ClientErrorIn, ClientErrorOut
from app.core.config import get_settings
from app.core.errors import get_request_id
from app.core.security import get_optional_user_id

router = APIRouter(prefix="/errors", tags=["telemetry"])


def _summarize_user_agent(raw_ua: str) -> str:
    return " ".join(str(raw_ua or "").split())[:160]


@router.post("/client", response_model=ClientErrorOut, status_code=status.HTTP_202_ACCEPTED)
def report_client_error_v1(payload: ClientErrorIn, request: Request) -> ClientErrorOut:
    """Persiste errores JS no capturados en errores_sistema con origen='frontend' (§19)."""
    req_id = get_request_id(request)
    uid = get_optional_user_id(request)
    client_host = request.client.host if request.client else ""
    ip = (request.headers.get("x-forwarded-for") or client_host or "anon").split(",")[0].strip()
    rl_key = f"u:{uid}" if uid is not None else f"ip:{ip}"

    if not ERR.permitir_reporte_frontend(rl_key, max_por_min=20):
        return ClientErrorOut(accepted=True, throttled=True, request_id=req_id)

    settings = get_settings()
    ctx: dict[str, Any] = dict(payload.contexto or {})
    ctx["ruta"] = (payload.ruta or str(ctx.get("ruta") or "")).strip()[:240]
    ctx["user_agent_resumido"] = _summarize_user_agent(request.headers.get("user-agent") or "")
    ctx["build_hash"] = (payload.build_hash or settings.build_hash).strip()[:64]
    ctx["request_id"] = req_id

    if ERR.es_error_extension_navegador(
        stack=payload.stack,
        contexto=ctx,
        mensaje=payload.mensaje,
    ):
        return ClientErrorOut(accepted=True, filtered=True, request_id=req_id)

    rec = ERR.registrar_error(
        "frontend",
        payload.codigo,
        payload.mensaje,
        stack=payload.stack,
        endpoint_o_vista=payload.endpoint_o_vista or ctx["ruta"],
        severidad=payload.severidad,
        user_id=uid,
        contexto=ctx,
    )
    err_id = int(rec["id"]) if (isinstance(rec, dict) and rec.get("id") is not None) else None
    return ClientErrorOut(accepted=True, id=err_id, request_id=req_id)
