"""Servicio de Autenticación, Autorización Multi-Tenant y Control de Suscripciones.

Implementación 100% stdlib (scrypt + HMAC-SHA256 JWT RFC 7519 + refresh tokens revocables en SQLite)
para mantener cero dependencias adicionales y máxima portabilidad en Docker.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from pathlib import Path

import catalogo_ligas as CL
import historial as H
import referral_service as REF
from app.repositories.columns import (
    SUBSCRIPTIONS_S_COLS,
    USER_RISK_CONFIG_COLS,
    USERS_COLS,
)

_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ACCESS_TTL_SEG = 3600 * 12  # 12 horas
_REFRESH_TTL_DIAS = 30

ESTADOS_USUARIO = frozenset({"PENDING_APPROVAL", "ACTIVE", "EXPIRED", "SUSPENDED"})
ROLES_VALIDOS = frozenset({"admin", "user"})
METODOS_PAGO = frozenset({"PAGO_MOVIL", "BINANCE", "ZELLE", "TRANSFERENCIA", "OTRO"})


def _ahora_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _ahora_iso() -> str:
    return _ahora_utc().isoformat(timespec="seconds")


def _leer_env(nombre: str, default: str = "") -> str:
    val = os.environ.get(nombre, "").strip()
    if val:
        return val
    env_p = Path(__file__).resolve().parent / ".env"
    if env_p.exists():
        try:
            for ln in env_p.read_text(encoding="utf-8").splitlines():
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith(f"{nombre}="):
                    return s.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
    return default


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(txt: str) -> bytes:
    pad = "=" * (-len(txt) % 4)
    return base64.urlsafe_b64decode((txt + pad).encode("ascii"))


def normalizar_email(email: str) -> str:
    em = str(email or "").strip().lower()
    if not em or len(em) > 160 or not _RE_EMAIL.match(em):
        raise ValueError("Correo electrónico inválido.")
    return em


def hash_password(password: str) -> str:
    pw = str(password or "")
    if len(pw) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres.")
    salt = secrets.token_bytes(16)
    n, r, p = 16384, 8, 1
    dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${_b64u_encode(salt)}${_b64u_encode(dk)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        alg, n_s, r_s, p_s, salt_s, dk_s = str(stored_hash or "").split("$", 5)
        if alg != "scrypt":
            return False
        salt = _b64u_decode(salt_s)
        dk_esperado = _b64u_decode(dk_s)
        dk_real = hashlib.scrypt(
            str(password or "").encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(dk_esperado),
        )
        return hmac.compare_digest(dk_real, dk_esperado)
    except Exception:
        return False


def _obtener_jwt_secret() -> bytes:
    env_sec = _leer_env("FPL_JWT_SECRET")
    if len(env_sec) >= 16:
        return env_sec.encode("utf-8")
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT valor FROM config_operativa WHERE clave='jwt_secret_key'").fetchone()
        if row and row["valor"]:
            return str(row["valor"]).encode("utf-8")
        nuevo = secrets.token_urlsafe(48)
        c.execute(
            "INSERT OR IGNORE INTO config_operativa (clave, valor, actualizado_at) VALUES ('jwt_secret_key', ?, ?)",
            (nuevo, _ahora_iso()),
        )
        row2 = c.execute("SELECT valor FROM config_operativa WHERE clave='jwt_secret_key'").fetchone()
        return str((row2["valor"] if row2 else nuevo)).encode("utf-8")


def crear_access_token(user: dict, *, ttl_seg: int = _ACCESS_TTL_SEG) -> str:
    ahora = int(_ahora_utc().timestamp())
    header = _b64u_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload_obj = {
        "sub": str(user["id"]),
        "uid": int(user["id"]),
        "email": user["email"],
        "role": user["role"],
        "iat": ahora,
        "exp": ahora + int(ttl_seg),
    }
    payload = _b64u_encode(json.dumps(payload_obj, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_obtener_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64u_encode(sig)}"


def decodificar_access_token(token: str) -> dict | None:
    try:
        partes = str(token or "").strip().split(".")
        if len(partes) != 3:
            return None
        header_b64, payload_b64, sig_b64 = partes
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        sig_esperada = hmac.new(_obtener_jwt_secret(), signing_input, hashlib.sha256).digest()
        sig_real = _b64u_decode(sig_b64)
        if not hmac.compare_digest(sig_esperada, sig_real):
            return None
        payload = json.loads(_b64u_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp") or 0) <= int(_ahora_utc().timestamp()):
            return None
        return payload
    except Exception:
        return None


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


def crear_refresh_token(user_id: int) -> str:
    raw = secrets.token_urlsafe(48)
    ahora = _ahora_utc()
    exp = (ahora + dt.timedelta(days=_REFRESH_TTL_DIAS)).isoformat(timespec="seconds")
    with H._conn() as c:
        c.execute(
            "INSERT INTO refresh_tokens (user_id, token_hash, expires_at, created_at) VALUES (?,?,?,?)",
            (int(user_id), _hash_token(raw), exp, ahora.isoformat(timespec="seconds")),
        )
    return raw


def rotar_refresh_token(raw_token: str) -> tuple[dict, str] | None:
    """Valida un refresh token activo, lo revoca y emite uno nuevo + datos de usuario."""
    th = _hash_token(raw_token)
    ahora = _ahora_utc()
    ahora_iso = ahora.isoformat(timespec="seconds")
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT id, user_id, expires_at, revoked_at FROM refresh_tokens WHERE token_hash=?",
            (th,),
        ).fetchone()
        if not row or row["revoked_at"] is not None:
            return None
        exp_dt = dt.datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=dt.timezone.utc)
        if exp_dt <= ahora:
            return None
        c.execute("UPDATE refresh_tokens SET revoked_at=? WHERE id=?", (ahora_iso, int(row["id"])))
        nuevo_raw = secrets.token_urlsafe(48)
        nuevo_exp = (ahora + dt.timedelta(days=_REFRESH_TTL_DIAS)).isoformat(timespec="seconds")
        c.execute(
            "INSERT INTO refresh_tokens (user_id, token_hash, expires_at, created_at) VALUES (?,?,?,?)",
            (int(row["user_id"]), _hash_token(nuevo_raw), nuevo_exp, ahora_iso),
        )
        uid = int(row["user_id"])
    usr = obtener_usuario_completo(uid)
    if not usr or usr["status"] == "SUSPENDED":
        return None
    return usr, nuevo_raw


def revocar_refresh_token(raw_token: str) -> None:
    if not raw_token:
        return
    with H._conn() as c:
        c.execute(
            "UPDATE refresh_tokens SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
            (_ahora_iso(), _hash_token(raw_token)),
        )


def revocar_todas_sesiones_usuario(user_id: int) -> None:
    with H._conn() as c:
        c.execute(
            "UPDATE refresh_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
            (_ahora_iso(), int(user_id)),
        )


def _construir_resumen_usuario(c: sqlite3.Connection, row_u: sqlite3.Row) -> dict:
    uid = int(row_u["id"])
    sub = c.execute(
        f"""SELECT {SUBSCRIPTIONS_S_COLS}, p.nombre AS plan_nombre, p.precio_mensual_usd, p.ai_monthly_limit,
                  p.max_tickets_diarios, p.features_json
           FROM subscriptions s
           LEFT JOIN plans p ON p.code = s.plan_code
           WHERE s.user_id=?""",
        (uid,),
    ).fetchone()
    risk = c.execute(
        f"SELECT {USER_RISK_CONFIG_COLS} FROM user_risk_config WHERE user_id=?",
        (uid,),
    ).fetchone()
    addons = []
    features = {}
    if sub:
        try:
            addons = json.loads(sub["addons_json"] or "[]")
        except Exception:
            addons = []
        try:
            features = json.loads(sub["features_json"] or "{}")
        except Exception:
            features = {}

    ahora_iso = _ahora_iso()
    sub_dict = {
        "plan_code": sub["plan_code"] if sub else "basico",
        "plan_nombre": (sub["plan_nombre"] if sub and sub["plan_nombre"] else "Plan Básico"),
        "status": sub["status"] if sub else "PENDING",
        "starts_at": sub["starts_at"] if sub else None,
        "expires_at": sub["expires_at"] if sub else None,
        "extra_ai_credits": int(sub["extra_ai_credits"] or 0) if sub else 0,
        "ai_monthly_limit": int(sub["ai_monthly_limit"] or 0) if sub else 0,
        "max_tickets_diarios": int(sub["max_tickets_diarios"] or 20) if sub else 20,
        "addons": addons,
        "features": features,
        "notes": sub["notes"] if sub else "",
    }
    es_admin = row_u["role"] == "admin"
    exp_ok = bool(
        sub_dict["expires_at"]
        and str(sub_dict["expires_at"]) > ahora_iso
    )
    acceso_activo = es_admin or (
        row_u["status"] == "ACTIVE"
        and sub_dict["status"] == "ACTIVE"
        and exp_ok
    )
    ref_code = row_u["referral_code"] if "referral_code" in row_u.keys() else None
    if not ref_code:
        try:
            ref_code = REF.asegurar_codigo_referido_en_conn(c, uid, row_u["nombre"])
        except Exception:
            ref_code = ""
    desc_info = REF.calcular_descuento_disponible_en_conn(c, uid, float(sub["precio_mensual_usd"] or 0.0) if sub else 0.0)
    usr_out = {
        "id": uid,
        "email": row_u["email"],
        "nombre": row_u["nombre"],
        "telefono": row_u["telefono"] or "",
        "role": row_u["role"],
        "status": row_u["status"],
        "acceso_activo": acceso_activo,
        "referral_code": ref_code or "",
        "descuento_referidos_pct": desc_info["descuento_pct"],
        "created_at": row_u["created_at"],
        "last_login_at": row_u["last_login_at"],
        "subscription": sub_dict,
        "bankroll": round(float(risk["bankroll"]), 2) if risk else 100.0,
        "cap_diario_pct": float(risk["cap_diario_pct"]) if risk else 0.05,
        "kelly_fraction": float(risk["kelly_fraction"]) if risk else 0.25,
    }
    usr_out["ligas_permitidas"] = sorted(CL.resolver_ligas_permitidas_usuario(usr_out))
    return usr_out


def obtener_usuario_completo(user_id: int) -> dict | None:
    with H._conn() as c:
        row = c.execute(f"SELECT {USERS_COLS} FROM users WHERE id=?", (int(user_id),)).fetchone()
        if not row:
            return None
        return _construir_resumen_usuario(c, row)


def contar_admins() -> int:
    with H._conn() as c:
        return int(c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] or 0)


def registrar_usuario(
    *,
    email: str,
    nombre: str,
    password: str,
    telefono: str = "",
    plan_solicitado: str = "basico",
    role: str = "user",
    status: str = "PENDING_APPROVAL",
    bankroll_inicial: float = 100.0,
    referral_code: str = "",
) -> dict:
    em = normalizar_email(email)
    nom = str(nombre or "").strip()
    if len(nom) < 2 or len(nom) > 100:
        raise ValueError("El nombre debe tener entre 2 y 100 caracteres.")
    if role not in ROLES_VALIDOS:
        raise ValueError("Rol inválido.")
    if status not in ESTADOS_USUARIO:
        raise ValueError("Estado de usuario inválido.")

    pw_hash = hash_password(password)
    tel = str(telefono or "").strip()[:40]
    banca = round(max(1.0, min(1_000_000.0, float(bankroll_inicial or 100.0))), 2)
    ahora = _ahora_iso()

    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        existe = c.execute("SELECT id FROM users WHERE email=?", (em,)).fetchone()
        if existe:
            raise ValueError("Ya existe una cuenta registrada con ese correo electrónico.")
        plan_ok = c.execute("SELECT code FROM plans WHERE code=?", (plan_solicitado,)).fetchone()
        plan_code = plan_ok["code"] if plan_ok else "basico"

        cur = c.execute(
            """INSERT INTO users (email, nombre, telefono, password_hash, role, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (em, nom, tel, pw_hash, role, status, ahora, ahora),
        )
        uid = int(cur.lastrowid)
        sub_status = "ACTIVE" if (role == "admin" or status == "ACTIVE") else "PENDING"
        exp = (_ahora_utc() + dt.timedelta(days=3650)).isoformat(timespec="seconds") if role == "admin" else None
        c.execute(
            """INSERT INTO subscriptions
               (user_id, plan_code, status, starts_at, expires_at, extra_ai_credits, addons_json, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (uid, "vip" if role == "admin" else plan_code, sub_status, ahora if sub_status == "ACTIVE" else None, exp, 0, "[]", ahora),
        )
        c.execute(
            """INSERT INTO user_risk_config (user_id, bankroll, cap_diario_pct, kelly_fraction, updated_at)
               VALUES (?,?,?,?,?)""",
            (uid, banca, 0.05, 0.25, ahora),
        )
        REF.asegurar_codigo_referido_en_conn(c, uid, nom)
        if referral_code:
            REF.vincular_referido_en_conn(c, uid, referral_code)
        row = c.execute(f"SELECT {USERS_COLS} FROM users WHERE id=?", (uid,)).fetchone()
        return _construir_resumen_usuario(c, row)


def asegurar_admin_env() -> dict | None:
    """Crea o sincroniza el administrador inicial desde variables de entorno o archivo .env."""
    em_raw = _leer_env("FPL_ADMIN_EMAIL")
    pw_raw = _leer_env("FPL_ADMIN_PASSWORD")
    if not em_raw or not pw_raw:
        return None
    em = normalizar_email(em_raw)
    nom = _leer_env("FPL_ADMIN_NAME", "Administrador") or "Administrador"
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT id, role, status, password_hash FROM users WHERE email=?", (em,)).fetchone()
        if row:
            uid = int(row["id"])
            updates = []
            params: list = []
            if row["role"] != "admin" or row["status"] != "ACTIVE":
                updates.extend(["role='admin'", "status='ACTIVE'"])
            if not verify_password(pw_raw, row["password_hash"]):
                updates.append("password_hash=?")
                params.append(hash_password(pw_raw))
            if updates:
                updates.append("updated_at=?")
                params.extend([ahora, uid])
                c.execute(f"UPDATE users SET {', '.join(updates)} WHERE id=?", params)
                exp = (_ahora_utc() + dt.timedelta(days=3650)).isoformat(timespec="seconds")
                c.execute(
                    """INSERT INTO subscriptions (user_id, plan_code, status, starts_at, expires_at, extra_ai_credits, addons_json, updated_at)
                       VALUES (?, 'vip', 'ACTIVE', ?, ?, 0, '[]', ?)
                       ON CONFLICT(user_id) DO UPDATE SET plan_code='vip', status='ACTIVE', expires_at=excluded.expires_at, updated_at=excluded.updated_at""",
                    (uid, ahora, exp, ahora),
                )
            row_full = c.execute(f"SELECT {USERS_COLS} FROM users WHERE id=?", (uid,)).fetchone()
            return _construir_resumen_usuario(c, row_full)
    return registrar_usuario(
        email=em,
        nombre=nom,
        password=pw_raw,
        role="admin",
        status="ACTIVE",
        plan_solicitado="vip",
    )


def autenticar_usuario(email: str, password: str) -> dict:
    em = normalizar_email(email)
    with H._conn() as c:
        row = c.execute(f"SELECT {USERS_COLS} FROM users WHERE email=?", (em,)).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            raise ValueError("CREDENCIALES_INVALIDAS")
        if row["status"] == "SUSPENDED":
            raise PermissionError("CUENTA_SUSPENDIDA")
        ahora = _ahora_iso()
        c.execute("UPDATE users SET last_login_at=?, updated_at=? WHERE id=?", (ahora, ahora, int(row["id"])))
        row2 = c.execute(f"SELECT {USERS_COLS} FROM users WHERE id=?", (int(row["id"]),)).fetchone()
        usr = _construir_resumen_usuario(c, row2)
    access = crear_access_token(usr)
    refresh = crear_refresh_token(usr["id"])
    return {"user": usr, "access_token": access, "refresh_token": refresh, "token_type": "bearer"}


def obtener_banca_usuario(user_id: int) -> float:
    with H._conn() as c:
        row = c.execute("SELECT bankroll FROM user_risk_config WHERE user_id=?", (int(user_id),)).fetchone()
        if row and row["bankroll"] is not None:
            return round(max(1.0, float(row["bankroll"])), 2)
        ahora = _ahora_iso()
        c.execute(
            "INSERT OR IGNORE INTO user_risk_config (user_id, bankroll, cap_diario_pct, kelly_fraction, updated_at) VALUES (?, 100.0, 0.05, 0.25, ?)",
            (int(user_id), ahora),
        )
        return 100.0


def actualizar_banca_usuario(
    user_id: int,
    nueva_banca: float,
    *,
    motivo: str = "Actualización de banca del usuario",
    origen: str = "usuario_autenticado",
) -> dict:
    val = round(float(nueva_banca), 2)
    if not (1.0 <= val <= 1_000_000.0):
        raise ValueError("Banca fuera de rango permitido ($1.00 - $1,000,000.00).")
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        prev = c.execute("SELECT bankroll FROM user_risk_config WHERE user_id=?", (int(user_id),)).fetchone()
        anterior = round(float(prev["bankroll"]), 2) if prev else 100.0
        c.execute(
            """INSERT INTO user_risk_config (user_id, bankroll, cap_diario_pct, kelly_fraction, updated_at)
               VALUES (?, ?, 0.05, 0.25, ?)
               ON CONFLICT(user_id) DO UPDATE SET bankroll=excluded.bankroll, updated_at=excluded.updated_at""",
            (int(user_id), val, ahora),
        )
        c.execute(
            """INSERT INTO auditoria_banca (user_id, banca_anterior, banca_nueva, motivo, origen, created_at)
               VALUES (?,?,?,?,?,?)""",
            (int(user_id), anterior, val, str(motivo or "")[:200], origen, ahora),
        )
    return {"ok": True, "user_id": int(user_id), "banca_anterior": anterior, "banca_nueva": val, "actualizado_at": ahora}


def sincronizar_expiraciones_mora() -> int:
    """Marca automáticamente como EXPIRED a suscriptores cuya fecha de vencimiento ya pasó."""
    ahora = _ahora_iso()
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        vencidos = c.execute(
            """SELECT s.user_id FROM subscriptions s
               JOIN users u ON u.id = s.user_id
               WHERE u.role != 'admin'
                 AND s.status = 'ACTIVE'
                 AND s.expires_at IS NOT NULL
                 AND s.expires_at <= ?""",
            (ahora,),
        ).fetchall()
        if not vencidos:
            return 0
        uids = [int(r["user_id"]) for r in vencidos]
        ph = ",".join("?" for _ in uids)
        c.execute(
            f"UPDATE subscriptions SET status='EXPIRED', updated_at=? WHERE user_id IN ({ph})",
            [ahora, *uids],
        )
        c.execute(
            f"UPDATE users SET status='EXPIRED', updated_at=? WHERE id IN ({ph}) AND status='ACTIVE'",
            [ahora, *uids],
        )
        return len(uids)
