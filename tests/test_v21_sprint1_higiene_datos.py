"""Pruebas duales (SQLite + PostgreSQL 16) Sprint 1:
1) Deduplicación inteligente de odds_snapshots sin perder apertura, movimientos reales ni cierre CLV.
2) Filtrado de ruido de extensiones de navegador (chrome-extension:// / M_ID) en telemetría.
3) Candado de CUARENTENA en evaluar_elegibilidad_pick / es_recomendado.
4) Uso de mv_rendimiento_liga_mercado en construir_memoria_sistema (PostgreSQL) con aislamiento temporal estricto.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import db_adapter as DBA
import error_telemetry as ERR
import historial as H


def _partido_snap(gid: str, cuota: float, cap_at: str, inicio_iso: str, estado: str = "PRE") -> list[dict]:
    return [{
        "g": {
            "id": gid,
            "liga": "eng.1",
            "partido": "ARS vs CHE",
            "estado": estado,
            "inicio_iso": inicio_iso,
        },
        "catalogo_cuotas": {
            "over25": {
                "mercado": "Total OVER 2.5",
                "seleccion": "Over 2.5 Goles",
                "linea": 2.5,
                "valor": cuota,
                "bookmaker": "pinnacle",
                "fuente": "bzzoiro",
                "es_directa": True,
                "es_obsoleta": False,
                "captured_at": cap_at,
            },
        },
    }]


def test_01_deduplicacion_odds_snapshots_preserva_apertura_cambios_y_cierre():
    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s1_snaps.db"
        H.limpiar_cache_snapshots_clv()
        try:
            H.migrar_esquema(H.DB)
            ini = "2027-01-10T18:00:00+00:00"
            # 1) Apertura (T-8h): siempre guarda
            n1 = H.registrar_snapshots_clv("2027-01-10", _partido_snap("g_s1", 1.90, "2027-01-10T10:00:00+00:00", ini))
            assert n1 == 1, n1
            # 2) Misma cuota 5 min después: debe omitirse (deduplicado!)
            n2 = H.registrar_snapshots_clv("2027-01-10", _partido_snap("g_s1", 1.90, "2027-01-10T10:05:00+00:00", ini))
            assert n2 == 0, n2
            # 3) Movimiento real de cuota (>= 0.01): debe guardarse (Steam Move)
            n3 = H.registrar_snapshots_clv("2027-01-10", _partido_snap("g_s1", 1.83, "2027-01-10T10:10:00+00:00", ini))
            assert n3 == 1, n3
            # 4) Ventana de cierre prepartido (T-15m, >10m tras previo): debe guardarse para CLV exacto
            n4 = H.registrar_snapshots_clv("2027-01-10", _partido_snap("g_s1", 1.83, "2027-01-10T17:45:00+00:00", ini))
            assert n4 == 1, n4
            # 5) Transición a EN_DIRECTO: debe guardarse
            n5 = H.registrar_snapshots_clv("2027-01-10", _partido_snap("g_s1", 1.83, "2027-01-10T18:05:00+00:00", ini, estado="In Progress"))
            assert n5 == 1, n5

            with H._conn() as c:
                total = c.execute("SELECT COUNT(*) AS n FROM odds_snapshots WHERE game_id='g_s1'").fetchone()["n"]
            assert total == 4, f"Esperado 4 snapshots útiles (sin duplicado), obtenido {total}"
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db
            H.limpiar_cache_snapshots_clv()


def test_02_filtro_ruido_extensiones_chrome_en_telemetria():
    assert ERR.es_error_extension_navegador(
        stack="TypeError: Cannot read properties of undefined (reading 'M_ID')\n    at b (chrome-extension://eppiocemhmnlbhjplcgkofciiegomcon/executors/200.js:1:761)"
    ) is True
    assert ERR.es_error_extension_navegador(
        stack="TypeError: foo is undefined\n    at renderMejoresPicks (https://parley.luminacore.tech/:2980:12)"
    ) is False

    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s1_err.db"
        try:
            H.migrar_esquema(H.DB)
            ignorado = ERR.registrar_error(
                "frontend",
                "JS_UNHANDLED_REJECTION",
                "Cannot read properties of undefined (reading 'M_ID')",
                stack="at b (chrome-extension://eppiocemhmnlbhjplcgkofciiegomcon/executors/200.js:1:761)",
                endpoint_o_vista="centro",
            )
            assert ignorado is None
            real = ERR.registrar_error(
                "frontend",
                "JS_WINDOW_ERROR",
                "ReferenceError: pruebaReal is not defined",
                stack="at renderCentro (https://parley.luminacore.tech/:1234:10)",
                endpoint_o_vista="centro",
            )
            assert real is not None and real.get("id")
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db


def test_03_cuarentena_bloquea_es_recomendado():
    cuarentena = {"TOTAL UNDER 2.5", "HÁNDICAP -1.5", "CÓRNERS UNDER 9.5"}
    res_bloq = H.evaluar_elegibilidad_pick(
        mercado_canonico="Total UNDER 2.5",
        cuota=2.05,
        cuota_es_real=1,
        prob_real=0.56,
        prob_mercado_novig=0.47,
        estado="VALOR",
        autorizado_motor=True,
        tipo_cuota="DIRECTA",
        cuota_directa=True,
        mercados_cuarentena=cuarentena,
    )
    assert res_bloq["es_recomendado"] == 0
    assert res_bloq["categoria"] == "RECHAZADO"
    assert res_bloq["motivo_rechazo"] == "MERCADO_EN_CUARENTENA"

    res_ok = H.evaluar_elegibilidad_pick(
        mercado_canonico="Doble Oportunidad",
        cuota=1.35,
        cuota_es_real=1,
        prob_real=0.78,
        prob_mercado_novig=0.72,
        estado="VALOR",
        autorizado_motor=True,
        tipo_cuota="DIRECTA",
        cuota_directa=True,
        mercados_cuarentena=cuarentena,
    )
    assert res_ok["es_recomendado"] == 1
    assert res_ok["categoria"] == "RECOMENDADO"
    assert res_ok["motivo_rechazo"] is None


def test_04_memoria_sistema_dual_sqlite_y_mv_postgresql():
    # En SQLite siempre usa picks_directo; en PostgreSQL en vivo usa mv_postgresql para fechas futuras
    if DBA.es_postgres():
        mem_fut = H.construir_memoria_sistema("2030-01-01", usar_cache=False)
        assert mem_fut.get("fuente_liga_mercado") == "mv_postgresql", mem_fut.get("fuente_liga_mercado")
        assert len(mem_fut.get("por_mercado_global") or {}) > 0
        # Aislamiento temporal: una fecha de corte pasada NO debe usar la MV global
        mem_pas = H.construir_memoria_sistema("2026-12-22", usar_cache=False)
        assert mem_pas.get("fuente_liga_mercado") == "picks_directo", mem_pas.get("fuente_liga_mercado")
    else:
        orig_db = H.DB
        with tempfile.TemporaryDirectory() as td:
            H.DB = Path(td) / "test_s1_mem.db"
            try:
                H.migrar_esquema(H.DB)
                mem = H.construir_memoria_sistema("2027-01-05", usar_cache=False)
                assert mem.get("fuente_liga_mercado") == "picks_directo"
            finally:
                H.DB = orig_db


def test_05_live_postgres_dedup_snapshots():
    """Prueba live en PostgreSQL 16 de deduplicación de odds_snapshots (se omite si no hay DATABASE_URL)."""
    if not DBA.es_postgres():
        return
    gid_test = "__test_v21_dedup_pg__"
    ini = "2027-02-15T18:00:00+00:00"
    H.limpiar_cache_snapshots_clv()
    try:
        n1 = H.registrar_snapshots_clv("2027-02-15", _partido_snap(gid_test, 2.05, "2027-02-15T10:00:00+00:00", ini))
        assert n1 == 1, n1
        # Duplicado inmediato con misma cuota -> debe omitirse
        n2 = H.registrar_snapshots_clv("2027-02-15", _partido_snap(gid_test, 2.05, "2027-02-15T10:03:00+00:00", ini))
        assert n2 == 0, n2
        # Cambio real -> debe guardarse
        n3 = H.registrar_snapshots_clv("2027-02-15", _partido_snap(gid_test, 1.97, "2027-02-15T10:06:00+00:00", ini))
        assert n3 == 1, n3
        # Forzar recarga fría desde PostgreSQL (prueba la query DISTINCT ON)
        H.limpiar_cache_snapshots_clv()
        n4 = H.registrar_snapshots_clv("2027-02-15", _partido_snap(gid_test, 1.97, "2027-02-15T10:09:00+00:00", ini))
        assert n4 == 0, f"Tras recarga fría desde PG debió omitir cuota repetida, insertó {n4}"
    finally:
        with H._conn() as c:
            c.execute("DELETE FROM odds_snapshots WHERE game_id = ?", (gid_test,))
        H.limpiar_cache_snapshots_clv()
