"""Servicio de Suscripciones, Cobros Semiautomáticos y Panel Administrativo Multi-Tenant."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

import auth_service as AUTH
import catalogo_ligas as CL
import db_adapter as DBA
import historial as H
import referral_service as REF
from app.repositories.columns import (
    AUDIT_ADMIN_LOGS_A_COLS,
    PAYMENT_RECORDS_COLS,
    PAYMENT_RECORDS_PR_COLS,
    PLANS_COLS,
    SUBSCRIPTIONS_COLS,
)

ADDONS_DISPONIBLES = (
    {"code": "addon_chatbot_ia", "nombre": "Chatbot IA Conversacional", "descripcion": "Consultas interactivas sobre el motor real"},
    {"code": "addon_cuotas_personales", "nombre": "Cuotas de Casa Propia", "descripcion": "Ajuste privado de cuotas y EV"},
    {"code": "addon_export_excel", "nombre": "Exportación Excel Pro", "descripcion": "Descarga completa de jornada en Excel"},
    {"code": "addon_clv_pro", "nombre": "Módulo CLV y Auditoría", "descripcion": "Acceso a métricas CLV avanzadas"},
    {"code": "addon_alertas_telegram", "nombre": "Alertas Telegram en Vivo", "descripcion": "Notificaciones de valor EV+ y liquidación"},
)


def _ahora_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _ahora_iso() -> str:
    return _ahora_utc().isoformat(timespec="seconds")


def _registrar_auditoria(c: sqlite3.Connection, admin_id: int, target_uid: int | None, accion: str, detalle: dict) -> None:
    c.execute(
        """INSERT INTO audit_admin_logs (admin_user_id, target_user_id, accion, detalle_json, created_at)
           VALUES (?,?,?,?,?)""",
        (int(admin_id), int(target_uid) if target_uid is not None else None, accion, json.dumps(detalle, ensure_ascii=False), _ahora_iso()),
    )


def listar_planes() -> dict:
    with H._conn() as c:
        rows = [dict(r) for r in c.execute(f"SELECT {PLANS_COLS} FROM plans WHERE activo=1 ORDER BY precio_mensual_usd ASC").fetchall()]
        cfg_ref = REF.obtener_config_referidos(c)
    activas_map = {x["slug"]: x["nombre"] for x in CL.ligas_activas()}
    for r in rows:
        try:
            feats = json.loads(r.pop("features_json", "{}"))
        except Exception:
            feats = {}
        r["features"] = feats
        lp = feats.get("ligas_permitidas")
        if isinstance(lp, list) and any(str(x).upper() == "ALL" for x in lp):
            slugs_p = list(activas_map.keys())
            r["todas_las_ligas"] = True
        elif isinstance(lp, list) and lp:
            slugs_p = [s for s in lp if s in activas_map]
            r["todas_las_ligas"] = False
        else:
            slugs_p = CL.slugs_por_tier(r["code"])
            r["todas_las_ligas"] = r["code"] == "vip"
        r["ligas_permitidas"] = slugs_p
        r["ligas_nombres"] = [activas_map[s] for s in slugs_p if s in activas_map]
        r["total_ligas"] = len(slugs_p)
    return {
        "planes": rows,
        "addons": list(ADDONS_DISPONIBLES),
        "metodos_pago": sorted(AUTH.METODOS_PAGO),
        "referidos_config": cfg_ref,
        "catalogo_ligas": CL.ligas_activas(),
    }


def actualizar_plan_admin(
    admin_id: int,
    plan_code: str,
    *,
    nombre: str | None = None,
    precio_mensual_usd: float | None = None,
    ai_monthly_limit: int | None = None,
    ligas_permitidas: list[str] | None = None,
) -> dict:
    pcode = str(plan_code or "").strip().lower()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"SELECT {PLANS_COLS} FROM plans WHERE code=?", (pcode,)).fetchone()
        if not row:
            raise ValueError(f"Plan no encontrado: {pcode}")
        try:
            feats = json.loads(row["features_json"] or "{}")
        except Exception:
            feats = {}
        nom_f = str(nombre).strip() if nombre is not None and str(nombre).strip() else row["nombre"]
        pre_f = round(max(0.0, float(precio_mensual_usd)), 2) if precio_mensual_usd is not None else float(row["precio_mensual_usd"])
        ai_f = max(0, int(ai_monthly_limit)) if ai_monthly_limit is not None else int(row["ai_monthly_limit"])
        if ligas_permitidas is not None:
            activas = {x["slug"] for x in CL.ligas_activas()}
            if any(str(x).strip().upper() == "ALL" for x in ligas_permitidas):
                feats["ligas_permitidas"] = ["ALL"]
            else:
                feats["ligas_permitidas"] = [str(x).strip() for x in ligas_permitidas if str(x).strip() in activas]
        c.execute(
            "UPDATE plans SET nombre=?, precio_mensual_usd=?, ai_monthly_limit=?, features_json=? WHERE code=?",
            (nom_f, pre_f, ai_f, json.dumps(feats, ensure_ascii=False), pcode),
        )
        _registrar_auditoria(
            c, admin_id, None, "UPDATE_PLAN",
            {"plan_code": pcode, "precio_mensual_usd": pre_f, "ai_monthly_limit": ai_f, "ligas_permitidas": feats.get("ligas_permitidas")},
        )
    return listar_planes()


def reportar_pago_usuario(
    user_id: int,
    *,
    plan_code: str,
    monto_usd: float,
    metodo: str,
    referencia: str,
    comprobante_nota: str = "",
    dias_solicitados: int = 30,
    addons_solicitados: list[str] | None = None,
    aplicar_descuento_referidos: bool = True,
) -> dict:
    met = str(metodo or "").strip().upper()
    if met not in AUTH.METODOS_PAGO:
        raise ValueError(f"Método de pago inválido. Permitidos: {', '.join(sorted(AUTH.METODOS_PAGO))}")
    ref = str(referencia or "").strip()
    if len(ref) < 3 or len(ref) > 100:
        raise ValueError("La referencia de pago debe tener entre 3 y 100 caracteres.")
    monto = round(float(monto_usd or 0.0), 2)
    if monto <= 0.0 or monto > 100_000.0:
        raise ValueError("El monto debe ser mayor a $0.00.")
    dias = int(dias_solicitados or 30)
    if dias < 1 or dias > 365:
        raise ValueError("Los días solicitados deben estar entre 1 y 365.")
    pcode = str(plan_code or "basico").strip().lower()
    addons_clean = [str(a).strip() for a in (addons_solicitados or []) if str(a).strip()]
    ahora = _ahora_iso()

    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        DBA.bloquear_usuario_en_conn(c, int(user_id))
        u = c.execute("SELECT id FROM users WHERE id=?", (int(user_id),)).fetchone()
        if not u:
            raise ValueError("Usuario no encontrado.")
        p = c.execute("SELECT code, precio_mensual_usd FROM plans WHERE code=? AND activo=1", (pcode,)).fetchone()
        if not p:
            raise ValueError(f"Plan no encontrado: {pcode}")
        precio_base = round(float(p["precio_mensual_usd"] or monto) * (dias / 30.0), 2)
        desc_usd = 0.0
        reward_ids: list[int] = []
        if aplicar_descuento_referidos and precio_base > 0:
            desc_info = REF.calcular_descuento_disponible_en_conn(c, int(user_id), precio_base)
            desc_usd = float(desc_info["descuento_usd"])
            reward_ids = list(desc_info["reward_ids"])

        cur = c.execute(
            """INSERT INTO payment_records
               (user_id, plan_code, monto_usd, precio_base_usd, descuento_referidos_usd, reward_ids_json,
                metodo, referencia, comprobante_nota, dias_solicitados, addons_solicitados_json, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,'PENDING',?)""",
            (
                int(user_id), pcode, monto, precio_base, desc_usd,
                json.dumps(reward_ids, ensure_ascii=False),
                met, ref,
                str(comprobante_nota or "").strip()[:300],
                dias, json.dumps(addons_clean, ensure_ascii=False), ahora,
            ),
        )
        pid = int(cur.lastrowid)
        if reward_ids:
            REF.reservar_recompensas_en_pago_en_conn(c, reward_ids, pid)
        row = dict(c.execute(f"SELECT {PAYMENT_RECORDS_COLS} FROM payment_records WHERE id=?", (pid,)).fetchone())
    row["addons_solicitados"] = json.loads(row.pop("addons_solicitados_json", "[]"))
    row["reward_ids"] = json.loads(row.pop("reward_ids_json", "[]") or "[]")
    return row


def listar_pagos_usuario(user_id: int) -> list[dict]:
    with H._conn() as c:
        rows = [
            dict(r)
            for r in c.execute(
                f"SELECT {PAYMENT_RECORDS_COLS} FROM payment_records WHERE user_id=? ORDER BY id DESC LIMIT 50",
                (int(user_id),),
            ).fetchall()
        ]
    for r in rows:
        try:
            r["addons_solicitados"] = json.loads(r.pop("addons_solicitados_json", "[]"))
        except Exception:
            r["addons_solicitados"] = []
    return rows


def _aplicar_activacion_en_conn(
    c: sqlite3.Connection,
    *,
    admin_id: int,
    target_user_id: int,
    plan_code: str | None = None,
    dias: int = 30,
    addons: list[str] | None = None,
    extra_ai_credits: int = 0,
    notes: str = "",
) -> None:
    uid = int(target_user_id)
    u_row = c.execute("SELECT id, role, status FROM users WHERE id=?", (uid,)).fetchone()
    if not u_row:
        raise ValueError("Usuario objetivo no encontrado.")

    sub = c.execute(f"SELECT {SUBSCRIPTIONS_COLS} FROM subscriptions WHERE user_id=?", (uid,)).fetchone()
    ahora_dt = _ahora_utc()
    ahora_iso = ahora_dt.isoformat(timespec="seconds")

    pcode = str(plan_code or (sub["plan_code"] if sub else "basico")).strip().lower()
    if not c.execute("SELECT code FROM plans WHERE code=?", (pcode,)).fetchone():
        raise ValueError(f"Plan inválido: {pcode}")

    dias_i = max(1, min(3650, int(dias or 30)))
    base_dt = ahora_dt
    if sub and sub["status"] == "ACTIVE" and sub["expires_at"]:
        try:
            prev_exp = dt.datetime.fromisoformat(str(sub["expires_at"]).replace("Z", "+00:00"))
            if prev_exp.tzinfo is None:
                prev_exp = prev_exp.replace(tzinfo=dt.timezone.utc)
            if prev_exp > ahora_dt:
                base_dt = prev_exp
        except Exception:
            pass
    nueva_exp = (base_dt + dt.timedelta(days=dias_i)).isoformat(timespec="seconds")

    if addons is not None:
        addons_final = sorted({str(a).strip() for a in addons if str(a).strip()})
    elif sub:
        try:
            addons_final = json.loads(sub["addons_json"] or "[]")
        except Exception:
            addons_final = []
    else:
        addons_final = []

    prev_credits = int(sub["extra_ai_credits"] or 0) if sub else 0
    new_credits = max(0, prev_credits + int(extra_ai_credits or 0))
    starts_at = (sub["starts_at"] if (sub and sub["starts_at"]) else ahora_iso)

    c.execute("UPDATE users SET status='ACTIVE', updated_at=? WHERE id=?", (ahora_iso, uid))
    c.execute(
        """INSERT INTO subscriptions
           (user_id, plan_code, status, starts_at, expires_at, extra_ai_credits, addons_json, approved_by, notes, updated_at)
           VALUES (?, ?, 'ACTIVE', ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             plan_code=excluded.plan_code,
             status='ACTIVE',
             starts_at=COALESCE(subscriptions.starts_at, excluded.starts_at),
             expires_at=excluded.expires_at,
             extra_ai_credits=excluded.extra_ai_credits,
             addons_json=excluded.addons_json,
             approved_by=excluded.approved_by,
             notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE subscriptions.notes END,
             updated_at=excluded.updated_at""",
        (uid, pcode, starts_at, nueva_exp, new_credits, json.dumps(addons_final, ensure_ascii=False), int(admin_id), str(notes or "")[:300], ahora_iso),
    )


def aprobar_o_renovar_usuario(
    admin_id: int,
    target_user_id: int,
    *,
    plan_code: str | None = None,
    dias: int = 30,
    addons: list[str] | None = None,
    extra_ai_credits: int = 0,
    notes: str = "",
) -> dict:
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _aplicar_activacion_en_conn(
            c,
            admin_id=admin_id,
            target_user_id=target_user_id,
            plan_code=plan_code,
            dias=dias,
            addons=addons,
            extra_ai_credits=extra_ai_credits,
            notes=notes,
        )
        _registrar_auditoria(
            c,
            admin_id,
            target_user_id,
            "APPROVE_OR_RENEW",
            {"plan_code": plan_code, "dias": dias, "addons": addons, "extra_ai_credits": extra_ai_credits, "notes": notes},
        )
    return AUTH.obtener_usuario_completo(target_user_id) or {}


def suspender_usuario(admin_id: int, target_user_id: int, *, motivo: str = "Suspendido por administración") -> dict:
    if int(admin_id) == int(target_user_id):
        raise ValueError("No puedes suspender tu propia cuenta de administrador.")
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        u = c.execute("SELECT id, role FROM users WHERE id=?", (int(target_user_id),)).fetchone()
        if not u:
            raise ValueError("Usuario no encontrado.")
        c.execute("UPDATE users SET status='SUSPENDED', updated_at=? WHERE id=?", (ahora, int(target_user_id)))
        c.execute(
            "UPDATE subscriptions SET status='SUSPENDED', notes=?, updated_at=? WHERE user_id=?",
            (str(motivo or "")[:300], ahora, int(target_user_id)),
        )
        c.execute(
            "UPDATE refresh_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
            (ahora, int(target_user_id)),
        )
        _registrar_auditoria(c, admin_id, target_user_id, "SUSPEND_USER", {"motivo": motivo})
    return AUTH.obtener_usuario_completo(target_user_id) or {}


def quitar_acceso_por_atraso(admin_id: int, target_user_id: int, *, motivo: str = "Atraso / mora en suscripción") -> dict:
    if int(admin_id) == int(target_user_id):
        raise ValueError("No puedes expirar tu propia cuenta de administrador.")
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        u = c.execute("SELECT id FROM users WHERE id=?", (int(target_user_id),)).fetchone()
        if not u:
            raise ValueError("Usuario no encontrado.")
        c.execute("UPDATE users SET status='EXPIRED', updated_at=? WHERE id=?", (ahora, int(target_user_id)))
        c.execute(
            "UPDATE subscriptions SET status='EXPIRED', expires_at=?, notes=?, updated_at=? WHERE user_id=?",
            (ahora, str(motivo or "")[:300], ahora, int(target_user_id)),
        )
        _registrar_auditoria(c, admin_id, target_user_id, "EXPIRE_OVERDUE", {"motivo": motivo})
    return AUTH.obtener_usuario_completo(target_user_id) or {}


def otorgar_creditos_ia(admin_id: int, target_user_id: int, delta_creditos: int, *, motivo: str = "Ajuste de créditos IA") -> dict:
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        sub = c.execute("SELECT extra_ai_credits FROM subscriptions WHERE user_id=?", (int(target_user_id),)).fetchone()
        if not sub:
            raise ValueError("Suscripción no encontrada para este usuario.")
        nuevo = max(0, int(sub["extra_ai_credits"] or 0) + int(delta_creditos))
        c.execute(
            "UPDATE subscriptions SET extra_ai_credits=?, updated_at=? WHERE user_id=?",
            (nuevo, ahora, int(target_user_id)),
        )
        _registrar_auditoria(
            c, admin_id, target_user_id, "ADJUST_AI_CREDITS", {"delta": int(delta_creditos), "nuevo_saldo": nuevo, "motivo": motivo}
        )
    return AUTH.obtener_usuario_completo(target_user_id) or {}


def listar_usuarios_admin(*, status: str | None = None, q: str | None = None) -> list[dict]:
    AUTH.sincronizar_expiraciones_mora()
    ym = _ahora_utc().strftime("%Y-%m")
    with H._conn() as c:
        sql = """
            SELECT u.id, u.email, u.nombre, u.telefono, u.role, u.status, u.created_at, u.last_login_at,
                   s.plan_code, s.status AS sub_status, s.starts_at, s.expires_at, s.extra_ai_credits, s.addons_json, s.notes,
                   p.nombre AS plan_nombre, p.ai_monthly_limit,
                   r.bankroll,
                   (SELECT COUNT(*) FROM payment_records pr WHERE pr.user_id = u.id AND pr.status = 'PENDING') AS pagos_pendientes,
                   (SELECT COUNT(*) FROM tickets tk WHERE tk.user_id = u.id) AS total_tickets,
                   (SELECT COALESCE(SUM(costo_creditos), 0) FROM ai_usage_ledger al WHERE al.user_id = u.id AND al.periodo_ym = ?) AS ai_usado_mes
            FROM users u
            LEFT JOIN subscriptions s ON s.user_id = u.id
            LEFT JOIN plans p ON p.code = s.plan_code
            LEFT JOIN user_risk_config r ON r.user_id = u.id
            WHERE 1=1
        """
        params: list = [ym]
        if status and status.upper() != "TODOS":
            sql += " AND u.status = ?"
            params.append(status.upper())
        if q and q.strip():
            like = f"%{q.strip().lower()}%"
            sql += " AND (LOWER(u.email) LIKE ? OR LOWER(u.nombre) LIKE ? OR LOWER(COALESCE(u.telefono, '')) LIKE ?)"
            params.extend([like, like, like])
        sql += " ORDER BY CASE u.status WHEN 'PENDING_APPROVAL' THEN 0 WHEN 'EXPIRED' THEN 1 WHEN 'ACTIVE' THEN 2 ELSE 3 END, u.id DESC"
        rows = [dict(r) for r in c.execute(sql, params).fetchall()]

    for r in rows:
        try:
            r["addons"] = json.loads(r.pop("addons_json", "[]") or "[]")
        except Exception:
            r["addons"] = []
    return rows


def listar_pagos_admin(*, status: str | None = None) -> list[dict]:
    with H._conn() as c:
        sql = f"""
            SELECT {PAYMENT_RECORDS_PR_COLS}, u.email AS user_email, u.nombre AS user_nombre, u.telefono AS user_telefono, u.status AS user_status
            FROM payment_records pr
            JOIN users u ON u.id = pr.user_id
            WHERE 1=1
        """
        params: list = []
        if status and status.upper() != "TODOS":
            sql += " AND pr.status = ?"
            params.append(status.upper())
        sql += " ORDER BY CASE pr.status WHEN 'PENDING' THEN 0 ELSE 1 END, pr.id DESC LIMIT 200"
        rows = [dict(r) for r in c.execute(sql, params).fetchall()]
    for r in rows:
        try:
            r["addons_solicitados"] = json.loads(r.pop("addons_solicitados_json", "[]") or "[]")
        except Exception:
            r["addons_solicitados"] = []
    return rows


def revisar_pago_admin(
    admin_id: int,
    payment_id: int,
    *,
    aprobar: bool,
    dias_otorgados: int | None = None,
    plan_code: str | None = None,
    addons: list[str] | None = None,
    extra_ai_credits: int = 0,
    rejection_reason: str = "",
) -> dict:
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        pr = c.execute(f"SELECT {PAYMENT_RECORDS_COLS} FROM payment_records WHERE id=?", (int(payment_id),)).fetchone()
        if not pr:
            raise ValueError("Registro de pago no encontrado.")
        if pr["status"] != "PENDING":
            raise ValueError(f"Este pago ya fue procesado ({pr['status']}).")

        uid = int(pr["user_id"])
        if aprobar:
            dias = int(dias_otorgados if dias_otorgados is not None else pr["dias_solicitados"])
            pcode = str(plan_code or pr["plan_code"])
            if addons is None:
                try:
                    req_addons = json.loads(pr["addons_solicitados_json"] or "[]")
                except Exception:
                    req_addons = []
                sub_prev = c.execute("SELECT addons_json FROM subscriptions WHERE user_id=?", (uid,)).fetchone()
                try:
                    prev_addons = json.loads(sub_prev["addons_json"] or "[]") if sub_prev else []
                except Exception:
                    prev_addons = []
                addons_eff = sorted(set(prev_addons) | set(req_addons))
            else:
                addons_eff = addons

            _aplicar_activacion_en_conn(
                c,
                admin_id=admin_id,
                target_user_id=uid,
                plan_code=pcode,
                dias=dias,
                addons=addons_eff,
                extra_ai_credits=extra_ai_credits,
                notes=f"Pago aprobado #{payment_id} ({pr['metodo']} ref {pr['referencia']})",
            )
            c.execute(
                "UPDATE payment_records SET status='APPROVED', reviewed_by=?, reviewed_at=? WHERE id=?",
                (int(admin_id), ahora, int(payment_id)),
            )
            ref_cred = REF.acreditar_referido_al_aprobar_pago_en_conn(c, uid)
            _registrar_auditoria(
                c, admin_id, uid, "APPROVE_PAYMENT",
                {"payment_id": int(payment_id), "monto_usd": float(pr["monto_usd"]), "plan_code": pcode, "dias": dias, "referido_acreditado": ref_cred},
            )
        else:
            motivo = str(rejection_reason or "Referencia no verificada").strip()[:300]
            c.execute(
                "UPDATE payment_records SET status='REJECTED', reviewed_by=?, reviewed_at=?, rejection_reason=? WHERE id=?",
                (int(admin_id), ahora, motivo, int(payment_id)),
            )
            REF.liberar_recompensas_de_pago_en_conn(c, int(payment_id))
            _registrar_auditoria(
                c, admin_id, uid, "REJECT_PAYMENT",
                {"payment_id": int(payment_id), "motivo": motivo},
            )
        row_out = dict(c.execute(f"SELECT {PAYMENT_RECORDS_COLS} FROM payment_records WHERE id=?", (int(payment_id),)).fetchone())
    row_out["addons_solicitados"] = json.loads(row_out.pop("addons_solicitados_json", "[]") or "[]")
    return {"ok": True, "payment": row_out, "user": AUTH.obtener_usuario_completo(uid)}


def obtener_metricas_admin() -> dict:
    AUTH.sincronizar_expiraciones_mora()
    ahora_dt = _ahora_utc()
    ahora_iso = ahora_dt.isoformat(timespec="seconds")
    pronto_iso = (ahora_dt + dt.timedelta(days=3)).isoformat(timespec="seconds")
    ym = ahora_dt.strftime("%Y-%m")
    mes_ini = ahora_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    mes_fin = (
        mes_ini.replace(year=mes_ini.year + 1, month=1)
        if mes_ini.month == 12
        else mes_ini.replace(month=mes_ini.month + 1)
    )
    mes_ini_iso = mes_ini.isoformat(timespec="seconds")
    mes_fin_iso = mes_fin.isoformat(timespec="seconds")

    with H._conn() as c:
        por_estado = dict(
            c.execute("SELECT status, COUNT(*) FROM users WHERE role != 'admin' GROUP BY status").fetchall()
        )
        por_vencer = int(
            c.execute(
                """SELECT COUNT(*) FROM subscriptions s
                   JOIN users u ON u.id = s.user_id
                   WHERE u.role != 'admin' AND s.status='ACTIVE'
                     AND s.expires_at IS NOT NULL AND s.expires_at > ? AND s.expires_at <= ?""",
                (ahora_iso, pronto_iso),
            ).fetchone()[0]
            or 0
        )
        pagos_pend = int(
            c.execute("SELECT COUNT(*) FROM payment_records WHERE status='PENDING'").fetchone()[0] or 0
        )
        ing_total = float(
            c.execute("SELECT COALESCE(SUM(monto_usd), 0) FROM payment_records WHERE status='APPROVED'").fetchone()[0] or 0.0
        )
        ing_mes = float(
            c.execute(
                """SELECT COALESCE(SUM(monto_usd), 0)
                   FROM payment_records
                   WHERE status='APPROVED'
                     AND COALESCE(reviewed_at, created_at) >= ?
                     AND COALESCE(reviewed_at, created_at) < ?""",
                (mes_ini_iso, mes_fin_iso),
            ).fetchone()[0]
            or 0.0
        )
        ai_mes = int(
            c.execute(
                "SELECT COALESCE(SUM(costo_creditos), 0) FROM ai_usage_ledger WHERE periodo_ym=?",
                (ym,),
            ).fetchone()[0]
            or 0
        )
        tickets_total = int(c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] or 0)

    return {
        "usuarios": {
            "activos": int(por_estado.get("ACTIVE", 0)),
            "pendientes": int(por_estado.get("PENDING_APPROVAL", 0)),
            "vencidos": int(por_estado.get("EXPIRED", 0)),
            "suspendidos": int(por_estado.get("SUSPENDED", 0)),
            "por_vencer_3d": por_vencer,
        },
        "pagos_pendientes": pagos_pend,
        "ingresos_usd_total": round(ing_total, 2),
        "ingresos_usd_mes": round(ing_mes, 2),
        "consultas_ia_mes": ai_mes,
        "tickets_totales": tickets_total,
    }


def listar_auditoria_admin(limit: int = 100) -> list[dict]:
    with H._conn() as c:
        rows = [
            dict(r)
            for r in c.execute(
                f"""SELECT {AUDIT_ADMIN_LOGS_A_COLS}, adm.email AS admin_email, tgt.email AS target_email
                   FROM audit_admin_logs a
                   LEFT JOIN users adm ON adm.id = a.admin_user_id
                   LEFT JOIN users tgt ON tgt.id = a.target_user_id
                   ORDER BY a.id DESC LIMIT ?""",
                (max(1, min(500, int(limit))),),
            ).fetchall()
        ]
    for r in rows:
        try:
            r["detalle"] = json.loads(r.pop("detalle_json", "{}") or "{}")
        except Exception:
            r["detalle"] = {}
    return rows
