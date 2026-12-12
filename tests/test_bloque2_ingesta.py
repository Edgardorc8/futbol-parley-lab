"""Suite de las 20 pruebas obligatorias del Bloque 2 — Ingesta, Matching, Cuotas y Caché.
100% simulada en local (cero llamadas de red y cero consumo de créditos de APIs).
Ejecución: python tests/test_bloque2_ingesta.py
"""
import concurrent.futures
import datetime as dt
import io
import json
import sys
import tempfile
import time
import traceback
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fuentes as F
import historial as H
import main as P
import motor as M


class _FakeHTTPResponse:
    def __init__(self, payload: dict | list, headers: dict | None = None):
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers = headers or {}

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


def _juego_espn(gid="401", liga="uefa.champions", h_id="86", h_nom="Real Madrid", h_ab="RMA",
                a_id="166", a_nom="Lille", a_ab="LILL", iso="2026-11-24T20:00:00Z"):
    return {
        "id": gid,
        "liga": liga,
        "liga_nombre": F.LIGAS[liga][0],
        "hora": "04:00 PM",
        "inicio_iso": iso,
        "partido": f"{h_ab} vs {a_ab}",
        "estado": "Scheduled",
        "home": {"id": h_id, "abbr": h_ab, "nombre": h_nom, "short_nombre": h_nom, "logo": ""},
        "away": {"id": a_id, "abbr": a_ab, "nombre": a_nom, "short_nombre": a_nom, "logo": ""},
        "dk": {"total": 2.5, "ml_home": 1.65, "ml_draw": 3.90, "ml_away": 5.10},
    }


# 1. Paginación de Bzzoiro con más de 6 páginas
def test_01_bzzoiro_paginacion_mas_de_6_paginas():
    with tempfile.TemporaryDirectory() as tmp:
        paginas_mock = {}
        for p_idx in range(1, 10):  # 9 páginas (> 6)
            u = f"https://sports.bzzoiro.com/api/v2/events/?date_from=2026-11-23&date_to=2026-11-25&limit={F.BZZOIRO_PAGE_LIMIT}" if p_idx == 1 else f"https://sports.bzzoiro.com/api/v2/events/?offset={p_idx}"
            nxt = f"https://sports.bzzoiro.com/api/v2/events/?offset={p_idx + 1}" if p_idx < 9 else None
            paginas_mock[u] = {
                "results": [
                    {"id": p_idx * 10 + 1, "league": {"id": 7, "name": "Champions League", "is_women": False},
                     "home_team": f"ClubH_{p_idx}_1", "away_team": f"ClubA_{p_idx}_1", "event_date": "2026-11-24T20:00:00Z"},
                    {"id": p_idx * 10 + 2, "league": {"id": 7, "name": "Champions League", "is_women": False},
                     "home_team": "Real Madrid" if p_idx == 9 else f"ClubH_{p_idx}_2",
                     "away_team": "LOSC Lille" if p_idx == 9 else f"ClubA_{p_idx}_2",
                     "event_date": "2026-11-24T20:00:00Z"},
                ],
                "next": nxt,
            }

        def _opener(req, timeout=20):
            return _FakeHTTPResponse(paginas_mock[req.full_url])

        res = F.descargar_eventos_bzzoiro(
            dt.date(2026, 11, 24), api_key="fake_token", ligas_objetivo={7},
            cache_dir=Path(tmp), opener=_opener, ahora_utc=dt.datetime(2026, 11, 24, 12, 0, tzinfo=dt.timezone.utc),
        )
        assert res["completo"] is True and res["truncado"] is False
        assert res["paginas"] == 9
        assert len(res["eventos"]) == 18
        assert any(e["home_team"] == "Real Madrid" for e in res["eventos"]), "No debe perder el partido de la página 9"


# 2. Eventos repetidos entre páginas
def test_02_bzzoiro_eventos_repetidos_deduplicados():
    with tempfile.TemporaryDirectory() as tmp:
        u1 = f"https://sports.bzzoiro.com/api/v2/events/?date_from=2026-11-23&date_to=2026-11-25&limit={F.BZZOIRO_PAGE_LIMIT}"
        u2 = "https://sports.bzzoiro.com/api/v2/events/?offset=2"
        datos = {
            u1: {"results": [{"id": 501, "home_team": "A"}, {"id": 502, "home_team": "B"}], "next": u2},
            u2: {"results": [{"id": 502, "home_team": "B"}, {"id": 503, "home_team": "C"}], "next": None},
        }
        res = F.descargar_eventos_bzzoiro(
            dt.date(2026, 11, 24), api_key="fake", cache_dir=Path(tmp),
            opener=lambda req, timeout=20: _FakeHTTPResponse(datos[req.full_url]),
        )
        ids = [e["id"] for e in res["eventos"]]
        assert ids == [501, 502, 503]


