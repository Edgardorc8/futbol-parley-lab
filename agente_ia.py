"""Agente Analista IA V2 — LLMRouter Multi-Proveedor + Consejo de 2 Agentes (Analista + Auditor Escéptico).

Proveedores soportados (100% stdlib, cero dependencias externas):
- gemini     : Google AI Studio (GEMINI_API_KEY)
- groq       : Groq Cloud Free Tier (GROQ_API_KEY -> openai/gpt-oss-120b, qwen/qwen3.8-27b)
- openrouter : OpenRouter :free (OPENROUTER_API_KEY -> nvidia/nemotron-3-ultra-550b-a55b:free, etc.)
- ollama     : Ollama local (http://127.0.0.1:11434 -> qwen3:8b, qwen3:14b, phi4:14b, gemma4:12b)
- lmstudio   : LM Studio local / AMD Vulkan (http://127.0.0.1:1234/v1)

Guardrails inviolables:
- Consume exclusivamente hechos reales del motor (probabilidades calibradas, cuotas directas,
  árbitros, rachas, clima, xG, bajas/lesiones y post-mortem real de historial.db).
- JAMÁS inventa cuotas, partidos ni probabilidades: los modelos devuelven solo IDs del catálogo real
  y el backend reconstruye cuotas reales y garantiza 0 correlación en combinadas.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

CACHE_DIR = Path(__file__).parent / "cache"
CACHE_DIR.mkdir(exist_ok=True)

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
)

GROQ_MODELS = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
)

OPENROUTER_MODELS = (
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "openrouter/free",
)

OLLAMA_PREFERIDOS_ANALISTA = (
    "qwen3:14b",
    "qwen3:8b",
    "gemma4:12b",
    "gemma3:12b",
    "qwen2.5:14b",
    "qwen2.5:7b",
    "phi4:14b",
    "phi4",
)

OLLAMA_PREFERIDOS_AUDITOR = (
    "phi4:14b",
    "phi4",
    "qwen3:14b",
    "qwen3:8b",
    "gemma4:12b",
    "gemma3:12b",
    "qwen2.5:14b",
    "qwen2.5:7b",
)

PERFILES_AGENTE = {
    "seguro": "Prioriza MÁXIMA PROBABILIDAD DE ACIERTO (picks sólidos entre 62% y 85% con cuota jugable >= 1.22, evitando sorpresas y partidos trampa).",
    "equilibrado": "Balance óptimo entre probabilidad real alta (>= 55%) y valor positivo frente a la cuota del mercado.",
    "valor": "Busca los mejores bordes matemáticos (EV positivo) en cuotas medias y altas (>= 1.65) con respaldo táctico real.",
    "1x2": "Enfócate en mercados de Ganador Directo (1X2) y Apuesta Sin Empate con mayor respaldo estadístico.",
    "goles": "Enfócate en mercados de Goles (Más/Menos 1.5, Más/Menos 2.5 y Ambos Anotan), prefiriendo Más de 2.5 sobre líneas extremas.",
    "corners": "Enfócate en mercados de Córners (Más/Menos 8.5/9.5/10.5 y Córners 1X2) con respaldo ofensivo.",
}

MODOS_AGENTE = ("consenso", "auto", "local", "gemini", "groq", "openrouter", "ollama", "lmstudio")


def _leer_env(nombre: str, default: str = "") -> str:
    val = os.environ.get(nombre, "").strip()
    if val:
        return val
    env_p = Path(__file__).parent / ".env"
    if env_p.exists():
        try:
            for ln in env_p.read_text(encoding="utf-8").splitlines():
                s = ln.strip()
                if s.startswith(f"{nombre}="):
                    return s.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
    return default


def _gemini_key() -> str:
    return _leer_env("GEMINI_API_KEY")


def _groq_key() -> str:
    return _leer_env("GROQ_API_KEY")


def _openrouter_key() -> str:
    return _leer_env("OPENROUTER_API_KEY")


def _ollama_url() -> str:
    return _leer_env("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def _lmstudio_url() -> str:
    return _leer_env("LMSTUDIO_URL", "http://127.0.0.1:1234/v1").rstrip("/")


def _sanitizar(msg: object) -> str:
    s = str(msg or "")
    s = re.sub(r"(key=)[^&\s'\"]+", r"\1***", s, flags=re.IGNORECASE)
    s = re.sub(r"(Bearer\s+)[^\s'\"]+", r"\1***", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(gsk_|sk-or-|AIza|AQ\.)[A-Za-z0-9._-]{8,}", r"\1***", s)
    return s


def _extraer_json_limpio(txt: str) -> dict:
    """Limpia bloques <think>...</think> (ej. DeepSeek-R1/Qwen3) y fences ```json``` antes de parsear."""
    t = str(txt or "").strip()
    t = re.sub(r"<think>[\s\S]*?</think>", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(t)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # Fallback: extraer primer objeto JSON balanceado { ... }
    ini = t.find("{")
    fin = t.rfind("}")
    if ini != -1 and fin > ini:
        parsed = json.loads(t[ini:fin + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Respuesta no contiene un objeto JSON válido.")


def _sondear_ollama_modelos(timeout: float = 0.6) -> list[str]:
    try:
        req = urllib.request.Request(f"{_ollama_url()}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8", "ignore"))
        return [str(m.get("name") or "").strip() for m in (raw.get("models") or []) if m.get("name")]
    except Exception:
        return []


def _sondear_lmstudio_modelos(timeout: float = 0.6) -> list[str]:
    try:
        req = urllib.request.Request(f"{_lmstudio_url()}/models", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8", "ignore"))
        return [str(m.get("id") or "").strip() for m in (raw.get("data") or []) if m.get("id")]
    except Exception:
        return []


def _elegir_modelo_ollama(instalados: list[str], rol: str = "analista") -> str:
    env_m = _leer_env("OLLAMA_MODEL_AUDITOR" if rol == "auditor" else "OLLAMA_MODEL")
    if env_m:
        return env_m
    if not instalados:
        return "qwen3:8b"
    prefs = OLLAMA_PREFERIDOS_AUDITOR if rol == "auditor" else OLLAMA_PREFERIDOS_ANALISTA
    for pref in prefs:
        for inst in instalados:
            if inst.lower() == pref.lower() or inst.lower().startswith(pref.lower()):
                return inst
    return instalados[0]


def detectar_proveedores_disponibles(*, check_local: bool = True) -> dict:
    """Detecta qué cerebros (Nube Gratis y Locales) están listos sin bloquear la UI."""
    gem_ok = bool(_gemini_key())
    groq_ok = bool(_groq_key())
    or_ok = bool(_openrouter_key())
    ollama_mdls = _sondear_ollama_modelos() if check_local else []
    lms_mdls = _sondear_lmstudio_modelos() if check_local else []

    provs = {
        "gemini": {
            "disponible": gem_ok,
            "tipo": "nube_gratis",
            "etiqueta": "Gemini 3",
            "modelos": list(GEMINI_MODELS) if gem_ok else [],
        },
        "groq": {
            "disponible": groq_ok,
            "tipo": "nube_gratis",
            "etiqueta": "Groq (120B / Qwen 27B)",
            "modelos": list(GROQ_MODELS) if groq_ok else [],
        },
        "openrouter": {
            "disponible": or_ok,
            "tipo": "nube_gratis",
            "etiqueta": "OpenRouter Gratis",
            "modelos": list(OPENROUTER_MODELS) if or_ok else [],
        },
        "ollama": {
            "disponible": bool(ollama_mdls),
            "tipo": "local",
            "etiqueta": "Ollama Local",
            "modelos": ollama_mdls[:6],
        },
        "lmstudio": {
            "disponible": bool(lms_mdls),
            "tipo": "local",
            "etiqueta": "LM Studio Local",
            "modelos": lms_mdls[:6],
        },
    }
    activos = [k for k, v in provs.items() if v["disponible"]]
    return {
        "proveedores": provs,
        "activos": activos,
        "doble_proveedor_real": len(activos) >= 2,
        "local_disponible": bool(ollama_mdls or lms_mdls),
        "nube_disponible": bool(gem_ok or groq_ok or or_ok),
    }


def _llamar_gemini_json(
    prompt: str,
    *,
    api_key: str,
    temperatura: float = 0.22,
    modelos: tuple[str, ...] = GEMINI_MODELS,
    max_tokens: int = 8192,
) -> tuple[dict, str]:
    """Invoca Gemini con salida JSON estructurada y fallback automático entre modelos."""
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperatura,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
        },
    }).encode("utf-8")

    ultimo_err = "Sin respuesta del modelo"
    for mdl in modelos:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=16) as resp:
                raw = json.loads(resp.read().decode("utf-8", "ignore"))
            cands = raw.get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            txt = "".join(str(p.get("text") or "") for p in parts).strip()
            if not txt:
                ultimo_err = f"{mdl}: respuesta vacía"
                continue
            return _extraer_json_limpio(txt), f"gemini:{mdl}"
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "ignore")[:220]
            ultimo_err = f"{mdl} HTTP {e.code}: {_sanitizar(err_body)}"
            continue
        except Exception as e:
            ultimo_err = f"{mdl}: {_sanitizar(e)}"
            continue
    raise RuntimeError(f"Gemini no disponible: {ultimo_err}")


def _llamar_openai_compatible_json(
    prompt: str,
    *,
    base_url: str,
    api_key: str,
    modelos: tuple[str, ...] | list[str],
    etiqueta: str,
    temperatura: float = 0.22,
    timeout: int = 24,
    extra_headers: dict | None = None,
    usar_response_format: bool = True,
    max_tokens: int | None = None,
    extra_body: dict | None = None,
) -> tuple[dict, str]:
    """Cliente estándar OpenAI-compatible para Groq, OpenRouter y LM Studio."""
    hdrs = {
        "Content-Type": "application/json",
        "User-Agent": "FutbolParleyLab/4.0",
    }
    if api_key:
        hdrs["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        hdrs.update(extra_headers)

    ultimo_err = f"{etiqueta}: sin modelos disponibles"
    for mdl in modelos:
        payload: dict = {
            "model": mdl,
            "temperature": temperatura,
            "messages": [
                {"role": "system", "content": "Responde exclusivamente con un objeto JSON válido, sin texto adicional ni markdown."},
                {"role": "user", "content": prompt},
            ],
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra_body:
            payload.update(extra_body)
        if usar_response_format:
            payload["response_format"] = {"type": "json_object"}
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(f"{base_url.rstrip('/')}/chat/completions", data=body, headers=hdrs, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8", "ignore"))
            choices = raw.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            txt = str(msg.get("content") or "").strip()
            if not txt:
                ultimo_err = f"{mdl}: respuesta vacía"
                continue
            return _extraer_json_limpio(txt), f"{etiqueta}:{mdl}"
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "ignore")[:220]
            # Si el modelo no soporta response_format=json_object, reintentar 1 vez sin él
            if usar_response_format and e.code == 400 and "response_format" in err_body.lower():
                try:
                    payload.pop("response_format", None)
                    req2 = urllib.request.Request(f"{base_url.rstrip('/')}/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
                    with urllib.request.urlopen(req2, timeout=timeout) as resp2:
                        raw2 = json.loads(resp2.read().decode("utf-8", "ignore"))
                    txt2 = str((((raw2.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
                    if txt2:
                        return _extraer_json_limpio(txt2), f"{etiqueta}:{mdl}"
                except Exception:
                    pass
            ultimo_err = f"{mdl} HTTP {e.code}: {_sanitizar(err_body)}"
            continue
        except Exception as e:
            ultimo_err = f"{mdl}: {_sanitizar(e)}"
            continue
    raise RuntimeError(f"{etiqueta} no disponible: {ultimo_err}")


def _llamar_ollama_json(
    prompt: str,
    *,
    rol: str = "analista",
    temperatura: float = 0.20,
    schema: dict | None = None,
    timeout: int = 150,
) -> tuple[dict, str]:
    """Invoca Ollama local (/api/chat) con salida JSON o JSON Schema estricto."""
    instalados = _sondear_ollama_modelos(timeout=1.0)
    mdl = _elegir_modelo_ollama(instalados, rol=rol)
    payload: dict = {
        "model": mdl,
        "stream": False,
        "format": schema if schema is not None else "json",
        "options": {
            "temperature": temperatura,
            "num_ctx": 8192,
        },
        "messages": [
            {"role": "system", "content": "Eres un analista cuantitativo deportivo. Devuelve únicamente JSON válido en español."},
            {"role": "user", "content": prompt},
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{_ollama_url()}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8", "ignore"))
        txt = str((raw.get("message") or {}).get("content") or "").strip()
        if not txt:
            raise RuntimeError("Ollama devolvió respuesta vacía.")
        return _extraer_json_limpio(txt), f"ollama:{mdl}"
    except Exception as e:
        raise RuntimeError(f"Ollama local ({mdl}) no disponible: {_sanitizar(e)}")


def _llamar_proveedor_json(
    proveedor: str,
    prompt: str,
    *,
    rol: str = "analista",
    temperatura: float = 0.22,
    gemini_modelos: tuple[str, ...] | None = None,
) -> tuple[dict, str]:
    """Despacha a un proveedor concreto del LLMRouter."""
    p = proveedor.lower().strip()
    if p == "gemini":
        key = _gemini_key()
        if not key:
            raise RuntimeError("GEMINI_API_KEY no configurada.")
        return _llamar_gemini_json(
            prompt,
            api_key=key,
            temperatura=temperatura,
            modelos=gemini_modelos or GEMINI_MODELS,
        )
    if p == "groq":
        key = _groq_key()
        if not key:
            raise RuntimeError("GROQ_API_KEY no configurada.")
        env_m = _leer_env("GROQ_MODEL")
        mdls = (env_m,) + tuple(m for m in GROQ_MODELS if m != env_m) if env_m else GROQ_MODELS
        return _llamar_openai_compatible_json(
            prompt,
            base_url="https://api.groq.com/openai/v1",
            api_key=key,
            modelos=mdls,
            etiqueta="groq",
            temperatura=temperatura,
            timeout=40,
        )
    if p == "openrouter":
        key = _openrouter_key()
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY no configurada.")
        env_m = _leer_env("OPENROUTER_MODEL")
        mdls = (env_m,) + tuple(m for m in OPENROUTER_MODELS if m != env_m) if env_m else OPENROUTER_MODELS
        return _llamar_openai_compatible_json(
            prompt,
            base_url="https://openrouter.ai/api/v1",
            api_key=key,
            modelos=mdls,
            etiqueta="openrouter",
            temperatura=temperatura,
            timeout=28,
            extra_body={"reasoning": {"effort": "low"}},
            extra_headers={"HTTP-Referer": "http://127.0.0.1:8001", "X-Title": "Futbol Parley Lab"},
        )
    if p == "ollama":
        return _llamar_ollama_json(prompt, rol=rol, temperatura=temperatura)
    if p == "lmstudio":
        mdls = _sondear_lmstudio_modelos(timeout=1.0)
        env_m = _leer_env("LMSTUDIO_MODEL")
        if env_m:
            mdls = [env_m] + [m for m in mdls if m != env_m]
        if not mdls:
            raise RuntimeError("LM Studio no tiene un modelo cargado en http://127.0.0.1:1234/v1.")
        return _llamar_openai_compatible_json(
            prompt,
            base_url=_lmstudio_url(),
            api_key="lm-studio",
            modelos=mdls[:2],
            etiqueta="lmstudio",
            temperatura=temperatura,
            timeout=150,
            usar_response_format=False,
        )
    raise RuntimeError(f"Proveedor desconocido: {proveedor}")


def _resolver_cadenas_router(modo: str, estado_provs: dict) -> tuple[list[str], list[str]]:
    """Determina la cadena de proveedores para Analista y para Auditor Escéptico según modo y disponibilidad."""
    activos = [k for k, v in (estado_provs.get("proveedores") or {}).items() if v.get("disponible")]
    m = (modo or "consenso").lower().strip()
    if m in ("gemini", "groq", "openrouter", "ollama", "lmstudio"):
        return [m], []
    if m == "local":
        locales = [p for p in ("ollama", "lmstudio") if p in activos]
        if not locales:
            locales = ["ollama", "lmstudio"]
        return locales, locales
    # "auto" o "consenso": orden óptimo de analista
    orden_analista = [p for p in ("gemini", "groq", "openrouter", "ollama", "lmstudio") if p in activos]
    if not orden_analista:
        orden_analista = ["gemini", "groq", "openrouter", "ollama", "lmstudio"]
    if m == "auto":
        return orden_analista, []
    # "consenso": priorizar auditor de OTRO proveedor distinto al analista
    orden_auditor = [p for p in ("groq", "openrouter", "ollama", "lmstudio", "gemini") if p in activos]
    if not orden_auditor:
        orden_auditor = list(orden_analista)
    return orden_analista, orden_auditor


def _llamar_router_json(
    prompt: str,
    *,
    cadena: list[str],
    rol: str = "analista",
    temperatura: float = 0.22,
    gemini_modelos: tuple[str, ...] | None = None,
    on_progress=None,
) -> tuple[dict, str, str]:
    etq_prov = {
        "gemini": "Gemini 3",
        "groq": "Groq",
        "openrouter": "OpenRouter Gratis",
        "ollama": "Ollama Local",
        "lmstudio": "LM Studio Local",
    }
    errores: list[str] = []
    for prov in cadena:
        if callable(on_progress):
            try:
                paso_n = 3 if rol == "auditor" else 2
                pct_n = 72 if rol == "auditor" else 42
                lbl_rol = "Auditor Escéptico" if rol == "auditor" else "Agente Analista"
                on_progress(
                    paso_n,
                    f"{lbl_rol} consultando {etq_prov.get(prov, prov)}...",
                    f"Procesando mercados reales en {etq_prov.get(prov, prov)}",
                    pct_n,
                )
            except Exception:
                pass
        try:
            data, mdl_tag = _llamar_proveedor_json(
                prov,
                prompt,
                rol=rol,
                temperatura=temperatura,
                gemini_modelos=gemini_modelos if prov == "gemini" else None,
            )
            return data, mdl_tag, prov
        except Exception as e:
            errores.append(f"{prov}: {_sanitizar(e)}")
            continue
    raise RuntimeError("No se pudo completar el análisis con ningún proveedor IA (" + " | ".join(errores[:3]) + ")")


def _filtrar_por_perfil(mkt_name: str, perfil: str) -> bool:
    u = str(mkt_name or "").upper()
    if perfil == "1x2":
        return u in ("1X2", "APUESTA SIN EMPATE", "DOBLE OPORTUNIDAD")
    if perfil == "goles":
        return u.startswith("TOTAL ") or "AMBOS MARCAN" in u
    if perfil == "corners":
        return "CÓRNERS" in u or "CORNERS" in u
    return True


def _construir_dossier_jornada(
    centro: dict,
    hist_resumen: dict | None,
    *,
    liga: str = "TODAS",
    perfil: str = "seguro",
    bajas_por_partido: dict[str, dict] | None = None,
    agente_hist: dict | None = None,
) -> tuple[dict, dict[str, dict]]:
    """Prepara un paquete compacto de hechos reales + catálogo indexado (M1..Mn) para validación estricta."""
    cards = centro.get("partidos_cards") or []
    if liga and liga != "TODAS":
        cards = [c for c in cards if c.get("liga") == liga]

    bajas_map = bajas_por_partido or {}
    catalogo: dict[str, dict] = {}
    partidos_doc: list[dict] = []
    idx = 1

    for c in cards:
        mkts = [
            m for m in (c.get("mercados") or [])
            if m.get("cuota_ejecutable") is not None
            and float(m.get("cuota_ejecutable") or 0.0) >= 1.18
            and str(m.get("tipo_cuota") or "").upper() == "DIRECTA"
            and (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
        ]
        mkts_pref = [m for m in mkts if _filtrar_por_perfil(m.get("mercado"), perfil)]
        mkts_usar = mkts_pref if mkts_pref else mkts
        if not mkts_usar:
            continue

        def _familia_mkt(m_nom: str) -> str:
            u = str(m_nom or "").upper()
            if u == "1X2":
                return "1X2"
            if u in ("TOTAL OVER 2.5", "TOTAL UNDER 2.5"):
                return "OU25"
            if u.startswith("TOTAL "):
                return "GOLES_OTROS"
            if "AMBOS MARCAN" in u:
                return "BTTS"
            if "DOBLE" in u or "SIN EMPATE" in u:
                return "DO_DNB"
            if "CÓRNERS" in u or "CORNERS" in u:
                return "CORNERS"
            if "TARJETA" in u or "ROJA" in u:
                return "TARJETAS"
            return "HANDICAP"

        def _rank_opt(m: dict):
            return (
                0 if m.get("tiene_valor_real") else 1,
                -(float(m.get("probabilidad") or 0.0)),
                -(float(m.get("ev_real") or -9.0)),
            )

        por_fam: dict[str, list[dict]] = {}
        for m in mkts_usar:
            por_fam.setdefault(_familia_mkt(m.get("mercado")), []).append(m)
        mkts_ord: list[dict] = []
        vistos_m: set[tuple[str, str]] = set()
        for fam in ("1X2", "OU25", "DO_DNB", "BTTS", "CORNERS", "GOLES_OTROS", "HANDICAP", "TARJETAS"):
            if fam in por_fam:
                best_f = sorted(por_fam[fam], key=_rank_opt)[0]
                kf = (str(best_f.get("mercado")), str(best_f.get("seleccion")))
                if kf not in vistos_m:
                    vistos_m.add(kf)
                    mkts_ord.append(best_f)
        for m in sorted(mkts_usar, key=_rank_opt):
            if len(mkts_ord) >= 8:
                break
            km = (str(m.get("mercado")), str(m.get("seleccion")))
            if km not in vistos_m:
                vistos_m.add(km)
                mkts_ord.append(m)

        bzz = c.get("contexto_bzzoiro") or {}
        bzz_eid = bzz.get("bzzoiro_event_id")
        gid_s = str(c.get("game_id") or "")
        bajas_ev = bajas_map.get(gid_s) or {}

        opciones_doc = []
        for m in mkts_ord:
            mid = f"M{idx}"
            idx += 1
            catalogo[mid] = {
                "pick_id": mid,
                "game_id": c.get("game_id"),
                "liga": c.get("liga"),
                "liga_nombre": c.get("liga_nombre"),
                "partido": c.get("partido"),
                "hora": c.get("hora"),
                "home_nombre": (c.get("home") or {}).get("nombre", ""),
                "away_nombre": (c.get("away") or {}).get("nombre", ""),
                "partido_completo": f"{(c.get('home') or {}).get('nombre', '')} vs {(c.get('away') or {}).get('nombre', '')}".strip(" vs"),
                "odds_event_id": m.get("event_id_cuota") or bzz_eid,
                "mercado": m.get("mercado"),
                "seleccion": m.get("seleccion"),
                "linea": m.get("linea"),
                "probabilidad": round(float(m.get("probabilidad") or 0.0), 4),
                "cuota_ejecutable": round(float(m["cuota_ejecutable"]), 2),
                "ev_real": round(float(m.get("ev_real") or 0.0), 4),
                "coherencia": (m.get("coherencia") or {}).get("estado"),
                "tiene_valor_real": bool(m.get("tiene_valor_real") or m.get("autorizado_operativamente")),
            }
            opt_doc = {
                "id": mid,
                "mercado": m.get("mercado"),
                "seleccion": m.get("seleccion"),
                "prob_pct": round(float(m.get("probabilidad") or 0.0) * 100, 1),
                "cuota": round(float(m["cuota_ejecutable"]), 2),
                "ev_pct": round(float(m.get("ev_real") or 0.0) * 100, 1),
            }
            coh_est = (m.get("coherencia") or {}).get("estado")
            if coh_est and coh_est != "COHERENTE CON EL PARTIDO":
                opt_doc["coherencia"] = coh_est
            opciones_doc.append(opt_doc)

        ap = c.get("analisis_previo") or {}
        loc = ap.get("local") or {}
        vis = ap.get("visitante") or {}
        rt = c.get("resumen_tabla") or {}
        pf = c.get("perfil") or {}
        ca = c.get("contexto_ampliado") or {}
        arb = ca.get("arbitro") or {}
        sh_c = c.get("sh") or {}
        sa_c = c.get("sa") or {}
        rc_loc = loc.get("rendimiento_condicion") or {}
        rc_vis = vis.get("rendimiento_condicion") or {}
        w_bzz = bzz.get("weather") if isinstance(bzz.get("weather"), dict) else {}
        h2h_bzz = bzz.get("head_to_head") if isinstance(bzz.get("head_to_head"), dict) else {}
        item_p = {
            "partido": c.get("partido"),
            "equipos": f"{(c.get('home') or {}).get('nombre', '')} vs {(c.get('away') or {}).get('nombre', '')}",
            "liga": c.get("liga_nombre"),
            "hora": c.get("hora"),
            "pos_local": f"{sh_c['rank']}° ({sh_c.get('pts', 0)} pts)" if sh_c.get("rank") else None,
            "pos_visita": f"{sa_c['rank']}° ({sa_c.get('pts', 0)} pts)" if sa_c.get("rank") else None,
            "marcador_pred": rt.get("marcador_pred"),
            "goles_esp": pf.get("goles_esperados_totales"),
            "corners_esp": ca.get("corners_total"),
            "tarjetas_esp": ca.get("tarjetas_esperadas"),
            "arbitro": f"{arb.get('nombre')} ({arb.get('amarillas_pp')} am/p)" if arb.get("nombre") else None,
            "es_derbi": bool(bzz.get("is_local_derby")),
            "viaje_km": bzz.get("travel_distance_km"),
            "clima": f"{w_bzz.get('temperature_c')}C {w_bzz.get('description', '')}".strip() if w_bzz.get("temperature_c") is not None else None,
            "h2h": f"Loc {h2h_bzz.get('home_wins',0)} - Emp {h2h_bzz.get('draws',0)} - Vis {h2h_bzz.get('away_wins',0)}" if h2h_bzz.get("home_wins") is not None else None,
            "fatiga": pf.get("contexto_fatiga"),
            "racha_local": f"{loc.get('victorias', 0)}G-{loc.get('empates', 0)}E-{loc.get('derrotas', 0)}P ({loc.get('goles_anotados', 0)}:{loc.get('goles_recibidos', 0)})",
            "local_en_casa": f"{rc_loc.get('victorias',0)}G-{rc_loc.get('empates',0)}E-{rc_loc.get('derrotas',0)}P" if rc_loc.get("partidos") else None,
            "racha_visita": f"{vis.get('victorias', 0)}G-{vis.get('empates', 0)}E-{vis.get('derrotas', 0)}P ({vis.get('goles_anotados', 0)}:{vis.get('goles_recibidos', 0)})",
            "visita_fuera": f"{rc_vis.get('victorias',0)}G-{rc_vis.get('empates',0)}E-{rc_vis.get('derrotas',0)}P" if rc_vis.get("partidos") else None,
            "opciones": opciones_doc,
        }
        if bajas_ev:
            if bajas_ev.get("bajas_local"):
                item_p["bajas_local"] = bajas_ev["bajas_local"][:4]
            if bajas_ev.get("bajas_visita"):
                item_p["bajas_visita"] = bajas_ev["bajas_visita"][:4]
            if bajas_ev.get("alineaciones_confirmadas"):
                item_p["alineaciones_confirmadas"] = True
        # Compactar claves nulas/vacías para acelerar inferencia sin perder ningún dato real
        item_p = {k: v for k, v in item_p.items() if v not in (None, "", [])}
        partidos_doc.append(item_p)

    rend_hist = []
    for pm in (hist_resumen or {}).get("por_mercado") or []:
        tot_m = int(pm.get("ganadas") or 0) + int(pm.get("perdidas") or 0)
        if tot_m >= 5:
            rend_hist.append({
                "mercado": pm.get("mercado"),
                "acierto_pct": round(float(pm.get("acierto") or 0.0) * 100, 1),
                "muestra": tot_m,
            })

    post_mortem = None
    if isinstance(agente_hist, dict):
        gl = agente_hist.get("global") or {}
        if (gl.get("ganadas") or 0) + (gl.get("perdidas") or 0) >= 3:
            post_mortem = {
                "acierto_agente_pct": gl.get("acierto_pct"),
                "roi_agente_pct": gl.get("roi_pct"),
                "muestra_decidida": (gl.get("ganadas") or 0) + (gl.get("perdidas") or 0),
                "mejores_mercados": (agente_hist.get("por_mercado") or [])[:4],
                "ultimos_fallos": [
                    f"{f.get('partido')} · {f.get('mercado')} ({f.get('seleccion')}) @{f.get('cuota')} [{f.get('marcador')}]"
                    for f in (agente_hist.get("ultimos_fallos") or [])[:5]
                ],
            }

    dossier = {
        "fecha": centro.get("fecha"),
        "total_partidos": len(partidos_doc),
        "rendimiento_historico_sistema": rend_hist[:8],
        "partidos": partidos_doc,
    }
    if post_mortem:
        dossier["post_mortem_agente"] = post_mortem
    return dossier, catalogo


def _ejecutar_auditor_esceptico(
    *,
    dossier: dict,
    candidatos_auditar: list[dict],
    combinada_ia: dict | None,
    cadena_auditor: list[str],
    prov_analista: str,
    modelo_analista: str,
    on_progress=None,
) -> tuple[dict[str, dict], str, str]:
    """Paso 2 del Consejo de 2 Agentes: intenta refutar cada pick buscando trampas, sesgos y bajas."""
    if not candidatos_auditar or not cadena_auditor:
        return {}, "", "OMITIDO"

    # Priorizar un proveedor DISTINTO al del Analista para tener verdadero Doble Proveedor
    distintos = [p for p in cadena_auditor if p != prov_analista]
    cadena_eff = distintos + [p for p in cadena_auditor if p == prov_analista]
    doble_prov_esperado = bool(distintos)

    partidos_idx = {p.get("partido"): {k: v for k, v in p.items() if k != "opciones"} for p in (dossier.get("partidos") or [])}
    paquete_audit = {
        "fecha": dossier.get("fecha"),
        "post_mortem_agente": dossier.get("post_mortem_agente"),
        "rendimiento_historico_sistema": dossier.get("rendimiento_historico_sistema"),
        "picks_propuestos": [
            {
                "id": p["pick_id"],
                "partido": p["partido"],
                "mercado": p["mercado"],
                "seleccion": p["seleccion"],
                "prob_pct": round(float(p["probabilidad"]) * 100, 1),
                "cuota": p["cuota_ejecutable"],
                "ev_pct": round(float(p["ev_real"]) * 100, 1),
                "razon_analista": p.get("razon"),
                "contexto_partido": partidos_idx.get(p["partido"], {}),
            }
            for p in candidatos_auditar
        ],
        "combinada_propuesta": [pt["pick_id"] for pt in (combinada_ia.get("piernas") or [])] if combinada_ia else [],
    }

    prompt_aud = f"""Eres el AUDITOR ESCÉPTICO (Abogado del Diablo) de Fútbol Parley Lab.
