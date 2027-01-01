"""Controlador MVC /api/v1/billing/* inyectado con BillingApplicationService."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, status

from app.api.deps import get_billing_service
from app.api.v1.schemas.billing import (
    BillingPlansOut,
    ReportPaymentRequest,
    UserPaymentsOut,
)
from app.core.security import get_current_user_v1
from app.services.billing_service import BillingApplicationService

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/plans", response_model=BillingPlansOut)
def list_plans_v1(
    service: BillingApplicationService = Depends(get_billing_service),
) -> BillingPlansOut:
    """Retorna los planes comerciales activos."""
    return BillingPlansOut(plans=service.list_active_plans())


@router.get("/my_payments", response_model=UserPaymentsOut)
def list_my_payments_v1(
    user: dict[str, Any] = Depends(get_current_user_v1),
    service: BillingApplicationService = Depends(get_billing_service),
) -> UserPaymentsOut:
    """Retorna los reportes de pago del usuario autenticado."""
    return UserPaymentsOut(payments=service.list_user_payments(int(user["id"])))


@router.post("/report_payment", status_code=status.HTTP_201_CREATED)
def report_payment_v1(
    payload: ReportPaymentRequest,
    user: dict[str, Any] = Depends(get_current_user_v1),
    service: BillingApplicationService = Depends(get_billing_service),
) -> dict[str, Any]:
    """Registra un comprobante de pago para revisión administrativa."""
    rec = service.report_payment(
        user_id=int(user["id"]),
        plan_code=payload.plan_code,
        monto_usd=payload.monto_usd,
        metodo=payload.metodo,
        referencia=payload.referencia,
        comprobante_nota=payload.comprobante_nota,
        dias_solicitados=payload.dias_solicitados,
        addons_solicitados=payload.addons_solicitados,
        usar_descuento_referidos=payload.usar_descuento_referidos,
    )
    try:
        import server as legacy_server

        legacy_server._publicar_evento_sse(
            "admin_update",
            {"tipo": "payment_reported", "user_id": int(user["id"]), "payment_id": rec.get("id")},
        )
    except Exception:
        pass
    return rec