# 3. Páginas sin resultados
def test_03_bzzoiro_paginas_sin_resultados():
    with tempfile.TemporaryDirectory() as tmp:
        res = F.descargar_eventos_bzzoiro(
            dt.date(2026, 11, 24), api_key="fake", cache_dir=Path(tmp),
            opener=lambda req, timeout=20: _FakeHTTPResponse({"results": [], "next": "https://loop-ignorado"}),
        )
        assert res["eventos"] == []
        assert res["completo"] is True and res["truncado"] is False


# 4. Paginación interrumpida y bucle de URL repetida
def test_04_bzzoiro_paginacion_interrumpida_y_bucle():
    with tempfile.TemporaryDirectory() as tmp:
        u1 = f"https://sports.bzzoiro.com/api/v2/events/?date_from=2026-11-23&date_to=2026-11-25&limit={F.BZZOIRO_PAGE_LIMIT}"
        u2 = "https://sports.bzzoiro.com/api/v2/events/?offset=2"

        def _opener_falla(req, timeout=20):
            if req.full_url == u1:
                return _FakeHTTPResponse({"results": [{"id": 1, "home_team": "X"}], "next": u2})
            raise urllib.error.URLError("timeout en página 2 con Token SECRETO_XYZ")

        r_int = F.descargar_eventos_bzzoiro(dt.date(2026, 11, 24), api_key="SECRETO_XYZ", cache_dir=Path(tmp), opener=_opener_falla)
        assert r_int["completo"] is False and r_int["truncado"] is True
        assert "SECRETO_XYZ" not in (r_int["motivo_truncado"] or "")
        # La caché en disco debe registrar completo=False para no confundirse con descarga completa
        guardado = json.loads((Path(tmp) / "bzzoiro_20261124.json").read_text(encoding="utf-8"))
        assert guardado["completo"] is False and guardado["truncado"] is True

        # Probar detección de URL repetida (bucle infinito)
        tmp2 = Path(tmp) / "loop"
        r_loop = F.descargar_eventos_bzzoiro(
            dt.date(2026, 11, 24), api_key="fake", cache_dir=tmp2,
            opener=lambda req, timeout=20: _FakeHTTPResponse({"results": [{"id": 9}], "next": u1}),
        )
        assert r_loop["truncado"] is True and r_loop["motivo_truncado"] == "PAGINA_REPETIDA_DETECTADA"


# 5. Matching de equipos correctos (incluyendo los 7 clubes auditados)
def test_05_matching_equipos_correctos_y_7_clubes():
    alias = F._cargar_alias()
    casos = [
        ("ita.1", "4007", "Monza", "110", "Internazionale", 4, 1286, "Monza", 77, "Inter", "soccer_italy_serie_a", "Monza", "Inter Milan"),
        ("eng.1", "337", "Brentford", "359", "Arsenal", 1, 16, "Brentford", 99, "Arsenal", "soccer_epl", "Brentford", "Arsenal"),
        ("esp.1", "1538", "Levante", "86", "Real Madrid", 3, 46, "Levante UD", 57, "Real Madrid", "soccer_spain_la_liga", "Levante", "Real Madrid"),
        ("ger.1", "122", "FC Cologne", "124", "Bayern Munich", 5, 94, "1. FC Köln", 88, "Bayern München", "soccer_germany_bundesliga", "1. FC Köln", "Bayern Munich"),
        ("uefa.champions", "166", "Lille", "86", "Real Madrid", 7, 106, "LOSC Lille", 57, "Real Madrid", "soccer_uefa_champs_league", "Lille", "Real Madrid"),
    ]
    for liga, hid, hnom, aid, anom, bzz_lg, b_hid, b_hnom, b_aid, b_anom, sk, o_hnom, o_anom in casos:
        g = _juego_espn(liga=liga, h_id=hid, h_nom=hnom, a_id=aid, a_nom=anom)
        evs_bzz = [
            # Trampa femenina y filial U23 que deben ignorarse
            {"id": 9991, "league": {"id": 36, "name": "Liga F", "is_women": True}, "home_team": hnom, "away_team": anom, "event_date": "2026-11-24T20:00:00Z"},
            {"id": 9992, "league": {"id": bzz_lg, "name": "Test", "is_women": False}, "home_team": "Inter U23", "away_team": "Monza U23", "event_date": "2026-11-24T20:00:00Z"},
            # Evento real correcto
            {"id": 100, "league": {"id": bzz_lg, "name": "Real", "is_women": False},
             "home_team": b_hnom, "away_team": b_anom,
             "home_team_obj": {"id": b_hid}, "away_team_obj": {"id": b_aid},
             "event_date": "2026-11-24T20:00:00Z"},
        ]
        mb = F.match_evento_detallado(g, evs_bzz, alias, fuente="bzzoiro", registrar_no_match=False)
        assert mb["ok"] is True and mb["evento"]["id"] == 100, f"Falló Bzzoiro en {hnom} vs {anom}: {mb}"

        evs_odds = [{"id": "oa1", "sport_key": sk, "home_team": o_hnom, "away_team": o_anom, "commence_time": "2026-11-24T20:00:00Z"}]
        mo = F.match_evento_detallado(g, evs_odds, alias, fuente="oddsapi", registrar_no_match=False)
        assert mo["ok"] is True and mo["evento"]["id"] == "oa1", f"Falló OddsAPI en {hnom} vs {anom}: {mo}"


