"""Suite de validación Bloque 6.2: observación operativa, cobertura, exclusiones, madurez y endpoints."""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import auth_service as AUTH
import historial as H
import observacion_operativa as OO
import server as S


def _auth_client() -> TestClient:
    H.migrar_esquema(H.DB)
    try:
        usr = AUTH.registrar_usuario(
            email="test_admin_b62@parley.local",
            nombre="Admin B62",
            password="TestPassword123",
            role="admin",
            status="ACTIVE",
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='test_admin_b62@parley.local'").fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"})


def _ins_pick_y_cap(
    c,
    *,
    gid: str,
    fecha: str = "2026-11-24",
    mercado: str = "Ambos Marcan",
    seleccion: str = "Ambos Marcan — SÍ",
    resultado: str = "PENDIENTE",
    prob: float = 0.58,
    cuota: float | None = 1.95,
    cap_at: str | None = "2026-11-24T16:00:00+00:00",
    inicio_iso: str = "2026-11-24T19:00:00+00:00",
    est_temp: str = "PREPARTIDO_VERIFICADO",
    tp_temp_cuota: str = "CUOTA_PREPARTIDO_CAPTURADA",
    es_dir: int = 1,
    es_sint: int = 0,
    tp_cuota: str = "DIRECTA",
    is_legacy: int = 0,
    crear_cap: bool = True,
    vincular_pick: bool = True,
    version: int = 1,
):
    cap_id = None
    if crear_cap:
        uid = f"cap:{fecha}:{gid}:{mercado}:{seleccion}:v{version}"
        cur = c.execute(
            """INSERT INTO predicciones_capturas (
                 capture_uid, version_captura, game_id, fecha_partido, hora_inicio, inicio_iso,
                 prediccion_at, mercado, mercado_canonico, seleccion, linea, linea_clave,
                 probabilidad_modelo, prob_mercado_novig, cuota_ejecutable, bookmaker, fuente_cuota,
                 cuota_captured_at, tipo_temporal_cuota, model_version, config_version,
                 estado_temporal, payload_reproducible_json, inmutable
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
            (
                uid, version, gid, fecha, "03:00 PM", inicio_iso,
                "2026-11-24T16:05:00+00:00", mercado, mercado, seleccion, None, "",
                prob, 0.51, cuota, "bet365", "oddsapi", cap_at, tp_temp_cuota,
                H.MODEL_VERSION, H.CONFIG_VERSION, est_temp, f'{{"v":{version},"p":{prob}}}',
            ),
        )
        cap_id = int(cur.lastrowid)

    if vincular_pick:
        c.execute(
            """INSERT INTO picks (
                 fecha, game_id, liga, partido, hora, mercado, mercado_canonico, seleccion,
                 cuota, prob_real, estado, resultado, is_legacy, cuota_es_real,
                 cuota_es_directa, cuota_es_sintetica, tipo_cuota, cuota_captured_at,
                 prediccion_at, prediccion_captura_id
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                fecha, gid, "eng.1", f"EQ{gid}A vs EQ{gid}B", "03:00 PM", mercado, mercado, seleccion,
                cuota or 0.0, prob, "LUZ VERDE", resultado, is_legacy, 1 if (cuota and cuota > 1.0 and is_legacy == 0) else 0,
                es_dir, es_sint, tp_cuota, cap_at,
                "2026-11-24T16:05:00+00:00" if cap_id else None, cap_id,
            ),
        )
    return cap_id


def test_01_base_vacia():
    """1 y 24. Base vacía -> 0 evaluables, SIN_DATOS y mensaje explícito sin métricas predictivas."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "vacia.db"
        H.migrar_esquema(db)
        inf = OO.generar_informe_observacion(db)
        assert inf["total_picks"] == 0 and inf["total_capturas"] == 0
        assert inf["predicciones_evaluables"] == 0
        assert inf["madurez"]["estado"] == "SIN_DATOS"
        assert "SIN MUESTRA EVALUABLE" in inf["mensaje_estado"]


def test_02_21_legacy_preservados_y_sin_evaluables():
    """2, 20 y 21. Base con solo picks legacy -> 0 evaluables, 0 capturas, legacy intactos."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b62.db"
    if not bkp.exists():
        return
    inf = OO.generar_informe_observacion(bkp)
    assert inf["total_picks"] == 538
    assert inf["total_capturas"] == 0
    assert inf["predicciones_evaluables"] == 0
    assert inf["madurez"]["estado"] == "SIN_DATOS"
    assert inf["motivos_exclusion"]["sin_captura_inmutable"] == 538


