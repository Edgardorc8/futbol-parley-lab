"""Pruebas V19 (Fase 3): Normalización 1FN/3FN (eventos_partidos, ticket_legs, payment_reward_redemptions) + Vista Materializada."""
from __future__ import annotations

import pathlib
import sys
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_adapter as DBA
import historial as H

SQL_F3 = ROOT / "migrations" / "002_fase3_normalizacion_3fn.sql"


def test_01_migracion_fase3_estructura_completa():
    assert SQL_F3.exists(), "Falta migrations/002_fase3_normalizacion_3fn.sql"
    txt = SQL_F3.read_text(encoding="utf-8")
    for obj in (
        "CREATE TABLE IF NOT EXISTS eventos_partidos",
        "CREATE TABLE IF NOT EXISTS ticket_legs",
        "CREATE TABLE IF NOT EXISTS payment_reward_redemptions",
        "CREATE MATERIALIZED VIEW IF NOT EXISTS mv_rendimiento_liga_mercado",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY mv_rendimiento_liga_mercado",
        "ON DELETE CASCADE",
        "reward_id  BIGINT NOT NULL UNIQUE",
    ):
        assert obj in txt, f"Falta bloque esperado en migración Fase 3: {obj}"


def test_02_live_postgres_fase3_completo():
    """Corre contra PostgreSQL 16 real cuando `DATABASE_URL=postgresql://...` está activo."""
    if not DBA.es_postgres():
        return

    # 1. Verificar que las 3 tablas + vista materializada existen y tienen datos backfilled
    with H._conn() as c:
        ev_n = c.execute("SELECT COUNT(*) AS n FROM eventos_partidos").fetchone()["n"]
        mv_n = c.execute("SELECT COUNT(*) AS n FROM mv_rendimiento_liga_mercado").fetchone()["n"]
        u_row = c.execute("SELECT id FROM users ORDER BY id ASC LIMIT 1").fetchone()
    assert int(ev_n) > 0, f"eventos_partidos vacío tras backfill: {ev_n}"
    assert int(mv_n) > 0, f"mv_rendimiento_liga_mercado vacía tras backfill: {mv_n}"
    uid = int(u_row["id"])

    # 2. Probar sincronización en vivo de ticket_legs + ON DELETE CASCADE
    tid = H.guardar_ticket(
        {
            "fecha": "2026-12-22",
            "modo_libre": True,
            "stake": 0.0,
            "cuota_total": 3.24,
            "prob_conjunta": 0.42,
            "patas": [
                {"fecha": "2026-12-22", "game_id": "f3_g1", "liga": "eng.1", "partido": "Arsenal vs Chelsea", "mercado": "1X2", "seleccion": "Local", "cuota": 1.80, "prob": 0.62},
                {"fecha": "2026-12-22", "game_id": "f3_g2", "liga": "esp.1", "partido": "Real Madrid vs Betis", "mercado": "Total OVER 2.5", "seleccion": "Más de 2.5", "linea": 2.5, "cuota": 1.80, "prob": 0.68},
            ],
            "notas": "__f3_test_legs__",
        },
        user_id=uid,
    )
    assert tid > 0
    try:
        with H._conn() as c:
            legs = [dict(r) for r in c.execute("SELECT * FROM ticket_legs WHERE ticket_id=? ORDER BY orden ASC", (tid,)).fetchall()]
        assert len(legs) == 2, f"Esperaba 2 ticket_legs, got {len(legs)}"
        assert legs[0]["orden"] == 1 and legs[0]["game_id"] == "f3_g1"
        assert legs[1]["orden"] == 2 and legs[1]["game_id"] == "f3_g2" and abs(float(legs[1]["linea"]) - 2.5) < 1e-6
    finally:
        assert H.borrar_ticket(tid, user_id=uid) is True

    # Confirmar ON DELETE CASCADE dejó 0 patas huérfanas
    with H._conn() as c:
        rem = c.execute("SELECT COUNT(*) AS n FROM ticket_legs WHERE ticket_id=?", (tid,)).fetchone()["n"]
    assert int(rem) == 0, f"ON DELETE CASCADE dejó {rem} legs huérfanas"

    # 3. Probar refresco CONCURRENTLY de la vista materializada
    assert DBA.refrescar_vista_rendimiento_pg() is True


def main():
    tests = [
        test_01_migracion_fase3_estructura_completa,
        test_02_live_postgres_fase3_completo,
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
    print(f"OK V19 ({ok}/{len(tests)}) motor={DBA.motor_actual()}")
    DBA.cerrar_pools()


if __name__ == "__main__":
    main()
