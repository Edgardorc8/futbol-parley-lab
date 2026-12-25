"""Pruebas V18: db_adapter dual SQLite / PostgreSQL 16 (traducción de dialecto, CompatRow y smoke live Postgres)."""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import traceback
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_adapter as DBA


def test_01_traducir_placeholders_y_like():
    sql = "SELECT * FROM picks WHERE partido LIKE '%?%' AND liga=? AND partido LIKE ?"
    pg, params, ret = DBA.traducir_sql_sqlite_a_pg(sql, ("eng.1", "%Arsenal%"))
    assert ret is False
    assert "'%%?%%'" in pg, pg
    assert "liga=%s" in pg and "LIKE %s" in pg
    assert params == ["eng.1", "%Arsenal%"]


def test_02_traducir_insert_or_ignore_y_booleanos():
    sql = """INSERT OR IGNORE INTO plans
             (code, nombre, precio_mensual_usd, ai_monthly_limit, max_tickets_diarios, features_json, activo)
             VALUES (?,?,?,?,?,?,1)"""
    pg, params, ret = DBA.traducir_sql_sqlite_a_pg(sql, ("basico", "Plan", 15.0, 15, 10, "{}"))
    assert ret is False  # plans PK es code, no id
    assert "OR IGNORE" not in pg.upper()
    assert "ON CONFLICT DO NOTHING" in pg.upper()
    assert ", TRUE)" in pg, pg


def test_03_traducir_insert_con_returning_id_y_bool_params():
    sql = "INSERT INTO tickets (user_id, fecha, stake, cuota_total, patas_json, es_activo) VALUES (?,?,?,?,?,?)"
    pg, params, ret = DBA.traducir_sql_sqlite_a_pg(sql, (1, "2026-12-22", 0.0, 1.85, "[]", 1))
    assert ret is True
    assert pg.endswith("RETURNING id")
    assert params[-1] is True


def test_04_traducir_ai_usage_ledger_sin_periodo_ym():
    sql = "INSERT INTO ai_usage_ledger (user_id, periodo_ym, fecha, session_id, costo_creditos, origen, created_at) VALUES (?,?,?,?,?,?,?)"
    pg, params, ret = DBA.traducir_sql_sqlite_a_pg(sql, (3, "2026-12", "2026-12-22", 1, 1, "plan_quota", "2026-12-22T10:00:00Z"))
    assert ret is True
    assert "periodo_ym" not in pg
    assert len(params) == 6
    assert params[0] == 3 and params[1] == "2026-12-22"
    assert params[-1] == "2026-12-22T10:00:00+00:00"


def test_05_traducir_picks_cuota_cero_y_coalesce_booleanos():
    sql = """INSERT INTO picks (fecha, game_id, mercado, seleccion, linea_clave, cuota, cuota_es_real, is_legacy)
             VALUES (?,?,?,?,?,?,?,?)
             ON CONFLICT(fecha, game_id, mercado, seleccion, linea_clave) DO UPDATE SET
               is_legacy = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN 0 ELSE excluded.is_legacy END"""
    pg, params, ret = DBA.traducir_sql_sqlite_a_pg(sql, ("2026-12-22", "g1", "1X2", "Local", "", 0.0, 0, 1))
    assert ret is True
    assert params[5] is None  # cuota 0.0 -> NULL
    assert params[6] is False
    assert params[7] is True
    assert "picks.is_legacy = FALSE" in pg
    assert "excluded.is_legacy = TRUE" in pg
    assert "THEN FALSE" in pg

    sql_c = "SELECT * FROM tickets WHERE COALESCE(es_activo, 1)=1 AND COALESCE(is_legacy, 0)=0 AND activo=1 OR piernas_estado_json LIKE '%PENDIENTE%'"
    pg_c, _, _ = DBA.traducir_sql_sqlite_a_pg(sql_c)
    assert "COALESCE(es_activo, TRUE) = TRUE" in pg_c
    assert "COALESCE(is_legacy, FALSE) = FALSE" in pg_c
    assert "activo = TRUE" in pg_c
    assert "piernas_estado_json::text LIKE '%%PENDIENTE%%'" in pg_c


