"""Pruebas automatizadas del Sistema de Referidos, Anti-Fraude y Rebajas en Suscripción."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import auth_service as AUTH
import billing_admin_service as BILL
import historial as H
import server as S


def _cliente(usr: dict) -> TestClient:
    return TestClient(S.app, headers={"Authorization": f"Bearer {AUTH.crear_access_token(usr)}"})


def test_flujo_completo_referidos_descuentos_y_reversion():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "ref.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)

            c_pub = TestClient(S.app)
            adm = AUTH.registrar_usuario(email="adm@r.test", nombre="Admin", password="Password123", role="admin", status="ACTIVE")
            c_adm = _cliente(adm)

            # 1. Usuario A (invitador) se registra y es activado
            u_a = AUTH.registrar_usuario(email="usera@r.test", nombre="Carlos", password="Password123", plan_solicitado="pro")
            BILL.aprobar_o_renovar_usuario(adm["id"], u_a["id"], plan_code="pro", dias=30)
            u_a = AUTH.obtener_usuario_completo(u_a["id"])
            c_a = _cliente(u_a)

            ref_a = c_a.get("/api/referrals/me").json()
            code_a = ref_a["referral_code"]
            assert "-" in code_a and len(code_a) >= 7 and ref_a["descuento_disponible_pct"] == 0.0

            # 2. Validación en vivo del código
            v_ok = c_pub.post("/api/referrals/validate", json={"code": code_a}).json()
            assert v_ok["valido"] is True and v_ok["referrer_nombre"] == "Carlos" and v_ok["welcome_pct"] == 10.0
            v_bad = c_pub.post("/api/referrals/validate", json={"code": "FPL-NOEXISTE"}).json()
            assert v_bad["valido"] is False

            # 3. Usuario B se registra con el código de A -> queda PENDING_PAYMENT (A todavía tiene 0% de rebaja!)
            r_reg_b = c_pub.post("/api/auth/register", json={
                "nombre": "Luis", "email": "userb@r.test", "password": "Password123",
                "plan_solicitado": "pro", "referral_code": code_a,
            })
            assert r_reg_b.status_code == 200
            u_b = r_reg_b.json()["user"]
            c_b = _cliente(u_b)

            # B tiene su bono de bienvenida (10%) disponible para su primer pago
            ref_b = c_b.get("/api/referrals/me").json()
            assert ref_b["descuento_disponible_pct"] == 10.0
            # A aún NO recibe recompensa porque B no ha pagado
            ref_a_pre = c_a.get("/api/referrals/me").json()
            assert ref_a_pre["pendientes"] == 1 and ref_a_pre["aprobados"] == 0 and ref_a_pre["descuento_disponible_pct"] == 0.0

            # 4. Usuario B reporta su primer pago (Pro $29 - 10% = $26.10) y Admin lo aprueba
            r_pay_b = c_b.post("/api/billing/report_payment", json={
                "plan_code": "pro", "monto_usd": 26.10, "metodo": "BINANCE", "referencia": "TX-B-001",
                "aplicar_descuento_referidos": True,
            })
            assert r_pay_b.status_code == 200
            pay_b = r_pay_b.json()["payment"]
            assert pay_b["precio_base_usd"] == 29.0
            assert pay_b["descuento_referidos_usd"] == 2.90

            r_rev_b = c_adm.post(f"/api/admin/payments/{pay_b['id']}/review", json={"aprobar": True})
            assert r_rev_b.status_code == 200

            # 5. Ahora SÍ se acreditó la rebaja de 15% al invitador A!
            ref_a_post = c_a.get("/api/referrals/me").json()
            assert ref_a_post["aprobados"] == 1 and ref_a_post["pendientes"] == 0
            assert ref_a_post["descuento_disponible_pct"] == 15.0

            # 6. Usuario A reporta renovación VIP ($59 - 15% = $50.15) -> Admin RECHAZA el pago -> recompensa se RESTAURA!
            r_pay_a = c_a.post("/api/billing/report_payment", json={
                "plan_code": "vip", "monto_usd": 50.15, "metodo": "ZELLE", "referencia": "TX-A-BAD",
                "aplicar_descuento_referidos": True,
            })
            assert r_pay_a.status_code == 200
            pay_a = r_pay_a.json()["payment"]
            assert pay_a["descuento_referidos_usd"] == 8.85
            assert c_a.get("/api/referrals/me").json()["descuento_disponible_pct"] == 0.0  # reservado mientras está pendiente

            r_rej_a = c_adm.post(f"/api/admin/payments/{pay_a['id']}/review", json={"aprobar": False, "rejection_reason": "Ref errada"})
            assert r_rej_a.status_code == 200
            # Al rechazar, la rebaja de 15% vuelve a estar DISPONIBLE para A!
            assert c_a.get("/api/referrals/me").json()["descuento_disponible_pct"] == 15.0

            # 7. Admin puede ajustar reglas globales de referidos y consultar métricas
            r_cfg = c_adm.patch("/api/admin/referrals/config", json={"reward_pct": 20, "welcome_pct": 12, "max_discount_pct": 50})
            assert r_cfg.status_code == 200 and r_cfg.json()["config"]["reward_pct"] == 20.0
            r_adm_ref = c_adm.get("/api/admin/referrals").json()
            assert r_adm_ref["total_aprobados"] == 1 and r_adm_ref["descuentos_otorgados_usd"] == 2.90
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    test_flujo_completo_referidos_descuentos_y_reversion()
    print("  [PASS] test_flujo_completo_referidos_descuentos_y_reversion")
    print("\nRESULTADO REFERIDOS Y DESCUENTOS: 1/1 PASS, 0 FAIL")
