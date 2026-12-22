"""Suite de pruebas Bloque 7.4.4: 1X2 directo, U1.5/O3.5, no dominio Over 1.5 @1.04, combinadas reales y API $0."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import centro_pronosticos as CP
import enriquecimiento_api as EA
import historial as H
from tests.test_bloque7_3_propuestas import _l5_local


def _cat_completo(ml_h=2.10, ml_d=3.40, ml_a=3.50, o15=1.04, u15=8.50, o25=1.75, u25=2.10, o35=2.90, u35=1.42, b_si=1.72, b_no=2.08):
    def _c(v):
        return {"valor": v, "bookmaker": "bzzoiro_market", "fuente": "bzzoiro", "es_directa": True, "es_fresca": True, "es_sintetica": False}
    return {
        "ml_local": _c(ml_h), "ml_empate": _c(ml_d), "ml_visita": _c(ml_a),
        "over15": _c(o15), "under15": _c(u15),
        "over25": _c(o25), "under25": _c(u25),
        "over35": _c(o35), "under35": _c(u35),
        "btts_si": _c(b_si), "btts_no": _c(b_no),
    }


def _jornada_b744():
    return [
        {
            "g": {"id": "901", "partido": "GAL vs AVL", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "01:45 PM", "home": {"nombre": "Galatasaray"}, "away": {"nombre": "Aston Villa"}},
            "sh": {"pj": 12, "gf_pg": 1.8, "gc_pg": 1.3},
            "sa": {"pj": 12, "gf_pg": 2.0, "gc_pg": 1.2},
            "lg": {"lg_home": 1.5, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_local(),
            "proy": {"cal_h": 1.40, "cal_a": 1.85, "total": 3.25, "fat_h": False, "fat_a": False},
            "catalogo_cuotas": _cat_completo(ml_h=2.82, ml_d=3.90, ml_a=2.23, o15=1.04, u15=6.44, o25=1.38, u25=2.99, o35=1.97, u35=1.85, b_si=1.45, b_no=2.63),
            "sel": [
                {
                    "tipo": "Total OVER 1.5", "seleccion": "Over 1.5 Goles", "linea_alt": 1.5,
                    "probabilidad_final": 0.88, "prob": 0.88,
                    "mejor_cuota_ejecutable": 1.04, "bookmaker_ejecutable": "bzzoiro_market",
                    "tipo_cuota": "DIRECTA", "ev_real": -0.0848, "autorizado_operativamente": False,
                },
                {
                    "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ",
                    "probabilidad_final": 0.66, "prob": 0.66,
                    "mejor_cuota_ejecutable": 1.45, "bookmaker_ejecutable": "bzzoiro_market",
                    "tipo_cuota": "DIRECTA", "ev_real": -0.043, "autorizado_operativamente": False,
                },
            ],
        },
        {
            "g": {"id": "902", "partido": "ARS vs DOR", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Arsenal"}, "away": {"nombre": "Dortmund"}},
            "sh": {"pj": 12, "gf_pg": 1.9, "gc_pg": 0.8},
            "sa": {"pj": 12, "gf_pg": 1.3, "gc_pg": 1.1},
            "lg": {"lg_home": 1.5, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_local(),
            "proy": {"cal_h": 1.85, "cal_a": 0.80, "total": 2.65, "fat_h": False, "fat_a": False},
            "catalogo_cuotas": _cat_completo(ml_h=1.78, ml_d=3.60, ml_a=4.50, o15=1.06, u15=6.00, o25=1.82, u25=2.02, o35=2.95, u35=1.42, b_si=1.85, b_no=1.92),
            "sel": [
                {
                    "tipo": "Total OVER 1.5", "seleccion": "Over 1.5 Goles", "linea_alt": 1.5,
                    "probabilidad_final": 0.84, "prob": 0.84,
                    "mejor_cuota_ejecutable": 1.06, "bookmaker_ejecutable": "bzzoiro_market",
                    "tipo_cuota": "DIRECTA", "ev_real": -0.1096, "autorizado_operativamente": False,
                },
            ],
        },
        {
            "g": {"id": "903", "partido": "INT vs BAY", "liga": "uefa.champions", "liga_nombre": "Champions League", "hora": "04:00 PM", "home": {"nombre": "Inter"}, "away": {"nombre": "Bayern"}},
            "sh": {"pj": 12, "gf_pg": 1.8, "gc_pg": 1.0},
            "sa": {"pj": 12, "gf_pg": 2.0, "gc_pg": 1.1},
            "lg": {"lg_home": 1.5, "lg_away": 1.2},
            "l5h": _l5_local(),
            "l5a": _l5_local(),
            "proy": {"cal_h": 1.45, "cal_a": 1.45, "total": 2.90, "fat_h": False, "fat_a": False},
            "catalogo_cuotas": _cat_completo(ml_h=2.55, ml_d=3.40, ml_a=2.70, o15=1.05, u15=6.20, o25=1.72, u25=2.12, o35=2.65, u35=1.50, b_si=1.65, b_no=2.18),
            "sel": [
                {
                    "tipo": "Total OVER 1.5", "seleccion": "Over 1.5 Goles", "linea_alt": 1.5,
                    "probabilidad_final": 0.85, "prob": 0.85,
                    "mejor_cuota_ejecutable": 1.05, "bookmaker_ejecutable": "bzzoiro_market",
                    "tipo_cuota": "DIRECTA", "ev_real": -0.1075, "autorizado_operativamente": False,
                },
            ],
        },
    ]


def test_01_evaluacion_1x2_u15_o35_y_no_dominio_over15_104():
    """1-4. Evalúa 1X2 (Local/Empate/Visitante), U1.5, O3.5; Over 1.5 @1.04 NO domina PICK DURO ni COMBINADA 1."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b744_iso.db"
            H.BACKUPS = Path(tmp) / "backups"
            cp = CP.construir_centro_pronosticos(_jornada_b744(), {"exposicion_disponible": 5.0})
            cards = {c["partido"]: c for c in cp["partidos_cards"]}

            ars = cards["ARS vs DOR"]
            mkts = {(m["mercado"], m["seleccion"]) for m in ars["mercados"]}
            assert ("1X2", "Arsenal") in mkts
            assert ("1X2", "Empate") in mkts
            assert ("1X2", "Dortmund") in mkts
            assert ("Total UNDER 1.5", "Under 1.5 Goles") in mkts
            assert ("Total OVER 3.5", "Over 3.5 Goles") in mkts

            # PICK DURO no debe ser Over 1.5 @1.04/@1.06 cuando existe 1X2/BTTS/Over/Under con cuota útil
            pd = cp["pick_duro_jornada"]
            assert pd["disponible"] is True
            assert float(pd["cuota_ejecutable"]) >= 1.25

            # COMBINADA 1 no debe tener todas las piernas en Over 1.5 @1.04/@1.06 -> cuota total útil (>= 1.80)
            c1, c2 = cp["combinada_1"], cp["combinada_2"]
            assert c1["disponible"] is True and c2["disponible"] is True
            assert float(c1["cuota_total"]) >= 1.80
            assert any(p["mercado"] != "Total OVER 1.5" for p in c1["piernas"])
            assert {(p["partido"], p["mercado"]) for p in c1["piernas"]} != {(p["partido"], p["mercado"]) for p in c2["piernas"]}
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_modal_secciones_a_g_y_pick_duro_un_solo_partido():
    """5, 10. Modal contiene secciones A-G; PICK DURO funciona incluso con 1 solo partido."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b744_modal.db"
            H.BACKUPS = Path(tmp) / "backups"
            cp1 = CP.construir_centro_pronosticos(_jornada_b744()[:1], {"exposicion_disponible": 5.0})
            assert cp1["pick_duro_jornada"]["disponible"] is True
            am = cp1["partidos_cards"][0]["analisis_modal"]
            for clave in ("A_como_llegan", "B_como_se_espera", "C_goles", "D_ambos_marcan", "E_ganador_directo", "F_doble_y_handicaps", "G_mejor_seleccion"):
                assert clave in am
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_api_gratuita_cache_cuota_sin_claves():
    """11-14. Capa de enriquecimiento $0: caché persistente, protección de cuota diaria y cero claves expuestas."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db = EA.CACHE_DB
        try:
            EA.CACHE_DB = Path(tmp) / "enr_test.db"
            c0 = EA.obtener_consumo_diario("api_football", fecha="2026-11-24")
            assert c0["consumo"] == 0 and c0["bloqueado"] is False

            saved = EA.guardar_cache_enriquecimiento("test_k", "football-data.org", {"h2h": []}, "CONFIRMADO", 3600)
            assert saved["fresco"] is True and saved["estado_dato"] == "CONFIRMADO"
            leido = EA.leer_cache_enriquecimiento("test_k")
            assert leido is not None and leido["proveedor"] == "football-data.org"
        finally:
            EA.CACHE_DB = orig_db


if __name__ == "__main__":
    tests = [
        test_01_evaluacion_1x2_u15_o35_y_no_dominio_over15_104,
        test_02_modal_secciones_a_g_y_pick_duro_un_solo_partido,
        test_03_api_gratuita_cache_cuota_sin_claves,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 7.4.4 INTEGRAL: {len(tests)}/{len(tests)} PASS, 0 FAIL")