# 6. Equipos con nombres ambiguos -> BLOQUEADO_AMBIGUO
def test_06_matching_ambiguo_bloqueado():
    g = _juego_espn(liga="eng.1", h_id="9001", h_nom="United", a_id="9002", a_nom="City")
    eventos = [
        {"id": "e1", "sport_key": "soccer_epl", "home_team": "United A", "away_team": "City A", "commence_time": "2026-11-24T20:00:00Z"},
        {"id": "e2", "sport_key": "soccer_epl", "home_team": "United B", "away_team": "City B", "commence_time": "2026-11-24T20:00:00Z"},
    ]
    r = F.match_evento_detallado(g, eventos, {}, fuente="oddsapi", min_lado=0.75, min_promedio=0.75, registrar_no_match=False)
    assert r["ok"] is False and r["estado"] == "BLOQUEADO_AMBIGUO" and r["evento"] is None


# 7. Local/visitante intercambiados
def test_07_matching_local_visitante_intercambiados():
    g = _juego_espn(liga="eng.1", h_id="359", h_nom="Arsenal", h_ab="ARS", a_id="363", a_nom="Chelsea", a_ab="CHE")
    eventos = [{"id": "inv1", "sport_key": "soccer_epl", "home_team": "Chelsea", "away_team": "Arsenal", "commence_time": "2026-11-24T20:00:00Z"}]
    r = F.match_evento_detallado(g, eventos, {}, fuente="oddsapi", registrar_no_match=False)
    assert r["ok"] is False and r["estado"] == "ORIENTACION_INVERTIDA"


# 8. Diferencias de competición y horarios
def test_08_matching_competicion_y_horarios():
    g = _juego_espn(liga="uefa.champions", h_id="359", h_nom="Arsenal", a_id="110", a_nom="Internazionale", iso="2026-11-24T20:00:00Z")
    alias = F._cargar_alias()
    # Competición errónea (Europa League en vez de Champions)
    ev_comp = [{"id": "c1", "sport_key": "soccer_uefa_europa_league", "home_team": "Arsenal", "away_team": "Inter Milan", "commence_time": "2026-11-24T20:00:00Z"}]
    r1 = F.match_evento_detallado(g, ev_comp, alias, fuente="oddsapi", registrar_no_match=False)
    assert r1["ok"] is False and r1["estado"] == "COMPETICION_DISTINTA"

    # Misma competición pero 30 horas de diferencia
    ev_hora = [{"id": "c2", "sport_key": "soccer_uefa_champs_league", "home_team": "Arsenal", "away_team": "Inter Milan", "commence_time": "2026-11-26T02:00:00Z"}]
    r2 = F.match_evento_detallado(g, ev_hora, alias, fuente="oddsapi", registrar_no_match=False)
    assert r2["ok"] is False and r2["estado"] == "HORARIO_FUERA_DE_VENTANA"


