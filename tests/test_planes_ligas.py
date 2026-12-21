"""Pruebas automatizadas de Catálogo Modular de 17 Ligas y Control de Acceso por Suscripción (Básico / Pro / VIP)."""
import datetime as dt
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import auth_service as AUTH
import billing_admin_service as BILL
import catalogo_ligas as CL
import historial as H
import server as S


def _cliente(usr: dict) -> TestClient:
    return TestClient(S.app, headers={"Authorization": f"Bearer {AUTH.crear_access_token(usr)}"})


def _mock_jornada_multiliga(fecha: dt.date) -> dict:
    def _partido(gid: str, liga: str, liga_nom: str, partido: str, h_nom: str, a_nom: str):
        return {
            "g": {
                "id": gid, "liga": liga, "liga_nombre": liga_nom, "hora": "04:00 PM",
                "inicio_iso": "2099-12-21T20:00:00Z", "partido": partido, "estado": "Scheduled",
                "home": {"id": f"h{gid}", "abbr": partido.split(" vs ")[0], "nombre": h_nom, "logo": ""},
                "away": {"id": f"a{gid}", "abbr": partido.split(" vs ")[1], "nombre": a_nom, "logo": ""},
                "dk": {"total": 2.5, "ml_home": 1.90, "ml_draw": 3.50, "ml_away": 4.10},
            },
            "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 0.9},
            "sa": {"pj": 12, "gf_pg": 1.4, "gc_pg": 1.2},
            "proy": {"cal_h": 1.85, "cal_a": 1.05, "total": 2.90},
            "dias_h": 5, "dias_a": 5,
            "sel": [
                {
                    "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                    "prob_modelo_esc1": 0.62, "prob_modelo_esc2": 0.60, "prob_modelo_conservadora": 0.60,
                    "prob_mercado_novig": 0.52, "probabilidad_final": 0.59, "prob": 0.59,
                    "cuota_referencia": 1.90, "mejor_cuota_ejecutable": 2.00, "cuota": 2.00,
                    "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": "bet365",
                    "ev_real": 0.18, "ev_ajustado": 0.14, "autorizado": True, "motivo_rechazo": None,
                    "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                    "cuota_fresca": True, "cuota_obsoleta": False, "mercado_completo": True,
                    "event_id_cuota": f"ev_{gid}", "fuente_cuota": "oddsapi",
                    "autorizado_operativamente": True, "motivos_bloqueo": [],
                    "kelly_completo": 0.12, "kelly_fraccionado": 0.03,
                    "stake_teorico": 3.0, "stake_aprobado": 3.0, "porcentaje_banca": 3.0,
                    "metodo_kelly": "kelly_binario_25pct", "estado": "LUZ VERDE", "cuota_est": False, "w_mod": 0.55,
                }
            ],
        }

    return {
        "fecha": str(fecha),
        "partidos": [
            _partido("101", "eng.1", "Premier League", "ARS vs CHE", "Arsenal", "Chelsea"),
            _partido("102", "uefa.champions", "Champions League", "RMA vs BAY", "Real Madrid", "Bayern"),
            _partido("103", "bra.1", "Brasileirão", "FLA vs PAL", "Flamengo", "Palmeiras"),
        ],
        "top_parley": [], "menu_apuestas": {}, "ingesta_meta": {},
    }


