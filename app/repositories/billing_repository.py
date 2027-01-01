"""Repositorio OOP de planes comerciales y pagos del usuario."""
from __future__ import annotations

from typing import Any

from app.domain.entities.models import PlanEntity
from app.repositories.base import BaseRepository

_PLAN_COLUMNS = (
    "code, nombre, precio_mensual_usd, ai_monthly_limit, "
    "max_tickets_diarios, features_json, activo"
)

_PAYMENT_COLUMNS = (
    "id, user_id, plan_code, monto_usd, metodo, referencia, comprobante_nota, "
    "dias_solicitados, addons_solicitados_json, status, reviewed_by, reviewed_at, "
    "rejection_reason, created_at, precio_base_usd, descuento_referidos_usd, reward_ids_json"
)


class BillingRepository(BaseRepository):
    """Consultas con columnas explícitas sobre plans y payment_records."""

    def list_active_plans(self) -> list[PlanEntity]:
        """Lista los planes activos ordenados por precio mensual ascendente."""
        sql = (
            f"SELECT {_PLAN_COLUMNS} FROM plans "
            "WHERE activo = 1 "
            "ORDER BY precio_mensual_usd ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()

        return [
            PlanEntity(
                code=str(row["code"]),
                nombre=str(row["nombre"]),
                precio_mensual_usd=float(row["precio_mensual_usd"] or 0.0),
                ai_monthly_limit=int(row["ai_monthly_limit"] or 0),
                max_tickets_diarios=int(row["max_tickets_diarios"] or 20),
                features=self._parse_json_dict(row["features_json"]),
                activo=bool(row["activo"]),
            )
            for row in rows
        ]

    def list_user_payments(self, user_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
        """Lista los reportes de pago recientes del usuario indicado."""
        safe_lim = max(1, min(200, int(limit)))
        sql = (
            f"SELECT {_PAYMENT_COLUMNS} FROM payment_records "
            "WHERE user_id = ? "
            "ORDER BY id DESC "
            "LIMIT ?"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, (int(user_id), safe_lim)).fetchall()

        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["addons_solicitados"] = self._parse_json_list(
                item.get("addons_solicitados_json")
            )
            out.append(item)
        return out
