"""Servicio de Referidos y Rebajas Automáticas en Suscripciones (Anti-Fraude).

Reglas:
- Cada usuario recibe un código único (`FPL-XXXXXX`).
- El referido vincula al invitador al registrarse, pero la rebaja para el invitador
  se acredita ÚNICAMENTE cuando el Administrador aprueba el primer pago real del invitado.
- Opcionalmente el invitado recibe un descuento de bienvenida en su primer pago.
- Los descuentos acumulados se aplican automáticamente (hasta el tope máximo configurado)
  al reportar una renovación o upgrade; si el pago es rechazado, la rebaja se restaura.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import sqlite3

import historial as H

DEFAULT_REWARD_PCT = 15.0        # % de rebaja al invitador por cada referido aprobado
DEFAULT_WELCOME_PCT = 10.0       # % de rebaja de bienvenida al invitado
DEFAULT_MAX_DISCOUNT_PCT = 60.0  # tope máximo acumulable en un mismo pago


def _ahora_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def obtener_config_referidos(c: sqlite3.Connection | None = None) -> dict:
    """Lee configuración vigente de rebajas por referidos (editable desde Panel Admin)."""
    def _leer(conn: sqlite3.Connection) -> dict:
        rows = dict(
            conn.execute(
                "SELECT clave, valor FROM config_operativa WHERE clave IN ('referral_reward_pct', 'referral_welcome_pct', 'referral_max_discount_pct')"
            ).fetchall()
        )
        def _f(k: str, d: float) -> float:
            try:
                return round(max(0.0, min(100.0, float(rows.get(k, d)))), 1)
            except Exception:
                return d
        return {
            "reward_pct": _f("referral_reward_pct", DEFAULT_REWARD_PCT),
            "welcome_pct": _f("referral_welcome_pct", DEFAULT_WELCOME_PCT),
            "max_discount_pct": _f("referral_max_discount_pct", DEFAULT_MAX_DISCOUNT_PCT),
        }

    if c is not None:
        return _leer(c)
    with H._conn() as conn:
        return _leer(conn)


def actualizar_config_referidos_admin(
    admin_id: int,
    *,
    reward_pct: float | None = None,
    welcome_pct: float | None = None,
    max_discount_pct: float | None = None,
) -> dict:
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        cambios = {}
        for clave, val in (
            ("referral_reward_pct", reward_pct),
            ("referral_welcome_pct", welcome_pct),
            ("referral_max_discount_pct", max_discount_pct),
        ):
            if val is None:
                continue
            fv = round(max(0.0, min(100.0, float(val))), 1)
            c.execute(
                """INSERT INTO config_operativa (clave, valor, actualizado_at) VALUES (?,?,?)
                   ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor, actualizado_at=excluded.actualizado_at""",
                (clave, str(fv), ahora),
            )
            cambios[clave] = fv
        if cambios:
            c.execute(
                """INSERT INTO audit_admin_logs (admin_user_id, target_user_id, accion, detalle_json, created_at)
                   VALUES (?, NULL, 'UPDATE_REFERRAL_CONFIG', ?, ?)""",
                (int(admin_id), json.dumps(cambios, ensure_ascii=False), ahora),
            )
        return obtener_config_referidos(c)


def _generar_codigo_unico(c: sqlite3.Connection, nombre: str = "") -> str:
    pref = re.sub(r"[^A-Z0-9]", "", str(nombre or "").upper())[:3]
    if len(pref) < 2:
        pref = "FPL"
    alf = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for _ in range(25):
        suf = "".join(secrets.choice(alf) for _ in range(5))
        cand = f"{pref}-{suf}"
        if not c.execute("SELECT id FROM users WHERE referral_code=?", (cand,)).fetchone():
            return cand
    return f"FPL-{secrets.token_hex(4).upper()}"


def asegurar_codigo_referido_en_conn(c: sqlite3.Connection, user_id: int, nombre: str = "") -> str:
    row = c.execute("SELECT referral_code, nombre FROM users WHERE id=?", (int(user_id),)).fetchone()
    if not row:
        return ""
    if row["referral_code"]:
        return str(row["referral_code"])
    code = _generar_codigo_unico(c, nombre or (row["nombre"] or ""))
    c.execute("UPDATE users SET referral_code=? WHERE id=? AND referral_code IS NULL", (code, int(user_id)))
    row2 = c.execute("SELECT referral_code FROM users WHERE id=?", (int(user_id),)).fetchone()
    return str(row2["referral_code"]) if row2 and row2["referral_code"] else code


def validar_codigo_referido(codigo: str, *, exclude_user_id: int | None = None) -> dict:
    cod = str(codigo or "").strip().upper()
    if not cod or len(cod) < 4 or len(cod) > 32:
        return {"valido": False, "motivo": "Código de referido inválido."}
    with H._conn() as c:
        row = c.execute(
            "SELECT id, nombre, status, role FROM users WHERE UPPER(referral_code)=?",
            (cod,),
        ).fetchone()
        if not row:
            return {"valido": False, "motivo": "Código de referido no encontrado."}
        if exclude_user_id is not None and int(row["id"]) == int(exclude_user_id):
            return {"valido": False, "motivo": "No puedes usar tu propio código de referido."}
        if row["status"] == "SUSPENDED":
            return {"valido": False, "motivo": "Este código de referido no está activo."}
        cfg = obtener_config_referidos(c)
        return {
            "valido": True,
            "code": cod,
            "referrer_id": int(row["id"]),
            "referrer_nombre": row["nombre"],
            "welcome_pct": cfg["welcome_pct"],
            "reward_pct": cfg["reward_pct"],
        }


def vincular_referido_en_conn(c: sqlite3.Connection, new_user_id: int, referral_code: str | None) -> dict | None:
    """Vincula un código de referido al registrarse (anti auto-referido) y crea bono de bienvenida si aplica."""
    cod = str(referral_code or "").strip().upper()
    if not cod:
        return None
    ref_u = c.execute(
        "SELECT id, nombre, status FROM users WHERE UPPER(referral_code)=?",
        (cod,),
    ).fetchone()
    if not ref_u or int(ref_u["id"]) == int(new_user_id) or ref_u["status"] == "SUSPENDED":
        return None

    cfg = obtener_config_referidos(c)
    ahora = _ahora_iso()
    ref_uid = int(ref_u["id"])
    c.execute("UPDATE users SET referred_by_user_id=? WHERE id=?", (ref_uid, int(new_user_id)))
    cur = c.execute(
        """INSERT OR IGNORE INTO referrals
           (referrer_user_id, referred_user_id, status, reward_pct, reward_usd, created_at)
           VALUES (?, ?, 'PENDING_PAYMENT', ?, 0.0, ?)""",
        (ref_uid, int(new_user_id), cfg["reward_pct"], ahora),
    )
    ref_id = int(cur.lastrowid) if cur.rowcount > 0 else None
    if ref_id and cfg["welcome_pct"] > 0.0:
        c.execute(
            """INSERT INTO referral_rewards (user_id, referral_id, tipo, valor, origen, estado, created_at)
               VALUES (?, ?, 'PCT', ?, 'bienvenida_referido', 'DISPONIBLE', ?)""",
            (int(new_user_id), ref_id, cfg["welcome_pct"], ahora),
        )
    return {"referrer_id": ref_uid, "referrer_nombre": ref_u["nombre"], "welcome_pct": cfg["welcome_pct"]}


def acreditar_referido_al_aprobar_pago_en_conn(c: sqlite3.Connection, paid_user_id: int) -> dict | None:
    """Cuando el Admin aprueba el primer pago de un invitado, acredita la rebaja al invitador de forma atómica."""
    from app.repositories.columns import REFERRALS_COLS

    row = c.execute(
        f"SELECT {REFERRALS_COLS} FROM referrals WHERE referred_user_id=? AND status='PENDING_PAYMENT'",
        (int(paid_user_id),),
    ).fetchone()
    if not row:
        return None
    ahora = _ahora_iso()
    ref_id = int(row["id"])
    referrer_id = int(row["referrer_user_id"])
    pct = float(row["reward_pct"] or DEFAULT_REWARD_PCT)
    cur = c.execute(
        "UPDATE referrals SET status='QUALIFIED', qualified_at=? WHERE id=? AND status='PENDING_PAYMENT'",
        (ahora, ref_id),
    )
    if cur.rowcount == 0:
        return None
    if pct > 0.0:
        c.execute(
            """INSERT INTO referral_rewards (user_id, referral_id, tipo, valor, origen, estado, created_at)
               VALUES (?, ?, 'PCT', ?, 'referido_aprobado', 'DISPONIBLE', ?)""",
            (referrer_id, ref_id, pct, ahora),
        )
    return {"referral_id": ref_id, "referrer_user_id": referrer_id, "reward_pct": pct}


def calcular_descuento_disponible_en_conn(
    c: sqlite3.Connection,
    user_id: int,
    precio_base_usd: float,
) -> dict:
    """Calcula el descuento acumulado disponible para el próximo pago de un usuario respetando el tope máximo."""
    base = round(max(0.0, float(precio_base_usd or 0.0)), 2)
    cfg = obtener_config_referidos(c)
    tope_pct = float(cfg["max_discount_pct"])
    rows = c.execute(
        "SELECT id, tipo, valor FROM referral_rewards WHERE user_id=? AND estado='DISPONIBLE' ORDER BY id ASC",
        (int(user_id),),
    ).fetchall()
    pct_acum = 0.0
    usados: list[int] = []
    for r in rows:
        if pct_acum >= tope_pct:
            break
        val = float(r["valor"] or 0.0)
        if str(r["tipo"] or "PCT").upper() == "PCT" and val > 0:
            pct_acum = min(tope_pct, pct_acum + val)
            usados.append(int(r["id"]))
        elif base > 0 and val > 0:
            pct_eq = (val / base) * 100.0
            pct_acum = min(tope_pct, pct_acum + pct_eq)
            usados.append(int(r["id"]))
    pct_fin = round(min(tope_pct, pct_acum), 1)
    desc_usd = round(base * (pct_fin / 100.0), 2)
    monto_fin = round(max(0.0, base - desc_usd), 2)
    return {
        "precio_base_usd": base,
        "descuento_pct": pct_fin,
        "descuento_usd": desc_usd,
        "monto_final_usd": monto_fin,
        "reward_ids": usados,
        "tope_pct": tope_pct,
    }


def reservar_recompensas_en_pago_en_conn(c: sqlite3.Connection, reward_ids: list[int], payment_id: int) -> None:
    if not reward_ids:
        return
    ph = ",".join("?" for _ in reward_ids)
    c.execute(
        f"UPDATE referral_rewards SET estado='APLICADO', usado_en_payment_id=? WHERE id IN ({ph}) AND estado='DISPONIBLE'",
        [int(payment_id), *[int(i) for i in reward_ids]],
    )
    if getattr(c, "is_postgres", False):
        for rid in reward_ids:
            c.execute(
                "INSERT INTO payment_reward_redemptions (payment_id, reward_id) VALUES (?, ?)",
                (int(payment_id), int(rid)),
            )


def liberar_recompensas_de_pago_en_conn(c: sqlite3.Connection, payment_id: int) -> int:
    """Restaura recompensas a DISPONIBLE si el Administrador rechaza el pago."""
    if getattr(c, "is_postgres", False):
        c.execute("DELETE FROM payment_reward_redemptions WHERE payment_id=?", (int(payment_id),))
    cur = c.execute(
        "UPDATE referral_rewards SET estado='DISPONIBLE', usado_en_payment_id=NULL WHERE usado_en_payment_id=? AND estado='APLICADO'",
        (int(payment_id),),
    )
    return int(cur.rowcount or 0)


def resumen_referidos_usuario(user_id: int) -> dict:
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        code = asegurar_codigo_referido_en_conn(c, user_id)
        cfg = obtener_config_referidos(c)
        refs = [
            dict(r)
            for r in c.execute(
                """SELECT r.id, r.status, r.reward_pct, r.qualified_at, r.created_at,
                          u.nombre AS invitado_nombre, u.status AS invitado_status
                   FROM referrals r
                   JOIN users u ON u.id = r.referred_user_id
                   WHERE r.referrer_user_id=?
                   ORDER BY r.id DESC LIMIT 50""",
                (int(user_id),),
            ).fetchall()
        ]
        rews = [
            dict(r)
            for r in c.execute(
                "SELECT id, tipo, valor, origen, estado, usado_en_payment_id, created_at FROM referral_rewards WHERE user_id=? ORDER BY id DESC LIMIT 50",
                (int(user_id),),
            ).fetchall()
        ]
        aprobados = sum(1 for r in refs if r["status"] == "QUALIFIED")
        pendientes = sum(1 for r in refs if r["status"] == "PENDING_PAYMENT")
        disp_pct = round(
            min(
                cfg["max_discount_pct"],
                sum(float(x["valor"] or 0.0) for x in rews if x["estado"] == "DISPONIBLE" and x["tipo"] == "PCT"),
            ),
            1,
        )
    return {
        "referral_code": code,
        "config": cfg,
        "aprobados": aprobados,
        "pendientes": pendientes,
        "descuento_disponible_pct": disp_pct,
        "referidos": refs,
        "recompensas": rews,
    }


def resumen_referidos_admin() -> dict:
    with H._conn() as c:
        cfg = obtener_config_referidos(c)
        tot = dict(c.execute("SELECT status, COUNT(*) FROM referrals GROUP BY status").fetchall())
        top = [
            dict(r)
            for r in c.execute(
                """SELECT u.id, u.nombre, u.email, u.referral_code,
                          COUNT(r.id) AS total_invitados,
                          SUM(CASE WHEN r.status='QUALIFIED' THEN 1 ELSE 0 END) AS aprobados
                   FROM users u
                   JOIN referrals r ON r.referrer_user_id = u.id
                   GROUP BY u.id
                   ORDER BY aprobados DESC, total_invitados DESC LIMIT 20"""
            ).fetchall()
        ]
        desc_tot = float(
            c.execute("SELECT COALESCE(SUM(descuento_referidos_usd), 0) FROM payment_records WHERE status='APPROVED'").fetchone()[0] or 0.0
        )
    return {
        "config": cfg,
        "total_pendientes": int(tot.get("PENDING_PAYMENT", 0)),
        "total_aprobados": int(tot.get("QUALIFIED", 0)),
        "descuentos_otorgados_usd": round(desc_tot, 2),
        "top_referidores": top,
    }
