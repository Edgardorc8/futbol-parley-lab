"""Sincronización analítica segura e idempotente: PostgreSQL 16 (VPS) → SQLite local (`historial.db`).

Copia EXCLUSIVAMENTE tablas analíticas (`picks`, `agente_picks`, `evento_estadisticas_reales`,
`odds_snapshots`, `calibracion_modelo_mercado`) para que el entorno local sea espejo analítico
del VPS SIN tocar jamás `users`, `subscriptions`, `payment_records`, `tickets` ni `predicciones_capturas`.

Uso:
  1. En VPS (dentro del contenedor con DATABASE_URL):
     python scripts/sincronizar_analitica_vps_a_local.py --exportar /tmp/analitica_vps.jsonl.gz
  2. En local (con backup automático previo de `historial.db`):
     python scripts/sincronizar_analitica_vps_a_local.py --importar /ruta/analitica_vps.jsonl.gz
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import gzip
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import historial as H  # noqa: E402

TABLAS_ANALITICAS: dict[str, tuple[str, ...]] = {
    "picks": (
        "fecha", "game_id", "liga", "partido", "hora", "mercado", "seleccion",
        "cuota", "prob_real", "linea_alt", "home_nombre", "away_nombre", "estado",
        "resultado", "marcador", "model_version", "prob_mercado_novig",
        "cuota_es_real", "is_legacy", "n_muestra", "cuota_apertura", "cuota_cierre",
        "mercado_original", "mercado_canonico", "linea_canonica", "cuota_ejecutable",
        "ev_real", "categoria", "es_recomendado", "motivo_rechazo", "tipo_cuota",
        "cuota_es_directa", "cuota_es_sintetica", "cuota_fresca", "fuente_cuota",
        "bookmaker_cuota", "cuota_captured_at", "odds_event_id", "stake_asignado",
        "importe_devuelto", "beneficio_neto", "fraccion_ganada", "fraccion_perdida",
        "fraccion_devuelta", "fuente_resultado", "liquidado_at",
        "regla_liquidacion_version", "autorizado_operativo", "motivos_bloqueo_op",
        "kelly_teorico", "stake_teorico", "stake_aprobado", "cuota_tomada",
        "cuota_apertura_at", "cuota_tomada_at", "cuota_cierre_at",
        "prob_entrada_novig", "prob_cierre_novig", "clv_cuota_pct", "clv_prob",
        "movimiento_linea", "clv_metodo", "clv_estado", "clv_fuentes_json",
        "linea_clave", "prediccion_at",
    ),
    "agente_picks": (
        "fecha", "game_id", "liga", "partido", "mercado", "seleccion", "linea",
        "cuota", "probabilidad", "ev_real", "rol", "perfil", "modelo_analista",
        "modelo_auditor", "consenso_estado", "confianza", "razon", "home_nombre",
        "away_nombre", "odds_event_id", "resultado", "marcador", "beneficio_u",
        "created_at", "liquidado_at",
    ),
    "evento_estadisticas_reales": (
        "game_id", "fecha", "liga", "home_nombre", "away_nombre", "goles_home",
        "goles_away", "corners_home", "corners_away", "amarillas_home",
        "amarillas_away", "rojas_home", "rojas_away", "faltas_home", "faltas_away",
        "remates_home", "remates_away", "remates_puerta_home", "remates_puerta_away",
        "grandes_ocasiones_home", "grandes_ocasiones_away", "posesion_home",
        "posesion_away", "xg_home", "xg_away", "arbitro_nombre", "fuente",
        "created_at", "updated_at",
    ),
    "odds_snapshots": (
        "fecha", "game_id", "liga", "partido", "captured_at", "ml_home", "ml_draw",
        "ml_away", "total_line", "mercado", "seleccion", "linea", "bookmaker",
        "fuente", "cuota", "captured_at_utc", "estado_mercado", "capture_id",
        "es_valida_clv", "lados_json", "inicio_iso",
    ),
    "calibracion_modelo_mercado": (
        "mercado_canonico", "liga", "n_muestra", "acierto_real",
        "prob_modelo_media", "prob_novig_media", "brier_modelo", "brier_novig",
        "shrinkage_novig", "sesgo_pp", "roi_flat_pct", "estado_calibracion",
        "ventana_dias", "created_at", "updated_at",
    ),
}


def _normalizar_valor_sqlite(val: Any) -> Any:
    """Convierte tipos de PostgreSQL (`Decimal`, `bool`, `date`, `datetime`, `dict/list`) a tipos SQLite."""
    if val is None:
        return None
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, decimal.Decimal):
        return float(val)
    if isinstance(val, dt.datetime):
        return val.isoformat(timespec="seconds")
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False, separators=(",", ":"))
    return val


def _columnas_reales(c: Any, tabla: str) -> set[str]:
    if getattr(c, "is_postgres", False):
        rows = c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
            (tabla,),
        ).fetchall()
        return {str(r["column_name"]) for r in rows}
    rows = c.execute(f"PRAGMA table_info({tabla})").fetchall()
    return {str(r[1]) for r in rows}


def exportar_analitica_a_jsonl_gz(salida: Path) -> dict[str, int]:
    """Exporta las 5 tablas analíticas desde la BD activa (PostgreSQL 16 o SQLite) a JSONL gzip."""
    salida.parent.mkdir(parents=True, exist_ok=True)
    conteos: dict[str, int] = {}
    tablas_con_id = {"picks", "agente_picks", "odds_snapshots", "calibracion_modelo_mercado"}
    with H._conn() as c, gzip.open(salida, "wt", encoding="utf-8", compresslevel=6) as gz:
        for tabla, cols in TABLAS_ANALITICAS.items():
            existentes = _columnas_reales(c, tabla)
            cols_sel = [col for col in cols if col in existentes]
            cols_sql = ", ".join(cols_sel)
            n = 0
            if tabla in tablas_con_id and "id" in existentes:
                last_id = 0
                while True:
                    batch = c.execute(
                        f"SELECT id, {cols_sql} FROM {tabla} WHERE id > ? ORDER BY id ASC LIMIT 10000",
                        (last_id,),
                    ).fetchall()
                    if not batch:
                        break
                    for row in batch:
                        last_id = int(row["id"])
                        vals = [
                            _normalizar_valor_sqlite(row[col]) if col in existentes else None
                            for col in cols
                        ]
                        gz.write(
                            json.dumps([tabla, vals], ensure_ascii=False, separators=(",", ":")) + "\n"
                        )
                        n += 1
            else:
                rows = c.execute(f"SELECT {cols_sql} FROM {tabla}").fetchall()
                for row in rows:
                    vals = [
                        _normalizar_valor_sqlite(row[col]) if col in existentes else None
                        for col in cols
                    ]
                    gz.write(
                        json.dumps([tabla, vals], ensure_ascii=False, separators=(",", ":")) + "\n"
                    )
                    n += 1
            conteos[tabla] = n
    return conteos


def importar_analitica_a_sqlite(
    archivo_gz: Path,
    *,
    db_path: Path | None = None,
    hacer_backup: bool = True,
    recalcular_calibracion: bool = True,
) -> dict[str, Any]:
    """Importa de forma aditiva e idempotente el dump analítico en SQLite local sin tocar usuarios ni tickets."""
    target_db = Path(db_path) if db_path is not None else Path(H.DB)
    backup_path: Path | None = None
    if hacer_backup and target_db.exists():
        bdir = ROOT / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        ts = dt.datetime.now(dt.UTC).strftime("%Y%m%d_%H%M%S")
        backup_path = bdir / f"historial_pre_sync_vps_{ts}.db"
        shutil.copy2(target_db, backup_path)

    H.migrar_esquema(target_db)

    conn = sqlite3.connect(str(target_db), timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")

    # Preparar SQL parametrizado por tabla
    sql_insert: dict[str, str] = {}
    for tabla, cols in TABLAS_ANALITICAS.items():
        cols_sql = ", ".join(cols)
        qmarks = ", ".join(["?"] * len(cols))
        if tabla in ("evento_estadisticas_reales", "calibracion_modelo_mercado"):
            sql_insert[tabla] = f"INSERT OR REPLACE INTO {tabla} ({cols_sql}) VALUES ({qmarks})"
        else:
            sql_insert[tabla] = f"INSERT OR IGNORE INTO {tabla} ({cols_sql}) VALUES ({qmarks})"

    # Si un pick ya existe en local como PENDIENTE pero en VPS ya está liquidado, actualizar resultado/marcador
    sql_update_pick_liq = """
        UPDATE picks
        SET resultado = ?, marcador = ?, fuente_resultado = COALESCE(?, fuente_resultado),
            liquidado_at = COALESCE(?, liquidado_at), cuota_cierre = COALESCE(?, cuota_cierre),
            clv_cuota_pct = COALESCE(?, clv_cuota_pct)
        WHERE fecha = ? AND game_id = ? AND mercado = ? AND seleccion = ? AND linea_clave = ?
          AND UPPER(COALESCE(resultado, 'PENDIENTE')) = 'PENDIENTE'
    """
    idx_pick = {col: i for i, col in enumerate(TABLAS_ANALITICAS["picks"])}

    buffers: dict[str, list[tuple[Any, ...]]] = {t: [] for t in TABLAS_ANALITICAS}
    pick_updates: list[tuple[Any, ...]] = []
    leidos: dict[str, int] = {t: 0 for t in TABLAS_ANALITICAS}
    antes: dict[str, int] = {}
    for t in TABLAS_ANALITICAS:
        antes[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])

    def _flush(tabla: str) -> None:
        buf = buffers[tabla]
        if not buf:
            return
        conn.executemany(sql_insert[tabla], buf)
        buf.clear()

    try:
        conn.execute("BEGIN")
        with gzip.open(archivo_gz, "rt", encoding="utf-8") as gz:
            for line in gz:
                line_s = line.strip()
                if not line_s:
                    continue
                tabla, vals = json.loads(line_s)
                if tabla not in TABLAS_ANALITICAS:
                    continue
                if tabla == "picks":
                    # Asegurar linea_clave NOT NULL
                    ik = idx_pick["linea_clave"]
                    if vals[ik] is None:
                        vals[ik] = ""
                    res_v = str(vals[idx_pick["resultado"]] or "PENDIENTE").upper()
                    if res_v in ("GANADA", "PERDIDA", "PUSH", "MEDIA_GANADA", "MEDIA_PERDIDA"):
                        pick_updates.append((
                            vals[idx_pick["resultado"]],
                            vals[idx_pick["marcador"]],
                            vals[idx_pick["fuente_resultado"]],
                            vals[idx_pick["liquidado_at"]],
                            vals[idx_pick["cuota_cierre"]],
                            vals[idx_pick["clv_cuota_pct"]],
                            vals[idx_pick["fecha"]],
                            vals[idx_pick["game_id"]],
                            vals[idx_pick["mercado"]],
                            vals[idx_pick["seleccion"]],
                            vals[idx_pick["linea_clave"]],
                        ))
                buffers[tabla].append(tuple(vals))
                leidos[tabla] += 1
                if len(buffers[tabla]) >= 10000:
                    _flush(tabla)
        for tabla in TABLAS_ANALITICAS:
            _flush(tabla)
        if pick_updates:
            conn.executemany(sql_update_pick_liq, pick_updates)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        despues: dict[str, int] = {}
        for t in TABLAS_ANALITICAS:
            despues[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        conn.close()

    if recalcular_calibracion:
        try:
            from app.services.calibration_service import CalibrationService

            prev_db = H.DB
            H.DB = target_db
            try:
                CalibrationService().recalcular_calibracion(ventana_dias=90)
            finally:
                H.DB = prev_db
            with sqlite3.connect(str(target_db)) as c_cal:
                despues["calibracion_modelo_mercado"] = int(
                    c_cal.execute("SELECT COUNT(*) FROM calibracion_modelo_mercado").fetchone()[0]
                )
        except Exception:
            pass

    return {
        "backup": str(backup_path) if backup_path else None,
        "leidos": leidos,
        "antes": antes,
        "despues": despues,
        "insertados": {t: despues[t] - antes[t] for t in TABLAS_ANALITICAS},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Sincronización analítica VPS (PG16) → Local (SQLite)")
    parser.add_argument("--exportar", type=str, help="Ruta .jsonl.gz de salida para exportar tablas analíticas")
    parser.add_argument("--importar", type=str, help="Ruta .jsonl.gz de entrada para importar a SQLite local")
    parser.add_argument("--sin-backup", action="store_true", help="Omitir copia de seguridad previa")
    args = parser.parse_args()

    if args.exportar:
        conteos = exportar_analitica_a_jsonl_gz(Path(args.exportar))
        print(json.dumps({"ok": True, "modo": "exportar", "conteos": conteos}, ensure_ascii=False))
    elif args.importar:
        res = importar_analitica_a_sqlite(Path(args.importar), hacer_backup=not args.sin_backup)
        print(json.dumps({"ok": True, "modo": "importar", **res}, ensure_ascii=False, indent=2))
    else:
        parser.error("Indica --exportar <archivo.jsonl.gz> o --importar <archivo.jsonl.gz>")


if __name__ == "__main__":
    main()