Otro analista IA propuso estos picks para hoy. Tu ÚNICA misión es auditar con rigor frío cada pick y detectar trampas antes de arriesgar dinero.

CRITERIOS DE AUDITORÍA ESTRICTOS:
1. VETA ("VETADO") solo si detectas un peligro real claro: bajas clave no descontadas, cuota engañosa con EV muy negativo y baja probabilidad, contradicción fuerte con marcador proyectado/clima extremo/viaje largo, o mercado con muy mal rendimiento reciente en el post-mortem.
2. Marca "PRECAUCION" si el pick es jugable pero existe un factor de riesgo real (derbi, árbitro muy tarjetero, fatiga, partido muy parejo).
3. Marca "APROBADO" cuando los números, contexto, cuota y coherencia respaldan firmemente el pick (Consenso Doble IA).
4. Redacta SIEMPRE en español directo, máximo 1 frase corta por pick, sin jerga en inglés (usa "Más de"/"Menos de").

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "evaluaciones": [
    {{
      "id": "M1",
      "veredicto": "APROBADO",
      "nota": "Confirmación breve o riesgo concreto detectado en 1 frase."
    }}
  ],
  "veredicto_combinada": "Breve opinión de 1 frase sobre la solidez conjunta de la combinada."
}}

PAQUETE A AUDITAR:
{json.dumps(paquete_audit, ensure_ascii=False)}
"""
    # Si cae en el mismo proveedor Gemini, usar el modelo ligero/alterno para mantener independencia
    gem_alt = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite") if "3.5-flash" in modelo_analista else ("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

    raw_aud, mdl_aud, prov_aud = _llamar_router_json(
        prompt_aud,
        cadena=cadena_eff,
        rol="auditor",
        temperatura=0.10,
        gemini_modelos=gem_alt,
        on_progress=on_progress,
    )
    tipo_aud = "DOBLE_PROVEEDOR" if (prov_aud != prov_analista and doble_prov_esperado) else "DOBLE_PASE_ADVERSARIAL"
    veredictos: dict[str, dict] = {}
    for ev in raw_aud.get("evaluaciones") or []:
        if not isinstance(ev, dict):
            continue
        pid = str(ev.get("id") or "").strip().upper()
        verd = str(ev.get("veredicto") or "PRECAUCION").strip().upper()
        if verd not in ("APROBADO", "PRECAUCION", "VETADO"):
            verd = "PRECAUCION"
        veredictos[pid] = {
            "veredicto": verd,
            "nota": str(ev.get("nota") or "").strip(),
        }
    if raw_aud.get("veredicto_combinada"):
        veredictos["_COMBINADA"] = {"nota": str(raw_aud["veredicto_combinada"]).strip()}
    return veredictos, mdl_aud, tipo_aud


def generar_picks_agente(
    centro: dict,
    hist_resumen: dict | None = None,
    *,
    perfil: str = "seguro",
    instruccion: str = "",
    liga: str = "TODAS",
    modo: str = "consenso",
    refrescar: bool = False,
    ttl_seg: int = 900,
    bajas_por_partido: dict[str, dict] | None = None,
    agente_hist: dict | None = None,
    on_progress=None,
) -> dict:
    """Genera análisis y picks verificados con LLMRouter + Consejo de 2 Agentes + guardrail estricto."""
    t_ini = time.perf_counter()
    modo_norm = str(modo or _leer_env("AGENTE_MODO", "consenso")).lower().strip()
    if modo_norm not in MODOS_AGENTE:
        modo_norm = "consenso"

    estado_provs = detectar_proveedores_disponibles(check_local=(modo_norm in ("consenso", "auto", "local", "ollama", "lmstudio")))
    if modo_norm == "local" and not estado_provs["local_disponible"]:
        raise ValueError("No se detectó Ollama (puerto 11434) ni LM Studio (puerto 1234) activos en tu PC.")
    if not estado_provs["activos"]:
        raise ValueError("No hay ningún proveedor IA configurado (GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY u Ollama/LM Studio local).")

    perf_norm = perfil if perfil in PERFILES_AGENTE else "seguro"
    instr_limpia = str(instruccion or "").strip()[:300]
    dossier, catalogo = _construir_dossier_jornada(
        centro,
        hist_resumen,
        liga=liga,
        perfil=perf_norm,
        bajas_por_partido=bajas_por_partido,
        agente_hist=agente_hist,
    )

    if not catalogo:
        return {
            "ok": False,
            "motivo": "No hay partidos con cuotas directas disponibles para analizar en esta fecha o liga.",
            "selecciones": [],
            "combinada_ia": None,
            "pick_estrella": None,
            "alertas_trampa": [],
        }

    # Caché por fecha + liga + perfil + modo + instrucción + cantidad de opciones
    sig_raw = f"v2|{dossier['fecha']}|{liga}|{perf_norm}|{modo_norm}|{instr_limpia}|{len(catalogo)}"
    cache_id = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:16]
    cache_p = CACHE_DIR / f"agente_ia_{cache_id}.json"
    if not refrescar and cache_p.exists() and (time.time() - cache_p.stat().st_mtime) < ttl_seg:
        try:
            cached = json.loads(cache_p.read_text(encoding="utf-8"))
            cached["from_cache"] = True
            return cached
        except Exception:
            pass

    regla_perfil = PERFILES_AGENTE[perf_norm]
    peticion_extra = f"\nPETICIÓN ESPECÍFICA DEL USUARIO: {instr_limpia}" if instr_limpia else ""

    prompt = f"""Eres el Agente Analista Cuantitativo de Fútbol Parley Lab. Tu misión es elegir los picks con MAYOR PROBABILIDAD REAL DE ACIERTO y solidez usando EXCLUSIVAMENTE los datos reales adjuntos.

