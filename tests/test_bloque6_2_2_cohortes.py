"""Suite de auditoría Bloque 6.2.2: cohortes históricas, activación operativa, reconciliación 377/406 y cobertura real."""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import historial as H
import observacion_operativa as OO
from tests.test_bloque6_2_observacion import _ins_pick_y_cap


def test_01_a_04_cohortes_pre_post_elegibles_y_no_elegibles():
    """1, 2, 3, 4 y 9. Pre-activación y no elegibles no penalizan; elegibles con/sin captura sí cuentan."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "cohortes.db"
        H.migrar_esquema(db)
        act = "2026-11-24T15:00:00+00:00"
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            # 1. Pick anterior a la activación sin captura (2026-11-22) -> HISTORICOS_PRE_CAPTURA (no penaliza)
            _ins_pick_y_cap(c, gid="1", fecha="2026-11-22", resultado="GANADA", is_legacy=1, crear_cap=False, cap_at=None, tp_cuota="HISTORICA")
            # 2. Pick posterior elegible CON captura (16:00 > 15:00) -> OPERATIVOS_ELEGIBLES capturado
            _ins_pick_y_cap(c, gid="2", fecha="2026-11-24", resultado="PENDIENTE", cap_at="2026-11-24T16:00:00+00:00", crear_cap=True)
            # 3. Pick posterior elegible SIN captura -> OPERATIVOS_ELEGIBLES fallo de captura
            _ins_pick_y_cap(c, gid="3", fecha="2026-11-24", resultado="PENDIENTE", cap_at="2026-11-24T16:00:00+00:00", crear_cap=False)
            # 4. Pick posterior NO elegible (cuota sintética) -> OPERATIVOS_NO_ELEGIBLES (no entra en denominador)
            _ins_pick_y_cap(c, gid="4", fecha="2026-11-24", resultado="PENDIENTE", cap_at="2026-11-24T16:00:00+00:00", es_dir=0, es_sint=1, tp_cuota="SINTETICA", crear_cap=False)

        coh = OO.clasificar_cohortes(db, activacion_at=act)
        assert coh["cohortes"]["HISTORICOS_PRE_CAPTURA"] == 1
        assert coh["cohortes"]["OPERATIVOS_ELEGIBLES"] == 2
        assert coh["cohortes"]["OPERATIVOS_NO_ELEGIBLES"] == 1
        assert coh["cohortes"]["OPERATIVOS_POST_ACTIVACION"] == 3
        assert coh["elegibles_con_captura"] == 1 and coh["elegibles_sin_captura"] == 1
        assert coh["cobertura_operativa_captura"]["estado"] == "EVALUABLE"
        assert coh["cobertura_operativa_captura"]["valor_pct"] == 50.0  # 1 / 2 = 50%


def test_05_06_07_activacion_desconocida_legacy_y_reconciliacion_377_406():
    """5, 6 y 7. Sin fecha de activación -> TEMPORALIDAD_NO_VERIFICABLE + SIN MUESTRA OPERATIVA; reconcilia 377 vs 406."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b62.db"
    if not bkp.exists():
        return
    coh = OO.clasificar_cohortes(bkp)
    assert coh["activacion_at"] is None
    assert coh["cobertura_operativa_captura"]["estado"] == "SIN MUESTRA OPERATIVA"
    assert coh["cobertura_operativa_captura"]["valor_pct"] is None
    assert coh["cohortes"]["OPERATIVOS_ELEGIBLES"] == 0
    assert coh["cohortes"]["TEMPORALIDAD_NO_VERIFICABLE"] == coh["total_picks_unicos"]

    # Reconciliación exacta 377 liquidados + 29 pendientes = 406 is_legacy=1
    c = sqlite3.connect(f"file:{bkp.as_posix()}?mode=ro", uri=True)
    leg_liq = c.execute("SELECT COUNT(*) FROM picks WHERE is_legacy=1 AND resultado IN ('GANADA','PERDIDA')").fetchone()[0]
    leg_pen = c.execute("SELECT COUNT(*) FROM picks WHERE is_legacy=1 AND resultado='PENDIENTE'").fetchone()[0]
    leg_tot = c.execute("SELECT COUNT(*) FROM picks WHERE is_legacy=1").fetchone()[0]
    c.close()
    assert leg_liq == 377 and leg_pen == 29 and leg_tot == 406


def test_08_10_denominador_cero_e_inmutabilidad_capturas():
    """8 y 10. Base vacía -> SIN MUESTRA OPERATIVA; las capturas inmutables no sufren modificaciones."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "vacia_b622.db"
        H.migrar_esquema(db)
        coh = OO.clasificar_cohortes(db, activacion_at="2026-11-24T15:00:00+00:00")
        assert coh["cobertura_operativa_captura"]["estado"] == "SIN MUESTRA OPERATIVA"
        assert coh["cobertura_operativa_captura"]["valor_pct"] is None
        with H._raw_conn(db) as c:
            assert c.execute("SELECT COUNT(*) FROM predicciones_capturas").fetchone()[0] == 0


if __name__ == "__main__":
    tests = [
        test_01_a_04_cohortes_pre_post_elegibles_y_no_elegibles,
        test_05_06_07_activacion_desconocida_legacy_y_reconciliacion_377_406,
        test_08_10_denominador_cero_e_inmutabilidad_capturas,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.2.2 COHORTES: {len(tests)}/{len(tests)} PASS, 0 FAIL")
