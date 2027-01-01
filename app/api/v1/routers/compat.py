"""Puente temporal /api/v1/* hacia controladores operativos existentes hasta Fase 2.

Garantiza cobertura completa bajo /api/v1/ con seguridad §14 y envelope §15 mientras
Fase 2 extrae los servicios OOP desde server.py y historial.py.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends

from app.core.security import (
    get_current_user_v1,
    require_active_subscription_v1,
    require_admin_v1,
)

router = APIRouter(tags=["v1-operacion"])


def _legacy() -> Any:
    import server as legacy_server

    return legacy_server


@router.get("/jornada")
def get_jornada_v1(
    fecha: str | None = None,
    refrescar: bool = False,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().jornada(fecha=fecha, refrescar=refrescar, user=user)


@router.get("/centro_pronosticos")
def get_centro_pronosticos_v1(
    fecha: str | None = None,
    refrescar: bool = False,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_centro_pronosticos(fecha=fecha, refrescar=refrescar, user=user)


@router.get("/partido/{game_id}")
def get_partido_v1(
    game_id: str,
    fecha: str | None = None,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_detalle_partido(game_id=game_id, fecha=fecha, user=user)


@router.get("/liga/{slug}/clasificacion")
def get_clasificacion_v1(
    slug: str,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_clasificacion_liga(slug=slug, user=user)


@router.get("/resultados")
def get_resultados_v1(
    fecha: str | None = None,
    liga: str | None = None,
    dias: int = 5,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_resultados(fecha=fecha, liga=liga, dias=dias, user=user)


@router.get("/config/ligas")
def get_config_ligas_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_config_ligas(user=user)


@router.get("/historial")
def get_historial_v1(
    verificar: bool = False,
    solo_limpios: bool = False,
    solo_recomendados: bool = False,
    incluir_bloqueados: bool = True,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_historial(
        verificar=verificar,
        solo_limpios=solo_limpios,
        solo_recomendados=solo_recomendados,
        incluir_bloqueados=incluir_bloqueados,
        user=user,
    )


@router.get("/historial/agente")
def get_historial_agente_v1(
    fecha: str | None = None,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().api_historial_agente_fecha(fecha=fecha, user=user)


@router.post("/user/banca")
def post_user_banca_v1(
    payload: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_user_banca(payload=payload, user=user)


@router.get("/user/perfil_ia")
def get_user_perfil_ia_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_user_perfil_ia(user=user)


@router.get("/agente/estado")
def get_agente_estado_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_agente_estado(user=user)


@router.get("/agente/progreso")
def get_agente_progreso_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_agente_progreso(user=user)


@router.get("/agente/job/{job_id}")
def get_agente_job_v1(
    job_id: str,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_agente_job_status(job_id=job_id, user=user)


@router.post("/agente/picks")
def post_agente_picks_v1(
    datos: dict[str, Any] = Body(default={}),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_agente_picks(datos=datos, user=user)


@router.get("/chat/quota")
def get_chat_quota_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_quota(user=user)


@router.get("/chat/sessions")
def get_chat_sessions_v1(
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_sessions(user=user)


@router.post("/chat/sessions")
def post_chat_session_v1(
    payload: dict[str, Any] = Body(default={}),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_create_session(payload=payload, user=user)


@router.get("/chat/sessions/{sid}/messages")
def get_chat_messages_v1(
    sid: int,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_messages(sid=sid, user=user)


@router.post("/chat/preguntar")
def post_chat_preguntar_v1(
    payload: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_preguntar(payload=payload, user=user)


@router.post("/chat/validar_boleta")
def post_chat_validar_boleta_v1(
    payload: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_chat_validar_boleta(payload=payload, user=user)


@router.get("/billing/plans")
def get_billing_plans_v1() -> Any:
    import server as legacy_server

    return legacy_server.api_billing_plans()


@router.post("/billing/report_payment")
def post_billing_report_payment_v1(
    payload: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(get_current_user_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_billing_report_payment(payload=payload, user=user)


@router.get("/billing/my_payments")
def get_billing_my_payments_v1(
    user: dict[str, Any] = Depends(get_current_user_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_billing_my_payments(user=user)


@router.get("/referrals/me")
def get_referrals_me_v1(
    user: dict[str, Any] = Depends(get_current_user_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_referrals_me(user=user)


@router.post("/referrals/validate")
def post_referrals_validate_v1(payload: dict[str, Any] = Body(...)) -> Any:
    import server as legacy_server

    return legacy_server.api_referrals_validate(payload=payload)


@router.get("/admin/metrics")
def get_admin_metrics_v1(admin: dict[str, Any] = Depends(require_admin_v1)) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_metrics(admin=admin)


@router.get("/admin/users")
def get_admin_users_v1(
    status: str | None = None,
    q: str | None = None,
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    return _legacy().api_admin_users(status=status, q=q, admin=admin)


@router.post("/admin/users/{uid}/approve")
def post_admin_approve_v1(
    uid: int,
    payload: dict[str, Any] = Body(default={}),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_approve_user(uid=uid, payload=payload, admin=admin)


@router.post("/admin/users/{uid}/suspend")
def post_admin_suspend_v1(
    uid: int,
    payload: dict[str, Any] = Body(default={}),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_suspend_user(uid=uid, payload=payload, admin=admin)


@router.post("/admin/users/{uid}/expire")
def post_admin_expire_v1(
    uid: int,
    payload: dict[str, Any] = Body(default={}),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_expire_user(uid=uid, payload=payload, admin=admin)


@router.post("/admin/users/{uid}/credits")
def post_admin_credits_v1(
    uid: int,
    payload: dict[str, Any] = Body(...),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_credits_user(uid=uid, payload=payload, admin=admin)


@router.get("/admin/payments")
def get_admin_payments_v1(
    status: str | None = None,
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    return _legacy().api_admin_payments(status=status, admin=admin)


@router.post("/admin/payments/{pid}/review")
def post_admin_review_payment_v1(
    pid: int,
    payload: dict[str, Any] = Body(...),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_review_payment(pid=pid, payload=payload, admin=admin)


@router.get("/admin/audit")
def get_admin_audit_v1(
    limit: int = 100,
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_audit(limit=limit, admin=admin)


@router.get("/admin/referrals")
def get_admin_referrals_v1(admin: dict[str, Any] = Depends(require_admin_v1)) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_referrals(admin=admin)


@router.patch("/admin/referrals/config")
def patch_admin_referrals_config_v1(
    payload: dict[str, Any] = Body(...),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_referrals_config(payload=payload, admin=admin)


@router.patch("/admin/plans/{plan_code}")
def patch_admin_plan_v1(
    plan_code: str,
    payload: dict[str, Any] = Body(...),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_update_plan(plan_code=plan_code, payload=payload, admin=admin)


@router.get("/admin/errores")
def get_admin_errores_v1(
    estado: str | None = None,
    origen: str | None = None,
    limite: int = 80,
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    return _legacy().api_admin_listar_errores(
        estado=estado,
        origen=origen,
        limite=limite,
        admin=admin,
    )


@router.post("/admin/errores/{error_id}/resolver")
def post_admin_resolver_error_v1(
    error_id: int,
    payload: dict[str, Any] = Body(default={}),
    admin: dict[str, Any] = Depends(require_admin_v1),
) -> Any:
    import server as legacy_server

    return legacy_server.api_admin_resolver_error(
        error_id=error_id,
        payload=payload,
        admin=admin,
    )


@router.get("/excel")
def get_excel_v1(
    fecha: str | None = None,
    user: dict[str, Any] = Depends(require_active_subscription_v1),
) -> Any:
    return _legacy().excel(fecha=fecha, user=user)
