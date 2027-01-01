"""Servicio de aplicación OOP para planes comerciales y pagos del usuario."""
from __future__ import annotations

from typing import Any

import billing_admin_service as BILL
from app.core.errors import AppError
from app.domain.ports.repositories import BillingRepositoryPort


class BillingApplicationService:
    """Orquesta consulta de planes, historial de pagos y reporte de comprobantes."""

    def __init__(self, billing_repo: BillingRepositoryPort) -> None:
        self._billing_repo = billing_repo

    def list_active_plans(self) -> list[dict[str, Any]]:
        """Retorna los planes activos serializados."""
        return [plan.to_dict() for plan in self._billing_repo.list_active_plans()]

    def list_user_payments(self, user_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
        """Retorna el historial de reportes de pago del usuario."""
        return self._billing_repo.list_user_payments(int(user_id), limit=limit)

    def report_payment(
        self,
        *,
        user_id: int,
        plan_code: str,
        monto_usd: float,
        metodo: str,
        referencia: str,
        comprobante_nota: str = "",
        dias_solicitados: int = 30,
        addons_solicitados: list[str] | None = None,
        usar_descuento_referidos: bool = True,
    ) -> dict[str, Any]:
        """Registra un reporte de pago con validación de dominio."""
        try:
            rec: dict[str, Any] = BILL.reportar_pago_usuario(
                user_id=int(user_id),
                plan_code=plan_code,
                monto_usd=float(monto_usd),
                metodo=metodo,
                referencia=referencia,
                comprobante_nota=comprobante_nota,
                dias_solicitados=int(dias_solicitados),
                addons_solicitados=addons_solicitados or [],
                aplicar_descuento_referidos=usar_descuento_referidos,
            )
            return rec
        except ValueError as exc:
            raise AppError(
                "ERR_PAGO_DATOS_INVALIDOS",
                str(exc),
                status_code=400,
                accion="Revisa el plan, monto, método y referencia del pago.",
            ) from exc
