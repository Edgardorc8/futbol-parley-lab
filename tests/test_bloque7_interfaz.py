"""Suite de validación Bloque 7: Centro de Pronósticos, coherencia, constructor manual y tickets sugeridos."""
import datetime as dt
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import auth_service as AUTH
import centro_pronosticos as CP
import historial as H
import server as S


def _auth_client_b7() -> TestClient:
    H.migrar_esquema(H.DB)
    try:
        usr = AUTH.registrar_usuario(
            email="adm_b7@parley.local", nombre="Admin B7", password="Password123", role="admin", status="ACTIVE"
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='adm_b7@parley.local'").fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    return TestClient(S.app, headers={"Authorization": f"Bearer {AUTH.crear_access_token(usr)}"})


def _analisis_b7(con_autorizados: bool = True) -> dict:
    return {
        "fecha": "2026-11-24",
        "partidos": [
            {
                "g": {"id": "701", "partido": "RMA vs PSV", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Real Madrid"}, "away": {"nombre": "PSV"}},
                "sh": {"pj": 12, "gf_pg": 2.4, "gc_pg": 0.9},
                "sa": {"pj": 12, "gf_pg": 1.9, "gc_pg": 1.3},
                "lg": {"lg_home": 1.5, "lg_away": 1.2},
                "proy": {"cal_h": 2.05, "cal_a": 1.15, "total": 3.20, "fat_h": False, "fat_a": False},
                "dias_h": 5, "dias_a": 5,
                "sel": [
                    {
                        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                        "probabilidad_final": 0.68, "prob": 0.68, "prob_modelo_esc1": 0.70, "prob_modelo_esc2": 0.66,
                        "mejor_cuota_ejecutable": 1.68 if con_autorizados else None, "cuota": 1.68,
                        "bookmaker_ejecutable": "bet365", "tipo_cuota": "DIRECTA" if con_autorizados else "ESTIMADA",
                        "cuota_directa": con_autorizados, "cuota_sintetica": False, "cuota_est": not con_autorizados,
                        "ev_real": 0.1424 if con_autorizados else None, "stake_aprobado": 3.00 if con_autorizados else 0.0,
                        "autorizado_operativamente": con_autorizados, "motivo_rechazo": None if con_autorizados else "SIN_CUOTA_REAL",
                    },
                    {
                        "tipo": "Total UNDER 2.5", "seleccion": "Under 2.5 Goles", "linea_alt": 2.5,
                        "probabilidad_final": 0.32, "prob": 0.32, "prob_modelo_esc1": 0.30, "prob_modelo_esc2": 0.34,
                        "mejor_cuota_ejecutable": 3.60 if con_autorizados else None, "cuota": 3.60,
                        "bookmaker_ejecutable": "pinnacle", "tipo_cuota": "DIRECTA",
                        "cuota_directa": True, "cuota_sintetica": False, "cuota_est": False,
                        "ev_real": 0.1520 if con_autorizados else None, "stake_aprobado": 1.20 if con_autorizados else 0.0,
                        "autorizado_operativamente": con_autorizados, "motivo_rechazo": None if con_autorizados else "SIN_CUOTA_REAL",
                    },
                    {
                        "tipo": "Doble Oportunidad", "seleccion": "1X", "linea_alt": None,
                        "probabilidad_final": 0.80, "prob": 0.80,
                        "mejor_cuota_ejecutable": None, "cuota": 1.30,
                        "tipo_cuota": "SINTETICA", "cuota_directa": False, "cuota_sintetica": True, "cuota_est": False,
                        "ev_real": None, "stake_aprobado": 0.0, "autorizado_operativamente": False, "motivo_rechazo": "CUOTA_SINTETICA_NO_EJECUTABLE",
                    },
                ],
            },
            {
                "g": {"id": "702", "partido": "ARS vs DOR", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Arsenal"}, "away": {"nombre": "Dortmund"}},
                "sh": {"pj": 12, "gf_pg": 1.9, "gc_pg": 0.8},
                "sa": {"pj": 12, "gf_pg": 1.5, "gc_pg": 1.1},
                "lg": {"lg_home": 1.5, "lg_away": 1.2},
                "proy": {"cal_h": 1.65, "cal_a": 1.05, "total": 2.70, "fat_h": False, "fat_a": False},
                "dias_h": 6, "dias_a": 4,
                "sel": [
                    {
                        "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ", "linea_alt": None,
                        "probabilidad_final": 0.60, "prob": 0.60, "prob_modelo_esc1": 0.61, "prob_modelo_esc2": 0.59,
                        "mejor_cuota_ejecutable": 1.85 if con_autorizados else None, "cuota": 1.85,
                        "bookmaker_ejecutable": "betsson", "tipo_cuota": "DIRECTA" if con_autorizados else "ESTIMADA",
                        "cuota_directa": con_autorizados, "cuota_sintetica": False, "cuota_est": not con_autorizados,
                        "ev_real": 0.1100 if con_autorizados else None, "stake_aprobado": 2.20 if con_autorizados else 0.0,
                        "autorizado_operativamente": con_autorizados, "motivo_rechazo": None if con_autorizados else "SIN_CUOTA_REAL",
                    },
                ],
            },
        ],
    }


def test_01_pantalla_principal_navegacion_y_reglas_ui():
    """1, 17, 19, 20, 21 y 22. Valida la nueva UI, las 11 secciones, ausencia de cálculos financieros en JS y responsive."""
    client = TestClient(S.app)
    r = client.get("/legacy")
    assert r.status_code == 200
    html = r.text
    for seccion in (
        "Centro de Pronósticos", "Mejores Picks", "Constructor de Tickets", "Partidos y Análisis",
        "Universo Analítico", "Apostados", "Liquidados", "Módulo CLV", "Diagnóstico",
        "Observación Operativa", "Editor CSV", "Mi Boleta", "Modo seguimiento",
    ):
        assert seccion in html, f"Falta sección/texto: {seccion}"
    assert "El modelo no ha encontrado oportunidades que cumplan todos los criterios actuales." in html
    assert "getBankrollInput" not in html
    assert "overflow-x:clip" in html


def test_02_centro_pronosticos_coherencia_contradicciones_y_exclusiones():
    """2–10. Perfil del partido, coherencia, detección de contradicción Under en partido de goles, y exclusión sintética/estimada."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "cp.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {"res": _analisis_b7(True), "path": "", "hora": "04:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=None: S.CACHE["2026-11-24"]
            client = _auth_client_b7()

            d = client.get("/api/centro_pronosticos?fecha=2026-11-24").json()
            assert d["sin_oportunidades"] is False
            cards = {c["partido"]: c for c in d["partidos_cards"]}
            rma = cards["RMA vs PSV"]

            # El mejor mercado prioriza COHERENTE (Over 2.5 EXCELENTE) sobre Under 2.5 aunque Under tenga mayor EV
            assert rma["mejor_mercado"]["mercado"] == "Total OVER 2.5"
            assert rma["mejor_mercado"]["clasificacion"] == "EXCELENTE"
            assert rma["mejor_mercado"]["coherencia"]["estado"] == "COHERENTE"

            # El evaluador detecta contradicción en Under 2.5 (3.20 goles esperados)
            under = next(m for m in rma["mercados"] if m["mercado"] == "Total UNDER 2.5")
            assert under["coherencia"]["estado"] == "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
            assert "contradice" in under["coherencia"]["explicacion"].lower()

            # La cuota sintética queda DESCARTADA y NO EVALUABLE
            dob = next(m for m in rma["mercados"] if m["mercado"] == "Doble Oportunidad")
            assert dob["clasificacion"] == "DESCARTADA"
            assert dob["coherencia"]["estado"] == "NO EVALUABLE"
            assert all(op["tipo_cuota"] != "SINTETICA" for op in d["mejores_oportunidades"])

            # Caso sin oportunidades autorizadas -> mensaje explícito sin inventar picks
            S.CACHE["2026-11-24"]["res"] = _analisis_b7(False)
            d_vacio = client.get("/api/centro_pronosticos?fecha=2026-11-24").json()
            assert d_vacio["sin_oportunidades"] is True
            assert d_vacio["mejores_oportunidades"] == []
            assert "no ha encontrado oportunidades" in d_vacio["mensaje_sin_oportunidades"]
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


def test_03_constructor_manual_tickets_sugeridos_correlacion_y_exposicion():
    """11–16. Constructor manual, evaluación backend, correlación, exposición 5%, y sugeridos Conservador/Equilibrado/Agresivo."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "tk.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {"res": _analisis_b7(True), "path": "", "hora": "04:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=None: S.CACHE["2026-11-24"]
            client = _auth_client_b7()

            # 1. Sugeridos: Conservador (2) disponible; Equilibrado/Agresivo marcan limitación al haber solo 2 partidos distintos
            cp = client.get("/api/centro_pronosticos?fecha=2026-11-24").json()
            sugs = {s["perfil"]: s for s in cp["tickets_sugeridos"]}
            assert sugs["CONSERVADOR"]["disponible"] is True and sugs["CONSERVADOR"]["num_selecciones"] == 2
            assert sugs["EQUILIBRADO"]["incompleto"] is True
            assert "independencia" in sugs["CONSERVADOR"]["limitacion_dependencia"].lower()

            # 2. Evaluar ticket con 2 selecciones del MISMO partido -> rechazado (Opción B: máx 1 selección por partido)
            ev_corr = client.post("/api/tickets/evaluar", json={
                "fecha": "2026-11-24", "stake": 2.0,
                "patas": [
                    {"partido": "RMA vs PSV", "mercado": "Total OVER 2.5"},
                    {"partido": "RMA vs PSV", "mercado": "Total UNDER 2.5"},
                ],
            }).json()
            assert ev_corr["valido"] is False and any("1 selección por partido" in e for e in ev_corr["errores"])

            # 3. En V15 tickets libres, un monto libre ($10.00) o vacío es válido sin tope de banca; solo se rechaza monto negativo
            ev_free = client.post("/api/tickets/evaluar", json={
                "fecha": "2026-11-24", "stake": 10.0,
                "patas": [
                    {"partido": "RMA vs PSV", "mercado": "Total OVER 2.5"},
                    {"partido": "ARS vs DOR", "mercado": "Ambos Marcan"},
                ],
            }).json()
            assert ev_free["valido"] is True and ev_free["modo_libre"] is True

            # 4. Evaluar y registrar ticket válido ($2.00)
            ev_ok = client.post("/api/tickets/evaluar", json={
                "fecha": "2026-11-24", "stake": 2.0,
                "patas": [
                    {"partido": "RMA vs PSV", "mercado": "Total OVER 2.5"},
                    {"partido": "ARS vs DOR", "mercado": "Ambos Marcan"},
                ],
            }).json()
            assert ev_ok["valido"] is True and ev_ok["cuota_total"] == round(1.68 * 1.85, 2)

            r_post = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "stake": 2.0,
                "patas": [
                    {"partido": "RMA vs PSV", "mercado": "Total OVER 2.5"},
                    {"partido": "ARS vs DOR", "mercado": "Ambos Marcan"},
                ],
            })
            assert r_post.status_code == 200
            assert H.listar_tickets(user_id=None)["total"] == 1

            # 5. Caso con solo 1 selección válida: NO completa combinada artificialmente
            an_1 = _analisis_b7(True)
            an_1["partidos"] = an_1["partidos"][:1]
            an_1["partidos"][0]["sel"] = an_1["partidos"][0]["sel"][:1]
            c_1 = CP.construir_centro_pronosticos(an_1["partidos"], {"exposicion_disponible": 5.0})
            assert c_1["tickets_sugeridos"][0]["disponible"] is False
            assert "1 selección" in c_1["tickets_sugeridos"][0]["motivo"]
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


if __name__ == "__main__":
    tests = [
        test_01_pantalla_principal_navegacion_y_reglas_ui,
        test_02_centro_pronosticos_coherencia_contradicciones_y_exclusiones,
        test_03_constructor_manual_tickets_sugeridos_correlacion_y_exposicion,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 7 INTERFAZ: {len(tests)}/{len(tests)} PASS, 0 FAIL")
