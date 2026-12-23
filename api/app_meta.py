"""Metadatos y diagnóstico de salud HTTP de la capa API (Fútbol Parley Lab V3)."""
from __future__ import annotations

from pathlib import Path

import db_adapter as DBA
from infrastructure.db_guard import (
    BASE_DIR,
    DEPORTE_ID,
    PUERTO_CANONICO,
    SISTEMA_ID,
    verificar_aislamiento_entorno,
    verificar_identidad_bd,
)


def construir_estado_salud(db_path: Path | str) -> dict:
    ent = verificar_aislamiento_entorno()
    bd = verificar_identidad_bd(db_path)
    return {
        "ok": True,
        "sistema": SISTEMA_ID,
        "deporte": DEPORTE_ID,
        "puerto": PUERTO_CANONICO,
        "base_dir": str(BASE_DIR),
        "motor_bd": DBA.motor_actual(),
        "aislamiento_entorno": ent["aislado"],
        "bd_identidad": bd,
    }