# 9. Sugerencias top-3 ordenadas por similitud sin rellenar mapear_a
def test_09_sugerencias_top3_ordenadas():
    with tempfile.TemporaryDirectory() as tmp:
        al_p = Path(tmp) / "alias_test.json"
        al_p.write_text(json.dumps({"ConfirmadoFC": {"mapear_a": "Real", "confirmado": True}}), encoding="utf-8")
        g = _juego_espn(liga="esp.1", h_id="7777", h_nom="Atlético Baleares", a_id="8888", a_nom="rival x")
        evs = [
            {"id": "1", "sport_key": "soccer_spain_la_liga", "home_team": "Macarthur FC", "away_team": "Z", "commence_time": "2026-11-24T20:00:00Z"},
            {"id": "2", "sport_key": "soccer_spain_la_liga", "home_team": "Atletico Balear", "away_team": "Z", "commence_time": "2026-11-24T20:00:00Z"},
            {"id": "3", "sport_key": "soccer_spain_la_liga", "home_team": "Atletico Madrid", "away_team": "Z", "commence_time": "2026-11-24T20:00:00Z"},
            {"id": "4", "sport_key": "soccer_spain_la_liga", "home_team": "Athletic Bilbao", "away_team": "Z", "commence_time": "2026-11-24T20:00:00Z"},
            {"id": "5", "sport_key": "soccer_spain_la_liga", "home_team": "Ilves", "away_team": "Z", "commence_time": "2026-11-24T20:00:00Z"},
        ]
        r = F.match_evento_detallado(g, evs, json.loads(al_p.read_text("utf-8")), fuente="oddsapi", alias_path=al_p)
        assert r["ok"] is False
        guardado = json.loads(al_p.read_text("utf-8"))
        assert guardado["ConfirmadoFC"]["mapear_a"] == "Real"
        entry = guardado["Atlético Baleares"]
        assert entry["mapear_a"] == ""
        sugs = entry["sugerencias"]
        assert len(sugs) == 3
        assert sugs[0]["equipo"] == "Atletico Balear"
        assert sugs[0]["score"] >= sugs[1]["score"] >= sugs[2]["score"]
        assert all(s["equipo"] not in ("Macarthur FC", "Ilves") for s in sugs)


# 10. Cuotas directas
def test_10_cuotas_directas():
    now = dt.datetime(2026, 11, 24, 15, 0, tzinfo=dt.timezone.utc)
    cot = F.construir_cotizacion(
        valor=1.95, fuente="oddsapi", bookmaker="pinnacle", mercado="btts", clave="btts_si",
        linea=None, seleccion="Ambos Marcan — SÍ", captured_at="2026-11-24T14:30:00Z",
        es_directa=True, es_sintetica=False, ahora_utc=now, event_id="ev99",
    )
    assert cot["tipo_cuota"] == "DIRECTA"
    assert cot["es_directa"] is True and cot["es_sintetica"] is False and cot["es_fresca"] is True
    assert cot["mejor_ejecutable"] == 1.95


# 11. Cuotas sintéticas (dutching 1X no se presenta como directa ejecutable)
def test_11_cuotas_sinteticas_separadas_de_directas():
    now = dt.datetime(2026, 11, 24, 15, 0, tzinfo=dt.timezone.utc)
    cot_sint = F.construir_cotizacion(
        valor=(1.80 * 3.60) / (1.80 + 3.60), fuente="bzzoiro", bookmaker="bzzoiro_market",
        mercado="bzzoiro", clave="dc_1x", linea=None, seleccion="Local o Empate (1X)",
        captured_at="2026-11-24T14:45:00Z", es_directa=False, es_sintetica=True, ahora_utc=now, event_id="600",
    )
    assert cot_sint["tipo_cuota"] == "SINTETICA"
    assert cot_sint["es_directa"] is False and cot_sint["es_sintetica"] is True
    assert cot_sint["mejor_ejecutable"] is None

    # Una sintética jamás pisa una directa fresca en fusión
    cot_dir = F.construir_cotizacion(
        valor=1.24, fuente="csv_manual", bookmaker="csv_manual", mercado="csv_manual",
        clave="dc_1x", linea=None, seleccion="Local o Empate (1X)",
        captured_at="2026-11-24T14:50:00Z", es_directa=True, es_sintetica=False, ahora_utc=now, event_id="csv1",
    )
    vig, _ = P.fusionar_catalogos_partido({"dc_1x": cot_dir}, {"dc_1x": cot_sint})
    assert vig["dc_1x"]["tipo_cuota"] == "DIRECTA" and vig["dc_1x"]["valor"] == 1.24

    # En historial, una cuota sintética no recibe cuota_ejecutable ni es_recomendado=1
    ev_h = H.evaluar_elegibilidad_pick(
        mercado_canonico="Doble Oportunidad", cuota=1.35, cuota_es_real=1, prob_real=0.80,
        prob_mercado_novig=0.72, estado="LUZ VERDE", tipo_cuota="SINTETICA", cuota_directa=False, cuota_sintetica=True,
    )
    assert ev_h["es_recomendado"] == 0
    assert ev_h["cuota_ejecutable"] is None
    assert ev_h["motivo_rechazo"] == "CUOTA_SINTETICA_NO_EJECUTABLE"