def test_03_04_05_pendiente_ganada_y_perdida_validas():
    """3, 4 y 5. Captura válida pendiente vs liquidada GANADA/PERDIDA."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "validas.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            _ins_pick_y_cap(c, gid="1", resultado="PENDIENTE")
            _ins_pick_y_cap(c, gid="2", resultado="GANADA")
            _ins_pick_y_cap(c, gid="3", resultado="PERDIDA")
        liq = OO.obtener_resumen_liquidaciones(db)
        cob = OO.obtener_cobertura_evaluable(db)
        assert liq["PENDIENTE"] == 1 and liq["GANADA"] == 1 and liq["PERDIDA"] == 1
        assert liq["predicciones_pendientes"] == 1 and liq["predicciones_liquidadas"] == 2
        assert cob["predicciones_evaluables"] == 2
        assert cob["porcentaje_cobertura_sobre_picks"] == round((2 / 3) * 100.0, 2)


def test_06_a_18_exclusiones_versiones_e_integridad():
    """6–18. Cubre sin cuota directa, sintética, sin timestamp, postpartido, prob inválida, huérfanas, v1/v2, resultado/mercado."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "excl.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            # 4. Válida inicial (v1) + versión posterior (v2) sobre el mismo pick
            cid1 = _ins_pick_y_cap(c, gid="10", resultado="GANADA", version=1, prob=0.58)
            _ins_pick_y_cap(c, gid="10", resultado="GANADA", version=2, prob=0.62, vincular_pick=False)
            # 6. Sin cuota directa
            _ins_pick_y_cap(c, gid="11", resultado="GANADA", cuota=None, es_dir=0)
            # 7. Cuota sintética
            _ins_pick_y_cap(c, gid="12", resultado="GANADA", es_dir=0, es_sint=1, tp_cuota="SINTETICA")
            # 8. Sin timestamp
            _ins_pick_y_cap(c, gid="13", resultado="GANADA", cap_at=None, est_temp="PREPARTIDO_NO_VERIFICABLE", tp_temp_cuota="CUOTA_TEMPORALIDAD_DESCONOCIDA")
            # 9. Postpartido
            _ins_pick_y_cap(c, gid="14", resultado="GANADA", cap_at="2026-11-24T20:00:00+00:00", est_temp="POSTPARTIDO", tp_temp_cuota="CUOTA_POSTPARTIDO")
            # 10. Probabilidad inválida (1.0)
            _ins_pick_y_cap(c, gid="15", resultado="GANADA", prob=1.0)
            # 11. Captura v1 sin pick asociado (huérfana)
            _ins_pick_y_cap(c, gid="16", crear_cap=True, vincular_pick=False, version=1)
            # 12. Pick sin captura
            _ins_pick_y_cap(c, gid="17", resultado="GANADA", crear_cap=False, vincular_pick=True)
            # 17. Resultado no verificable (REVISION_MANUAL)
            _ins_pick_y_cap(c, gid="18", resultado="REVISION_MANUAL")
            # 18. Mercado sin liquidación compatible
            _ins_pick_y_cap(c, gid="19", mercado="Ganador (2 Goles)", seleccion="Local 2G", resultado="GANADA")
            assert cid1 is not None

        res_cap = OO.obtener_resumen_capturas(db)
        assert res_cap["capturas_iniciales"] == 9
        assert res_cap["capturas_posteriores"] == 1
        assert res_cap["capturas_sin_pick_vinculado"] == 1
        assert res_cap["picks_sin_captura"] == 1

        # Solo la captura inicial (v1) de gid=10 es evaluable; v2 queda fuera del dataset evaluable
        cob = OO.obtener_cobertura_evaluable(db)
        assert cob["predicciones_evaluables"] == 1
        assert cob["observaciones_evaluables"][0]["capture_id"] == cid1

        mots = OO.obtener_motivos_exclusion(db)
        assert mots["sin_cuota_directa"] >= 1
        assert mots["cuota_sintetica"] >= 1
        assert mots["cuota_sin_timestamp_verificable"] >= 1
        assert mots["captura_posterior_al_inicio"] >= 1
        assert mots["sin_probabilidad_valida"] >= 1
        assert mots["inconsistencia_vinculo"] >= 1
        assert mots["sin_captura_inmutable"] >= 1
        assert mots["liquidacion_no_verificable"] >= 1
        assert mots["mercado_sin_liquidacion_compatible"] >= 1


