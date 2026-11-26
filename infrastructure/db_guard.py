"""Guardia de aislamiento físico y lógico para Fútbol Parley Lab V3 (Puerto 8001).

Garantiza que el backend de Fútbol nunca cargue módulos ni abra la base de datos de NBA Parley Lab (Puerto 8000).
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SISTEMA_ID = "FUTBOL_PARLEY_LAB_V3"
DEPORTE_ID = "futbol"
PUERTO_CANONICO = 8001
MODULOS_CRITICOS = ("motor", "fuentes", "historial", "main", "excel", "gestion_riesgo", "centro_pronosticos")


def verificar_aislamiento_entorno() -> dict:
    """Limpia rutas de nba-parley-lab de sys.path y valida que ningún módulo crítico provenga de NBA."""
    base_str = str(BASE_DIR)
    sys.path[:] = [
        p for p in sys.path
        if "nba-parley-lab" not in str(p).lower().replace("\\", "/")
    ]
    if not sys.path or Path(sys.path[0]).resolve() != BASE_DIR:
        if base_str in sys.path:
            sys.path.remove(base_str)
        sys.path.insert(0, base_str)

    contaminados = []
    for mod_name in MODULOS_CRITICOS:
        mod = sys.modules.get(mod_name)
        mod_file = getattr(mod, "__file__", None) if mod else None
        if mod_file and "nba-parley-lab" in str(mod_file).lower().replace("\\", "/"):
            contaminados.append(f"{mod_name} -> {mod_file}")
    if contaminados:
        raise RuntimeError(f"Violación de aislamiento NBA/Fútbol detectada en módulos: {', '.join(contaminados)}")

    return {
        "aislado": True,
        "base_dir": base_str,
        "sistema_id": SISTEMA_ID,
        "deporte": DEPORTE_ID,
        "puerto": PUERTO_CANONICO,
    }


def verificar_identidad_bd(db_path: Path | str) -> dict:
    """Verifica que el archivo SQLite pertenezca a Fútbol Parley Lab V3 y nunca a NBA Parley Lab."""
    p = Path(db_path).resolve()
    p_norm = str(p).lower().replace("\\", "/")
    if "nba-parley-lab" in p_norm:
        raise RuntimeError(f"Bloqueo de seguridad: intento de abrir base de datos de NBA desde Fútbol ({p}).")

    if not p.exists():
        return {"verificada": True, "sistema_id": SISTEMA_ID, "path": str(p), "estado": "NUEVA"}

    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        tablas = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "config_operativa" in tablas:
            row = c.execute("SELECT valor FROM config_operativa WHERE clave='sistema_id'").fetchone()
            if row and row["valor"] != SISTEMA_ID:
                raise RuntimeError(f"Identidad de BD incompatible: esperado {SISTEMA_ID}, encontrado {row['valor']}.")
            if not row:
                c.execute(
                    "INSERT OR IGNORE INTO config_operativa (clave, valor, actualizado_at) VALUES ('sistema_id', ?, datetime('now'))",
                    (SISTEMA_ID,),
                )
                c.commit()
        elif "picks" in tablas:
            # Si es una BD existente sin config_operativa (ej. NBA), verificar si contiene ligas/equipos de NBA
            muestra = [r[0] for r in c.execute("SELECT DISTINCT liga FROM picks LIMIT 10").fetchall() if r[0]]
            if any("nba" in str(x).lower() for x in muestra):
                raise RuntimeError(f"Bloqueo de seguridad: la BD {p} contiene registros de NBA ({muestra}).")
        return {"verificada": True, "sistema_id": SISTEMA_ID, "path": str(p), "estado": "EXISTENTE_OK"}
    finally:
        c.close()