PERFIL ACTIVO ({perf_norm.upper()}): {regla_perfil}{peticion_extra}

REGLAS ESTRICTAS (OBLIGATORIAS):
1. SOLO puedes elegir opciones usando exactamente los IDs ("M1", "M2", ...) que aparecen en el JSON adjunto. NUNCA inventes partidos, mercados ni cuotas.
2. En "combinada_ia" elige 2 o 3 IDs de PARTIDOS DISTINTOS (nunca repitas el mismo partido en la combinada).
3. En "selecciones" devuelve entre 4 y 6 mejores picks de partidos distintos (si hay suficientes partidos).
4. En "alertas_trampa" señala 1 a 3 partidos riesgosos o trampas a evitar hoy (por bajas/lesiones, fatiga, partido muy parejo, clima extremo o cuota engañosa).
5. Redacta SIEMPRE en español natural, directo y sin jerga en inglés (usa "Más de" / "Menos de", nunca "Over"/"Under").
6. Ten en cuenta "rendimiento_historico_sistema", "post_mortem_agente" (si existe) y "bajas_local"/"bajas_visita" para evitar repetir fallos pasados y no apostar ciegamente a equipos diezmados.

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "resumen_jornada": "2 frases claras resumiendo cómo se presenta la jornada de hoy.",
  "pick_estrella": {{
    "id": "M1",
    "confianza": "ALTA",
    "razon": "Por qué es la jugada más sólida del día en 1-2 frases.",
    "riesgo": "Principal riesgo a vigilar en 1 frase corta."
  }},
  "combinada_ia": {{
    "titulo": "Nombre corto del planteamiento (ej. Triple Sólida Europea)",
    "ids": ["M1", "M8", "M15"],
    "razon": "Por qué estas patas se complementan bien en 1-2 frases."
  }},
  "selecciones": [
    {{
      "id": "M1",
      "confianza": "ALTA",
      "razon": "Justificación futbolística y estadística en 1-2 frases.",
      "riesgo": "Riesgo principal en 1 frase."
    }}
  ],
  "alertas_trampa": [
    {{
      "partido": "ABC vs XYZ",
      "motivo": "Por qué conviene evitarlo o ir con cautela hoy."
    }}
  ]
}}

