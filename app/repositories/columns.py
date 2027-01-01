"""Proyecciones explícitas de columnas SQL compartidas (SQLite y PostgreSQL 16).

Asegura proyecciones de columnas explícitas en toda la capa de producción (AGENTS.md §9).
"""
from __future__ import annotations

from typing import Any

USERS_COLS = (
    "id, email, nombre, telefono, password_hash, role, status, "
    "created_at, updated_at, last_login_at, referral_code, referred_by_user_id"
)

SUBSCRIPTIONS_COLS = (
    "id, user_id, plan_code, status, starts_at, expires_at, "
    "extra_ai_credits, addons_json, approved_by, notes, updated_at"
)

SUBSCRIPTIONS_S_COLS = (
    "s.id, s.user_id, s.plan_code, s.status, s.starts_at, s.expires_at, "
    "s.extra_ai_credits, s.addons_json, s.approved_by, s.notes, s.updated_at"
)

USER_RISK_CONFIG_COLS = (
    "user_id, bankroll, cap_diario_pct, kelly_fraction, updated_at"
)

PLANS_COLS = (
    "code, nombre, precio_mensual_usd, ai_monthly_limit, "
    "max_tickets_diarios, features_json, activo"
)

PAYMENT_RECORDS_COLS = (
    "id, user_id, plan_code, monto_usd, metodo, referencia, comprobante_nota, "
    "dias_solicitados, addons_solicitados_json, status, reviewed_by, reviewed_at, "
    "rejection_reason, created_at, precio_base_usd, descuento_referidos_usd, reward_ids_json"
)

PAYMENT_RECORDS_PR_COLS = (
    "pr.id, pr.user_id, pr.plan_code, pr.monto_usd, pr.metodo, pr.referencia, "
    "pr.comprobante_nota, pr.dias_solicitados, pr.addons_solicitados_json, pr.status, "
    "pr.reviewed_by, pr.reviewed_at, pr.rejection_reason, pr.created_at, "
    "pr.precio_base_usd, pr.descuento_referidos_usd, pr.reward_ids_json"
)

AUDIT_ADMIN_LOGS_A_COLS = (
    "a.id, a.admin_user_id, a.target_user_id, a.accion, a.detalle_json, a.created_at"
)

TICKETS_COLS = (
    "id, fecha, stake, cuota_total, prob_conjunta, patas_json, resultado, beneficio, "
    "notas, importe_devuelto, liquidado_at, regla_liquidacion_version, idempotency_key, "
    "piernas_estado_json, es_activo, user_id"
)

AUDITORIA_ACTIVACION_COLS = (
    "id, evento, activacion_at, activacion_anterior, code_version, "
    "config_version, motivo, origen, created_at"
)

PREDICCIONES_CAPTURAS_COLS = (
    "id, capture_uid, version_captura, game_id, fecha_partido, hora_inicio, inicio_iso, "
    "prediccion_at, mercado, mercado_canonico, seleccion, linea, linea_clave, "
    "probabilidad_modelo, prob_mercado_novig, cuota_ejecutable, bookmaker, fuente_cuota, "
    "cuota_captured_at, tipo_temporal_cuota, model_version, config_version, "
    "estado_temporal, payload_reproducible_json, inmutable"
)

PICKS_ALL_COLS = (
    "id, fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real, "
    "linea_alt, home_nombre, away_nombre, estado, resultado, marcador, model_version, "
    "linea_clave, prob_mercado_novig, cuota_es_real, is_legacy, n_muestra, "
    "cuota_apertura, cuota_cierre, mercado_original, mercado_canonico, linea_canonica, "
    "cuota_ejecutable, ev_real, categoria, es_recomendado, motivo_rechazo, tipo_cuota, "
    "cuota_es_directa, cuota_es_sintetica, cuota_fresca, fuente_cuota, bookmaker_cuota, "
    "cuota_captured_at, odds_event_id, stake_asignado, importe_devuelto, beneficio_neto, "
    "fraccion_ganada, fraccion_perdida, fraccion_devuelta, fuente_resultado, liquidado_at, "
    "regla_liquidacion_version, autorizado_operativo, motivos_bloqueo_op, kelly_teorico, "
    "stake_teorico, stake_aprobado, cuota_tomada, cuota_apertura_at, cuota_tomada_at, "
    "cuota_cierre_at, prob_entrada_novig, prob_cierre_novig, clv_cuota_pct, clv_prob, "
    "movimiento_linea, clv_metodo, clv_estado, clv_fuentes_json, prediccion_captura_id, "
    "prediccion_at"
)

AGENTE_PICKS_COLS = (
    "id, fecha, game_id, liga, partido, mercado, seleccion, linea, cuota, probabilidad, "
    "ev_real, rol, perfil, modelo_analista, modelo_auditor, consenso_estado, confianza, "
    "razon, home_nombre, away_nombre, odds_event_id, resultado, marcador, beneficio_u, "
    "created_at, liquidado_at, user_id"
)

REFERRALS_COLS = (
    "id, referrer_user_id, referred_user_id, status, reward_pct, reward_usd, "
    "qualified_at, created_at"
)


def resolve_existing_columns(conn: Any, table_name: str, canonical_cols: str) -> str:
    """Intersecta una lista canónica de columnas con las presentes en un backup SQLite antiguo."""
    import db_adapter as DBA

    if DBA.es_postgres():
        return canonical_cols
    try:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing = {str(r[1]) for r in rows}
        if not existing:
            return canonical_cols
        cols = [c.strip() for c in canonical_cols.split(",") if c.strip() in existing]
        return ", ".join(cols) if cols else canonical_cols
    except Exception:
        return canonical_cols
