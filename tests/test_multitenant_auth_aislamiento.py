"""Suite Fase 1 Multi-Tenant: Autenticación, Aprobación Pendiente, Roles y Aislamiento por Usuario.
Ejecución: python tests/test_multitenant_auth_aislamiento.py
"""
import datetime as dt
import os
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


def _mock_jornada_mt():
    g1 = {
        "id": "9101", "liga": "eng.1", "liga_nombre": "Premier League", "hora": "04:00 PM",
        "inicio_iso": "2099-11-24T20:00:00Z", "partido": "ARS vs CHE", "estado": "Scheduled",
        "home": {"id": "359", "abbr": "ARS", "nombre": "Arsenal", "logo": ""},
        "away": {"id": "363", "abbr": "CHE", "nombre": "Chelsea", "logo": ""},
        "dk": {"total": 2.5, "ml_home": 1.95, "ml_draw": 3.50, "ml_away": 4.00},
    }
    g2 = {
        "id": "9102", "liga": "esp.1", "liga_nombre": "LaLiga", "hora": "06:00 PM",
        "inicio_iso": "2099-11-24T22:00:00Z", "partido": "RMA vs BAR", "estado": "Scheduled",
        "home": {"id": "86", "abbr": "RMA", "nombre": "Real Madrid", "logo": ""},
        "away": {"id": "83", "abbr": "BAR", "nombre": "Barcelona", "logo": ""},
        "dk": {"total": 2.5, "ml_home": 2.10, "ml_draw": 3.50, "ml_away": 3.40},
    }
    sel1 = {
        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
        "prob_modelo_esc1": 0.58, "prob_modelo_esc2": 0.58, "prob_modelo_conservadora": 0.58,
        "prob_mercado_novig": 0.51, "probabilidad_final": 0.56, "prob": 0.56,
        "cuota_referencia": 1.92, "mejor_cuota_ejecutable": 2.10, "cuota": 2.10,
        "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": "bet365",
        "ev_real": 0.176, "ev_ajustado": 0.12, "autorizado": True, "motivo_rechazo": None,
        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
        "cuota_fresca": True, "cuota_obsoleta": False, "mercado_completo": True,
        "event_id_cuota": "ev_9101", "fuente_cuota": "oddsapi", "cuota_est": False,
    }
    sel2 = {
        "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ", "linea_alt": None,
        "prob_modelo_esc1": 0.60, "prob_modelo_esc2": 0.60, "prob_modelo_conservadora": 0.60,
        "prob_mercado_novig": 0.54, "probabilidad_final": 0.58, "prob": 0.58,
        "cuota_referencia": 1.85, "mejor_cuota_ejecutable": 1.95, "cuota": 1.95,
        "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": "bet365",
        "ev_real": 0.131, "ev_ajustado": 0.10, "autorizado": True, "motivo_rechazo": None,
        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
        "cuota_fresca": True, "cuota_obsoleta": False, "mercado_completo": True,
        "event_id_cuota": "ev_9102", "fuente_cuota": "oddsapi", "cuota_est": False,
    }
    return {
        "fecha": "2026-11-24",
        "partidos": [
            {"g": g1, "sel": [sel1], "ya_empezo": False},
            {"g": g2, "sel": [sel2], "ya_empezo": False},
        ],
        "fijas": [],
        "combinadas": {"doble": None, "triple": None, "cuadruple": None},
    }


