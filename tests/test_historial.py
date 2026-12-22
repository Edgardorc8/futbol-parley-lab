"""Suite completa de pruebas obligatorias — Bloque 1: Integridad SQLite, Persistencia y Calidad del Historial.
Ejecución: python tests/test_historial.py
"""
import datetime as dt
import hashlib
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fuentes as F
import historial as H
import motor as M
from scripts.backup_db import (
    probar_restauracion_temporal,
    realizar_backup_sqlite,
    rotar_backups_diarios,
)

BASELINE_SHA256 = "c2c69b765df460d6639e444b0054243503167b858f0cd5efca1fe7283a500e44"


def _juego_demo(gid="7001", partido="ARS vs CHE"):
    return {
        "id": gid,
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "hora": "04:00 PM",
        "inicio_iso": "2099-11-28T20:00:00Z",
        "partido": partido,
        "estado": "Scheduled",
        "home": {"id": "359", "abbr": "ARS", "nombre": "Arsenal", "logo": ""},
        "away": {"id": "363", "abbr": "CHE", "nombre": "Chelsea", "logo": ""},
        "dk": {"total": 2.5, "ml_home": 1.85, "ml_draw": 3.60, "ml_away": 4.20},
    }


class _EntornoDBTemporal:
    """Aísla H.DB y H.BACKUPS en un directorio temporal estricto (falla en Windows si hay fuga de conexiones)."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()  # Sin ignore_cleanup_errors: exige 0 handles abiertos al salir
        self.dir = Path(self._tmp.name)
        self._orig_db = H.DB
        self._orig_bkp = H.BACKUPS
        H.DB = self.dir / "temp_historial.db"
        H.BACKUPS = self.dir / "backups"
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        H.DB = self._orig_db
        H.BACKUPS = self._orig_bkp
        assert H.conexiones_activas() == 0, f"Fuga de conexiones detectada: {H.conexiones_activas()}"
        self._tmp.cleanup()
        return False


def test_01_apertura_y_cierre_conexiones():
    assert H.conexiones_activas() == 0
    with _EntornoDBTemporal():
        with H._conn() as c:
            assert H.conexiones_activas() == 1
            c.execute("SELECT 1").fetchone()
        assert H.conexiones_activas() == 0

        try:
            with H._conn() as c:
                assert H.conexiones_activas() == 1
                raise RuntimeError("forzar salida con error")
        except RuntimeError:
            pass
        assert H.conexiones_activas() == 0


def test_02_confirmacion_transacciones():
    with _EntornoDBTemporal():
        tid = H.guardar_ticket({
            "fecha": "2026-11-24",
            "bankroll": 200.0,
            "stake": 4.0,
            "cuota_total": 1.95,
            "prob_conjunta": 0.56,
            "patas": [{"partido": "ARS vs CHE", "seleccion": "Arsenal o Empate (1X)", "cuota": 1.30}],
        })
        assert tid == 1
        # Nueva conexión independiente confirma que el commit fue persistido
        tks = H.listar_tickets()
        assert tks["total"] == 1 and tks["tickets"][0]["stake"] == 4.0


def test_03_rollback_ante_errores():
    with _EntornoDBTemporal():
        try:
            with H._conn() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute(
                    "INSERT INTO tickets (fecha, stake, cuota_total, prob_conjunta, patas_json) VALUES (?,?,?,?,?)",
                    ("2026-11-24", 5.0, 2.0, 0.5, "[]"),
                )
                raise ValueError("error simulado a mitad de transacción")
        except ValueError:
            pass
        assert H.conexiones_activas() == 0
        assert H.listar_tickets()["total"] == 0, "El rollback debió revertir el INSERT parcial"


def test_04_backup_con_wal_activo_y_proteccion_bloque0():
    with _EntornoDBTemporal() as env:
        H.guardar_ticket({
            "fecha": "2026-11-24", "bankroll": 100.0, "stake": 2.0,
            "cuota_total": 1.85, "prob_conjunta": 0.58, "patas": [],
        })
        # Mantener un lector/escritor concurrente en modo WAL mientras se hace el backup online
        conn_abierta = H._conn()
        try:
            modo = conn_abierta.execute("PRAGMA journal_mode").fetchone()[0]
            assert modo.lower() == "wal"
            dst = env.dir / "backups" / "historial_wal_test.db"
            meta = realizar_backup_sqlite(H.DB, dst, verificar_restauracion=True)
            assert meta["integrity_check"] == "ok"
            assert meta["restauracion_ok"] is True
            assert meta["conteos"]["tickets"] == 1
            assert len(meta["sha256"]) == 64
        finally:
            conn_abierta.close()

        # Verificar prohibición absoluta de sobrescribir historial_v3_baseline.db
        protegido = env.dir / "backups" / "historial_v3_baseline.db"
        protegido.write_bytes(b"inmutable")
        bloqueado = False
        try:
            realizar_backup_sqlite(H.DB, protegido)
        except PermissionError:
            bloqueado = True
        assert bloqueado, "Debe lanzar PermissionError al intentar sobrescribir historial_v3_baseline.db"

        # Verificar rotación de 14 diarios sin tocar historial_v3_baseline.db
        for d in range(1, 18):
            (env.dir / "backups" / f"historial_202611{d:02d}.db").write_bytes(b"x")
        eliminados = rotar_backups_diarios(env.dir / "backups", max_diarios=14)
        assert len(eliminados) == 3
        assert protegido.exists() and protegido.read_bytes() == b"inmutable"


def test_05_restauracion_del_respaldo():
    with _EntornoDBTemporal() as env:
        g1 = _juego_demo(gid="7001", partido="ARS vs CHE")
        sel = [{
            "tipo": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)",
            "cuota": 1.45, "cuota_est": False, "prob": 0.74, "prob_novig": 0.69,
            "ventaja": 0.073, "ev_ajustado": 0.04, "estado": "LUZ VERDE",
        }]
        # Día 1 puebla la base; Día 2 dispara _backup_diario previo a escribir Día 2
        H.registrar_jornada("2026-11-24", [{"g": g1, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sel}])
        g2 = _juego_demo(gid="7002", partido="LIV vs TOT")
        H.registrar_jornada("2026-11-25", [{"g": g2, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sel}])

        bkp_pre_dia2 = env.dir / "backups" / "historial_20261125.db"
        assert bkp_pre_dia2.exists()
        assert probar_restauracion_temporal(bkp_pre_dia2, {"picks": 1, "odds_snapshots": 1, "tickets": 0}) is True

        # Respaldo completo tras Día 2 y restauración explícita en archivo nuevo verificando filas y campos
        bkp_post = env.dir / "backups" / "post_dia2.db"
        meta = realizar_backup_sqlite(H.DB, bkp_post, verificar_restauracion=True)
        assert meta["conteos"]["odds_snapshots"] == 2 and meta["conteos"]["picks"] == 2 and meta["conteos"]["tickets"] == 0
        assert "reservas_exposicion" in meta["conteos"]

        restaurada = env.dir / "restaurada_manual.db"
        src = sqlite3.connect(f"file:{bkp_post}?mode=ro", uri=True)
        dst = sqlite3.connect(restaurada)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()

        chk = sqlite3.connect(f"file:{restaurada}?mode=ro", uri=True)
        try:
            assert chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            partidos_rest = [r[0] for r in chk.execute("SELECT partido FROM picks ORDER BY game_id").fetchall()]
            assert partidos_rest == ["ARS vs CHE", "LIV vs TOT"]
        finally:
            chk.close()


def test_06_integridad_tablas_y_conteos_produccion():
    # Ejecutar migración idempotente sobre historial.db real y comprobar invariantes
    H.migrar_esquema(H.DB)
    assert H.conexiones_activas() == 0

    bkp_b0 = ROOT / "backups" / "historial_v3_baseline.db"
    assert bkp_b0.exists()
    assert hashlib.sha256(bkp_b0.read_bytes()).hexdigest() == BASELINE_SHA256, "El backup canónico del Bloque 0 fue alterado"

    with H._conn() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        n_picks = c.execute("SELECT COUNT(*) FROM picks").fetchone()[0]
        res_map = dict(c.execute("SELECT resultado, COUNT(*) FROM picks GROUP BY resultado").fetchall())
        limpios_db = c.execute("SELECT COUNT(*) FROM picks WHERE is_legacy=0").fetchone()[0]
        verificables_db = c.execute(
            "SELECT COUNT(*) FROM picks WHERE cuota_es_real=1 AND cuota > 1.0 AND prob_mercado_novig > 0 AND prob_mercado_novig < 1 AND prob_real > 0 AND prob_real < 1"
        ).fetchone()[0]

    assert n_picks >= 524
    assert res_map.get("GANADA", 0) >= 252 and res_map.get("PERDIDA", 0) >= 125
    assert limpios_db == verificables_db, f"Invariante is_legacy roto: {limpios_db} != {verificables_db}"

    # Conteos y beneficio exactos del baseline canónico del Bloque 0 (inmutable)
    cb = sqlite3.connect(f"file:{bkp_b0.as_posix()}?mode=ro", uri=True)
    try:
        res_b0 = dict(cb.execute("SELECT resultado, COUNT(*) FROM picks GROUP BY resultado").fetchall())
        ben_b0 = cb.execute(
            "SELECT ROUND(SUM(CASE WHEN resultado='GANADA' THEN cuota - 1.0 WHEN resultado='PERDIDA' THEN -1.0 ELSE 0.0 END), 4) FROM picks"
        ).fetchone()[0]
    finally:
        cb.close()
    assert res_b0["GANADA"] == 252 and res_b0["PERDIDA"] == 125
    assert abs(ben_b0 - (-13.267)) < 1e-4, f"Beneficio baseline alterado: {ben_b0}"


def test_07_upsert_con_informacion_valida_y_correccion_562_569():
    # Verificar corrección efectiva de id=562 e id=569 en producción
    with H._conn() as c:
        r562_569 = c.execute("SELECT id, is_legacy, cuota_es_real, cuota_apertura FROM picks WHERE id IN (562, 569) ORDER BY id").fetchall()
    if len(r562_569) == 2:
        for r in r562_569:
            assert r["is_legacy"] == 0 and r["cuota_es_real"] == 1 and r["cuota_apertura"] is not None

    # Probar promoción limpia 1 -> 0 en entorno aislado
    with _EntornoDBTemporal():
        g = _juego_demo()
        sel_incompleta = [{
            "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ",
            "cuota": 1.75, "cuota_est": True, "prob": 0.58, "prob_novig": None,
            "ventaja": 0.015, "estado": "BLOQUEADO_SIN_CUOTA_REAL",
        }]
        H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 8}, "sa": {"pj": 8}, "sel": sel_incompleta}])
        with H._conn() as c:
            r1 = c.execute("SELECT * FROM picks WHERE mercado='Ambos Marcan'").fetchone()
            assert r1["is_legacy"] == 1 and r1["cuota_es_real"] == 0 and r1["cuota_ejecutable"] is None

        sel_valida = [{
            "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ",
            "cuota": 1.92, "cuota_est": False, "prob": 0.58, "prob_novig": 0.51,
            "ventaja": 0.1136, "ev_ajustado": 0.0568, "estado": "LUZ VERDE",
        }]
        H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 8}, "sa": {"pj": 8}, "sel": sel_valida}])
        with H._conn() as c:
            r2 = c.execute("SELECT * FROM picks WHERE mercado='Ambos Marcan'").fetchone()
            assert r2["is_legacy"] == 0
            assert r2["cuota_es_real"] == 1
            assert abs(r2["cuota_ejecutable"] - 1.92) < 1e-6
            assert abs(r2["cuota_apertura"] - 1.92) < 1e-6
            assert r2["es_recomendado"] == 1 and r2["categoria"] == "RECOMENDADO"


def test_08_upsert_con_informacion_incompleta_no_contamina():
    with _EntornoDBTemporal():
        g = _juego_demo()
        sel_valida = [{
            "tipo": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)",
            "cuota": 1.50, "cuota_est": False, "prob": 0.72, "prob_novig": 0.66,
            "ventaja": 0.08, "ev_ajustado": 0.04, "estado": "LUZ VERDE",
        }]
        H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sel_valida}])

        # Simular caída posterior de API (llega cuota_est=True / prob_novig=None)
        sel_caida = [{
            "tipo": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)",
            "cuota": 1.35, "cuota_est": True, "prob": 0.72, "prob_novig": None,
            "ventaja": -0.028, "estado": "BLOQUEADO_SIN_CUOTA_REAL",
        }]
        H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sel_caida}])

        with H._conn() as c:
            r = c.execute("SELECT * FROM picks WHERE mercado='Doble Oportunidad'").fetchone()
            assert r["is_legacy"] == 0, "No debe degradar un registro ya verificado por caída temporal"
            assert r["cuota_es_real"] == 1 and abs(r["cuota"] - 1.50) < 1e-6
            assert r["es_recomendado"] == 1


def test_09_preservacion_registros_legacy():
    with _EntornoDBTemporal():
        with H._conn() as c:
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion,
                   cuota, prob_real, home_nombre, away_nombre, estado, resultado, marcador, model_version)
                   VALUES ('2026-11-21','1001','eng.1','LIV vs MCI','01:30 PM','Doble Oportunidad',
                   'Liverpool o Empate (1X)', 1.38, 0.75, 'Liverpool', 'Man City', 'LUZ VERDE', 'GANADA', '2-1 (3)', 'v1')"""
            )
        H.migrar_esquema(H.DB)
        # Intentar sobreescribir un partido ya GANADA vía registrar_jornada
        g = _juego_demo(gid="1001", partido="LIV vs MCI")
        H.registrar_jornada("2026-11-21", [{"g": g, "sh": {"pj": 12}, "sa": {"pj": 12}, "sel": [{
            "tipo": "Doble Oportunidad", "seleccion": "Cambio", "cuota": 2.20, "cuota_est": False,
            "prob": 0.60, "prob_novig": 0.50, "ventaja": 0.32, "estado": "LUZ VERDE",
        }]}])
        with H._conn() as c:
            r = c.execute("SELECT * FROM picks WHERE game_id='1001'").fetchone()
            assert r["resultado"] == "GANADA"
            assert r["is_legacy"] == 1
            assert r["categoria"] == "OBSERVADO"
            assert r["es_recomendado"] == 0
            assert r["cuota_ejecutable"] is None
            assert abs(r["cuota"] - 1.38) < 1e-6


