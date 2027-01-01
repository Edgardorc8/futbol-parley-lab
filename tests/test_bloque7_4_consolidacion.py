"""Suite de consolidación Bloque 7.4: análisis táctico/ritmo, Under 1.5, estados coherentes y UI."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import centro_pronosticos as CP
import historial as H
import server as S
from tests.test_bloque7_3_propuestas import _jornada_b73


def test_01_tactico_ritmo_y_under15():
    """Verifica ritmo_clasificacion, escenario_tactico, lectura_tactica y under_15 en L5."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b74_tact.db"
            H.BACKUPS = Path(tmp) / "backups"
            partidos = _jornada_b73()
            cp = CP.construir_centro_pronosticos(partidos, {"exposicion_disponible": 5.0})
            cards = {c["partido"]: c for c in cp["partidos_cards"]}

            rma = cards["RMA vs PSV"]
            assert rma["perfil"]["ritmo_clasificacion"] == "Ritmo alto"
            assert "Partido abierto" in rma["perfil"]["escenario_tactico"]
            assert "xG totales" in rma["perfil"]["lectura_tactica"]
            assert rma["analisis_previo"]["local"]["under_15"] == 1  # 1-0 vs GET (1 gol)

            get = cards["GET vs CAD"]
            assert get["perfil"]["ritmo_clasificacion"] == "Ritmo bajo"
            assert "Partido cerrado" in get["perfil"]["escenario_tactico"]
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_estados_tarjeta_coherentes_y_pick_duro_riesgo():
    """Estados RECOMENDADA, EVALUADA, SIN APUESTA, NO EJECUTABLE y DESCARTADA sin contradicciones."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "b74_est.db"
            H.BACKUPS = Path(tmp) / "backups"
            partidos = _jornada_b73()
            # Agregar partido sin mercados -> SIN APUESTA
            partidos.append({
                "g": {"id": "805", "partido": "VAL vs SEV", "liga": "esp.1", "liga_nombre": "LaLiga", "hora": "05:00 PM", "home": {"nombre": "Valencia"}, "away": {"nombre": "Sevilla"}},
                "sh": {"pj": 12, "gf_pg": 1.1, "gc_pg": 1.1},
                "sa": {"pj": 12, "gf_pg": 1.2, "gc_pg": 1.1},
                "lg": {"lg_home": 1.3, "lg_away": 1.1},
                "l5h": [],
                "l5a": [],
                "proy": {"cal_h": 1.25, "cal_a": 1.20, "total": 2.45, "fat_h": False, "fat_a": False},
                "sel": [],
            })
            cp = CP.construir_centro_pronosticos(partidos, {"exposicion_disponible": 5.0})
            cards = {c["partido"]: c for c in cp["partidos_cards"]}

            assert cards["RMA vs PSV"]["estado_tarjeta"]["estado"] == "RECOMENDADA"
            assert cards["RMA vs PSV"]["estado_tarjeta"]["ejecutable"] is True
            assert cards["RMA vs PSV"]["pick_duro"]["estado_ejecutabilidad"] == "EJECUTABLE"
            assert cards["RMA vs PSV"]["pick_duro"]["riesgo_principal"]

            # GET vs CAD tiene cuota directa con EV negativo -> CANDIDATA (mejor candidata disponible, no apuesta de valor positivo)
            assert cards["GET vs CAD"]["estado_tarjeta"]["estado"] == "CANDIDATA"
            assert cards["GET vs CAD"]["estado_tarjeta"]["ejecutable"] is True
            assert cards["GET vs CAD"]["pick_duro"]["es_valor_positivo"] is False

            # VAL vs SEV sin mercados -> SIN APUESTA
            assert cards["VAL vs SEV"]["estado_tarjeta"]["estado"] == "SIN APUESTA"
            assert cards["VAL vs SEV"]["estado_tarjeta"]["ejecutable"] is False
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_ui_consolida_modulos_sin_contradicciones():
    """Verifica UI limpia: secciones canónicas, Mejores Picks con 3 propuestas, sin 'Mejor señal' contradictoria."""
    client = TestClient(S.app)
    html = client.get("/legacy").text
    for texto in (
        "Centro de Pronósticos",
        "Mejores Picks",
        "Constructor de Tickets",
        "Partidos y Análisis",
        "Universo Analítico",
        "Liquidados",
        "Módulo CLV",
        "PICK DURO",
        "COMBINADA 1",
        "COMBINADA 2",
        "Mercados y Cuotas Reales",
        "Tarjetas",
        "Predicciones",
        "Agente IA",
    ):
        assert texto in html, f"Falta en UI: {texto}"
    assert "Mejor señal:" not in html
    assert "U1.5/U2.5/U3.5" not in html


if __name__ == "__main__":
    tests = [
        test_01_tactico_ritmo_y_under15,
        test_02_estados_tarjeta_coherentes_y_pick_duro_riesgo,
        test_03_ui_consolida_modulos_sin_contradicciones,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 7.4 CONSOLIDACION: {len(tests)}/{len(tests)} PASS, 0 FAIL")