def test_13_captura_duplicada_detectada():
    """13. Detecta capturas duplicadas (misma clave lógica y misma versión) como problema de integridad."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dup.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute(
                """INSERT INTO predicciones_capturas (
                     capture_uid, version_captura, game_id, fecha_partido, prediccion_at,
                     mercado, mercado_canonico, seleccion, linea_clave, probabilidad_modelo,
                     model_version, config_version, estado_temporal, payload_reproducible_json
                   ) VALUES
                   ('u1',1,'50','2026-11-24','2026-11-24T12:00:00Z','BTTS','Ambos Marcan','Sí','',0.55,'m','c','PREPARTIDO_VERIFICADO','{}'),
                   ('u2',1,'50','2026-11-24','2026-11-24T12:05:00Z','BTTS','Ambos Marcan','Sí','',0.55,'m','c','PREPARTIDO_VERIFICADO','{}')"""
            )
        rc = OO.obtener_resumen_capturas(db)
        assert rc["capturas_duplicadas"] == 1 and rc["capturas_problemas_integridad"] >= 1


def test_19_20_22_23_migracion_persistencia_madurez_y_endpoints():
    """19, 20, 22, 23 y endpoints /api/observacion/* + UI pestaña Observación Operativa."""
    # 23. Todos los umbrales de madurez
    assert OO.calcular_madurez_estadistica(0)["estado"] == "SIN_DATOS"
    assert OO.calcular_madurez_estadistica(1)["estado"] == "DATOS_INICIALES"
    assert OO.calcular_madurez_estadistica(99)["estado"] == "DATOS_INICIALES"
    assert OO.calcular_madurez_estadistica(100)["estado"] == "MUESTRA_LIMITADA"
    assert OO.calcular_madurez_estadistica(299)["estado"] == "MUESTRA_LIMITADA"
    assert OO.calcular_madurez_estadistica(300)["estado"] == "MUESTRA_INTERMEDIA"
    assert OO.calcular_madurez_estadistica(499)["estado"] == "MUESTRA_INTERMEDIA"
    assert OO.calcular_madurez_estadistica(500)["estado"] == "MUESTRA_AMPLIA"

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "obs_api.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            H.migrar_esquema(H.DB)
            with H._conn() as c:
                assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

            # 22. Repetición del informe persistido sin duplicación
            inf1 = OO.generar_informe_observacion(H.DB, persistir=True)
            inf2 = OO.generar_informe_observacion(H.DB, persistir=True)
            assert inf1["dataset_hash"] == inf2["dataset_hash"]
            with H._conn() as c:
                assert c.execute("SELECT COUNT(*) FROM informes_observacion").fetchone()[0] == 1

            # Endpoints de solo lectura (requieren auth) y pestaña UI
            raw_client = TestClient(S.app)
            assert raw_client.get("/api/observacion/resumen").status_code == 401
            client = _auth_client()
            for ep in ("/api/observacion/resumen", "/api/observacion/capturas", "/api/observacion/exclusiones", "/api/observacion/madurez"):
                r = client.get(ep)
                assert r.status_code == 200, f"{ep} falló: {r.status_code}"
            res_obs_api = client.get("/api/observacion/resumen").json()
            assert "SIN MUESTRA EVALUABLE — NO ES POSIBLE MEDIR LA CALIDAD PREDICTIVA" in str(res_obs_api.get("mensaje_estado") or "")
            html = client.get("/legacy").text
            assert "Observación Operativa" in html
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    tests = [
        test_01_base_vacia,
        test_02_21_legacy_preservados_y_sin_evaluables,
        test_03_04_05_pendiente_ganada_y_perdida_validas,
        test_06_a_18_exclusiones_versiones_e_integridad,
        test_13_captura_duplicada_detectada,
        test_19_20_22_23_migracion_persistencia_madurez_y_endpoints,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.2 OBSERVACION: {len(tests)}/{len(tests)} PASS, 0 FAIL")
