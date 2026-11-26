"""Suite de pruebas de Ingeniería de Software: Aislamiento NBA vs Fútbol y Estructura en Capas."""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import enriquecimiento_api as EA
import historial as H
import server as S
from infrastructure.db_guard import (
    BASE_DIR,
    DEPORTE_ID,
    PUERTO_CANONICO,
    SISTEMA_ID,
    verificar_aislamiento_entorno,
    verificar_identidad_bd,
)


def test_01_aislamiento_sys_path_y_rutas_ancladas():
    """Verifica que sys.path limpie nba-parley-lab y que todas las rutas estén ancladas a BASE_DIR."""
    sys.path.append(r"c:\Users\Usuario\Documents\nba-parley-lab")
    info = verificar_aislamiento_entorno()
    assert info["aislado"] is True
    assert info["sistema_id"] == "FUTBOL_PARLEY_LAB_V3"
    assert info["deporte"] == "futbol"
    assert info["puerto"] == 8001
    assert all("nba-parley-lab" not in str(p).lower().replace("\\", "/") for p in sys.path)

    # Todas las rutas críticas deben residir dentro de futbol-parley-lab (BASE_DIR)
    assert Path(H.DB).resolve().parent == BASE_DIR
    assert Path(H.BACKUPS).resolve().parent == BASE_DIR
    assert Path(EA.CACHE_DB).resolve().parent == BASE_DIR


def test_02_bloqueo_base_datos_nba_o_ajena():
    """Verifica que db_guard rechace abrir una BD ubicada en nba-parley-lab o con identidad NBA."""
    # 1. Bloqueo por ruta de NBA
    try:
        verificar_identidad_bd(r"c:\Users\Usuario\Documents\nba-parley-lab\historial.db")
        raise AssertionError("Debió bloquear ruta de nba-parley-lab")
    except RuntimeError as e:
        assert "NBA" in str(e)

    # 2. Bloqueo por firma de otro sistema en config_operativa
    with tempfile.TemporaryDirectory() as tmp:
        fake_db = Path(tmp) / "fake_nba.db"
        c = sqlite3.connect(str(fake_db))
        c.execute("CREATE TABLE config_operativa (clave TEXT PRIMARY KEY, valor TEXT NOT NULL, actualizado_at TEXT NOT NULL)")
        c.execute("INSERT INTO config_operativa VALUES ('sistema_id', 'NBA_PARLEY_LAB_V1', '2026-11-26')")
        c.commit()
        c.close()
        try:
            verificar_identidad_bd(fake_db)
            raise AssertionError("Debió bloquear BD con sistema_id NBA_PARLEY_LAB_V1")
        except RuntimeError as e:
            assert "incompatible" in str(e).lower()


def test_03_endpoint_health_y_capas_arquitectura():
    """Verifica GET /api/health y la existencia de las 4 capas de arquitectura."""
    client = TestClient(S.app)
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert d["sistema"] == SISTEMA_ID
    assert d["deporte"] == DEPORTE_ID
    assert d["puerto"] == PUERTO_CANONICO
    assert d["bd_identidad"]["verificada"] is True

    for pkg in ("api", "domain", "infrastructure", "audit"):
        assert (BASE_DIR / pkg / "__init__.py").exists(), f"Falta paquete de capa: {pkg}"


if __name__ == "__main__":
    tests = [
        test_01_aislamiento_sys_path_y_rutas_ancladas,
        test_02_bloqueo_base_datos_nba_o_ajena,
        test_03_endpoint_health_y_capas_arquitectura,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO ARQUITECTURA Y AISLAMIENTO: {len(tests)}/{len(tests)} PASS, 0 FAIL")