DATOS REALES DE LA JORNADA:
{json.dumps(dossier, ensure_ascii=False)}
"""

    cadena_analista, cadena_auditor = _resolver_cadenas_router(modo_norm, estado_provs)
    raw_ia, modelo_usado, prov_analista = _llamar_router_json(
        prompt,
        cadena=cadena_analista,
        rol="analista",
        temperatura=0.22,
        on_progress=on_progress,
    )

    # GUARDRAIL ESTRICTO DEL BACKEND: reconstruir cada pick desde `catalogo` real (cero datos inventados)
    def _hidratar(item: dict | None) -> dict | None:
        if not isinstance(item, dict):
            return None
        pid = str(item.get("id") or "").strip().upper()
        base = catalogo.get(pid)
        if not base:
            return None
        conf = str(item.get("confianza") or "MEDIA").strip().upper()
        if conf not in ("ALTA", "MEDIA", "MODERADA"):
            conf = "MEDIA"
        return {
            **base,
            "confianza": conf,
            "razon": str(item.get("razon") or "").strip(),
            "riesgo": str(item.get("riesgo") or "").strip(),
            "auditoria_estado": "UNICO",
            "auditoria_nota": "",
        }

    pick_estrella = _hidratar(raw_ia.get("pick_estrella"))

    selecciones: list[dict] = []
    vistos_sel: set[str] = set()
    for it in raw_ia.get("selecciones") or []:
        h = _hidratar(it)
        if not h:
            continue
        k = f"{h['partido']}|{h['mercado']}|{h['seleccion']}"
        if k in vistos_sel:
            continue
        vistos_sel.add(k)
        selecciones.append(h)

    if not pick_estrella and selecciones:
        pick_estrella = dict(selecciones[0])

    # Hidratar combinada garantizando 0 correlación (máximo 1 pata por partido)
    comb_raw = raw_ia.get("combinada_ia") if isinstance(raw_ia.get("combinada_ia"), dict) else {}
    piernas_comb: list[dict] = []
    partidos_comb: set[str] = set()
    for pid_c in comb_raw.get("ids") or []:
        base_c = catalogo.get(str(pid_c or "").strip().upper())
        if not base_c or base_c["partido"] in partidos_comb:
            continue
        partidos_comb.add(base_c["partido"])
        piernas_comb.append(dict(base_c))
        if len(piernas_comb) >= 4:
            break

    combinada_ia = None
    if len(piernas_comb) >= 2:
        cuota_tot = 1.0
        prob_conj = 1.0
        for p_c in piernas_comb:
            cuota_tot *= float(p_c["cuota_ejecutable"])
            prob_conj *= float(p_c["probabilidad"])
        combinada_ia = {
            "titulo": str(comb_raw.get("titulo") or "Combinada Recomendada IA").strip(),
            "razon": str(comb_raw.get("razon") or "").strip(),
            "cuota_total": round(cuota_tot, 2),
            "probabilidad_conjunta": round(prob_conj, 4),
            "piernas": piernas_comb,
        }

    mapa_completo = {
        str(p.get("partido") or "").strip().upper(): str(p.get("equipos") or p.get("partido") or "").strip()
        for p in (dossier.get("partidos") or [])
    }
    alertas = []
    for al in (raw_ia.get("alertas_trampa") or [])[:4]:
        if isinstance(al, dict) and al.get("partido") and al.get("motivo"):
            p_al = str(al["partido"]).strip()
            alertas.append({
                "partido": p_al,
                "partido_completo": mapa_completo.get(p_al.upper(), p_al),
                "motivo": str(al["motivo"]).strip(),
            })

    # PASO 2: CONSEJO DE 2 AGENTES (AUDITOR ESCÉPTICO)
    modelo_auditor = ""
    tipo_auditoria = "DESACTIVADA"
    auditoria_resumen = None
    if modo_norm in ("consenso", "local") and cadena_auditor:
        # Unificar candidatos únicos a auditar
        unicos_aud: dict[str, dict] = {}
        if pick_estrella:
            unicos_aud[pick_estrella["pick_id"]] = pick_estrella
        for s in selecciones:
            unicos_aud.setdefault(s["pick_id"], s)
        for pt in (combinada_ia.get("piernas") or []) if combinada_ia else []:
            unicos_aud.setdefault(pt["pick_id"], pt)
        try:
            veredictos, modelo_auditor, tipo_auditoria = _ejecutar_auditor_esceptico(
                dossier=dossier,
                candidatos_auditar=list(unicos_aud.values()),
                combinada_ia=combinada_ia,
                cadena_auditor=cadena_auditor,
                prov_analista=prov_analista,
                modelo_analista=modelo_usado,
                on_progress=on_progress,
            )

            def _aplicar_aud(obj: dict | None):
                if not obj:
                    return
                ev = veredictos.get(obj["pick_id"])
                if not ev:
                    return
                v = ev["veredicto"]
                obj["auditoria_estado"] = "CONSENSO_DOBLE_IA" if v == "APROBADO" else v
                obj["auditoria_nota"] = ev.get("nota") or ""

            _aplicar_aud(pick_estrella)
            for s in selecciones:
                _aplicar_aud(s)

            # Si el Pick Estrella fue VETADO y existe un pick APROBADO por consenso, promoverlo
            if pick_estrella and pick_estrella.get("auditoria_estado") == "VETADO":
                aprobados = [s for s in selecciones if s.get("auditoria_estado") == "CONSENSO_DOBLE_IA"]
                if aprobados:
                    alertas.insert(0, {
                        "partido": pick_estrella["partido"],
                        "motivo": f"Vetado por Auditor IA ({pick_estrella['seleccion']}): {pick_estrella.get('auditoria_nota') or 'Riesgo elevado detectado.'}",
                    })
                    pick_estrella = dict(aprobados[0])

            # En combinada: aplicar auditoría y filtrar patas VETADAS si quedan >= 2 limpias
            if combinada_ia:
                for pt in combinada_ia["piernas"]:
                    _aplicar_aud(pt)
                limpias = [pt for pt in combinada_ia["piernas"] if pt.get("auditoria_estado") != "VETADO"]
                if len(limpias) < len(combinada_ia["piernas"]):
                    # Intentar completar con un pick aprobado de partido distinto
                    partidos_ya = {p["partido"] for p in limpias}
                    for s in selecciones:
                        if len(limpias) >= 3:
                            break
                        if s.get("auditoria_estado") == "CONSENSO_DOBLE_IA" and s["partido"] not in partidos_ya:
                            partidos_ya.add(s["partido"])
                            limpias.append(dict(s))
                if len(limpias) >= 2:
                    ct, pc = 1.0, 1.0
                    for pt in limpias:
                        ct *= float(pt["cuota_ejecutable"])
                        pc *= float(pt["probabilidad"])
                    combinada_ia["piernas"] = limpias
                    combinada_ia["cuota_total"] = round(ct, 2)
                    combinada_ia["probabilidad_conjunta"] = round(pc, 4)
                if veredictos.get("_COMBINADA"):
                    combinada_ia["auditoria_nota"] = veredictos["_COMBINADA"]["nota"]

            # Ordenar selecciones poniendo Consenso Doble IA arriba y Vetados al final
            orden_aud = {"CONSENSO_DOBLE_IA": 0, "PRECAUCION": 1, "UNICO": 2, "VETADO": 3}
            selecciones.sort(key=lambda x: (orden_aud.get(x.get("auditoria_estado"), 2), -(x.get("probabilidad") or 0.0)))

            n_apr = sum(1 for s in selecciones if s.get("auditoria_estado") == "CONSENSO_DOBLE_IA")
            n_pre = sum(1 for s in selecciones if s.get("auditoria_estado") == "PRECAUCION")
            n_vet = sum(1 for s in selecciones if s.get("auditoria_estado") == "VETADO")
            auditoria_resumen = {
                "activa": True,
                "tipo": tipo_auditoria,
                "modelo_analista": modelo_usado,
                "modelo_auditor": modelo_auditor,
                "aprobados": n_apr,
                "precaucion": n_pre,
                "vetados": n_vet,
            }
        except Exception as e_aud:
            auditoria_resumen = {
                "activa": False,
                "tipo": "FALLBACK_ANALISTA",
                "modelo_analista": modelo_usado,
                "modelo_auditor": "",
                "aviso": f"Auditor omitido temporalmente: {_sanitizar(e_aud)}",
            }

    if callable(on_progress):
        try:
            on_progress(4, "Validando cuotas directas y guardando picks...", "Guardrail matemático y sin correlación verificado", 95)
        except Exception:
            pass

    resultado = {
        "ok": True,
        "fecha": dossier["fecha"],
        "perfil": perf_norm,
        "modo": modo_norm,
        "instruccion": instr_limpia,
        "modelo_ia": modelo_usado,
        "modelo_auditor": modelo_auditor,
        "auditoria": auditoria_resumen,
        "duracion_seg": round(time.perf_counter() - t_ini, 1),
        "generado_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "from_cache": False,
        "resumen_jornada": str(raw_ia.get("resumen_jornada") or "").strip(),
        "pick_estrella": pick_estrella,
        "combinada_ia": combinada_ia,
        "selecciones": selecciones,
        "alertas_trampa": alertas[:5],
    }
    try:
        cache_p.write_text(json.dumps(resultado, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return resultado