def test_catalogo_17_ligas_y_aislamiento_por_suscripcion():
    assert len(CL.ligas_activas()) == 17
    assert set(CL.slugs_por_tier("basico")) == {"eng.1", "esp.1", "ita.1"}
    assert len(CL.slugs_por_tier("pro")) == 9
    assert "uefa.champions" in CL.slugs_por_tier("pro")
    assert "uefa.europa" in CL.slugs_por_tier("pro")
    assert len(CL.slugs_por_tier("vip")) == 17

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "planes.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            H.migrar_esquema(H.DB)

            f_test = dt.date(2026, 12, 21)
            S.CACHE[str(f_test)] = {"res": _mock_jornada_multiliga(f_test), "path": "", "hora": "04:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=100.0: S.CACHE[str(f_test)]

            adm = AUTH.registrar_usuario(email="adm@p.test", nombre="Admin", password="Password123", role="admin", status="ACTIVE")
            u_bas = AUTH.registrar_usuario(email="bas@p.test", nombre="Basico", password="Password123", plan_solicitado="basico")
            u_pro = AUTH.registrar_usuario(email="pro@p.test", nombre="Pro", password="Password123", plan_solicitado="pro")
            u_vip = AUTH.registrar_usuario(email="vip@p.test", nombre="Vip", password="Password123", plan_solicitado="vip")

            BILL.aprobar_o_renovar_usuario(adm["id"], u_bas["id"], plan_code="basico", dias=30)
            BILL.aprobar_o_renovar_usuario(adm["id"], u_pro["id"], plan_code="pro", dias=30)
            BILL.aprobar_o_renovar_usuario(adm["id"], u_vip["id"], plan_code="vip", dias=30)

            u_bas = AUTH.obtener_usuario_completo(u_bas["id"])
            u_pro = AUTH.obtener_usuario_completo(u_pro["id"])
            u_vip = AUTH.obtener_usuario_completo(u_vip["id"])

            c_adm, c_bas, c_pro, c_vip = _cliente(adm), _cliente(u_bas), _cliente(u_pro), _cliente(u_vip)

            # 1. /api/config/ligas devuelve ÚNICAMENTE las ligas permitidas del plan (sin ligas bloqueadas)
            l_bas = [x["slug"] for x in c_bas.get("/api/config/ligas").json()["ligas"]]
            l_pro = [x["slug"] for x in c_pro.get("/api/config/ligas").json()["ligas"]]
            l_vip = [x["slug"] for x in c_vip.get("/api/config/ligas").json()["ligas"]]
            assert set(l_bas) == {"eng.1", "esp.1", "ita.1"}
            assert "uefa.champions" not in l_bas and "bra.1" not in l_bas
            assert len(l_pro) == 9 and "uefa.champions" in l_pro and "bra.1" not in l_pro
            assert len(l_vip) == 17 and "bra.1" in l_vip

            # 2. /api/centro_pronosticos filtra estrictamente los partidos por plan
            cp_bas = [c["liga"] for c in c_bas.get(f"/api/centro_pronosticos?fecha={f_test}").json()["partidos_cards"]]
            cp_pro = [c["liga"] for c in c_pro.get(f"/api/centro_pronosticos?fecha={f_test}").json()["partidos_cards"]]
            cp_vip = [c["liga"] for c in c_vip.get(f"/api/centro_pronosticos?fecha={f_test}").json()["partidos_cards"]]
            assert cp_bas == ["eng.1"]
            assert set(cp_pro) == {"eng.1", "uefa.champions"}
            assert set(cp_vip) == {"eng.1", "uefa.champions", "bra.1"}

            # 3. Clasificación y tickets bloquean ligas fuera del plan
            r_cl_forb = c_bas.get("/api/liga/uefa.champions/clasificacion")
            assert r_cl_forb.status_code == 403
            r_tk_forb = c_bas.post("/api/tickets", json={
                "fecha": str(f_test), "stake": 2.0,
                "patas": [{"partido": "RMA vs BAY", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"}],
            })
            assert r_tk_forb.status_code == 400

            # 4. Admin agrega Champions League al plan básico en vivo -> el usuario básico ahora la ve al instante
            r_upd = c_adm.patch("/api/admin/plans/basico", json={
                "precio_mensual_usd": 19.0,
                "ai_monthly_limit": 25,
                "ligas_permitidas": ["eng.1", "esp.1", "ita.1", "uefa.champions"],
            })
            assert r_upd.status_code == 200
            l_bas_2 = [x["slug"] for x in c_bas.get("/api/config/ligas").json()["ligas"]]
            assert "uefa.champions" in l_bas_2
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


if __name__ == "__main__":
    test_catalogo_17_ligas_y_aislamiento_por_suscripcion()
    print("  [PASS] test_catalogo_17_ligas_y_aislamiento_por_suscripcion")
    print("\nRESULTADO PLANES Y LIGAS: 1/1 PASS, 0 FAIL")
