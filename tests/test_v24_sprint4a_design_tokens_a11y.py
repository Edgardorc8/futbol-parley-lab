"""Pruebas de cumplimiento normativo AGENTS.md (Sprint 4A — Tokens, Tipografía, Tabler Icons, Skeletons y A11y)."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "static" / "index.html"


def test_01_tokens_normativos_y_cero_ai_slop_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    # Tokens obligatorios de AGENTS.md §3.1
    for tok in (
        "--bg-base:",
        "#0A0E17",
        "--bg-surface:",
        "#111827",
        "--bg-elevated:",
        "#1A2332",
        "--bg-inset:",
        "#0D131F",
        "--border-subtle:",
        "#1F2A3C",
        "--border-strong:",
        "#2B3A54",
        "--text-primary:",
        "#E6EDF7",
        "--accent:",
        "#F5A623",
        "--focus-ring:",
        "--radius:         8px;",
    ):
        assert tok in html, f"Falta token obligatorio AGENTS.md en static/index.html: {tok}"

    # Tipografía AGENTS.md §3.2 (Manrope + JetBrains Mono, sin Inter/Roboto/Arial)
    assert "Manrope" in html and "JetBrains Mono" in html
    assert "display=swap" in html
    assert re.search(r"font-family:[^;]*\b(Inter|Roboto|Arial|Helvetica)\b", html) is None

    # Lista negra AI slop AGENTS.md §4
    assert "backdrop-filter" not in html
    assert "linear-gradient" not in html
    assert "radial-gradient" not in html
    assert "--purp" not in html
    assert "#a78bfa" not in html.lower()
    assert ":focus-visible" in html


def test_02_cero_emojis_y_tabler_icons_inline_con_a11y():
    html = HTML_PATH.read_text(encoding="utf-8")
    emoji_pat = re.compile(r"[\u23f1\u23f3\u2694\u2696\u2699\u26a0\u26a1\u26bd\u26d4\u2705\u2708\u2728\u2b50\U0001F300-\U0001FAFF]")
    hallados = emoji_pat.findall(html)
    assert not hallados, f"Quedan emojis prohibidos por AGENTS.md §4.6 en static/index.html: {set(hallados)}"

    # Helper Tabler Icons + skeletons accesibles
    assert "function ti(name" in html
    assert 'aria-hidden="true"' in html
    assert "function renderSkeleton(" in html
    assert 'role="status" aria-live="polite"' in html
    # Nunca envolver ti() dentro de esc(...)
    assert re.search(r"esc\([^)\n]*\bti\(", html) is None


def test_03_sintaxis_js_valida_con_node():
    html = HTML_PATH.read_text(encoding="utf-8")
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html)
    assert scripts
    with tempfile.TemporaryDirectory() as td:
        js_p = Path(td) / "sprint4a_check.js"
        js_p.write_text("\n".join(scripts), encoding="utf-8")
        r = subprocess.run(["node", "--check", str(js_p)], capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"Error de sintaxis JS en static/index.html:\n{r.stderr}"
