"""Guardrails normativos AGENTS.md para el frontend modular V4 (Fase 3)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FE_SRC = ROOT / "frontend" / "src"

_EMOJI_RE = re.compile(
    r"[\u23f1\u23f3\u2694\u2696\u2699\u26a0\u26a1\u26bd\u26d4\u2705\u2708\u2728\u2b50\U0001F300-\U0001FAFF]"
)


def _iter_fe_files(exts: tuple[str, ...]) -> list[Path]:
    return sorted(p for p in FE_SRC.rglob("*") if p.is_file() and p.suffix in exts)


def test_01_frontend_v4_cero_ai_slop_y_tokens_normativos() -> None:
    tokens = (FE_SRC / "styles" / "tokens.css").read_text(encoding="utf-8")
    for expected in (
        "--bg-base: #0A0E17",
        "--bg-surface: #111827",
        "--bg-elevated: #1A2332",
        "--bg-inset: #0D131F",
        "--border-subtle: #1F2A3C",
        "--border-strong: #2B3A54",
        "--text-primary: #E6EDF7",
        "--accent: #F5A623",
        "--radius: 8px",
        "General Sans",
        "Manrope",
        "JetBrains Mono",
    ):
        assert expected in tokens, f"Falta token obligatorio en tokens.css: {expected}"

    for css_file in _iter_fe_files((".css",)):
        txt = css_file.read_text(encoding="utf-8")
        assert "backdrop-filter" not in txt, f"backdrop-filter prohibido en {css_file.name}"
        assert "linear-gradient" not in txt, f"linear-gradient prohibido en {css_file.name}"
        assert "radial-gradient" not in txt, f"radial-gradient prohibido en {css_file.name}"
        assert "prefers-color-scheme" not in txt, f"prefers-color-scheme prohibido en {css_file.name}"
        assert re.search(r"font-family:[^;]*\b(Inter|Roboto|Arial|Helvetica)\b", txt) is None


def test_02_frontend_v4_seguridad_a11y_y_cero_antipatrones_ts() -> None:
    ts_files = _iter_fe_files((".ts", ".tsx"))
    assert len(ts_files) >= 20

    for path in ts_files:
        txt = path.read_text(encoding="utf-8")
        is_test = path.name.endswith(".test.ts") or path.name.endswith(".test.tsx")
        assert not _EMOJI_RE.search(txt), f"Emoji prohibido en {path.name}"
        if is_test:
            continue
        code_only = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", txt)
        assert re.search(r"\b(?:localStorage|sessionStorage)\b", code_only) is None, (
            f"localStorage/sessionStorage prohibido en {path.name} (§14)"
        )
        assert re.search(r"\bsetInterval\s*\(", code_only) is None, (
            f"setInterval manual prohibido en {path.name} (§17)"
        )
        assert re.search(r"\b(?:alert|confirm|prompt)\s*\(", code_only) is None, (
            f"alert/confirm prohibido en {path.name} (§6)"
        )
        assert "style={{" not in code_only, f"Estilo inline style={{{{ prohibido en {path.name}"
        assert re.search(r":\s*any\b|\bas\s+any\b", code_only) is None, (
            f"Tipo any prohibido en {path.name} (§9)"
        )
        assert re.search(r"<div\b[^>]*onClick=", code_only) is None or path.name == "Modal.tsx", (
            f"<div onClick> no semántico en {path.name} (§18)"
        )
