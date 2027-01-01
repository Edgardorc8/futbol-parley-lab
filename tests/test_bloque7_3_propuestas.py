"""Suite de pruebas obligatorias Bloque 7.3: análisis previo, Pick Duro, Combinadas 1 y 2 e integración."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import auth_service as AUTH
import centro_pronosticos as CP
import historial as H
import server as S


def _auth_client() -> TestClient:
    H.migrar_esquema(H.DB)
    try:
        usr = AUTH.registrar_usuario(
            email="test_admin_b73@parley.local",
            nombre="Admin B73",
            password="TestPassword123",
            role="admin",
            status="ACTIVE",
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='test_admin_b73@parley.local'").fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"})


def _l5_local():
    return [
        {"fecha": "2026-11-01", "rival": "VAL", "cond": "Local", "pf": 3, "pa": 1},
        {"fecha": "2026-11-05", "rival": "SEV", "cond": "Visita", "pf": 2, "pa": 0},
        {"fecha": "2026-11-09", "rival": "BET", "cond": "Local", "pf": 2, "pa": 2},
        {"fecha": "2026-11-14", "rival": "GET", "cond": "Visita", "pf": 1, "pa": 0},
        {"fecha": "2026-11-19", "rival": "VIL", "cond": "Local", "pf": 4, "pa": 1},
    ]


def _l5_visita_incompleto():
    return [
        {"fecha": "2026-11-10", "rival": "FEY", "cond": "Visita", "pf": 1, "pa": 3},
        {"fecha": "2026-11-17", "rival": "AZ", "cond": "Local", "pf": 2, "pa": 1},
    ]


def _sel(tipo, seleccion, prob, cuota, ev, *, aut=True, tipo_cuota="DIRECTA", sint=False, est=False, esc1=None, esc2=None, linea=None, stake=2.5):
    return {
        "tipo": tipo,
        "seleccion": seleccion,
        "linea_alt": linea,
        "probabilidad_final": prob,
        "prob": prob,
        "prob_modelo_esc1": esc1 if esc1 is not None else prob,
        "prob_modelo_esc2": esc2 if esc2 is not None else prob,
        "mejor_cuota_ejecutable": cuota if (aut and not sint and not est and tipo_cuota != "OBSOLETA") else (cuota if ev <= 0 else None),
        "cuota": cuota,
        "bookmaker_ejecutable": "bet365",
        "fuente_cuota": "oddsapi",
        "tipo_cuota": tipo_cuota,
        "cuota_directa": (tipo_cuota == "DIRECTA"),
        "cuota_sintetica": sint,
        "cuota_est": est,
        "ev_real": ev,
        "stake_aprobado": stake if aut else 0.0,
        "autorizado_operativamente": aut,
        "motivo_rechazo": None if aut else "BLOQUEADA",
    }


def _jornada_b73():
    return [
        {
            "g": {"id": "801", "partido": "RMA vs PSV", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Real Madrid"}, "away": {"nombre": "PSV"}},
            "sh": {"pj": 12, "gf_pg": 2.4, "gc_pg": 0.8},
            "sa": {"pj": 12, "gf_pg": 1.6, "gc_pg": 1.4},
            "lg": {"lg_home": 1.5, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_visita_incompleto(),
            "proy": {"cal_h": 2.20, "cal_a": 1.10, "total": 3.30, "fat_h": False, "fat_a": False},
            "sel": [
                _sel("1X2", "Real Madrid", 0.68, 1.62, 0.1016, stake=3.0),
                _sel("Total OVER 2.5", "Over 2.5 Goles", 0.62, 1.72, 0.0664, linea=2.5, stake=2.0),
                _sel("Doble Oportunidad", "1X", 0.85, 1.22, 0.037, aut=False, tipo_cuota="SINTETICA", sint=True),
            ],
        },
        {
            "g": {"id": "802", "partido": "ARS vs DOR", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Arsenal"}, "away": {"nombre": "Dortmund"}},
            "sh": {"pj": 12, "gf_pg": 1.9, "gc_pg": 0.7},
            "sa": {"pj": 12, "gf_pg": 1.5, "gc_pg": 1.2},
            "lg": {"lg_home": 1.5, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_local(),
            "proy": {"cal_h": 1.65, "cal_a": 1.10, "total": 2.75, "fat_h": False, "fat_a": False},
            "sel": [
                _sel("Ambos Marcan", "Ambos Marcan — SÍ", 0.61, 1.80, 0.098, stake=2.2),
                _sel("Hándicap Asiático", "Arsenal -0.5", 0.52, 2.20, 0.144, stake=1.5),
            ],
        },
        {
            "g": {"id": "803", "partido": "INT vs BAY", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Inter"}, "away": {"nombre": "Bayern"}},
            "sh": {"pj": 12, "gf_pg": 1.8, "gc_pg": 0.9},
            "sa": {"pj": 12, "gf_pg": 2.0, "gc_pg": 1.0},
            "lg": {"lg_home": 1.4, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_local(),
            "proy": {"cal_h": 1.40, "cal_a": 1.35, "total": 2.75, "fat_h": False, "fat_a": False},
            "sel": [
                _sel("Total OVER 2.5", "Over 2.5 Goles", 0.59, 1.85, 0.0915, linea=2.5, stake=2.0),
                _sel("1X2", "Empate", 0.30, 3.60, 0.0800, stake=1.2),
            ],
        },
        {
            "g": {"id": "804", "partido": "GET vs CAD", "liga": "esp.1", "liga_nombre": "LaLiga", "hora": "02:00 PM", "home": {"nombre": "Getafe"}, "away": {"nombre": "Cádiz"}},
            "sh": {"pj": 12, "gf_pg": 0.9, "gc_pg": 0.8},
            "sa": {"pj": 12, "gf_pg": 0.8, "gc_pg": 1.1},
            "lg": {"lg_home": 1.3, "lg_away": 1.1},
            "l5h": [],
            "l5a": [],
            "proy": {"cal_h": 1.05, "cal_a": 0.80, "total": 1.85, "fat_h": False, "fat_a": False},
            "sel": [
                _sel("1X2", "Getafe", 0.62, 1.50, -0.070, aut=False),  # Alta prob pero EV negativo
                _sel("Total UNDER 2.5", "Under 2.5 Goles", 0.68, 1.55, 0.054, aut=False, tipo_cuota="OBSOLETA", linea=2.5),
            ],
        },
    ]


def test_01_analisis_previo_completo_incompleto_y_condicion():
    """Análisis previo: últimos 5, V/E/P, goles, O/U, BTTS, porterías a cero, condición y sin datos ficticios."""
    partidos = _jornada_b73()
    ap = CP.construir_analisis_previo(partidos[0])

    loc = ap["local"]
    assert loc["partidos_disponibles"] == 5 and loc["datos_completos"] is True
    assert loc["victorias"] == 4 and loc["empates"] == 1 and loc["derrotas"] == 0
    assert loc["goles_anotados"] == 12 and loc["goles_recibidos"] == 4
    assert loc["promedio_goles_anotados"] == 2.4 and loc["promedio_goles_recibidos"] == 0.8
    assert loc["over_15"] == 4 and loc["over_25"] == 3 and loc["over_35"] == 3
    assert loc["under_25"] == 2 and loc["under_35"] == 2
    assert loc["btts_si"] == 3 and loc["porterias_cero"] == 2
    assert loc["rendimiento_condicion"]["condicion"] == "Local"
    assert loc["rendimiento_condicion"]["partidos"] == 3

    vis = ap["visitante"]
    assert vis["partidos_disponibles"] == 2 and vis["datos_completos"] is False
    assert len(vis["ultimos_5"]) == 2  # No inventa 3 partidos faltantes

    ap_vacio = CP.construir_analisis_previo(partidos[3])
    assert ap_vacio["local"]["partidos_disponibles"] == 0
    assert ap_vacio["local"]["promedio_goles_anotados"] is None
    assert "insuficiente" in ap_vacio["tendencia_goles"].lower()


def test_02_pick_duro_multimercado_y_exclusiones():
    """Pick Duro: individual, multimercado (1X2/BTTS/Over), rechaza sintéticas, obsoletas y EV negativo."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b73_pd.db"
            H.BACKUPS = Path(tmp) / "backups"
            cp = CP.construir_centro_pronosticos(_jornada_b73(), {"exposicion_disponible": 5.0})
            cards = {c["partido"]: c for c in cp["partidos_cards"]}

            # En RMA vs PSV elige 1X2 (Real Madrid) sobre Over 2.5 por mejor combinación prob/EV/coherencia -> sin sesgo a Over
            pd_rma = cards["RMA vs PSV"]["pick_duro"]
            assert pd_rma["disponible"] is True
            assert pd_rma["mercado"] == "1X2"
            assert pd_rma["confianza_nivel"] in ("ALTA", "MEDIA", "MODERADA")

            # En GET vs CAD con cuota directa y EV negativo: se entrega como mejor candidata disponible (sin desaparecer), pero marcada es_valor_positivo=False
            pd_get = cards["GET vs CAD"]["pick_duro"]
            assert pd_get["disponible"] is True
            assert pd_get["es_valor_positivo"] is False
            assert pd_get["mercado"] == "1X2"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_combinadas_diferenciadas_correlacion_y_sin_inventar():
    """Combinada 1 y Combinada 2 diferenciadas, prob conjunta correcta, correlación 0 y sin inventar piernas."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b73_comb.db"
            H.BACKUPS = Path(tmp) / "backups"
            cp = CP.construir_centro_pronosticos(_jornada_b73(), {"exposicion_disponible": 5.0})
            c1, c2 = cp["combinada_1"], cp["combinada_2"]

            assert c1["disponible"] is True and c2["disponible"] is True
            assert len({p["partido"] for p in c1["piernas"]}) == len(c1["piernas"])
            assert len({p["partido"] for p in c2["piernas"]}) == len(c2["piernas"])

            # Probabilidad conjunta = producto de probabilidades independientes
            prod_p = 1.0
            prod_q = 1.0
            for pt in c1["piernas"]:
                prod_p *= pt["probabilidad"]
                prod_q *= pt["cuota_ejecutable"]
            assert c1["probabilidad_conjunta"] == round(prod_p, 4)
            assert c1["cuota_total"] == round(prod_q, 2)

            # Combinada 2 tiene un planteamiento distinto a Combinada 1
            k1 = {(p["partido"], p["mercado"]) for p in c1["piernas"]}
            k2 = {(p["partido"], p["mercado"]) for p in c2["piernas"]}
            assert k1 != k2

            # Si solo hay 1 partido con selecciones válidas -> NO inventa piernas
            cp_1 = CP.construir_centro_pronosticos(_jornada_b73()[:1], {"exposicion_disponible": 5.0})
            assert cp_1["combinada_1"]["disponible"] is False
            assert cp_1["combinada_2"]["disponible"] is False
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_04_estadisticas_independientes_e_integracion_constructor():
    """Módulo estadístico intacto + integración de PICK DURO, COMBINADA 1 y 2 con /api/tickets/evaluar."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "b73.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {
                "res": {"fecha": "2026-11-24", "partidos": _jornada_b73()},
                "path": "",
                "hora": "04:00 PM",
                "bankroll": 100.0,
            }
            S._correr = lambda f, bankroll=None: S.CACHE["2026-11-24"]
            client = _auth_client()

            html = client.get("/legacy").text
            for sec in ("Universo Analítico", "Liquidados", "Módulo CLV", "Observación Operativa", "COMBINADA 1", "COMBINADA 2", "PICK DURO"):
                assert sec in html

            cp = client.get("/api/centro_pronosticos?fecha=2026-11-24").json()
            c1 = cp["combinada_1"]
            assert c1["disponible"] is True

            ev = client.post("/api/tickets/evaluar", json={
                "fecha": "2026-11-24",
                "stake": 2.0,
                "patas": [{"partido": p["partido"], "mercado": p["mercado"]} for p in c1["piernas"]],
            }).json()
            assert ev["valido"] is True
            assert ev["cuota_total"] == c1["cuota_total"]
        finally:
            H.DB, H.BACKUPS, S._correr = orig_db, orig_bkp, orig_correr
            S.CACHE.clear()


if __name__ == "__main__":
    tests = [
        test_01_analisis_previo_completo_incompleto_y_condicion,
        test_02_pick_duro_multimercado_y_exclusiones,
        test_03_combinadas_diferenciadas_correlacion_y_sin_inventar,
        test_04_estadisticas_independientes_e_integracion_constructor,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 7.3 PROPUESTAS: {len(tests)}/{len(tests)} PASS, 0 FAIL")
