"""Suite Fase 2: Cobro Semiautomático, Aprobación Administrativa, Mora, Créditos IA y Panel Admin.
Ejecución: python tests/test_admin_billing.py
"""
import datetime as dt
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import auth_service as AUTH
import historial as H
import server as S


def test_01_flujo_pago_semiautomatico_aprobacion_mora_y_suspension():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "billing.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {
                "res": {"fecha": "2026-11-24", "partidos": [], "ingesta_meta": {}},
                "path": "", "hora": "12:00 PM", "bankroll": 100.0,
            }
            S._correr = lambda f, bankroll=100.0: S.CACHE["2026-11-24"]

            adm = AUTH.registrar_usuario(
                email="jefe@parley.local", nombre="Jefe Admin", password="AdminPassword123",
                role="admin", status="ACTIVE",
            )
            client = TestClient(S.app)
            adm_tok = client.post("/api/auth/login", json={"email": "jefe@parley.local", "password": "AdminPassword123"}).json()["access_token"]
            hdr_adm = {"Authorization": f"Bearer {adm_tok}"}

            # 1. Planes públicos visibles
            r_plans = client.get("/api/billing/plans")
            assert r_plans.status_code == 200
            codes = {p["code"] for p in r_plans.json()["planes"]}
            assert {"basico", "pro", "vip"}.issubset(codes)

            # 2. Cliente se registra -> PENDING_APPROVAL y reporta pago por Binance
            client.post("/api/auth/register", json={
                "email": "luis@gmail.com", "nombre": "Luis Gómez",
                "password": "LuisPassword123", "telefono": "04120001122", "plan_solicitado": "pro",
            })
            r_log = client.post("/api/auth/login", json={"email": "luis@gmail.com", "password": "LuisPassword123"}).json()
            uid = r_log["user"]["id"]
            hdr_u = {"Authorization": f"Bearer {r_log['access_token']}"}
            ref_u = r_log["refresh_token"]

            assert client.get("/api/jornada?fecha=2026-11-24", headers=hdr_u).status_code == 403
            assert client.get("/api/admin/users", headers=hdr_u).status_code == 403

            r_rep = client.post("/api/billing/report_payment", json={
                "plan_code": "pro",
                "monto_usd": 29.0,
                "metodo": "BINANCE",
                "referencia": "TX99887766",
                "comprobante_nota": "USDT TRC20",
                "dias_solicitados": 30,
                "addons_solicitados": ["addon_chatbot_ia"],
            }, headers=hdr_u)
            assert r_rep.status_code == 200
            pid = r_rep.json()["payment"]["id"]

            r_mp = client.get("/api/billing/my_payments", headers=hdr_u)
            assert r_mp.status_code == 200 and len(r_mp.json()["payments"]) == 1

            # 3. Admin ve métricas, pagos pendientes y aprueba el pago
            met0 = client.get("/api/admin/metrics", headers=hdr_adm).json()
            assert met0["pagos_pendientes"] == 1
            assert met0["usuarios"]["pendientes"] == 1

            r_rev = client.post(f"/api/admin/payments/{pid}/review", json={
                "aprobar": True,
                "extra_ai_credits": 25,
            }, headers=hdr_adm)
            assert r_rev.status_code == 200
            usr_act = r_rev.json()["user"]
            assert usr_act["status"] == "ACTIVE"
            assert usr_act["acceso_activo"] is True
            assert usr_act["subscription"]["plan_code"] == "pro"
            assert usr_act["subscription"]["extra_ai_credits"] == 25
            assert "addon_chatbot_ia" in usr_act["subscription"]["addons"]

            # Cliente ya tiene acceso inmediato a la jornada
            assert client.get("/api/jornada?fecha=2026-11-24", headers=hdr_u).status_code == 200

            # 4. Admin suma créditos adicionales y renueva +15 días (acumulados sobre vencimiento actual)
            exp1 = dt.datetime.fromisoformat(usr_act["subscription"]["expires_at"].replace("Z", "+00:00"))
            r_cr = client.post(f"/api/admin/users/{uid}/credits", json={"delta_creditos": 10}, headers=hdr_adm)
            assert r_cr.json()["user"]["subscription"]["extra_ai_credits"] == 35
            r_ren = client.post(f"/api/admin/users/{uid}/approve", json={"plan_code": "vip", "dias": 15}, headers=hdr_adm)
            exp2 = dt.datetime.fromisoformat(r_ren.json()["user"]["subscription"]["expires_at"].replace("Z", "+00:00"))
            assert (exp2 - exp1).days >= 14

            # 5. Admin quita acceso por atraso (mora) -> bloqueado 403 SUBSCRIPTION_EXPIRED
            r_exp = client.post(f"/api/admin/users/{uid}/expire", json={"motivo": "Atraso cuota mes 2"}, headers=hdr_adm)
            assert r_exp.status_code == 200 and r_exp.json()["user"]["status"] == "EXPIRED"
            r_blk = client.get("/api/jornada?fecha=2026-11-24", headers=hdr_u)
            assert r_blk.status_code == 403 and r_blk.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"

            # 6. Admin suspende cuenta -> revoca refresh token y bloquea login
            r_sus = client.post(f"/api/admin/users/{uid}/suspend", json={"motivo": "Fraude"}, headers=hdr_adm)
            assert r_sus.status_code == 200 and r_sus.json()["user"]["status"] == "SUSPENDED"
            assert client.post("/api/auth/refresh", json={"refresh_token": ref_u}).status_code == 401
            assert client.post("/api/auth/login", json={"email": "luis@gmail.com", "password": "LuisPassword123"}).status_code == 403

            # 7. Métricas y auditoría reflejan ingresos y trazabilidad completa
            met1 = client.get("/api/admin/metrics", headers=hdr_adm).json()
            assert met1["ingresos_usd_total"] == 29.0
            assert met1["pagos_pendientes"] == 0
            aud = client.get("/api/admin/audit", headers=hdr_adm).json()["logs"]
            acciones = {a["accion"] for a in aud}
            assert {"APPROVE_PAYMENT", "ADJUST_AI_CREDITS", "APPROVE_OR_RENEW", "EXPIRE_OVERDUE", "SUSPEND_USER"}.issubset(acciones)
        finally:
            S._correr = orig_correr
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_rechazo_pago_conserva_usuario_pendiente():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "billing2.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            AUTH.registrar_usuario(email="adm2@parley.local", nombre="Admin", password="Password123", role="admin", status="ACTIVE")
            client = TestClient(S.app)
            adm_tok = client.post("/api/auth/login", json={"email": "adm2@parley.local", "password": "Password123"}).json()["access_token"]
            hdr_adm = {"Authorization": f"Bearer {adm_tok}"}

            client.post("/api/auth/register", json={"email": "mario@correo.com", "nombre": "Mario", "password": "Password123"})
            u_tok = client.post("/api/auth/login", json={"email": "mario@correo.com", "password": "Password123"}).json()["access_token"]
            hdr_u = {"Authorization": f"Bearer {u_tok}"}

            pid = client.post("/api/billing/report_payment", json={
                "plan_code": "basico", "monto_usd": 15.0, "metodo": "PAGO_MOVIL", "referencia": "000111",
            }, headers=hdr_u).json()["payment"]["id"]

            r_rej = client.post(f"/api/admin/payments/{pid}/review", json={
                "aprobar": False, "rejection_reason": "Referencia duplicada o inexistente",
            }, headers=hdr_adm)
            assert r_rej.status_code == 200
            assert r_rej.json()["payment"]["status"] == "REJECTED"
            assert r_rej.json()["user"]["status"] == "PENDING_APPROVAL"
            assert r_rej.json()["user"]["acceso_activo"] is False
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    pruebas = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    ok, fail = 0, 0
    for fn in pruebas:
        try:
            fn()
            print(f"  [PASS] {fn.__name__}")
            ok += 1
        except Exception as e:
            print(f"  [FAIL] {fn.__name__}: {e}")
            traceback.print_exc()
            fail += 1
    print(f"\nRESULTADO FASE 2 ADMIN Y BILLING: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
