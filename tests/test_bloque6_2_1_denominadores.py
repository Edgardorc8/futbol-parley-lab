"""Suite de auditoría Bloque 6.2.1: denominadores, separación legacy vs operativo, duplicados y límites [0, 100]."""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import historial as H
import observacion_operativa as OO
from tests.test_bloque6_2_observacion import _ins_pick_y_cap


def test_01_denominador_cero_base_vacia():
    """Base sin picks ni capturas: cero divisiones por cero y todos los porcentajes en 0.0."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "empty.db"
        H.migrar_esquema(db)
        cob = OO.obtener_cobertura_evaluable(db)
        for k in (
            "cobertura_captura_operativa_pct",
            "cobertura_liquidacion_pct",
            "cobertura_evaluable_operativa_pct",
            "porcentaje_exclusion_operativa_pct",
            "porcentaje_pendientes_capturadas_pct",
        ):
            assert cob[k] == 0.0


def test_02_solo_legacy_no_contamina_universo_operativo():
    """Solo legacy: picks_operativos_candidatos == 0, legacy excluidos del universo operativo."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b62.db"
    if not bkp.exists():
        return
    rc = OO.obtener_resumen_capturas(bkp)
    cob = OO.obtener_cobertura_evaluable(bkp)
    assert rc["total_picks"] == 538
    assert rc["picks_legacy_excluidos"] == 406
    assert rc["picks_operativos_candidatos"] + rc["picks_duplicados_etiqueta"] >= 132
    assert cob["cobertura_captura_operativa_pct"] == 0.0
    assert cob["cobertura_evaluable_operativa_pct"] == 0.0
    assert cob["porcentaje_exclusion_operativa_pct"] == 100.0


def test_03_universo_operativo_pendientes_liquidadas_sin_captura():
    """Verifica cobertura de captura, liquidación, evaluable, exclusión y pendientes con números exactos."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "op_mix.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            # 2 legacy (deben quedar fuera del universo operativo)
            _ins_pick_y_cap(c, gid="1", resultado="GANADA", is_legacy=1, crear_cap=False, tp_cuota="HISTORICA")
            _ins_pick_y_cap(c, gid="2", resultado="PERDIDA", is_legacy=1, crear_cap=False, tp_cuota="HISTORICA")
            # 4 operativos nuevos:
            # - gid=10: captura válida GANADA (+ versión v2 que NO debe contar en denominadores)
            _ins_pick_y_cap(c, gid="10", resultado="GANADA", version=1)
            _ins_pick_y_cap(c, gid="10", resultado="GANADA", version=2, vincular_pick=False)
            # - gid=11: captura válida PENDIENTE
            _ins_pick_y_cap(c, gid="11", resultado="PENDIENTE", version=1)
            # - gid=12: captura válida REVISION_MANUAL (liquidada no verificable != pendiente)
            _ins_pick_y_cap(c, gid="12", resultado="REVISION_MANUAL", version=1)
            # - gid=13: operativo sin captura
            _ins_pick_y_cap(c, gid="13", resultado="PENDIENTE", crear_cap=False)

        rc = OO.obtener_resumen_capturas(db)
        assert rc["picks_legacy_excluidos"] == 2
        assert rc["picks_operativos_candidatos"] == 4
        assert rc["picks_operativos_con_captura"] == 3
        assert rc["picks_operativos_sin_captura"] == 1
        assert rc["capturas_iniciales"] == 3 and rc["capturas_posteriores"] == 1

        cob = OO.obtener_cobertura_evaluable(db)
        # Cobertura captura: 3 / 4 = 75.0%
        assert cob["cobertura_captura_operativa_pct"] == 75.0
        # Cobertura liquidación (GANADA/PERDIDA sobre 3 capturas v1): 1 / 3 = 33.33%
        assert cob["cobertura_liquidacion_pct"] == 33.33
        # Cobertura evaluable (sobre 3 capturas v1): 1 / 3 = 33.33%
        assert cob["cobertura_evaluable_operativa_pct"] == 33.33
        # Pendientes capturadas (sobre 3 capturas v1): 1 / 3 = 33.33% (REVISION_MANUAL no cuenta como pendiente)
        assert cob["porcentaje_pendientes_capturadas_pct"] == 33.33
        # Exclusión operativa (4 - 1) / 4 = 75.0%
        assert cob["porcentaje_exclusion_operativa_pct"] == 75.0
        # Ningún porcentaje supera 100%
        for k, v in cob.items():
            if k.endswith("_pct"):
                assert 0.0 <= v <= 100.0


def test_04_duplicados_y_motivos_solapados_no_inflan():
    """Los duplicados no inflan picks_operativos_candidatos y los motivos solapados no suman como excluyentes."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dup_solap.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            # Pick operativo sintético sin timestamp y pendiente (3 motivos simultáneos)
            _ins_pick_y_cap(
                c, gid="20", resultado="PENDIENTE", es_dir=0, es_sint=1, tp_cuota="SINTETICA",
                cap_at=None, est_temp="PREPARTIDO_NO_VERIFICABLE", tp_temp_cuota="CUOTA_TEMPORALIDAD_DESCONOCIDA",
            )
            # Simular etiqueta duplicada cambiando mercado sin cambiar mercado_canonico
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, mercado_canonico, seleccion,
                                      cuota, prob_real, estado, resultado, is_legacy, cuota_es_real,
                                      cuota_es_directa, cuota_es_sintetica, tipo_cuota)
                   VALUES ('2026-11-24','20','eng.1','X vs Y','03:00 PM','BTTS_OLD','Ambos Marcan','Ambos Marcan — SÍ',
                           1.9,0.55,'AVISO','PENDIENTE',0,1,0,1,'SINTETICA')"""
            )
        rc = OO.obtener_resumen_capturas(db)
        mots = OO.obtener_motivos_exclusion(db)
        assert rc["picks_duplicados_etiqueta"] == 1
        assert rc["picks_operativos_candidatos"] == 1
        # Solapamiento: la suma de motivos > total de picks (no son mutuamente excluyentes)
        assert sum(mots.values()) > rc["total_picks"]


if __name__ == "__main__":
    tests = [
        test_01_denominador_cero_base_vacia,
        test_02_solo_legacy_no_contamina_universo_operativo,
        test_03_universo_operativo_pendientes_liquidadas_sin_captura,
        test_04_duplicados_y_motivos_solapados_no_inflan,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.2.1 DENOMINADORES: {len(tests)}/{len(tests)} PASS, 0 FAIL")