def test_06_compat_row_normaliza_tipos_postgres():
    row = DBA.CompatRow(
        ("id", "fecha", "created_at", "monto_usd", "features_json", "activo"),
        (7, dt.date(2026, 12, 22), dt.datetime(2026, 12, 22, 15, 0, tzinfo=dt.timezone.utc), Decimal("29.50"), {"a": 1}, True),
    )
    assert row["id"] == 7 and row[0] == 7
    assert row["fecha"] == "2026-12-22"
    assert row["created_at"].startswith("2026-12-22T15:00:00")
    assert row["monto_usd"] == 29.5 and isinstance(row["monto_usd"], float)
    assert json.loads(row["features_json"]) == {"a": 1}
    assert bool(row["activo"]) is True
    d = dict(row)
    assert d["fecha"] == "2026-12-22" and d["monto_usd"] == 29.5


def test_07_live_postgres_end_to_end_si_hay_database_url():
    """Solo corre cuando `DATABASE_URL=postgresql://...` está definido en el entorno."""
    if not DBA.es_postgres():
        return
    import auth_service as AUTH
    import billing_admin_service as BILL
    import error_telemetry as ERR
    import historial as H

    # 1. Verificar lectura de planes, usuarios, historial y agente_picks en Postgres real
    planes = BILL.listar_planes()
    assert len(planes) >= 3, f"Esperaba >=3 planes, got {len(planes)}"
    res_h = H.resumen()
    assert isinstance(res_h, dict) and "picks" in res_h
    res_ag = H.resumen_agente_ia()
    assert isinstance(res_ag, dict) and "fechas_disponibles" in res_ag
    dia = H.listar_picks_agente_por_fecha("2026-12-22")
    assert dia["fecha"] == "2026-12-22"

    # 2. Verificar lectura de auth + perfil IA + escritura/borrado limpio de ticket en usuario real
    with H._conn() as c:
        u = c.execute("SELECT id, email FROM users ORDER BY id ASC LIMIT 1").fetchone()
    assert u is not None
    uid = int(u["id"])
    usr_full = AUTH.obtener_usuario_completo(uid)
    assert usr_full and usr_full["id"] == uid

    # Guardar y eliminar un ticket temporal (modo libre stake=0) para validar INSERT RETURNING id + JSONB + DELETE
    tid = H.guardar_ticket(
        {
            "fecha": "2026-12-22",
            "modo_libre": True,
            "stake": 0.0,
            "cuota_total": 1.85,
            "prob_conjunta": 0.62,
            "patas": [{"fecha": "2026-12-22", "game_id": "pg_smoke_1", "liga": "eng.1", "partido": "Test A vs Test B", "mercado": "1X2", "seleccion": "Local", "cuota": 1.85}],
            "notas": "__pg_smoke_v18__",
        },
        user_id=uid,
    )
    assert tid > 0
    tks = H.listar_tickets(user_id=uid)
    assert any(int(t["id"]) == tid for t in tks["tickets"])
    assert H.borrar_ticket(tid, user_id=uid) is True

    # 3. Verificar telemetría de errores y panel administrativo completo (métricas, usuarios, pagos, auditoría)
    errs = ERR.listar_errores(limite=5)
    assert isinstance(errs, dict) and ("errores" in errs or "items" in errs)
    met = BILL.obtener_metricas_admin()
    assert isinstance(met, dict) and "ingresos_usd_mes" in met and "usuarios" in met
    usrs = BILL.listar_usuarios_admin()
    assert isinstance(usrs, list) and len(usrs) >= 1
    pags = BILL.listar_pagos_admin()
    assert isinstance(pags, list)
    auds = BILL.listar_auditoria_admin(limit=10)
    assert isinstance(auds, list)


def main():
    tests = [
        test_01_traducir_placeholders_y_like,
        test_02_traducir_insert_or_ignore_y_booleanos,
        test_03_traducir_insert_con_returning_id_y_bool_params,
        test_04_traducir_ai_usage_ledger_sin_periodo_ym,
        test_05_traducir_picks_cuota_cero_y_coalesce_booleanos,
        test_06_compat_row_normaliza_tipos_postgres,
        test_07_live_postgres_end_to_end_si_hay_database_url,
    ]
    ok = 0
    for fn in tests:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
            ok += 1
        except Exception:
            print(f"  FAIL  {fn.__name__}")
            traceback.print_exc()
            sys.exit(1)
    print(f"OK V18 ({ok}/{len(tests)}) motor={DBA.motor_actual()}")
    DBA.cerrar_pools()


if __name__ == "__main__":
    main()