def test_10_separacion_observados_recomendados_y_rechazados():
    with _EntornoDBTemporal():
        g = _juego_demo()
        sels = [
            # 1. Elegible #1 (mayor EV -> RECOMENDADO)
            {"tipo": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)", "cuota": 1.60, "cuota_est": False,
             "prob": 0.70, "prob_novig": 0.62, "ventaja": 0.12, "ev_ajustado": 0.08, "estado": "LUZ VERDE"},
            # 2. Elegible #2 en el mismo partido (menor EV -> RECHAZADO por CORRELACION_MISMO_PARTIDO)
            {"tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ", "cuota": 1.90, "cuota_est": False,
             "prob": 0.56, "prob_novig": 0.51, "ventaja": 0.064, "ev_ajustado": 0.04, "estado": "LUZ VERDE"},
            # 3. EV insuficiente (<2%) -> RECHAZADO
            {"tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5, "cuota": 1.80, "cuota_est": False,
             "prob": 0.56, "prob_novig": 0.54, "ventaja": 0.008, "ev_ajustado": 0.004, "estado": "AVISO: DESCARTADO_POR_EV_BAJO (+0.8%)"},
            # 4. EV negativo -> RECHAZADO
            {"tipo": "Total UNDER 2.5", "seleccion": "Under 2.5 Goles", "linea_alt": 2.5, "cuota": 2.00, "cuota_est": False,
             "prob": 0.44, "prob_novig": 0.46, "ventaja": -0.12, "ev_ajustado": -0.06, "estado": "AVISO: sin +EV (-12.0%)"},
            # 5. Sin cuota real -> RECHAZADO
            {"tipo": "Hándicap +1.5", "seleccion": "Chelsea +1.5 Goles", "cuota": 1.35, "cuota_est": True,
             "prob": 0.76, "prob_novig": 0.72, "ventaja": 0.026, "ev_ajustado": 0.015, "estado": "BLOQUEADO_SIN_CUOTA_REAL"},
        ]
        out = H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 12}, "sa": {"pj": 12}, "sel": sels}])
        assert out["observados"] == 5
        assert out["recomendados"] == 1
        assert out["rechazados"] == 4

        res_all = H.resumen(incluir_bloqueados=True)
        res_rec = H.resumen(solo_recomendados=True)
        assert res_all["universo_analitico"]["total"] == 5
        assert res_all["estrategia_autorizada"]["total"] == 1
        assert res_rec["total"] == 1 and res_rec["picks"][0]["mercado"] == "Doble Oportunidad"
        motivos = res_all["rechazados"]["por_motivo"]
        assert motivos.get("CORRELACION_MISMO_PARTIDO") == 1
        assert motivos.get("EV_MENOR_MINIMO_2PCT") == 1
        assert motivos.get("EV_NO_POSITIVO") == 1
        assert motivos.get("SIN_CUOTA_REAL") == 1