def test_01_registro_pendiente_aprobacion_y_bootstrap_admin():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_tok = os.environ.get("FPL_ADMIN_TOKEN")
        try:
            H.DB = Path(tmp) / "mt1.db"
            H.BACKUPS = Path(tmp) / "backups"
            os.environ.pop("FPL_ADMIN_TOKEN", None)
            H.migrar_esquema(H.DB)
            client = TestClient(S.app)

            # Sin token -> 401 en rutas protegidas
            assert client.get("/api/jornada").status_code == 401
            assert client.get("/api/tickets").status_code == 401

            # Bootstrap admin inicial (cuando 0 admins)
            r_adm = client.post("/api/auth/bootstrap_admin", json={
                "email": "admin@parley.local", "nombre": "Admin Jefe", "password": "AdminPassword123"
            })
            assert r_adm.status_code == 200 and r_adm.json()["user"]["role"] == "admin"

            # Segundo intento de bootstrap falla 403
            r_adm2 = client.post("/api/auth/bootstrap_admin", json={
                "email": "intruso@parley.local", "nombre": "Intruso", "password": "Password123"
            })
            assert r_adm2.status_code == 403

            # Registro de suscriptor normal -> queda en PENDING_APPROVAL
            r_reg = client.post("/api/auth/register", json={
                "email": "carlos@correo.com", "nombre": "Carlos Perez",
                "password": "MiPassword123", "telefono": "04141234567", "plan_solicitado": "pro",
            })
            assert r_reg.status_code == 200
            u_reg = r_reg.json()["user"]
            assert u_reg["status"] == "PENDING_APPROVAL"
            assert u_reg["acceso_activo"] is False

            # Puede hacer login para ver /api/auth/me (estado pendiente), pero bloqueado de la app operativa
            r_log = client.post("/api/auth/login", json={"email": "carlos@correo.com", "password": "MiPassword123"})
            assert r_log.status_code == 200
            tok = r_log.json()["access_token"]
            ref = r_log.json()["refresh_token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            r_me = client.get("/api/auth/me", headers=hdr)
            assert r_me.status_code == 200 and r_me.json()["user"]["status"] == "PENDING_APPROVAL"

            r_jor = client.get("/api/jornada", headers=hdr)
            assert r_jor.status_code == 403
            assert r_jor.json()["detail"]["code"] == "ACCOUNT_PENDING_APPROVAL"

            # Refresh token rotation y logout
            r_ref = client.post("/api/auth/refresh", json={"refresh_token": ref})
            assert r_ref.status_code == 200
            new_ref = r_ref.json()["refresh_token"]
            assert new_ref != ref
            assert client.post("/api/auth/refresh", json={"refresh_token": ref}).status_code == 401
            assert client.post("/api/auth/logout", json={"refresh_token": new_ref}).status_code == 200
            assert client.post("/api/auth/refresh", json={"refresh_token": new_ref}).status_code == 401
        finally:
            if orig_tok is not None:
                os.environ["FPL_ADMIN_TOKEN"] = orig_tok
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_aislamiento_banca_tickets_exposicion_y_roles():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "mt2.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {"res": _mock_jornada_mt(), "path": "", "hora": "12:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=100.0: S.CACHE["2026-11-24"]

            exp_futuro = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).isoformat(timespec="seconds")
            u_a = AUTH.registrar_usuario(
                email="ana@test.com", nombre="Ana", password="Password123",
                status="ACTIVE", bankroll_inicial=100.0,
            )
            u_b = AUTH.registrar_usuario(
                email="beto@test.com", nombre="Beto", password="Password123",
                status="ACTIVE", bankroll_inicial=500.0,
            )
            with H._conn() as c:
                c.execute("UPDATE subscriptions SET expires_at=? WHERE user_id IN (?,?)", (exp_futuro, u_a["id"], u_b["id"]))

            client = TestClient(S.app)
            tok_a = client.post("/api/auth/login", json={"email": "ana@test.com", "password": "Password123"}).json()["access_token"]
            tok_b = client.post("/api/auth/login", json={"email": "beto@test.com", "password": "Password123"}).json()["access_token"]
            hdr_a = {"Authorization": f"Bearer {tok_a}"}
            hdr_b = {"Authorization": f"Bearer {tok_b}"}

            # 1. Misma caché compartida, pero banca y stake personalizados por usuario
            ja = client.get("/api/jornada?fecha=2026-11-24", headers=hdr_a).json()
            jb = client.get("/api/jornada?fecha=2026-11-24", headers=hdr_b).json()
            assert ja["riesgo"]["bankroll"] == 100.0
            assert jb["riesgo"]["bankroll"] == 500.0
            stk_a = ja["partidos"][0]["sel"][0]["stake_aprobado"]
            stk_b = jb["partidos"][0]["sel"][0]["stake_aprobado"]
            assert stk_a > 0 and stk_b > stk_a, f"Stake B ({stk_b}) debe reflejar banca $500 frente a Stake A ({stk_a})"

            # 2. Ana actualiza su banca -> Beto permanece intacto en $500
            r_ba = client.post("/api/user/banca", json={"bankroll": 200.0, "confirmado": True}, headers=hdr_a)
            assert r_ba.status_code == 200 and r_ba.json()["banca_nueva"] == 200.0
            assert AUTH.obtener_banca_usuario(u_b["id"]) == 500.0

            # 3. Ana crea ticket por $10 (su tope 5% de $200). Beto no lo ve y no puede editarlo/borrarlo.
            r_tk_a = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "stake": 10.0,
                "patas": [{"partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"}],
            }, headers=hdr_a)
            assert r_tk_a.status_code == 200
            tid_a = r_tk_a.json()["id"]

            assert client.get("/api/tickets", headers=hdr_a).json()["total"] == 1
            assert client.get("/api/tickets", headers=hdr_b).json()["total"] == 0
            assert client.patch(f"/api/tickets/{tid_a}", json={"resultado": "ANULADA"}, headers=hdr_b).status_code == 404
            assert client.delete(f"/api/tickets/{tid_a}", headers=hdr_b).status_code == 404

            # 4. En V15 tickets libres, Ana puede crear múltiples tickets sin tope 5%, y Beto sigue 100% aislado
            r_tk_a2 = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "stake": 2.0,
                "patas": [{"partido": "RMA vs BAR", "mercado": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ"}],
            }, headers=hdr_a)
            assert r_tk_a2.status_code == 200
            assert client.get("/api/tickets", headers=hdr_a).json()["total"] == 2
            assert client.get("/api/tickets", headers=hdr_b).json()["total"] == 0

            r_tk_b = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "stake": 20.0,
                "patas": [{"partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"}],
            }, headers=hdr_b)
            assert r_tk_b.status_code == 200

            # 5. Suscriptores normales no acceden a rutas exclusivas de admin
            assert client.post("/api/cuotas?fecha=2026-11-24", json={}, headers=hdr_a).status_code == 403
            assert client.get("/api/diagnostico", headers=hdr_a).status_code == 403
            assert client.get("/api/observacion/resumen", headers=hdr_a).status_code == 403

            # 6. Expiración automática por mora bloquea inmediatamente a Ana sin afectar a Beto
            pasado = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat(timespec="seconds")
            with H._conn() as c:
                c.execute("UPDATE subscriptions SET expires_at=? WHERE user_id=?", (pasado, u_a["id"]))
            assert AUTH.sincronizar_expiraciones_mora() == 1
            r_exp = client.get("/api/jornada?fecha=2026-11-24", headers=hdr_a)
            assert r_exp.status_code == 403 and r_exp.json()["detail"]["code"] == "SUBSCRIPTION_EXPIRED"
            assert client.get("/api/jornada?fecha=2026-11-24", headers=hdr_b).status_code == 200
        finally:
            S._correr = orig_correr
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
    print(f"\nRESULTADO FASE 1 MULTI-TENANT: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
