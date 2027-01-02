"""Tests de regresión Sprint C — Pre-cómputo silencioso delta y ranking real de pares de modelos IA."""
from __future__ import annotations

from pathlib import Path

import pytest

import historial as H
from app.repositories.agent_analysis_repository import AgentAnalysisRepository


def test_ranking_modelos_ia_ordena_por_roi_real_y_filtra_muestra_minima(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_sprintC.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)

    filas = [
        # Par ganador: 4G/1P (+2.40u -> +48% ROI)
        ("2026-12-20", "g1", "eng.1", "A vs B", "1X2", "A", 1.85, "seguro", "gemini:3-flash", "openrouter:550b", "CONSENSO_DOBLE_IA", "ALTA", "GANADA", 0.85),
        ("2026-12-21", "g2", "eng.1", "C vs D", "1X2", "C", 1.85, "seguro", "gemini:3-flash", "openrouter:550b", "CONSENSO_DOBLE_IA", "ALTA", "GANADA", 0.85),
        ("2026-12-22", "g3", "eng.1", "E vs F", "1X2", "E", 1.85, "seguro", "gemini:3-flash", "openrouter:550b", "CONSENSO_DOBLE_IA", "ALTA", "GANADA", 0.85),
        ("2026-12-23", "g4", "eng.1", "G vs H", "1X2", "G", 1.85, "seguro", "gemini:3-flash", "openrouter:550b", "CONSENSO_DOBLE_IA", "ALTA", "GANADA", 0.85),
        ("2026-12-24", "g5", "eng.1", "I vs J", "1X2", "I", 1.85, "seguro", "gemini:3-flash", "openrouter:550b", "CONSENSO_DOBLE_IA", "ALTA", "PERDIDA", -1.00),
        # Par perdedor: 1G/3P (-2.40u -> -60% ROI)
        ("2026-12-20", "g6", "fra.1", "K vs L", "1X2", "K", 1.60, "seguro", "modelo:flojo", "", "UNICO", "MEDIA", "GANADA", 0.60),
        ("2026-12-21", "g7", "fra.1", "M vs N", "1X2", "M", 1.60, "seguro", "modelo:flojo", "", "UNICO", "MEDIA", "PERDIDA", -1.00),
        ("2026-12-22", "g8", "fra.1", "O vs P", "1X2", "O", 1.60, "seguro", "modelo:flojo", "", "UNICO", "MEDIA", "PERDIDA", -1.00),
        ("2026-12-23", "g9", "fra.1", "Q vs R", "1X2", "Q", 1.60, "seguro", "modelo:flojo", "", "UNICO", "MEDIA", "PERDIDA", -1.00),
        # Muestra muy pequeña (n=1) -> debe omitirse cuando min_muestra=3
        ("2026-12-24", "g10", "por.1", "S vs T", "1X2", "S", 2.50, "seguro", "modelo:unico", "", "UNICO", "ALTA", "GANADA", 1.50),
    ]
    with H._conn() as c:
        c.executemany(
            """INSERT INTO agente_picks (
                   fecha, game_id, liga, partido, mercado, seleccion, cuota, perfil,
                   modelo_analista, modelo_auditor, consenso_estado, confianza, resultado, beneficio_u
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            filas,
        )

    ranking = AgentAnalysisRepository().obtener_ranking_modelos_ia(min_muestra=3)
    assert len(ranking) == 2
    assert ranking[0]["modelo_analista"] == "gemini:3-flash"
    assert ranking[0]["acierto_pct"] == 80.0
    assert ranking[0]["roi_pct"] == 48.0
    assert ranking[0]["doble_ia_pct"] == 100.0
    assert ranking[1]["modelo_analista"] == "modelo:flojo"
    assert ranking[1]["roi_pct"] < 0