def test_11_normalizacion_nombres_historicos_sin_inventar_lineas():
    assert H.normalizar_mercado("Total OVER", 1.5) == ("Total OVER 1.5", 1.5)
    assert H.normalizar_mercado("Total UNDER", 3.5) == ("Total UNDER 3.5", 3.5)
    assert H.normalizar_mercado("Total OVER 2.5", None) == ("Total OVER 2.5", 2.5)
    assert H.normalizar_mercado("Hándicap +1.5", None) == ("Hándicap +1.5", 1.5)
    # Regla crítica: si un registro antiguo dice "Total OVER" y NO trae línea, NO inventarla
    assert H.normalizar_mercado("Total OVER", None) == ("Total OVER", None)
    assert H.normalizar_mercado("Total UNDER", None) == ("Total UNDER", None)

    with _EntornoDBTemporal():
        with H._conn() as c:
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real, linea_alt, estado)
                   VALUES ('2026-11-21','1','eng.1','A vs B','Total OVER','Over 1.5 Goles',1.30,0.78,1.5,'AVISO')"""
            )
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real, linea_alt, estado)
                   VALUES ('2026-11-21','2','eng.1','C vs D','Total OVER','Over goles',1.85,0.55,NULL,'AVISO')"""
            )
        H.migrar_esquema(H.DB)
        with H._conn() as c:
            r1 = c.execute("SELECT mercado, mercado_original, mercado_canonico, linea_canonica FROM picks WHERE game_id='1'").fetchone()
            r2 = c.execute("SELECT mercado, mercado_original, mercado_canonico, linea_canonica FROM picks WHERE game_id='2'").fetchone()
            assert r1["mercado"] == "Total OVER" and r1["mercado_original"] == "Total OVER"
            assert r1["mercado_canonico"] == "Total OVER 1.5" and r1["linea_canonica"] == 1.5
            assert r2["mercado_original"] == "Total OVER"
            assert r2["mercado_canonico"] == "Total OVER" and r2["linea_canonica"] is None