# 12. Cuotas obsoletas no pueden aparecer como actuales
def test_12_cuotas_obsoletas_bloqueadas():
    now = dt.datetime(2026, 11, 24, 20, 0, tzinfo=dt.timezone.utc)
    cot_vieja = F.construir_cotizacion(
        valor=2.10, fuente="oddsapi", bookmaker="pinnacle", mercado="h2h", clave="ml_local",
        linea=None, seleccion="Local", captured_at="2026-11-24T08:00:00Z",  # 12h > 6h max
        es_directa=True, es_sintetica=False, ahora_utc=now, event_id="old1",
    )
    assert cot_vieja["tipo_cuota"] == "OBSOLETA"
    assert cot_vieja["es_obsoleta"] is True and cot_vieja["es_fresca"] is False
    assert F.extraer_mapa_plano({"ml_local": cot_vieja}) == {}, "Nunca debe pasar al mapa de cuotas vigentes"


# 13. Mercados incompletos y no mezcla de líneas
def test_13_mercados_incompletos_y_lineas_exactas():
    now = dt.datetime(2026, 11, 24, 15, 0, tzinfo=dt.timezone.utc)
    bms = [
        # Operador 1: solo tiene Over 2.5 (falta Under 2.5)
        {"key": "pinnacle", "last_update": "2026-11-24T14:50:00Z",
         "markets": [{"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.92}]}]},
        # Operador 2: tiene Under pero de línea 2.25 (distinta línea)
        {"key": "bet365", "last_update": "2026-11-24T14:50:00Z",
         "markets": [{"key": "totals", "outcomes": [{"name": "Under", "point": 2.25, "price": 1.95}]}]},
    ]
    sel = F.seleccionar_mercado_bookmakers(bms, market_key="totals", linea_exacta=2.5, ahora_utc=now)
    assert sel["mercado_completo"] is False and sel["referencia"] is None
    assert len(sel["incompletos"]) == 1


# 14. Devigging con cotizaciones de una misma casa vs mejor precio disponible
def test_14_devigging_misma_casa_vs_mejor_precio():
    now = dt.datetime(2026, 11, 24, 15, 0, tzinfo=dt.timezone.utc)
    bms = [
        {"key": "pinnacle", "last_update": "2026-11-24T14:50:00Z",
         "markets": [{"key": "totals", "outcomes": [
             {"name": "Over", "point": 2.5, "price": 1.91},
             {"name": "Under", "point": 2.5, "price": 1.95},
         ]}]},
        {"key": "williamhill", "last_update": "2026-11-24T14:50:00Z",
         "markets": [{"key": "totals", "outcomes": [
             {"name": "Over", "point": 2.5, "price": 1.98},
             {"name": "Under", "point": 2.5, "price": 1.82},
         ]}]},
    ]
    sel = F.seleccionar_mercado_bookmakers(bms, market_key="totals", linea_exacta=2.5, ahora_utc=now)
    assert sel["mercado_completo"] is True
    # Referencia para devigging proviene íntegramente de pinnacle (sin mezclar con williamhill)
    assert sel["referencia"]["bookmaker"] == "pinnacle"
    assert sel["referencia"]["lados"] == {"over": 1.91, "under": 1.95}
    # Pero el mejor ejecutable directo en Over 2.5 registra a williamhill (1.98)
    assert sel["mejores_ejecutables"]["over"] == (1.98, "williamhill")


# 15. CSV completo + hándicap + no sobrescribir con vacíos + duplicados
def test_15_csv_completo_validaciones_y_no_sobrescritura():
    with tempfile.TemporaryDirectory() as tmp:
        orig_ent = P.ENTRADA
        try:
            P.ENTRADA = Path(tmp)
            fecha = dt.date(2026, 11, 24)
            g1 = _juego_espn(gid="1", liga="esp.1", h_nom="Real Madrid", h_ab="RMA", a_nom="Levante", a_ab="LEV")
            P.guardar_cuotas(fecha, {
                "RMA vs LEV": {
                    "ml_local": 1.45, "ml_empate": 4.50, "ml_visita": 6.80,
                    "dc_1x": 1.14, "dc_x2": 2.75,
                    "over15": 1.22, "under15": 4.10,
                    "over25": 1.68, "under25": 2.18,
                    "over35": 2.65, "under35": 1.48,
                    "btts_si": 1.92, "btts_no": 1.88,
                    "ah_away_+1.5": 1.72,
                }
            })
            # Guardar actualización parcial con celdas vacías NO debe borrar over25 ni btts_si
            P.guardar_cuotas(fecha, {"RMA vs LEV": {"ml_local": 1.48, "over25": "", "btts_si": ""}})
            cat, errs = P.leer_cuotas_detalladas(fecha, juegos=[g1])
            assert errs == []
            c_rma = cat["RMA vs LEV"]
            assert c_rma["ml_local"]["valor"] == 1.48
            assert c_rma["over25"]["valor"] == 1.68
            assert c_rma["btts_si"]["valor"] == 1.92
            assert c_rma["dc_1x"]["es_directa"] is True
            assert c_rma["ah_away_+1.5"]["linea"] == 1.5 and c_rma["ah_away_+1.5"]["es_directa"] is True

            # Probar rechazo de columna sin mercado identificable y duplicados
            csv_malo = Path(tmp) / "cuotas_20261125.csv"
            csv_malo.write_text(
                "partido;over25;columna_inventada\nRMA vs LEV;1.85;2.10\nRMA vs LEV;1.90;2.10\nPARTIDO_FANTASMA;1.80;2.0\n",
                encoding="utf-8-sig",
            )
            cat2, errs2 = P.leer_cuotas_detalladas(dt.date(2026, 11, 25), juegos=[g1])
            assert "RMA vs LEV" not in cat2, "Partidos duplicados en CSV deben bloquearse"
            motivos = {e["motivo"].split()[0] for e in errs2}
            assert "MERCADO_CSV_NO_IDENTIFICADO" in motivos
            assert "PARTIDO_DUPLICADO_CSV" in motivos
            assert "PARTIDO_NO_IDENTIFICADO" in motivos
        finally:
            P.ENTRADA = orig_ent


# 16. CSV antiguo (6 columnas heredadas)
def test_16_csv_antiguo_compatible():
    with tempfile.TemporaryDirectory() as tmp:
        orig_ent = P.ENTRADA
        try:
            P.ENTRADA = Path(tmp)
            f = dt.date(2026, 11, 21)
            (Path(tmp) / "cuotas_20261121.csv").write_text(
                "partido;ml_local;dc_1x;dc_x2;under35;over15\nRMA vs LILL;1.62;1.18;;1.44;1.26\n",
                encoding="utf-8-sig",
            )
            plano = P.leer_cuotas(f)
            assert plano["RMA vs LILL"] == {"ml_local": 1.62, "dc_1x": 1.18, "under35": 1.44, "over15": 1.26}
        finally:
            P.ENTRADA = orig_ent


# 17. CSV con comas decimales y derivación sintética cuando falta dc_1x explícito
def test_17_csv_con_comas_decimales():
    with tempfile.TemporaryDirectory() as tmp:
        orig_ent = P.ENTRADA
        try:
            P.ENTRADA = Path(tmp)
            f = dt.date(2026, 11, 26)
            (Path(tmp) / "cuotas_20261126.csv").write_text(
                "partido;ml_local;ml_empate;ml_visita;btts_si;btts_no\nRMA vs LILL;1,80;3,60;4,50;1,85;1,95\n",
                encoding="utf-8-sig",
            )
            cat, errs = P.leer_cuotas_detalladas(f)
            assert errs == []
            c = cat["RMA vs LILL"]
            assert c["ml_local"]["valor"] == 1.80 and c["ml_local"]["es_directa"] is True
            # dc_1x derivado de 1,80 y 3,60 = 1.20 -> marcado como SINTETICA, no directa
            assert c["dc_1x"]["valor"] == 1.20
            assert c["dc_1x"]["tipo_cuota"] == "SINTETICA" and c["dc_1x"]["es_directa"] is False
        finally:
            P.ENTRADA = orig_ent


# 18. Control mensual de créditos persistente entre días
def test_18_control_mensual_creditos():
    with tempfile.TemporaryDirectory() as tmp:
        cf = Path(tmp) / "credits.json"
        F.registrar_creditos_oddsapi(35, used=465, ahora_utc=dt.datetime(2026, 11, 20, 18, 0, tzinfo=dt.timezone.utc), credits_file=cf)
        # 5 días después en el MISMO mes (2026-11) -> sigue bloqueando (<50)
        est_mismo_mes = F.estado_creditos_oddsapi(ahora_utc=dt.datetime(2026, 11, 25, 10, 0, tzinfo=dt.timezone.utc), credits_file=cf)
        assert est_mismo_mes["ok"] is False and est_mismo_mes["remaining"] == 35
        # Mes siguiente (2026-12) -> nuevo periodo mensual habilita consulta
        est_nuevo_mes = F.estado_creditos_oddsapi(ahora_utc=dt.datetime(2026, 12, 1, 0, 5, tzinfo=dt.timezone.utc), credits_file=cf)
        assert est_nuevo_mes["ok"] is True and est_nuevo_mes["motivo"] == "NUEVO_PERIODO_MENSUAL"


# 19. Caché concurrente, fallback y separación entre créditos y frescura
def test_19_cache_concurrente_y_fallback_sin_falsa_frescura():
    with tempfile.TemporaryDirectory() as tmp:
        cdir = Path(tmp)
        cf = cdir / "credits.json"
        llamadas = 0
        lock_cnt = concurrent.futures.ThreadPoolExecutor  # solo referencia

        def _opener_lento(req, timeout=20):
            nonlocal llamadas
            llamadas += 1
            time.sleep(0.08)
            return _FakeHTTPResponse([{"id": "ev1"}], headers={"x-requests-remaining": "420", "x-requests-used": "80"})

        now0 = dt.datetime(2026, 11, 24, 12, 0, tzinfo=dt.timezone.utc)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            futs = [
                ex.submit(
                    F._http_odds_con_meta, "https://api.the-odds-api.com/v4/test?apiKey=SECRET123",
                    "concurrent_test", mercado="h2h", ahora_utc=now0, cache_dir=cdir, credits_file=cf, opener=_opener_lento,
                )
                for _ in range(5)
            ]
            res_list = [f.result() for f in futs]
        assert llamadas == 1, f"Protección concurrente falló: {llamadas} llamadas HTTP en vez de 1"
        assert all(r["es_fresca"] is True for r in res_list)

        # Ahora avanzar 9 horas (> 6h max_edad de h2h) y bajar créditos a 20 -> usa fallback pero marca es_fresca=False
        F.registrar_creditos_oddsapi(20, ahora_utc=now0 + dt.timedelta(hours=8), credits_file=cf)
        r_vieja = F._http_odds_con_meta(
            "https://api.the-odds-api.com/v4/test?apiKey=SECRET123",
            "concurrent_test", mercado="h2h", ahora_utc=now0 + dt.timedelta(hours=9), cache_dir=cdir, credits_file=cf,
        )
        assert r_vieja["from_fallback"] is True
        assert r_vieja["es_fresca"] is False, "Una caché caducada en fallback por créditos jamás debe marcarse fresca"


# 20. Variables de entorno Docker y sanitización de claves en logs
def test_20_docker_env_y_logs_sin_claves():
    dc_txt = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    gi_txt = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "env_file:" in dc_txt and ".env" in dc_txt
    assert "ODDS_API_KEY=" not in dc_txt and "BZZOIRO_API_KEY=" not in dc_txt
    assert "./historial.db:/app/historial.db" in dc_txt
    assert ".env" in gi_txt.splitlines()

    sucio = "Error HTTP en https://api.the-odds-api.com/v4/sports/?apiKey=CLAVE_REAL_999 y Header Token TOKEN_SECRETO_888"
    limpio = F._sanitizar_texto(sucio)
    assert "CLAVE_REAL_999" not in limpio and "TOKEN_SECRETO_888" not in limpio
    assert "apiKey=***" in limpio and "Token ***" in limpio


# 21. Bzzoiro API v2 (eventos con league_id/team_id planos + /api/v2/odds/ + caché)
def test_21_bzzoiro_api_v2_eventos_y_cuotas():
    with tempfile.TemporaryDirectory() as tmp:
        cdir = Path(tmp)
        now = dt.datetime(2026, 11, 24, 14, 0, tzinfo=dt.timezone.utc)
        u_ev = f"https://sports.bzzoiro.com/api/v2/events/?date_from=2026-11-23&date_to=2026-11-25&limit={F.BZZOIRO_PAGE_LIMIT}"
        u_odds = f"https://sports.bzzoiro.com/api/v2/odds/?event_id=777001&bookmaker_slug=consensus&limit={F.BZZOIRO_PAGE_LIMIT}"
        llamadas = []

        resp_map = {
            u_ev: {
                "count": 2,
                "next": None,
                "results": [
                    {
                        "id": 777001, "league_id": 1,
                        "home_team_id": 16, "home_team": "Brentford",
                        "away_team_id": 99, "away_team": "Arsenal",
                        "event_date": "2026-11-24T20:00:00+00:00",
                    },
                    {
                        "id": 777002, "league_id": 120,  # Otra liga distinta -> debe filtrarse
                        "home_team_id": 500, "home_team": "Brentford",
                        "away_team_id": 501, "away_team": "Arsenal",
                        "event_date": "2026-11-24T20:00:00+00:00",
                    },
                ],
            },
            u_odds: {
                "count": 11,
                "next": None,
                "results": [
                    {"market": "1x2", "outcome": "HOME", "bookmaker_slug": "consensus", "decimal_odds": 4.20, "is_live": None},
                    {"market": "1x2", "outcome": "DRAW", "bookmaker_slug": "consensus", "decimal_odds": 3.60, "is_live": None},
                    {"market": "1x2", "outcome": "AWAY", "bookmaker_slug": "consensus", "decimal_odds": 1.85, "is_live": None},
                    {"market": "double_chance", "outcome": "1X", "bookmaker_slug": "consensus", "decimal_odds": 1.94, "is_live": None},
                    {"market": "double_chance", "outcome": "X2", "bookmaker_slug": "consensus", "decimal_odds": 1.22, "is_live": None},
                    {"market": "over_under_25", "outcome": "over", "line": 2.5, "bookmaker_slug": "consensus", "decimal_odds": 1.78, "is_live": None},
                    {"market": "over_under_25", "outcome": "under", "line": 2.5, "bookmaker_slug": "consensus", "decimal_odds": 2.05, "is_live": None},
                    {"market": "btts", "outcome": "yes", "bookmaker_slug": "consensus", "decimal_odds": 1.72, "is_live": None},
                    {"market": "btts", "outcome": "no", "bookmaker_slug": "consensus", "decimal_odds": 2.10, "is_live": None},
                    # Fila live debe ignorarse
                    {"market": "1x2", "outcome": "HOME", "bookmaker_slug": "consensus", "decimal_odds": 9.99, "is_live": True},
                ],
            },
        }

        def _opener(req, timeout=20):
            llamadas.append(req.full_url)
            return _FakeHTTPResponse(resp_map[req.full_url])

        g = _juego_espn(gid="e1", liga="eng.1", h_id="337", h_nom="Brentford", h_ab="BRE", a_id="359", a_nom="Arsenal", a_ab="ARS")
        cat, info = F.obtener_cuotas_bzzoiro_detalladas(
            dt.date(2026, 11, 24), [g], ahora_utc=now, api_key="fake_v2", cache_dir=cdir, opener=_opener,
        )
        assert info["completo"] is True and info["truncado"] is False
        assert "BRE vs ARS" in cat
        c = cat["BRE vs ARS"]
        assert c["ml_local"]["valor"] == 4.20 and c["ml_visita"]["valor"] == 1.85
        assert c["dc_1x"]["valor"] == 1.94 and c["dc_1x"]["es_directa"] is True
        assert c["over25"]["valor"] == 1.78 and c["under25"]["valor"] == 2.05
        assert c["btts_si"]["valor"] == 1.72 and c["btts_no"]["valor"] == 2.10
        assert len(llamadas) == 2

        # Segunda llamada dentro del TTL debe venir 100% de caché (cero llamadas HTTP nuevas)
        cat2, info2 = F.obtener_cuotas_bzzoiro_detalladas(
            dt.date(2026, 11, 24), [g], ahora_utc=now + dt.timedelta(minutes=5), api_key="fake_v2", cache_dir=cdir, opener=_opener,
        )
        assert info2["from_cache"] is True
        assert len(llamadas) == 2
        assert cat2["BRE vs ARS"]["btts_si"]["valor"] == 1.72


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
    print(f"\nRESULTADO BLOQUE 2 INGESTA: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
