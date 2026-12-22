"""Suite de auditoría Bloque 5.2: seguridad administrativa, beneficio histórico legacy e idempotencia/unicidad."""
import datetime as dt
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import historial as H
import server as S


def _juego_demo(gid="9501", partido="ARS vs CHE"):
    return {
        "id": gid, "liga": "eng.1", "partido": partido, "hora": "15:00",
        "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"},
        "dk": {"ml_home": 1.85, "ml_draw": 3.60, "ml_away": 4.20, "total": 2.5},
    }


def test_01_proteccion_endpoint_administrativo_banca():
    """POST /api/config/banca falla cerrado sin token, rechaza 401/403/CSRF y solo acepta token válido."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_tok = os.environ.get("FPL_ADMIN_TOKEN")
        try:
            H.DB = Path(tmp) / "admin_sec.db"
            H.BACKUPS = Path(tmp) / "backups"
            client = TestClient(S.app)

            # 1. Sin FPL_ADMIN_TOKEN configurado -> HTTP 503 (fail-closed, sin secreto por defecto)
            os.environ.pop("FPL_ADMIN_TOKEN", None)
            r_503 = client.post("/api/config/banca", json={"bankroll": 500.0, "confirmado": True})
            assert r_503.status_code == 503

            # 2. Con FPL_ADMIN_TOKEN configurado: sin credenciales (aunque confirmado=True) -> HTTP 401
            os.environ["FPL_ADMIN_TOKEN"] = "secreto_admin_b52_xyz"
            r_401 = client.post("/api/config/banca", json={"bankroll": 500.0, "confirmado": True})
            assert r_401.status_code == 401

            # 3. Con credenciales inválidas -> HTTP 403
            r_403 = client.post(
                "/api/config/banca",
                json={"bankroll": 500.0, "confirmado": True},
                headers={"Authorization": "Bearer clave_falsa"},
            )
            assert r_403.status_code == 403

            # 4. Validación exacta de Origin (sin startswith inseguro) y ausencia de CORS permisivo
            origenes_rechazados = [
                "http://localhost.ejemplo.com",
                "http://127.0.0.1.ejemplo.com",
                "http://evil-localhost.com",
                "https://localhost",
                "null",
                "",
                "malformado_sin_esquema",
                "http://[::1",
                "http://localhost:9999",
                "http://localhost:8001/ruta",
                "http://user@localhost:8001",
            ]
            for org_bad in origenes_rechazados:
                r_bad_org = client.post(
                    "/api/config/banca",
                    json={"bankroll": 500.0, "confirmado": True},
                    headers={"Authorization": "Bearer secreto_admin_b52_xyz", "Origin": org_bad},
                )
                assert r_bad_org.status_code == 403, f"Origin inseguro aceptado: {org_bad!r} -> {r_bad_org.status_code}"
                assert "access-control-allow-origin" not in {k.lower() for k in r_bad_org.headers}

            assert S._obtener_banca_canonica() == 100.0

            # 4b. Orígenes locales permitidos exactos (con y sin puerto 8001)
            for org_ok in ("http://localhost", "http://localhost:8001", "http://127.0.0.1", "http://127.0.0.1:8001"):
                r_org_ok = client.post(
                    "/api/config/banca",
                    json={"bankroll": 150.0, "confirmado": True, "motivo": f"Origin {org_ok}"},
                    headers={"Authorization": "Bearer secreto_admin_b52_xyz", "Origin": org_ok},
                )
                assert r_org_ok.status_code == 200, f"Origin local legítimo rechazado: {org_ok!r}"
                assert "access-control-allow-origin" not in {k.lower() for k in r_org_ok.headers}
                assert "access-control-allow-credentials" not in {k.lower() for k in r_org_ok.headers}

            # 4c. Rotación de token y no persistencia en SQLite ni respuestas
            os.environ["FPL_ADMIN_TOKEN"] = "nuevo_token_rotado_b52"
            r_old_tok = client.post(
                "/api/config/banca",
                json={"bankroll": 300.0, "confirmado": True},
                headers={"Authorization": "Bearer secreto_admin_b52_xyz"},
            )
            assert r_old_tok.status_code == 403
            r_rot_ok = client.post(
                "/api/config/banca",
                json={"bankroll": 250.0, "confirmado": True, "motivo": "Aporte auditado"},
                headers={"Authorization": "Bearer nuevo_token_rotado_b52"},
            )
            assert r_rot_ok.status_code == 200 and r_rot_ok.json()["banca_nueva"] == 250.0
            assert "nuevo_token_rotado_b52" not in r_rot_ok.text
            assert "secreto_admin_b52_xyz" not in r_old_tok.text

            with H._conn() as c:
                aud = c.execute("SELECT * FROM auditoria_banca ORDER BY id DESC LIMIT 1").fetchone()
                assert aud["banca_anterior"] == 150.0 and aud["banca_nueva"] == 250.0
                assert aud["origen"] == "admin_token_verificado"
                dump_cfg = str(c.execute("SELECT * FROM config_operativa").fetchall()) + str(dict(aud))
                assert "nuevo_token_rotado_b52" not in dump_cfg and "secreto_admin_b52_xyz" not in dump_cfg

            # 5. Confirmar que el servidor escucha únicamente en interfaz local 127.0.0.1 y sin CORSMiddleware
            srv_src = Path(S.__file__).read_text(encoding="utf-8")
            assert 'host="127.0.0.1"' in srv_src
            assert "CORSMiddleware" not in srv_src and "Access-Control-Allow-Origin" not in srv_src
        finally:
            if orig_tok is None:
                os.environ.pop("FPL_ADMIN_TOKEN", None)
            else:
                os.environ["FPL_ADMIN_TOKEN"] = orig_tok
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_beneficio_historico_stakes_uniformes_variables_y_desconocidos():
    """Verifica semántica de unidades normalizadas (1u/pick) con stakes uniformes, variables y desconocidos."""
    # A. Stakes desconocidos en foto histórica pre-B62 (copia temporal aislada, sin alterar backup ni depender de historial.db viva)
    bkp_pre = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b62.db"
    if bkp_pre.exists():
        with tempfile.TemporaryDirectory() as tmp_h:
            orig_db, orig_bkp = H.DB, H.BACKUPS
            try:
                H.DB = Path(tmp_h) / "hist_pre_b62.db"
                H.BACKUPS = Path(tmp_h) / "backups"
                shutil.copy2(bkp_pre, H.DB)
                res_real = H.resumen(incluir_bloqueados=True)
                assert res_real["beneficio_u"] == -13.27
                assert res_real["beneficio_tipo"] == "UNIDADES_NORMALIZADAS_1U"
                assert res_real["stakes_legacy_disponibles"] is False
                assert "no representa dinero real" in res_real["beneficio_etiqueta"]
            finally:
                H.DB, H.BACKUPS = orig_db, orig_bkp

    # B. Stakes uniformes (1u por pick) vs Stakes variables en BD temporal
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "stakes.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                # Pick 1: GANADA @2.00 con stake_asignado desconocido (NULL) -> +1.00u normalizado
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                          estado, resultado, marcador, is_legacy, categoria, es_recomendado)
                       VALUES ('2026-11-20','1','eng.1','A vs B','12:00','Ambos Marcan','Sí',2.00,0.55,
                               'LUZ VERDE','GANADA','1-1',1,'RECOMENDADO',1)"""
                )
                # Pick 2: PERDIDA @2.00 con stake_asignado desconocido (NULL) -> -1.00u normalizado
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                          estado, resultado, marcador, is_legacy, categoria, es_recomendado)
                       VALUES ('2026-11-20','2','eng.1','C vs D','12:00','Ambos Marcan','Sí',2.00,0.55,
                               'LUZ VERDE','PERDIDA','1-0',1,'RECOMENDADO',1)"""
                )
            r_unif = H.resumen(incluir_bloqueados=True)
            assert r_unif["beneficio_u"] == 0.0
            assert r_unif["stakes_legacy_disponibles"] is False
            assert r_unif["beneficio_tipo"] == "UNIDADES_NORMALIZADAS_1U"

            # Agregar Pick 3 con stake variable ($5.00, beneficio_neto=$5.00 @2.00):
            # H.resumen sigue reportando unidades normalizadas (+1.00u), nunca mezcla dólares con unidades
            with H._conn() as c:
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                          estado, resultado, marcador, is_legacy, categoria, es_recomendado,
                                          stake_asignado, beneficio_neto)
                       VALUES ('2026-11-21','3','eng.1','E vs F','14:00','Ambos Marcan','Sí',2.00,0.55,
                               'LUZ VERDE','GANADA','2-1',0,'RECOMENDADO',1, 5.00, 5.00)"""
                )
            r_var = H.resumen(incluir_bloqueados=True)
            assert r_var["beneficio_u"] == 1.0  # +1u - 1u + 1u = +1.00u (unidades normalizadas, no $5.00)
            assert r_var["stakes_legacy_disponibles"] is True
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_unicidad_idempotencia_selecciones_distintas_y_lineas():
    """Prueba migración de unicidad, 3x idempotencia, conservación de 2 selecciones/líneas distintas e inmutabilidad de liquidadas."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            db_old = Path(tmp) / "legacy_unique.db"
            H.DB = db_old
            H.BACKUPS = Path(tmp) / "backups"

            # 1. Crear BD con esquema antiguo UNIQUE(fecha, game_id, mercado) + 1 pick ya liquidado
            c_raw = sqlite3.connect(db_old)
            c_raw.execute("""CREATE TABLE picks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha TEXT, game_id TEXT, liga TEXT, partido TEXT, hora TEXT,
                mercado TEXT, seleccion TEXT, cuota REAL, prob_real REAL,
                linea_alt REAL, home_nombre TEXT, away_nombre TEXT,
                estado TEXT, resultado TEXT DEFAULT 'PENDIENTE', marcador TEXT DEFAULT '',
                model_version TEXT DEFAULT 'v1',
                UNIQUE(fecha, game_id, mercado)
            )""")
            c_raw.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, marcador)
                   VALUES ('2026-11-22','9000','eng.1','LIV vs MCI','12:00','Doble Oportunidad','Liverpool o Empate (1X)',
                           1.55,0.68,'LUZ VERDE','GANADA','2-0')"""
            )
            c_raw.commit()
            c_raw.close()

            # 2. Ejecutar migración idempotente (2 veces) y verificar nueva clave única + fila intacta
            H.migrar_esquema(db_old)
            H.migrar_esquema(db_old)
            with H._conn() as c:
                assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                sql_picks = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='picks'").fetchone()[0]
                assert "UNIQUE(fecha, game_id, mercado, seleccion, linea_clave)" in sql_picks
                idx_list = c.execute("PRAGMA index_list('picks')").fetchall()
                idx_map = {r["name"]: r["unique"] for r in idx_list}
                assert idx_map.get("idx_picks_clave_legacy") == 0
                auto_cols = [r["name"] for r in c.execute("PRAGMA index_info('sqlite_autoindex_picks_1')").fetchall()]
                assert auto_cols == ["fecha", "game_id", "mercado", "seleccion", "linea_clave"]
                liq_row = c.execute("SELECT resultado, marcador, seleccion FROM picks WHERE game_id='9000'").fetchone()
                assert liq_row["resultado"] == "GANADA" and liq_row["marcador"] == "2-0"

            # 3. Registrar jornada con 2 selecciones legítimas en mismo mercado (1X y X2) + 2 líneas distintas (2.5 y 3.5)
            g = _juego_demo(gid="9501")
            sels = [
                {"tipo": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)", "cuota": 1.45, "cuota_est": False, "prob": 0.72, "prob_novig": 0.68, "estado": "LUZ VERDE"},
                {"tipo": "Doble Oportunidad", "seleccion": "Chelsea o Empate (X2)", "cuota": 2.15, "cuota_est": False, "prob": 0.42, "prob_novig": 0.44, "estado": "AVISO: sin +EV"},
                {"tipo": "Total OVER", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5, "cuota": 1.95, "cuota_est": False, "prob": 0.56, "prob_novig": 0.51, "estado": "LUZ VERDE"},
                {"tipo": "Total OVER", "seleccion": "Over 3.5 Goles", "linea_alt": 3.5, "cuota": 3.10, "cuota_est": False, "prob": 0.34, "prob_novig": 0.31, "estado": "LUZ VERDE"},
            ]
            # Repetir 3 veces
            for _ in range(3):
                H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sels}])

            with H._conn() as c:
                filas_hoy = c.execute("SELECT mercado, seleccion, linea_clave, mercado_original, mercado_canonico FROM picks WHERE fecha='2026-11-24' ORDER BY id").fetchall()
                assert len(filas_hoy) == 4, f"Esperadas 4 filas distintas (sin sobrescribir), hay {len(filas_hoy)}"
                assert {r["seleccion"] for r in filas_hoy if r["mercado"] == "Doble Oportunidad"} == {"Arsenal o Empate (1X)", "Chelsea o Empate (X2)"}
                assert {r["linea_clave"] for r in filas_hoy if r["mercado"] == "Total OVER"} == {"2.5000", "3.5000"}
                assert any(r["mercado_original"] == "Total OVER" and r["mercado_canonico"] == "Total OVER 2.5" for r in filas_hoy)
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    tests = [
        test_01_proteccion_endpoint_administrativo_banca,
        test_02_beneficio_historico_stakes_uniformes_variables_y_desconocidos,
        test_03_unicidad_idempotencia_selecciones_distintas_y_lineas,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 5.2 AUDITORIA: {len(tests)}/{len(tests)} PASS, 0 FAIL")