def test_12_idempotencia_migraciones():
    with _EntornoDBTemporal():
        with H._conn() as c:
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real, linea_alt, estado)
                   VALUES ('2026-11-22','99','esp.1','RMA vs BAR','Total UNDER','Under 3.5 Goles',1.42,0.74,3.5,'LUZ VERDE')"""
            )
        m1 = H.migrar_esquema(H.DB)
        m2 = H.migrar_esquema(H.DB)
        m3 = H.migrar_esquema(H.DB)
        assert m2["columnas_creadas"] == [] and m2["filas_actualizadas"] == 0
        assert m3["columnas_creadas"] == [] and m3["filas_actualizadas"] == 0
        assert m1["filas_actualizadas"] >= 1


def test_13_compatibilidad_tickets_exposicion_y_liquidacion():
    with _EntornoDBTemporal():
        # 1. Tickets y exposición diaria atómica (cap 5% de $200 = $10.00)
        t1 = H.guardar_ticket({"fecha": "2026-11-24", "bankroll": 200.0, "stake": 6.0, "cuota_total": 2.0, "prob_conjunta": 0.55, "patas": []})
        assert H.exposicion_diaria("2026-11-24") == 6.0
        excedido = False
        try:
            H.guardar_ticket({"fecha": "2026-11-24", "bankroll": 200.0, "stake": 4.5, "cuota_total": 1.9, "prob_conjunta": 0.55, "patas": []})
        except ValueError:
            excedido = True
        assert excedido and H.exposicion_diaria("2026-11-24") == 6.0

        assert H.estado_ticket(t1, "PERDIDA", "falló última pata") is True
        assert H.listar_tickets()["beneficio"] == -6.0
        assert H.borrar_ticket(t1) is True
        assert H.borrar_ticket(t1) is False

        # 2. Liquidación con mercado histórico normalizado y 0 conexiones abiertas durante HTTP
        with H._conn() as c:
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real, linea_alt, home_nombre, away_nombre, estado)
                   VALUES ('2026-11-24','5050','eng.1','ARS vs CHE','Total OVER','Over 1.5 Goles',1.32,0.79,1.5,'Arsenal','Chelsea','LUZ VERDE')"""
            )
        H.migrar_esquema(H.DB)
        orig_http = F.http

        def _fake_http(url, ttl=300):
            assert H.conexiones_activas() == 0, "No debe haber conexión SQLite abierta durante llamada HTTP"
            return {
                "events": [{
                    "id": "5050",
                    "competitions": [{
                        "status": {"type": {"completed": True}},
                        "competitors": [
                            {"homeAway": "home", "score": "2"},
                            {"homeAway": "away", "score": "1"},
                        ],
                    }],
                }]
            }

        try:
            F.http = _fake_http
            liq = H.verificar_resultados()
            assert liq == 1
        finally:
            F.http = orig_http

        with H._conn() as c:
            r = c.execute("SELECT resultado, marcador FROM picks WHERE game_id='5050'").fetchone()
            assert r["resultado"] == "GANADA" and r["marcador"] == "2-1 (3)"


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
    print(f"\nRESULTADO TEST_HISTORIAL BLOQUE 1: {ok}/{ok + fail} PASS, {fail} FAIL (conexiones_activas={H.conexiones_activas()})")
    sys.exit(1 if fail else 0)
