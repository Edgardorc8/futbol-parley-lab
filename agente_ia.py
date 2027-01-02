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

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

_DEFAULT_CACHE_DIR = Path(__file__).parent / "cache"
CACHE_DIR = _DEFAULT_CACHE_DIR
CACHE_DIR.mkdir(exist_ok=True)
MAX_PARTIDOS_POR_LOTE = 8
MAX_WORKERS_LOTES = 2
MAX_ALERTAS_TRAMPA = 24
MAX_AUDITOR_POR_LOTE = 20

# Circuit-breaker ligero por modelo (evita reintentar modelos con HTTP 404/429/503)
_MODEL_COOLDOWN_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}
_LLM_CONCURRENCY_SEM = threading.Semaphore(3)


def _modelo_en_cooldown(clave: str) -> bool:
    with _MODEL_COOLDOWN_LOCK:
        exp = _MODEL_COOLDOWN_UNTIL.get(clave, 0.0)
        return time.monotonic() < exp


def _marcar_modelo_cooldown(clave: str, segundos: float = 120.0) -> None:
    with _MODEL_COOLDOWN_LOCK:
        _MODEL_COOLDOWN_UNTIL[clave] = time.monotonic() + segundos


def _ordenar_modelos_activos(etiqueta: str, modelos: tuple[str, ...] | list[str]) -> list[str]:
    """Coloca primero los modelos fuera de cooldown; mantiene los enfriados al final como último recurso."""
    activos = [m for m in modelos if not _modelo_en_cooldown(f"{etiqueta}:{m}")]
    enfriados = [m for m in modelos if _modelo_en_cooldown(f"{etiqueta}:{m}")]
    return activos + enfriados

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.5-flash",
)

GROQ_MODELS = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
)

OPENROUTER_MODELS = (
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-31b-it:free",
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
    "seguro": "Prioriza MÁXIMA SOLIDEZ DE ACIERTO evitando pagar margen excesivo: prefiere banda saludable @1.35-@1.80 con probabilidad >= 60%, evitando cuotas @1.18-@1.29 salvo probabilidad >= 84% y evitando partidos trampa.",
    "equilibrado": "Balance óptimo entre probabilidad real alta (>= 55%) y valor positivo frente a la cuota del mercado.",
    "valor": "Busca los mejores bordes matemáticos (EV positivo) en cuotas medias y altas (>= 1.65) con respaldo táctico real.",
    "1x2": "Enfócate en mercados de Ganador Directo (1X2) y Apuesta Sin Empate con mayor respaldo estadístico.",
    "goles": "Enfócate en mercados de Goles (Más/Menos 1.5, Más/Menos 2.5 y Ambos Anotan), prefiriendo Más de 2.5 sobre líneas extremas.",
    "corners": "Enfócate en mercados de Córners (Más/Menos 8.5/9.5/10.5 y Córners 1X2) con respaldo ofensivo.",
    "tarjetas": "Enfócate en mercados y proyecciones de Tarjetas (Más/Menos 3.5, 4.5, 5.5 y Tarjeta Roja) usando el perfil disciplinario de ambos equipos, faltas, árbitro real y derbis.",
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
    for mdl in _ordenar_modelos_activos("gemini", modelos):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with _LLM_CONCURRENCY_SEM, urllib.request.urlopen(req, timeout=12) as resp:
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
            if e.code == 429 and "perday" not in err_body.lower():
                # Breve backoff ante pico de RPM antes de enfriar este modelo
                time.sleep(1.5)
                try:
                    with _LLM_CONCURRENCY_SEM, urllib.request.urlopen(req, timeout=12) as resp_r:
                        raw_r = json.loads(resp_r.read().decode("utf-8", "ignore"))
                    cands_r = raw_r.get("candidates") or []
                    parts_r = ((cands_r[0].get("content") or {}).get("parts") or []) if cands_r else []
                    txt_r = "".join(str(p.get("text") or "") for p in parts_r).strip()
                    if txt_r:
                        return _extraer_json_limpio(txt_r), f"gemini:{mdl}"
                except Exception:
                    pass
                _marcar_modelo_cooldown(f"gemini:{mdl}", 25.0)
            elif e.code in (404, 429, 503):
                _marcar_modelo_cooldown(f"gemini:{mdl}", 180.0 if e.code == 404 else 120.0)
            ultimo_err = f"{mdl} HTTP {e.code}: {_sanitizar(err_body)}"
            continue
        except Exception as e:
            if "timed out" in str(e).lower():
                _marcar_modelo_cooldown(f"gemini:{mdl}", 45.0)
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
    for mdl in _ordenar_modelos_activos(etiqueta, modelos):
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
            with _LLM_CONCURRENCY_SEM, urllib.request.urlopen(req, timeout=timeout) as resp:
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
            if e.code in (404, 429, 503):
                _marcar_modelo_cooldown(f"{etiqueta}:{mdl}", 180.0 if e.code == 404 else 120.0)
            # Si el modelo no soporta response_format=json_object, reintentar 1 vez sin él
            if usar_response_format and e.code == 400 and "response_format" in err_body.lower():
                try:
                    payload.pop("response_format", None)
                    req2 = urllib.request.Request(f"{base_url.rstrip('/')}/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
                    with _LLM_CONCURRENCY_SEM, urllib.request.urlopen(req2, timeout=timeout) as resp2:
                        raw2 = json.loads(resp2.read().decode("utf-8", "ignore"))
                    txt2 = str((((raw2.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
                    if txt2:
                        return _extraer_json_limpio(txt2), f"{etiqueta}:{mdl}"
                except Exception:
                    pass
            ultimo_err = f"{mdl} HTTP {e.code}: {_sanitizar(err_body)}"
            continue
        except Exception as e:
            if "timed out" in str(e).lower():
                _marcar_modelo_cooldown(f"{etiqueta}:{mdl}", 45.0)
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
            modelos=mdls[:3],
            etiqueta="openrouter",
            temperatura=temperatura,
            timeout=16,
            max_tokens=2048,
            extra_body={"reasoning": {"enabled": False}},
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
                etapa_limpia = (
                    "Segunda verificación de riesgos y trampas..."
                    if rol == "auditor"
                    else "Analizando todos los partidos de la jornada..."
                )
                det_limpio = (
                    "Revisando bajas, clima, árbitros y consistencia de cada pick"
                    if rol == "auditor"
                    else "Cruzando estadísticas, rachas, cuotas directas y bajas"
                )
                on_progress(paso_n, etapa_limpia, det_limpio, pct_n)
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
    if perfil == "tarjetas":
        return "TARJETA" in u or "ROJA" in u
    return True


def _construir_dossier_jornada(
    centro: dict,
    hist_resumen: dict | None,
    *,
    liga: str = "TODAS",
    perfil: str = "seguro",
    bajas_por_partido: dict[str, dict] | None = None,
    agente_hist: dict | None = None,
    memoria_sistema: dict | None = None,
    game_ids_permitidos: set[str] | None = None,
) -> tuple[dict, dict[str, dict]]:
    """Prepara un paquete compacto de hechos reales + memoria histórica V9 + catálogo indexado (M1..Mn)."""
    import fuentes as F
    ahora_utc = F._ahora_utc()
    cards = centro.get("partidos_cards") or []
    # Plan V12: excluir partidos ya finalizados o congelados (<= 30 min antes del inicio) para jamás re-analizarlos ni cambiar predicciones
    cards_pre = []
    for c in cards:
        if c.get("completado") or c.get("congelado_prepartido"):
            continue
        ini_iso = c.get("inicio_iso")
        if ini_iso:
            _, locked = F.calcular_ttl_adaptativo_cuotas(ini_iso, ahora_utc, completado=False)
            if locked:
                continue
        cards_pre.append(c)
    cards = cards_pre
    if liga and liga != "TODAS":
        cards = [c for c in cards if c.get("liga") == liga]
    if game_ids_permitidos is not None:
        gids_ok = {str(g).strip() for g in game_ids_permitidos if str(g).strip()}
        cards = [c for c in cards if str(c.get("game_id") or "").strip() in gids_ok]

    bajas_map = bajas_por_partido or {}
    mem_v9 = memoria_sistema if isinstance(memoria_sistema, dict) else {}
    por_eq_mem = mem_v9.get("por_equipo") or {}
    try:
        from app.services.calibration_service import CalibrationService

        cal_map_bd = CalibrationService().obtener_mapa_calibracion()
    except Exception:
        cal_map_bd = {}
    pend_hoy_map: dict[str, list[str]] = {}
    for ph in ((mem_v9.get("apuestas_aceptadas") or {}).get("apuestas_pendientes_hoy") or []):
        pk_ph = str(ph.get("partido") or "").strip().upper()
        if pk_ph:
            pend_hoy_map.setdefault(pk_ph, []).append(f"{ph.get('mercado')}: {ph.get('seleccion')}")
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

        import centro_pronosticos as CP

        def _familia_mkt(m_nom: str) -> str:
            return CP.tipo_apuesta_bucket(m_nom)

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
        # V8: Poner el Pick Oficial del Motor SIEMPRE como primera opción del partido si está disponible
        pd_c = c.get("pick_duro") if isinstance(c.get("pick_duro"), dict) else {}
        if pd_c.get("disponible"):
            m_pd = next(
                (m for m in mkts_usar if m.get("mercado") == pd_c.get("mercado") and m.get("seleccion") == pd_c.get("seleccion")),
                None,
            )
            if m_pd is not None:
                k_pd = (str(m_pd.get("mercado")), str(m_pd.get("seleccion")))
                vistos_m.add(k_pd)
                mkts_ord.append(m_pd)
        # Incluir la mejor opción real de CADA tipo de apuesta disponible (8 familias)
        for fam in ("1X2", "OU25", "DO_SE", "BTTS", "CORNERS", "GOLES_OTROS", "HANDICAP", "TARJETAS"):
            if fam in por_fam:
                best_f = sorted(por_fam[fam], key=_rank_opt)[0]
                kf = (str(best_f.get("mercado")), str(best_f.get("seleccion")))
                if kf not in vistos_m:
                    vistos_m.add(kf)
                    mkts_ord.append(best_f)
        for m in sorted(mkts_usar, key=_rank_opt):
            if len(mkts_ord) >= 10:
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
        pick_oficial_id = None
        for m in mkts_ord:
            mid = f"M{idx}"
            idx += 1
            es_of_motor = bool(
                pd_c.get("disponible")
                and m.get("mercado") == pd_c.get("mercado")
                and m.get("seleccion") == pd_c.get("seleccion")
            )
            if es_of_motor:
                pick_oficial_id = mid
            bucket_m = CP.tipo_apuesta_bucket(m.get("mercado"))
            prob_mod_f = round(float(m.get("probabilidad") or 0.0), 4)
            cuo_ej_f = round(float(m["cuota_ejecutable"]), 2)
            prob_nv_raw = m.get("prob_novig") if m.get("prob_novig") is not None else m.get("prob_mercado_novig")
            if prob_nv_raw is not None and 0.0 < float(prob_nv_raw) < 1.0:
                prob_nv_f = round(float(prob_nv_raw), 4)
            elif cuo_ej_f > 1.0:
                # Aproximación conservadora de probabilidad de mercado sin margen (~4% overround típico)
                prob_nv_f = round(min(0.95, (1.0 / cuo_ej_f) * 0.96), 4)
            else:
                prob_nv_f = None
            gap_mkt_pp = (
                round((prob_mod_f - prob_nv_f) * 100.0, 1)
                if prob_nv_f is not None
                else None
            )
            alerta_sobreconf = bool(gap_mkt_pp is not None and gap_mkt_pp > 15.0)
            mkt_str_c = str(m.get("mercado_canonico") or m.get("mercado") or "").strip()
            lg_str_c = str(c.get("liga") or "GLOBAL").strip().lower()
            cal_ent = cal_map_bd.get((mkt_str_c, lg_str_c)) or cal_map_bd.get((mkt_str_c, "GLOBAL")) or {}
            estado_cal_m = str(
                m.get("estado_calibracion")
                or m.get("estado_acierto_mercado")
                or cal_ent.get("estado_calibracion")
                or "NEUTRO"
            ).strip().upper()
            st_mv = m.get("steam_move")
            mov_cuota_txt = ""
            if isinstance(st_mv, dict) and st_mv.get("estado_steam") in ("STEAM_A_FAVOR", "CONTRA_STEAM"):
                etq_st = "SHARP" if st_mv["estado_steam"] == "STEAM_A_FAVOR" else "CONTRA"
                mov_cuota_txt = (
                    f"@{float(st_mv['cuota_apertura']):.2f}->@{float(st_mv['cuota_actual']):.2f} "
                    f"({float(st_mv['delta_prob_pp']):+.1f}pp {etq_st})"
                )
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
                "tipo_apuesta": bucket_m,
                "seleccion": m.get("seleccion"),
                "linea": m.get("linea"),
                "probabilidad": prob_mod_f,
                "prob_mercado_novig": prob_nv_f,
                "gap_vs_mercado_pp": gap_mkt_pp,
                "alerta_sobreconfianza": alerta_sobreconf,
                "estado_calibracion": estado_cal_m,
                "mov_cuota": mov_cuota_txt,
                "cuota_ejecutable": cuo_ej_f,
                "ev_real": round(float(m.get("ev_real") or 0.0), 4),
                "score_pick_duro": round(float(pd_c.get("score_pick_duro") or 0.0), 4) if es_of_motor else 0.0,
                "coherencia": (m.get("coherencia") or {}).get("estado"),
                "tiene_valor_real": bool(m.get("tiene_valor_real") or m.get("autorizado_operativamente")),
                "es_pick_oficial_motor": es_of_motor,
            }
            opt_doc = {
                "id": mid,
                "tipo": bucket_m,
                "mercado": m.get("mercado"),
                "seleccion": m.get("seleccion"),
                "prob_pct": round(prob_mod_f * 100, 1),
                "cuota": cuo_ej_f,
                "ev_pct": round(float(m.get("ev_real") or 0.0) * 100, 1),
            }
            if prob_nv_f is not None:
                opt_doc["prob_mercado_novig_pct"] = round(prob_nv_f * 100, 1)
                opt_doc["gap_vs_mercado_pp"] = gap_mkt_pp
            if alerta_sobreconf:
                opt_doc["alerta_sobreconfianza"] = True
            if estado_cal_m and estado_cal_m != "NEUTRO":
                opt_doc["estado_calibracion"] = estado_cal_m
            if es_of_motor:
                opt_doc["pick_motor"] = True
            if isinstance(st_mv, dict):
                if mov_cuota_txt:
                    opt_doc["mov_cuota"] = mov_cuota_txt
                n_bm = int(st_mv.get("num_bookmakers") or 0)
                c_pin = st_mv.get("cuota_pinnacle")
                p_diff = st_mv.get("pinnacle_vs_mercado_pp")
                if c_pin or n_bm >= 2:
                    partes_cm: list[str] = []
                    if n_bm >= 2:
                        partes_cm.append(f"{n_bm} casas")
                    if c_pin:
                        pin_txt = f"Pinnacle @{float(c_pin):.2f}"
                        if p_diff is not None and abs(float(p_diff)) >= 1.0:
                            pin_txt += f" ({float(p_diff):+.1f}pp)"
                        partes_cm.append(pin_txt)
                    if partes_cm:
                        opt_doc["consenso_mercado"] = " · ".join(partes_cm)
            coh_est = (m.get("coherencia") or {}).get("estado")
            if coh_est and coh_est != "COHERENTE":
                opt_doc["coherencia"] = coh_est
            opciones_doc.append(opt_doc)

        ap = c.get("analisis_previo") or {}
        loc = ap.get("local") or {}
        vis = ap.get("visitante") or {}
        rt = c.get("resumen_tabla") or {}
        pf = c.get("perfil") or {}
        ca = c.get("contexto_ampliado") or {}
        arb = ca.get("arbitro") or {}
        hd_c = ca.get("home_discipline") if isinstance(ca.get("home_discipline"), dict) else {}
        ad_c = ca.get("away_discipline") if isinstance(ca.get("away_discipline"), dict) else {}
        proys_t_c = c.get("proyecciones_tarjetas") or []
        mejor_t_c = proys_t_c[0] if proys_t_c else None
        sh_c = c.get("sh") or {}
        sa_c = c.get("sa") or {}
        rc_loc = loc.get("rendimiento_condicion") or {}
        rc_vis = vis.get("rendimiento_condicion") or {}
        w_bzz = bzz.get("weather") if isinstance(bzz.get("weather"), dict) else {}
        h2h_bzz = bzz.get("head_to_head") if isinstance(bzz.get("head_to_head"), dict) else {}
        item_p = {
            "game_id": gid_s,
            "partido": c.get("partido"),
            "equipos": f"{(c.get('home') or {}).get('nombre', '')} vs {(c.get('away') or {}).get('nombre', '')}",
            "liga": c.get("liga_nombre"),
            "hora": c.get("hora"),
            "pick_oficial_motor_id": pick_oficial_id,
            "pos_local": f"{sh_c['rank']}° ({sh_c.get('pts', 0)} pts)" if sh_c.get("rank") else None,
            "pos_visita": f"{sa_c['rank']}° ({sa_c.get('pts', 0)} pts)" if sa_c.get("rank") else None,
            "marcador_pred": rt.get("marcador_pred"),
            "goles_esp": pf.get("goles_esperados_totales"),
            "corners_esp": ca.get("corners_total"),
            "tarjetas_esp": ca.get("tarjetas_esperadas"),
            "tarjetas_modelo": {
                "esperadas": ca.get("tarjetas_esperadas"),
                "local": ca.get("tarjetas_local"),
                "visita": ca.get("tarjetas_visita"),
                "p_o35_pct": round(float(ca.get("p_tarjetas_o35") or 0.0) * 100, 1),
                "p_o45_pct": round(float(ca.get("p_tarjetas_o45") or 0.0) * 100, 1),
                "p_o55_pct": round(float(ca.get("p_tarjetas_o55") or 0.0) * 100, 1),
                "p_roja_pct": round(float(ca.get("p_roja_si") or 0.0) * 100, 1),
                "disc_local": f"{hd_c.get('tarjetas_pp')} tarj/p ({hd_c.get('faltas_pp')} faltas/p)" if hd_c.get("tarjetas_pp") is not None else None,
                "disc_visita": f"{ad_c.get('tarjetas_pp')} tarj/p ({ad_c.get('faltas_pp')} faltas/p)" if ad_c.get("tarjetas_pp") is not None else None,
                "mejor_linea": f"{mejor_t_c.get('seleccion')} ({round(float(mejor_t_c.get('probabilidad') or 0)*100,1)}%)" if mejor_t_c else None,
            },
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

        # Fase 3: Inyectar telemetría real histórica (xG, remates a puerta, grandes ocasiones, posesión, córners, tarjetas)
        def _compact_stats_real(st_r: dict | None) -> dict | None:
            if not isinstance(st_r, dict) or int(st_r.get("n_partidos") or 0) < 2:
                return None
            out_r = {"n": int(st_r["n_partidos"])}
            for k_src, k_dst in (
                ("xg_favor_pp", "xg_f"),
                ("xg_contra_pp", "xg_c"),
                ("diff_goles_vs_xg", "goles_vs_xg"),
                ("remates_pp", "rem_p"),
                ("remates_puerta_pp", "sot_p"),
                ("grandes_ocasiones_pp", "go_p"),
                ("posesion_pct", "pos_pct"),
                ("corners_favor_pp", "cor_f"),
                ("corners_contra_pp", "cor_c"),
                ("tarjetas_pp", "tarj_p"),
                ("rojas_pp", "rojas_p"),
                ("faltas_pp", "faltas_p"),
            ):
                if st_r.get(k_src) is not None:
                    out_r[k_dst] = st_r[k_src]
            return out_r if len(out_r) > 1 else None

        sr_loc = _compact_stats_real(c.get("stats_reales_local"))
        sr_vis = _compact_stats_real(c.get("stats_reales_visita"))
        if sr_loc:
            item_p["stats_reales_local"] = sr_loc
        if sr_vis:
            item_p["stats_reales_visita"] = sr_vis

        # Memoria histórica V9 por equipo (solo si el equipo tiene >= 4 registros decididos en el sistema)
        def _fmt_mem_eq(nom_eq: str) -> str | None:
            st_e = por_eq_mem.get(str(nom_eq or "").strip().lower())
            if not st_e or int(st_e.get("n") or 0) < 4:
                return None
            txt = f"{st_e['ganadas']}G-{st_e['perdidas']}P ({round(float(st_e['acierto'])*100)}%, {st_e['perfil']})"
            if st_e.get("peor_mercado"):
                txt += f" · débil: {st_e['peor_mercado']}"
            elif st_e.get("mejor_mercado"):
                txt += f" · fuerte: {st_e['mejor_mercado']}"
            return txt

        hl_mem = _fmt_mem_eq((c.get("home") or {}).get("nombre") or "")
        ha_mem = _fmt_mem_eq((c.get("away") or {}).get("nombre") or "")
        if hl_mem:
            item_p["hist_local_sistema"] = hl_mem
        if ha_mem:
            item_p["hist_visita_sistema"] = ha_mem
        ya_pend = pend_hoy_map.get(str(c.get("partido") or "").strip().upper())
        if ya_pend:
            item_p["apuesta_pendiente_usuario"] = ya_pend[:2]

        # Compactar claves nulas/vacías para acelerar inferencia sin perder ningún dato real
        item_p = {k: v for k, v in item_p.items() if v not in (None, "", [])}
        partidos_doc.append(item_p)

    rend_hist = []
    por_mkt_mem = mem_v9.get("por_mercado_global") or {}
    if por_mkt_mem:
        for mk_k, st_m in sorted(por_mkt_mem.items(), key=lambda kv: (-int(kv[1].get("n") or 0), -float(kv[1].get("acierto") or 0.0))):
            tot_m = int(st_m.get("n") or 0)
            if tot_m < 8:
                continue
            row_h = {
                "mercado": mk_k,
                "acierto_pct": round(float(st_m.get("acierto") or 0.0) * 100, 1),
                "estado_acierto": st_m.get("estado_acierto") or "NEUTRO",
                "muestra": tot_m,
            }
            if st_m.get("roi_pct") is not None:
                row_h["roi_pct"] = st_m["roi_pct"]
            if st_m.get("beneficio_u") is not None:
                row_h["beneficio_u"] = st_m["beneficio_u"]
            rend_hist.append(row_h)
    else:
        for pm in (hist_resumen or {}).get("por_mercado") or []:
            tot_m = int(pm.get("ganadas") or 0) + int(pm.get("perdidas") or 0)
            if tot_m >= 5:
                rend_hist.append({
                    "mercado": pm.get("mercado"),
                    "acierto_pct": round(float(pm.get("acierto") or 0.0) * 100, 1),
                    "muestra": tot_m,
                })

    # Memoria V9/V11: Liga x Mercado + CLV + ROI + estado_acierto filtrada a las ligas del dossier
    ligas_en_dossier = {str(c.get("liga") or "").strip().lower() for c in cards if c.get("liga")}
    rend_liga_mkt = []
    for _, lm in (mem_v9.get("por_liga_mercado") or {}).items():
        if ligas_en_dossier and str(lm.get("liga") or "").lower() not in ligas_en_dossier:
            continue
        if int(lm.get("n") or 0) < 5:
            continue
        row_lm = {
            "liga": lm.get("liga"),
            "mercado": lm.get("mercado"),
            "acierto_pct": round(float(lm.get("acierto_suavizado") or lm.get("acierto") or 0.0) * 100, 1),
            "estado_acierto": lm.get("estado_acierto") or "NEUTRO",
            "muestra": lm.get("n"),
        }
        if lm.get("roi_pct") is not None:
            row_lm["roi_pct"] = lm["roi_pct"]
        if lm.get("clv_pct") is not None:
            row_lm["clv_pct"] = lm["clv_pct"]
        rend_liga_mkt.append(row_lm)
    rend_liga_mkt.sort(key=lambda x: (-int(x["muestra"]), -float(x["acierto_pct"])))

    # Memoria V9: Calibración por rango de cuota
    cal_cuotas_doc = {}
    for bk, st_c in (mem_v9.get("calibracion_cuotas") or {}).items():
        cal_cuotas_doc[bk] = {
            "acierto_real_pct": round(float(st_c.get("acierto_real") or 0.0) * 100, 1),
            "prob_esp_pct": round(float(st_c["prob_esperada_media"]) * 100, 1) if st_c.get("prob_esperada_media") is not None else None,
            "n": st_c.get("n"),
        }

    # Memoria V9: Apuestas aceptadas reales (tickets) y pendientes de hoy
    ap_acc = mem_v9.get("apuestas_aceptadas") or {}
    apuestas_usr_doc = None
    if (
        (ap_acc.get("tickets_ganados") or 0)
        + (ap_acc.get("tickets_perdidos") or 0)
        + len(ap_acc.get("apuestas_pendientes_hoy") or [])
        > 0
    ):
        apuestas_usr_doc = {
            "tickets_ganados": ap_acc.get("tickets_ganados", 0),
            "tickets_perdidos": ap_acc.get("tickets_perdidos", 0),
            "beneficio_real": ap_acc.get("tickets_beneficio", 0.0),
            "mercados_tickets": ap_acc.get("mercados_tickets") or [],
            "ultimos_fallos_tickets": ap_acc.get("ultimos_fallos_tickets") or [],
            "apuestas_pendientes_hoy": ap_acc.get("apuestas_pendientes_hoy") or [],
        }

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
        "rendimiento_historico_sistema": rend_hist[:14],
        "partidos": partidos_doc,
    }
    if rend_liga_mkt:
        dossier["rendimiento_liga_mercado"] = rend_liga_mkt[:24]
    if cal_cuotas_doc:
        dossier["calibracion_cuotas"] = cal_cuotas_doc
    if apuestas_usr_doc:
        dossier["apuestas_aceptadas_usuario"] = apuestas_usr_doc
    if mem_v9.get("patrones_fallo_7d"):
        dossier["patrones_fallo_7d"] = mem_v9["patrones_fallo_7d"]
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
    propuestas_por_partido: dict[str, list[str]] | None = None,
    on_progress=None,
) -> tuple[dict[str, dict], str, str]:
    """Paso 2 del Consejo Multi-Agente: delega al Juez Escéptico modular con alternativas reales del partido."""
    from app.agents.critic_judge import ejecutar_juez_esceptico

    return ejecutar_juez_esceptico(
        dossier=dossier,
        candidatos_auditar=candidatos_auditar,
        combinada_ia=combinada_ia,
        cadena_auditor=cadena_auditor,
        prov_analista=prov_analista,
        modelo_analista=modelo_analista,
        llamar_router=_llamar_router_json,
        propuestas_por_partido=propuestas_por_partido,
        on_progress=on_progress,
    )


def calcular_fingerprint_jornada(dossier: dict, catalogo: dict[str, dict]) -> str:
    """Huella determinista V10 de cuotas (paso 0.05), bajas, alineaciones y partidos pre-partido activos.

    - Un movimiento menor de ±0.01 no rompe el caché.
    - Un movimiento real de cuota (>=0.08), una baja nueva, una alineación confirmada o un partido que inicia
      cambia la huella al instante e invalida cualquier análisis obsoleto.
    """
    piezas = []
    for p in sorted(dossier.get("partidos") or [], key=lambda x: str(x.get("partido") or "")):
        piezas.append({
            "p": p.get("partido"),
            "al": bool(p.get("alineaciones_confirmadas")),
            "bl": p.get("bajas_local") or [],
            "bv": p.get("bajas_visita") or [],
        })
    opts = []
    for _, item in sorted(catalogo.items()):
        c_q = round(float(item.get("cuota_ejecutable") or 0.0) * 20.0) / 20.0
        opts.append((item.get("partido"), item.get("mercado"), item.get("seleccion"), c_q))
    raw = json.dumps({"p": piezas, "o": opts}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _particionar_partidos_en_lotes(
    partidos_doc: list[dict],
    catalogo: dict[str, dict],
    *,
    max_por_lote: int = MAX_PARTIDOS_POR_LOTE,
) -> list[tuple[str, list[str]]]:
    """Agrupa partidos por liga y divide ligas grandes en micro-lotes de <= max_por_lote.

    Empaqueta ligas pequeñas (1-3 partidos) juntas hasta max_por_lote para minimizar llamadas LLM
    garantizando 100% de cobertura en todas las competiciones (ej. por.1, esp.1, fra.1).
    Retorna lista de `(etiqueta_lote, [game_id, ...])`.
    """
    gid_a_liga: dict[str, str] = {}
    for item in catalogo.values():
        gid = str(item.get("game_id") or "").strip()
        if gid and gid not in gid_a_liga:
            gid_a_liga[gid] = str(item.get("liga") or "otros").strip().lower()

    por_liga: dict[str, list[str]] = {}
    for p in partidos_doc:
        gid = str(p.get("game_id") or "").strip()
        if not gid:
            continue
        lg = gid_a_liga.get(gid) or str(p.get("liga") or "otros").strip().lower()
        por_liga.setdefault(lg, []).append(gid)

    lotes: list[tuple[str, list[str]]] = []
    pequenos: list[tuple[str, list[str]]] = []
    for lg, gids in por_liga.items():
        if len(gids) > max_por_lote:
            n_chunks = (len(gids) + max_por_lote - 1) // max_por_lote
            base_sz, extra = divmod(len(gids), n_chunks)
            pos = 0
            for idx_c in range(n_chunks):
                sz = base_sz + (1 if idx_c < extra else 0)
                lotes.append((f"{lg}#{idx_c + 1}", gids[pos:pos + sz]))
                pos += sz
        elif len(gids) >= max(4, max_por_lote - 2):
            lotes.append((lg, gids))
        else:
            pequenos.append((lg, gids))

    # Empaquetar ligas pequeñas en lotes de <= max_por_lote
    pequenos.sort(key=lambda kv: -len(kv[1]))
    buf_lgs: list[str] = []
    buf_gids: list[str] = []
    for lg, gids in pequenos:
        if buf_gids and len(buf_gids) + len(gids) > max_por_lote:
            lotes.append(("+".join(buf_lgs), buf_gids))
            buf_lgs, buf_gids = [], []
        buf_lgs.append(lg)
        buf_gids.extend(gids)
    if buf_gids:
        lotes.append(("+".join(buf_lgs), buf_gids))
    return lotes


def _escribir_json_atomico(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp_p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_p, path)
    finally:
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except Exception:
                pass


def calcular_fingerprints_por_partido(dossier: dict, catalogo: dict[str, dict]) -> dict[str, str]:
    """Calcula una huella determinista por partido (cuotas paso 0.05 + bajas + alineaciones) para Análisis Delta."""
    opts_por_gid: dict[str, list[tuple]] = {}
    for item in catalogo.values():
        gid = str(item.get("game_id") or "").strip()
        if not gid:
            continue
        c_q = round(float(item.get("cuota_ejecutable") or 0.0) * 20.0) / 20.0
        opts_por_gid.setdefault(gid, []).append((item.get("mercado"), item.get("seleccion"), c_q))

    fps: dict[str, str] = {}
    for p in dossier.get("partidos") or []:
        gid = str(p.get("game_id") or "").strip()
        if not gid:
            continue
        payload = {
            "g": gid,
            "al": bool(p.get("alineaciones_confirmadas")),
            "bl": sorted(str(x) for x in (p.get("bajas_local") or [])),
            "bv": sorted(str(x) for x in (p.get("bajas_visita") or [])),
            "o": sorted(opts_por_gid.get(gid, [])),
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        fps[gid] = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return fps


def _persistir_analisis_en_bd(
    fecha: str,
    resultado: dict,
    *,
    fingerprints_por_gid: dict[str, str] | None = None,
    congelados_por_gid: dict[str, dict] | None = None,
) -> int:
    """Guarda el análisis por partido en `analisis_partido_ia` (SQLite / PostgreSQL 16) de forma segura."""
    if not isinstance(resultado, dict) or not resultado.get("ok"):
        return 0
    if str(resultado.get("instruccion") or "").strip():
        return 0
    try:
        from app.repositories.agent_analysis_repository import AgentAnalysisRepository

        cong_ids = set(congelados_por_gid.keys()) if isinstance(congelados_por_gid, dict) else set()
        return AgentAnalysisRepository().guardar_analisis_partidos(
            fecha,
            resultado,
            fingerprints_por_gid=fingerprints_por_gid,
            congelados_ids=cong_ids,
        )
    except Exception:
        return 0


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
    memoria_sistema: dict | None = None,
    congelados_por_gid: dict[str, dict] | None = None,
    on_progress=None,
    _es_sublote: bool = False,
    _game_ids_permitidos: set[str] | None = None,
    usar_persistencia_bd: bool | None = None,
) -> dict:
    """Genera análisis y picks verificados con LLMRouter + Consejo de 2 Agentes + guardrail estricto + congelamiento V12."""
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
        memoria_sistema=memoria_sistema,
        game_ids_permitidos=_game_ids_permitidos,
    )

    if not catalogo:
        solo_cong = integrar_veredictos_congelados(None, congelados_por_gid, centro=centro, liga=liga)
        if solo_cong and solo_cong.get("ok"):
            return solo_cong
        hay_cards_lg = any(
            (liga == "TODAS" or c.get("liga") == liga)
            for c in (centro.get("partidos_cards") or [])
        )
        motivo_v = (
            "No hay partidos disponibles para análisis en esta fecha o liga."
            if hay_cards_lg
            else "No hay partidos con cuotas directas disponibles para analizar en esta fecha o liga."
        )
        return {
            "ok": False,
            "motivo": motivo_v,
            "selecciones": [],
            "combinada_ia": None,
            "pick_estrella": None,
            "alertas_trampa": [],
        }

    # Caché inteligente V12 + Persistencia BD (`analisis_partido_ia`) + Análisis Delta por huella de partido
    fp_jornada = calcular_fingerprint_jornada(dossier, catalogo)
    fp_por_gid = calcular_fingerprints_por_partido(dossier, catalogo)
    usar_bd = (CACHE_DIR == _DEFAULT_CACHE_DIR) if usar_persistencia_bd is None else bool(usar_persistencia_bd)
    sig_raw = f"v12|{dossier['fecha']}|{liga}|{perf_norm}|{modo_norm}|{instr_limpia}|{fp_jornada}"
    cache_id = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:16]
    cache_p = CACHE_DIR / f"agente_ia_{cache_id}.json"

    ligas_dossier = sorted(
        {str(it.get("liga") or "").strip().lower() for it in catalogo.values() if it.get("liga")}
    )

    # Sprint A: Fuente de verdad persistente en PostgreSQL/SQLite + Análisis Delta incremental (< 50 ms si nada cambió)
    if usar_bd and not _es_sublote and not instr_limpia and not refrescar and fp_por_gid:
        try:
            from app.repositories.agent_analysis_repository import AgentAnalysisRepository

            repo_ia = AgentAnalysisRepository()
            guardados_bd = repo_ia.obtener_analisis_por_fecha(
                str(dossier["fecha"]),
                perfil=perf_norm,
                modo=modo_norm,
                liga=liga,
            )
            gids_vigentes: set[str] = set()
            gids_delta: set[str] = set()
            for gid_cur, fp_cur in fp_por_gid.items():
                row_bd = guardados_bd.get(gid_cur)
                if row_bd and (row_bd.get("congelado") or row_bd.get("fingerprint") == fp_cur):
                    gids_vigentes.add(gid_cur)
                else:
                    gids_delta.add(gid_cur)

            if gids_vigentes and not gids_delta:
                # 100% vigente en BD: responder en < 50 ms con 0 llamadas LLM
                desde_bd = repo_ia.ensamblar_resultado_desde_bd(
                    str(dossier["fecha"]),
                    perfil=perf_norm,
                    modo=modo_norm,
                    liga=liga,
                    ligas_esperadas=ligas_dossier if liga == "TODAS" else None,
                    game_ids_filtro=set(fp_por_gid.keys()),
                )
                if desde_bd and desde_bd.get("ok"):
                    desde_bd["fingerprint"] = fp_jornada
                    desde_bd["delta_reutilizados"] = len(gids_vigentes)
                    desde_bd["delta_analizados"] = 0
                    return integrar_veredictos_congelados(
                        desde_bd, congelados_por_gid, centro=centro, liga=liga
                    ) or desde_bd

            if gids_vigentes and gids_delta:
                # Análisis Delta: SOLO invocar a los especialistas sobre los partidos nuevos/modificados
                if callable(on_progress):
                    try:
                        on_progress(
                            2,
                            f"Actualizando {len(gids_delta)} partido(s) con cambios...",
                            f"Reutilizando {len(gids_vigentes)} partido(s) vigentes desde base de datos",
                            40,
                        )
                    except Exception:
                        pass
                res_delta = generar_picks_agente(
                    centro,
                    hist_resumen,
                    perfil=perf_norm,
                    instruccion="",
                    liga=liga,
                    modo=modo_norm,
                    refrescar=True,
                    ttl_seg=ttl_seg,
                    bajas_por_partido=bajas_por_partido,
                    agente_hist=agente_hist,
                    memoria_sistema=memoria_sistema,
                    congelados_por_gid=None,
                    on_progress=on_progress,
                    _es_sublote=True if len(gids_delta) <= MAX_PARTIDOS_POR_LOTE else False,
                    _game_ids_permitidos=gids_delta,
                    usar_persistencia_bd=False,
                )
                if res_delta and res_delta.get("ok"):
                    _persistir_analisis_en_bd(
                        str(dossier["fecha"]),
                        res_delta,
                        fingerprints_por_gid=fp_por_gid,
                        congelados_por_gid=congelados_por_gid,
                    )
                combinado_bd = repo_ia.ensamblar_resultado_desde_bd(
                    str(dossier["fecha"]),
                    perfil=perf_norm,
                    modo=modo_norm,
                    liga=liga,
                    ligas_esperadas=ligas_dossier if liga == "TODAS" else None,
                    game_ids_filtro=set(fp_por_gid.keys()),
                )
                if combinado_bd and combinado_bd.get("ok"):
                    combinado_bd["fingerprint"] = fp_jornada
                    combinado_bd["from_cache"] = False
                    combinado_bd["delta_reutilizados"] = len(gids_vigentes)
                    combinado_bd["delta_analizados"] = len(gids_delta)
                    combinado_bd["duracion_seg"] = round(time.perf_counter() - t_ini, 1)
                    try:
                        _escribir_json_atomico(cache_p, combinado_bd)
                    except Exception:
                        pass
                    return integrar_veredictos_congelados(
                        combinado_bd, congelados_por_gid, centro=centro, liga=liga
                    ) or combinado_bd
        except Exception:
            pass

    if not _es_sublote and not refrescar and cache_p.exists() and (time.time() - cache_p.stat().st_mtime) < ttl_seg:
        try:
            cached = json.loads(cache_p.read_text(encoding="utf-8"))
            cached["from_cache"] = True
            return integrar_veredictos_congelados(cached, congelados_por_gid, centro=centro, liga=liga) or cached
        except Exception:
            pass

    # Fase 1: Si la jornada supera MAX_PARTIDOS_POR_LOTE, dividir en micro-lotes paralelos por liga
    # para garantizar 100% de cobertura en todas las ligas (evita que un prompt gigante omita partidos).
    if not _es_sublote and len(dossier.get("partidos") or []) > MAX_PARTIDOS_POR_LOTE:
        lotes = _particionar_partidos_en_lotes(
            dossier.get("partidos") or [],
            catalogo,
            max_por_lote=MAX_PARTIDOS_POR_LOTE,
        )
        if len(lotes) > 1:
            if callable(on_progress):
                try:
                    on_progress(
                        2,
                        f"Analizando {len(dossier['partidos'])} partidos en {len(lotes)} bloques...",
                        "Evaluación en paralelo por competición para cobertura completa",
                        35,
                    )
                except Exception:
                    pass
            res_lotes: list[dict] = []
            workers = min(MAX_WORKERS_LOTES, len(lotes))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                fut_map = {
                    pool.submit(
                        generar_picks_agente,
                        centro,
                        hist_resumen,
                        perfil=perf_norm,
                        instruccion=instr_limpia,
                        liga=liga,
                        modo=modo_norm,
                        refrescar=True,
                        ttl_seg=ttl_seg,
                        bajas_por_partido=bajas_por_partido,
                        agente_hist=agente_hist,
                        memoria_sistema=memoria_sistema,
                        congelados_por_gid=None,
                        on_progress=None,
                        _es_sublote=True,
                        _game_ids_permitidos=set(gids_lote),
                    ): (idx_l, etq_l)
                    for idx_l, (etq_l, gids_lote) in enumerate(lotes)
                }
                completados = 0
                for fut in as_completed(fut_map):
                    completados += 1
                    try:
                        r_sub = fut.result()
                        if isinstance(r_sub, dict) and r_sub.get("ok"):
                            res_lotes.append(r_sub)
                    except Exception:
                        continue
                    if callable(on_progress):
                        try:
                            pct_l = min(88, 35 + int(50 * completados / len(lotes)))
                            on_progress(
                                3 if completados >= len(lotes) else 2,
                                f"Bloques verificados ({completados}/{len(lotes)})...",
                                "Consolidando consenso y coherencia entre competiciones",
                                pct_l,
                            )
                        except Exception:
                            pass
            if res_lotes:
                fusionado = fusionar_resultados_agente(
                    res_lotes,
                    liga_objetivo=liga,
                    ligas_esperadas=ligas_dossier,
                )
                if fusionado and fusionado.get("ok"):
                    fusionado["fingerprint"] = fp_jornada
                    fusionado["liga"] = liga
                    fusionado["perfil"] = perf_norm
                    fusionado["modo"] = modo_norm
                    fusionado["instruccion"] = instr_limpia
                    fusionado["from_cache"] = False
                    fusionado["duracion_seg"] = round(time.perf_counter() - t_ini, 1)
                    fusionado["generado_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                    fusionado["lotes_procesados"] = len(res_lotes)
                    fusionado["lotes_totales"] = len(lotes)
                    if usar_bd:
                        _persistir_analisis_en_bd(
                            str(dossier["fecha"]),
                            fusionado,
                            fingerprints_por_gid=fp_por_gid,
                            congelados_por_gid=congelados_por_gid,
                        )
                    try:
                        _escribir_json_atomico(cache_p, fusionado)
                    except Exception:
                        pass
                    if callable(on_progress):
                        try:
                            on_progress(4, "Análisis completo verificado", "Cobertura total de la jornada", 96)
                        except Exception:
                            pass
                    return integrar_veredictos_congelados(
                        fusionado, congelados_por_gid, centro=centro, liga=liga
                    ) or fusionado

    regla_perfil = PERFILES_AGENTE[perf_norm]
    cadena_analista, cadena_auditor = _resolver_cadenas_router(modo_norm, estado_provs)

    from app.agents.context_builder import dominio_de_opcion
    from app.agents.critic_judge import aplicar_reemplazos_juez, promover_respaldo_tras_veto
    from app.agents.guardrails import (
        clave_ranking_pick,
        construir_combinada_optima,
        es_trampa_jugo_bajo,
        evaluar_filtro_perfil,
        puntaje_calidad_pick,
        seleccionar_mejor_pick_estrella,
    )
    from app.agents.prompts import PROMPT_VERSION
    from app.agents.specialists import ejecutar_especialistas_en_paralelo

    raw_ia, modelo_usado, prov_analista, especialistas_ok = ejecutar_especialistas_en_paralelo(
        dossier,
        catalogo,
        perfil=perf_norm,
        regla_perfil=regla_perfil,
        instruccion=instr_limpia,
        cadena_analista=cadena_analista,
        llamar_router=_llamar_router_json,
        on_progress=on_progress,
    )

    import centro_pronosticos as CP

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
            "accion_ia": "CONFIRMAR" if base.get("es_pick_oficial_motor") else "AJUSTAR",
            "confianza": conf,
            "razon": str(item.get("razon") or "").strip(),
            "riesgo": str(item.get("riesgo") or "").strip(),
            "auditoria_estado": "UNICO",
            "auditoria_nota": "",
        }

    pick_estrella = _hidratar(raw_ia.get("pick_estrella"))

    # V8: Garantizar MÁXIMO 1 pick oficial por partido en `selecciones`
    selecciones: list[dict] = []
    partidos_sel: set[str] = set()
    for it in raw_ia.get("selecciones") or []:
        h = _hidratar(it)
        if not h:
            continue
        p_k = str(h["partido"])
        if p_k in partidos_sel:
            continue
        partidos_sel.add(p_k)
        selecciones.append(h)

    if pick_estrella and str(pick_estrella["partido"]) not in partidos_sel:
        partidos_sel.add(str(pick_estrella["partido"]))
        selecciones.insert(0, dict(pick_estrella))
    elif not pick_estrella and selecciones:
        pick_estrella = dict(selecciones[0])

    # Hidratar evaluaciones por tipo de apuesta devueltas por el Analista
    eval_mercados_raw: dict[str, dict] = {}
    for ev_m in raw_ia.get("por_mercado_ia") or []:
        if not isinstance(ev_m, dict):
            continue
        pid_m = str(ev_m.get("id") or "").strip().upper()
        if pid_m not in catalogo:
            continue
        verd_m = str(ev_m.get("veredicto") or "PRECAUCION").strip().upper()
        if verd_m not in ("APROBADO", "PRECAUCION", "DESCARTADO"):
            verd_m = "PRECAUCION"
        eval_mercados_raw[pid_m] = {
            **catalogo[pid_m],
            "veredicto_conjunto": verd_m,
            "nota_mercado": str(ev_m.get("nota") or "").strip(),
            "razon": str(ev_m.get("nota") or "").strip(),
            "auditoria_estado": "UNICO",
            "auditoria_nota": "",
        }

    # Hidratar combinada garantizando 0 correlación y concordancia con los picks oficiales del bloque
    mapa_sel_por_partido = {str(s["partido"]): s for s in selecciones}
    comb_raw = raw_ia.get("combinada_ia") if isinstance(raw_ia.get("combinada_ia"), dict) else {}
    piernas_comb: list[dict] = []
    partidos_comb: set[str] = set()
    for pid_c in comb_raw.get("ids") or []:
        base_c = catalogo.get(str(pid_c or "").strip().upper())
        if not base_c or base_c["partido"] in partidos_comb:
            continue
        # Si ya existe un pick oficial elegido para ese partido, forzar concordancia 100%
        p_usar = dict(mapa_sel_por_partido.get(str(base_c["partido"]), base_c))
        partidos_comb.add(p_usar["partido"])
        piernas_comb.append(p_usar)
        if len(piernas_comb) >= 3:
            break

    combinada_ia = None
    if len(piernas_comb) >= 2:
        cuota_tot = 1.0
        prob_conj = 1.0
        for p_c in piernas_comb:
            cuota_tot *= float(p_c["cuota_ejecutable"])
            prob_conj *= float(p_c["probabilidad"])
        combinada_ia = {
            "titulo": str(comb_raw.get("titulo") or "Combinada Recomendada").strip(),
            "razon": str(comb_raw.get("razon") or "").strip(),
            "cuota_total": round(cuota_tot, 2),
            "probabilidad_conjunta": round(prob_conj, 4),
            "piernas": piernas_comb,
        }

    mapa_completo = {
        str(p.get("partido") or "").strip().upper(): str(p.get("equipos") or p.get("partido") or "").strip()
        for p in (dossier.get("partidos") or [])
    }
    alias_a_partido: dict[str, str] = {}
    for p in dossier.get("partidos") or []:
        p_can = str(p.get("partido") or "").strip()
        eq_can = str(p.get("equipos") or "").strip()
        if p_can:
            alias_a_partido[p_can.upper()] = p_can
        if eq_can and p_can:
            alias_a_partido[eq_can.upper()] = p_can

    def _canon_partido_alerta(txt: str) -> str:
        t = str(txt or "").strip()
        return alias_a_partido.get(t.upper(), t)

    alertas = []
    for al in (raw_ia.get("alertas_trampa") or [])[:MAX_ALERTAS_TRAMPA]:
        if isinstance(al, dict) and al.get("partido") and al.get("motivo"):
            p_al = _canon_partido_alerta(str(al["partido"]))
            alertas.append({
                "partido": p_al,
                "partido_completo": mapa_completo.get(p_al.upper(), str(al["partido"]).strip()),
                "motivo": str(al["motivo"]).strip(),
            })

    # Fase 1: Validación de cobertura 100% del lote — si el Analista omitió algún partido,
    # disparar 1 mini-reintento focalizado SOLO con los partidos faltantes antes de auditar.
    cubiertos_u = {str(s["partido"]).strip().upper() for s in selecciones} | {
        str(a["partido"]).strip().upper() for a in alertas
    }
    faltantes_doc = [
        p for p in (dossier.get("partidos") or [])
        if str(p.get("partido") or "").strip().upper() not in cubiertos_u
    ]
    if faltantes_doc and len(dossier.get("partidos") or []) > 1:
        dossier_falt = {
            "fecha": dossier.get("fecha"),
            "total_partidos": len(faltantes_doc),
            "rendimiento_historico_sistema": dossier.get("rendimiento_historico_sistema"),
            "rendimiento_liga_mercado": dossier.get("rendimiento_liga_mercado"),
            "partidos": faltantes_doc,
        }
        prompt_falt = (
            f"Completa el análisis del perfil {perf_norm.upper()} ({regla_perfil}) para los "
            f"{len(faltantes_doc)} partidos pendientes. Debes incluir EXACTAMENTE cada partido en "
            '"selecciones" (1 ID por partido) o en "alertas_trampa" si conviene evitarlo. '
            'Usa únicamente IDs exactos ("M1", "M2", ...) del JSON y responde en español directo.\n'
            'DEVUELVE ÚNICAMENTE JSON: {"selecciones":[{"id":"M1","accion_ia":"CONFIRMAR","confianza":"ALTA",'
            '"razon":"1 frase clara","riesgo":"1 frase"}], "por_mercado_ia":[{"id":"M2","veredicto":"APROBADO",'
            '"nota":"1 frase"}], "alertas_trampa":[{"partido":"ABC vs XYZ","motivo":"1 frase"}]}\n'
            f"PARTIDOS PENDIENTES:\n{json.dumps(dossier_falt, ensure_ascii=False)}"
        )
        try:
            raw_falt, _, _ = _llamar_router_json(
                prompt_falt,
                cadena=cadena_analista,
                rol="analista",
                temperatura=0.18,
                on_progress=None,
            )
            for it_f in raw_falt.get("selecciones") or []:
                hf = _hidratar(it_f)
                if not hf:
                    continue
                pk_f = str(hf["partido"])
                if pk_f not in partidos_sel:
                    partidos_sel.add(pk_f)
                    selecciones.append(hf)
            for ev_f in raw_falt.get("por_mercado_ia") or []:
                if not isinstance(ev_f, dict):
                    continue
                pid_f = str(ev_f.get("id") or "").strip().upper()
                if pid_f in catalogo and pid_f not in eval_mercados_raw:
                    verd_f = str(ev_f.get("veredicto") or "PRECAUCION").strip().upper()
                    if verd_f not in ("APROBADO", "PRECAUCION", "DESCARTADO"):
                        verd_f = "PRECAUCION"
                    eval_mercados_raw[pid_f] = {
                        **catalogo[pid_f],
                        "veredicto_conjunto": verd_f,
                        "nota_mercado": str(ev_f.get("nota") or "").strip(),
                        "razon": str(ev_f.get("nota") or "").strip(),
                        "auditoria_estado": "UNICO",
                        "auditoria_nota": "",
                    }
            for al_f in (raw_falt.get("alertas_trampa") or [])[:MAX_ALERTAS_TRAMPA]:
                if isinstance(al_f, dict) and al_f.get("partido") and al_f.get("motivo"):
                    p_af = _canon_partido_alerta(str(al_f["partido"]))
                    if p_af.upper() not in {str(s["partido"]).strip().upper() for s in selecciones}:
                        alertas.append({
                            "partido": p_af,
                            "partido_completo": mapa_completo.get(p_af.upper(), str(al_f["partido"]).strip()),
                            "motivo": str(al_f["motivo"]).strip(),
                        })
            if not pick_estrella and selecciones:
                pick_estrella = dict(selecciones[0])
        except Exception:
            pass

    # PASO 2: CONSEJO DE 2 AGENTES (AUDITOR ESCÉPTICO — audita 100% de picks principales + aprobados por tipo de apuesta)
    modelo_auditor = ""
    tipo_auditoria = "DESACTIVADA"
    auditoria_resumen = None
    if modo_norm in ("consenso", "local") and cadena_auditor:
        # Auditar 100% de los picks principales + hasta 4 mercados secundarios top (mantiene el prompt del Juez compacto y veloz)
        unicos_aud: dict[str, dict] = {}
        if pick_estrella:
            unicos_aud[pick_estrella["pick_id"]] = pick_estrella
        for s in selecciones:
            unicos_aud.setdefault(s["pick_id"], s)
        for pt in (combinada_ia.get("piernas") or []) if combinada_ia else []:
            unicos_aud.setdefault(pt["pick_id"], pt)
        extra_mkt_aud = 0
        for pid_m, obj_m in eval_mercados_raw.items():
            if extra_mkt_aud >= 4:
                break
            if obj_m.get("veredicto_conjunto") == "APROBADO" and pid_m not in unicos_aud:
                unicos_aud[pid_m] = obj_m
                extra_mkt_aud += 1
        try:
            cands_list = list(unicos_aud.values())
            prop_map_juez = raw_ia.get("propuestas_por_partido") if isinstance(raw_ia.get("propuestas_por_partido"), dict) else None
            veredictos: dict[str, dict] = {}
            if len(cands_list) <= MAX_AUDITOR_POR_LOTE:
                veredictos, modelo_auditor, tipo_auditoria = _ejecutar_auditor_esceptico(
                    dossier=dossier,
                    candidatos_auditar=cands_list,
                    combinada_ia=combinada_ia,
                    cadena_auditor=cadena_auditor,
                    prov_analista=prov_analista,
                    modelo_analista=modelo_usado,
                    propuestas_por_partido=prop_map_juez,
                    on_progress=on_progress,
                )
            else:
                for pos_a in range(0, len(cands_list), MAX_AUDITOR_POR_LOTE):
                    chunk_a = cands_list[pos_a:pos_a + MAX_AUDITOR_POR_LOTE]
                    v_ch, m_ch, t_ch = _ejecutar_auditor_esceptico(
                        dossier=dossier,
                        candidatos_auditar=chunk_a,
                        combinada_ia=combinada_ia if pos_a == 0 else None,
                        cadena_auditor=cadena_auditor,
                        prov_analista=prov_analista,
                        modelo_analista=modelo_usado,
                        propuestas_por_partido=prop_map_juez,
                        on_progress=on_progress if pos_a == 0 else None,
                    )
                    veredictos.update(v_ch)
                    if m_ch and not modelo_auditor:
                        modelo_auditor = m_ch
                    if t_ch and tipo_auditoria == "DESACTIVADA":
                        tipo_auditoria = t_ch

            n_reemplazos = 0
            pick_estrella = aplicar_reemplazos_juez(pick_estrella, veredictos, catalogo, perfil=perf_norm)
            if pick_estrella and pick_estrella.get("accion_ia") == "AJUSTADO_AUDITOR":
                n_reemplazos += 1

            # Aplicar veredictos del Juez a mercados secundarios ANTES de buscar respaldos
            for obj_m in eval_mercados_raw.values():
                ev_m = veredictos.get(obj_m["pick_id"])
                if not ev_m:
                    continue
                v_m = ev_m.get("veredicto") or "PRECAUCION"
                obj_m["auditoria_estado"] = "CONSENSO_DOBLE_IA" if v_m == "APROBADO" else ("PRECAUCION" if v_m == "REEMPLAZAR" else v_m)
                obj_m["auditoria_nota"] = ev_m.get("nota") or ""
                if obj_m.get("auditoria_estado") == "VETADO":
                    obj_m["veredicto_conjunto"] = "DESCARTADO"
                    if obj_m.get("auditoria_nota"):
                        obj_m["nota_mercado"] = obj_m["auditoria_nota"]
                        obj_m["razon"] = obj_m["auditoria_nota"]
                elif obj_m.get("auditoria_estado") == "PRECAUCION" and obj_m.get("veredicto_conjunto") == "APROBADO":
                    obj_m["veredicto_conjunto"] = "PRECAUCION"
                    if obj_m.get("auditoria_nota") and not obj_m.get("nota_mercado"):
                        obj_m["nota_mercado"] = obj_m["auditoria_nota"]

            sels_post_aud: list[dict] = []
            partidos_rescatados: set[str] = set()
            for s in selecciones:
                s_upd = aplicar_reemplazos_juez(s, veredictos, catalogo, perfil=perf_norm)
                if not s_upd:
                    continue
                if s_upd.get("auditoria_estado") == "VETADO":
                    pid_v = str(s_upd.get("pick_id") or "").strip().upper()
                    nota_v = str(s_upd.get("auditoria_nota") or "Riesgo elevado detectado en este mercado.").strip()
                    if pid_v and pid_v in catalogo:
                        eval_mercados_raw[pid_v] = {
                            **catalogo[pid_v],
                            "veredicto_conjunto": "DESCARTADO",
                            "nota_mercado": nota_v,
                            "razon": nota_v,
                            "auditoria_estado": "VETADO",
                            "auditoria_nota": nota_v,
                        }
                    # Rescate granular: si falla 1 mercado (ej. Hándicap o DO @1.22),
                    # promover el mejor mercado SANO de otro dominio antes de vetar todo el partido.
                    respaldo = promover_respaldo_tras_veto(
                        s_upd,
                        eval_mercados_raw=eval_mercados_raw,
                        catalogo=catalogo,
                        veredictos=veredictos,
                        perfil=perf_norm,
                    )
                    if respaldo is not None:
                        n_reemplazos += 1
                        partidos_rescatados.add(str(respaldo.get("partido") or "").strip().upper())
                        sels_post_aud.append(respaldo)
                    else:
                        alertas.append({
                            "partido": s_upd["partido"],
                            "partido_completo": s_upd.get("partido_completo") or s_upd["partido"],
                            "motivo": f"Descartado tras verificación ({s_upd['seleccion']}): {nota_v}",
                        })
                    continue

                if s_upd.get("accion_ia") == "AJUSTADO_AUDITOR" and s_upd.get("pick_reemplazado_id") != (pick_estrella or {}).get("pick_reemplazado_id"):
                    n_reemplazos += 1
                sels_post_aud.append(s_upd)
            selecciones = sels_post_aud

            # Si el Pick Estrella fue VETADO: si ya fue rescatado con otro mercado sano, solo promover nuevo Pick Estrella;
            # si no tuvo respaldo en ningún dominio, registrar alerta del partido.
            if pick_estrella and pick_estrella.get("auditoria_estado") == "VETADO":
                pk_pe = str(pick_estrella.get("partido") or "").strip().upper()
                pid_pe = str(pick_estrella.get("pick_id") or "").strip().upper()
                nota_pe = str(pick_estrella.get("auditoria_nota") or "Riesgo elevado detectado.").strip()
                if pid_pe and pid_pe in catalogo and pid_pe not in eval_mercados_raw:
                    eval_mercados_raw[pid_pe] = {
                        **catalogo[pid_pe],
                        "veredicto_conjunto": "DESCARTADO",
                        "nota_mercado": nota_pe,
                        "razon": nota_pe,
                        "auditoria_estado": "VETADO",
                        "auditoria_nota": nota_pe,
                    }
                if pk_pe not in partidos_rescatados:
                    ya_alert = any(str(a.get("partido") or "").strip().upper() == pk_pe for a in alertas)
                    if not ya_alert:
                        alertas.insert(0, {
                            "partido": pick_estrella["partido"],
                            "partido_completo": pick_estrella.get("partido_completo") or pick_estrella["partido"],
                            "motivo": f"Descartado tras verificación ({pick_estrella['seleccion']}): {nota_pe}",
                        })
                pick_estrella = None

            # Ordenar selecciones priorizando Consenso Doble IA + Confianza ALTA + banda de cuota saludable
            selecciones.sort(key=lambda x: clave_ranking_pick(x, perfil=perf_norm))
            pick_estrella = seleccionar_mejor_pick_estrella(
                selecciones, actual=pick_estrella, perfil=perf_norm
            )

            # En combinada: aplicar reemplazos y reconstruir limpiando VETADO y priorizando ALTA + CONSENSO
            if combinada_ia:
                mapa_sel_aud = {str(s["partido"]): s for s in selecciones}
                piernas_aud: list[dict] = []
                for pt in combinada_ia["piernas"]:
                    pt_upd = mapa_sel_aud.get(str(pt.get("partido") or "")) or aplicar_reemplazos_juez(
                        pt, veredictos, catalogo, perfil=perf_norm
                    )
                    if pt_upd and pt_upd.get("auditoria_estado") != "VETADO":
                        piernas_aud.append(dict(pt_upd))
                combinada_re = construir_combinada_optima(
                    piernas_aud + selecciones,
                    pick_estrella=pick_estrella,
                    titulo=str(combinada_ia.get("titulo") or "Combinada Recomendada"),
                    razon=str(combinada_ia.get("razon") or ""),
                    perfil=perf_norm,
                )
                if combinada_re:
                    combinada_ia = combinada_re
                if combinada_ia and veredictos.get("_COMBINADA"):
                    combinada_ia["auditoria_nota"] = veredictos["_COMBINADA"]["nota"]

            n_apr = sum(1 for s in selecciones if s.get("auditoria_estado") == "CONSENSO_DOBLE_IA")
            n_pre = sum(1 for s in selecciones if s.get("auditoria_estado") == "PRECAUCION")
            n_vet = sum(1 for s in selecciones if s.get("auditoria_estado") == "VETADO")
            auditoria_resumen = {
                "activa": True,
                "tipo": tipo_auditoria,
                "modelo_analista": modelo_usado,
                "modelo_auditor": modelo_auditor,
                "aprobados": n_apr,
                "reemplazados": n_reemplazos,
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
            on_progress(4, "Validando coherencia entre todos los mercados...", "Guardrail matemático y anti-contradicción verificado", 95)
        except Exception:
            pass

    dominios_rechazados_map: dict[str, dict[str, str]] = {}
    if isinstance(raw_ia.get("dominios_rechazados"), dict):
        for pk_dr, doms_dr in raw_ia["dominios_rechazados"].items():
            if isinstance(doms_dr, dict):
                dominios_rechazados_map[str(pk_dr).strip().upper()] = {
                    str(dk): str(dv) for dk, dv in doms_dr.items()
                }

    # V8 INVARIANTE ANTI-CONTRADICCIÓN ABSOLUTO (GLOBAL + POR TIPO DE APUESTA):
    # 1. Filtrar selecciones vetadas por el Auditor Escéptico y garantizar máximo 1 selección por partido
    sel_limpias: list[dict] = []
    vistos_p_final: set[str] = set()
    for s in selecciones:
        if s.get("auditoria_estado") == "VETADO":
            continue
        pk_u = str(s.get("partido") or "").strip().upper()
        if not pk_u or pk_u in vistos_p_final:
            continue
        vistos_p_final.add(pk_u)
        sel_limpias.append(s)

    # Invariante 2 (Rescate post-auditoría): si algún partido no está en `sel_limpias` pero SÍ tiene
    # mercados APROBADOS / CONSENSO_DOBLE_IA (o PRECAUCION sólidos) en `eval_mercados_raw`,
    # promover el mejor mercado sano y evitar que el partido caiga en `trampas_set` (`evitar=True`).
    rescate_por_partido: dict[str, list[tuple[tuple[int, int, float], dict]]] = {}
    for pid_m, obj_m in eval_mercados_raw.items():
        if str(obj_m.get("auditoria_estado") or "").upper() == "VETADO":
            continue
        verd_m = str(obj_m.get("veredicto_conjunto") or "").upper()
        if verd_m not in ("APROBADO", "PRECAUCION"):
            continue
        pk_m = str(obj_m.get("partido") or "").strip().upper()
        if not pk_m or pk_m in vistos_p_final:
            continue
        cuota_m = float(obj_m.get("cuota_ejecutable") or 0.0)
        prob_m = float(obj_m.get("probabilidad") or 0.0)
        aud_m = str(obj_m.get("auditoria_estado") or "UNICO").upper()
        if not evaluar_filtro_perfil(obj_m, perfil=perf_norm, relajado=True)[0]:
            continue
        if aud_m != "CONSENSO_DOBLE_IA" and verd_m == "PRECAUCION" and (
            not evaluar_filtro_perfil(obj_m, perfil=perf_norm, relajado=False)[0]
            or es_trampa_jugo_bajo(cuota_m, prob_m, perfil=perf_norm)
        ):
            continue
        tier_aud = 0 if aud_m == "CONSENSO_DOBLE_IA" else (1 if verd_m == "APROBADO" else 2)
        en_banda = 0 if (1.32 <= cuota_m <= 2.05) else 1
        sc_m = puntaje_calidad_pick(
            {
                **obj_m,
                "confianza": "ALTA" if tier_aud <= 1 else "MEDIA",
                "auditoria_estado": aud_m,
            },
            perfil=perf_norm,
        )
        rescate_por_partido.setdefault(pk_m, []).append(((tier_aud, en_banda, -sc_m), obj_m))

    for pk_m, lista_r in rescate_por_partido.items():
        lista_r.sort(key=lambda x: x[0])
        elegido_r = dict(lista_r[0][1])
        aud_r = str(elegido_r.get("auditoria_estado") or "UNICO").upper()
        verd_r = str(elegido_r.get("veredicto_conjunto") or "PRECAUCION").upper()
        elegido_r["accion_ia"] = "AJUSTADO_RESPALDO"
        elegido_r["confianza"] = "ALTA" if (aud_r == "CONSENSO_DOBLE_IA" or verd_r == "APROBADO") else "MEDIA"
        elegido_r["razon"] = str(elegido_r.get("nota_mercado") or elegido_r.get("razon") or "").strip()
        elegido_r.setdefault("riesgo", "")
        vistos_p_final.add(pk_m)
        sel_limpias.append(elegido_r)

    selecciones = sel_limpias

    # 2. Si pick_estrella fue vetado o no existe, promover el #1 de selecciones limpias
    if pick_estrella and pick_estrella.get("auditoria_estado") == "VETADO":
        pick_estrella = seleccionar_mejor_pick_estrella(selecciones, actual=None, perfil=perf_norm)
    elif not pick_estrella and selecciones:
        pick_estrella = seleccionar_mejor_pick_estrella(selecciones, actual=None, perfil=perf_norm)

    # 3. Construir bloque oficial unificado (1 pick por partido; si fue elegido, nunca puede figurar en trampas)
    partidos_recomendados_u = {str(s.get("partido") or "").strip().upper() for s in selecciones}
    if pick_estrella:
        partidos_recomendados_u.add(str(pick_estrella.get("partido") or "").strip().upper())

    alertas_limpias: list[dict] = []
    trampas_vistas: set[str] = set()
    trampas_motivo: dict[str, str] = {}
    for al in alertas:
        pk_al = str(al.get("partido") or "").strip().upper()
        if not pk_al or pk_al in trampas_vistas or pk_al in partidos_recomendados_u:
            continue
        trampas_vistas.add(pk_al)
        trampas_motivo[pk_al] = str(al.get("motivo") or "").strip()
        alertas_limpias.append(al)
    alertas = alertas_limpias
    trampas_set = trampas_vistas

    picks_oficiales_consenso = list(selecciones)
    partidos_en_cons = {str(s["partido"]) for s in picks_oficiales_consenso}
    if pick_estrella and str(pick_estrella["partido"]) not in partidos_en_cons:
        partidos_en_cons.add(str(pick_estrella["partido"]))
        picks_oficiales_consenso.insert(0, dict(pick_estrella))

    # Completar con el mejor mercado NO descartado y fuera de dominios rechazados para partidos
    # que no recibieron selección explícita ni veto global.
    opts_por_partido_comp: dict[str, list[dict]] = {}
    for mid_cat, item_cat in catalogo.items():
        opts_por_partido_comp.setdefault(str(item_cat["partido"]), []).append(item_cat)

    for pk_p, opts_cand in opts_por_partido_comp.items():
        pk_u = pk_p.strip().upper()
        if pk_p in partidos_en_cons or pk_u in trampas_set:
            continue
        doms_rej_p = dominios_rechazados_map.get(pk_u, {})
        elegibles_m: list[tuple[tuple[int, int, float], dict]] = []
        for item_cat in opts_cand:
            pid_c = str(item_cat.get("pick_id") or "")
            ev_c = eval_mercados_raw.get(pid_c)
            if ev_c and (
                str(ev_c.get("veredicto_conjunto") or "").upper() == "DESCARTADO"
                or str(ev_c.get("auditoria_estado") or "").upper() == "VETADO"
            ):
                continue
            if dominio_de_opcion(item_cat) in doms_rej_p:
                continue
            pasa_f_est, _ = evaluar_filtro_perfil(item_cat, perfil=perf_norm, relajado=False)
            pasa_f_rel = pasa_f_est or evaluar_filtro_perfil(item_cat, perfil=perf_norm, relajado=True)[0]
            if not pasa_f_rel:
                continue
            cuota_c = float(item_cat.get("cuota_ejecutable") or 0.0)
            prob_c = float(item_cat.get("probabilidad") or 0.0)
            es_of_m = 0 if item_cat.get("es_pick_oficial_motor") else 1
            en_banda_c = 0 if (1.32 <= cuota_c <= 2.25) else 1
            elegibles_m.append(((0 if pasa_f_est else 1, es_of_m, en_banda_c, -prob_c), item_cat))

        if elegibles_m:
            elegibles_m.sort(key=lambda x: x[0])
            item_best = elegibles_m[0][1]
            partidos_en_cons.add(pk_p)
            picks_oficiales_consenso.append({
                **item_best,
                "accion_ia": "MOTOR",
                "confianza": "MEDIA",
                "razon": "",
                "riesgo": "",
                "auditoria_estado": "UNICO",
                "auditoria_nota": "",
            })
        else:
            # Si 100% de las opciones de todos sus dominios fueron rechazadas, ahora sí marcar evitar
            trampas_set.add(pk_u)
            mot_neutro = "Sin mercados con valor suficiente en los tipos de apuesta evaluados para este partido."
            trampas_motivo[pk_u] = mot_neutro
            alertas.append({
                "partido": pk_p,
                "partido_completo": opts_cand[0].get("partido_completo") or pk_p,
                "motivo": mot_neutro,
            })

    # 4. Garantizar que combinada_ia concuerde 100% con picks_oficiales_consenso y no contenga partidos trampa
    mapa_of_cons = {str(p["partido"]): p for p in picks_oficiales_consenso}
    if combinada_ia:
        piernas_ok = []
        v_c1 = set()
        for pt in combinada_ia.get("piernas") or []:
            pk_pt = str(pt.get("partido") or "")
            if not pk_pt or pk_pt in v_c1 or pk_pt.upper() in trampas_set:
                continue
            if pk_pt in mapa_of_cons:
                v_c1.add(pk_pt)
                piernas_ok.append(dict(mapa_of_cons[pk_pt]))
        for p in picks_oficiales_consenso:
            if len(piernas_ok) >= 3:
                break
            if p["partido"] not in v_c1:
                v_c1.add(p["partido"])
                piernas_ok.append(dict(p))
        if len(piernas_ok) >= 2:
            ct1, pc1 = 1.0, 1.0
            for pt in piernas_ok:
                ct1 *= float(pt["cuota_ejecutable"])
                pc1 *= float(pt["probabilidad"])
            combinada_ia["piernas"] = piernas_ok
            combinada_ia["cuota_total"] = round(ct1, 2)
            combinada_ia["probabilidad_conjunta"] = round(pc1, 4)
        else:
            combinada_ia = None
    elif len(picks_oficiales_consenso) >= 2:
        piernas_auto = [dict(p) for p in picks_oficiales_consenso[:3]]
        ct1, pc1 = 1.0, 1.0
        for pt in piernas_auto:
            ct1 *= float(pt["cuota_ejecutable"])
            pc1 *= float(pt["probabilidad"])
        combinada_ia = {
            "titulo": "Combinada Recomendada",
            "razon": "Selecciones concordantes con el análisis completo de la jornada.",
            "cuota_total": round(ct1, 2),
            "probabilidad_conjunta": round(pc1, 4),
            "piernas": piernas_auto,
        }

    # Segunda combinada alternativa concordante y diversificada si hay >= 4 partidos oficiales en consenso
    combinada_alt_ia = None
    if len(picks_oficiales_consenso) >= 4 and combinada_ia:
        partido_estrella = str((pick_estrella or {}).get("partido") or "")
        ya_c1 = {p["partido"] for p in (combinada_ia.get("piernas") or [])}
        patas_c2 = [
            p for p in picks_oficiales_consenso
            if p["partido"] not in ya_c1 and p["partido"] != partido_estrella
        ][:3]
        if len(patas_c2) < 2:
            for p in picks_oficiales_consenso:
                if p["partido"] != partido_estrella and p["partido"] not in {x["partido"] for x in patas_c2}:
                    patas_c2.append(p)
                if len(patas_c2) >= 2:
                    break
        if len(patas_c2) >= 2:
            ct2, pc2 = 1.0, 1.0
            for pt2 in patas_c2:
                ct2 *= float(pt2["cuota_ejecutable"])
                pc2 *= float(pt2["probabilidad"])
            combinada_alt_ia = {
                "titulo": "Combinada Alternativa",
                "razon": "Segunda selección diversificada y concordante con el bloque oficial.",
                "cuota_total": round(ct2, 2),
                "probabilidad_conjunta": round(pc2, 4),
                "piernas": patas_c2,
            }

    # 5. V8 BLOQUE CONJUNTO POR TIPO DE APUESTA Y POR PARTIDO (100% coherente, 0 trampas, máx 1/partido)
    claves_mercado = ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")
    por_mercado_consenso: dict[str, list[dict]] = {k: [] for k in claves_mercado}
    por_partido_consenso: dict[str, dict] = {}

    # Agrupar todo el catálogo real por partido
    cat_por_partido: dict[str, list[dict]] = {}
    for mid_c, it_c in catalogo.items():
        cat_por_partido.setdefault(str(it_c["partido"]), []).append(it_c)

    for p_str, opts_p in cat_por_partido.items():
        p_up = p_str.strip().upper()
        gid_p = str(opts_p[0].get("game_id") or "")
        liga_p = opts_p[0].get("liga") or ""
        liga_nom_p = opts_p[0].get("liga_nombre") or ""
        p_comp = opts_p[0].get("partido_completo") or p_str
        es_evitar = p_up in trampas_set
        mot_evitar = trampas_motivo.get(p_up, "")
        pick_of = None if es_evitar else mapa_of_cons.get(p_str)

        mercados_eval_p: list[dict] = []
        elegidos_bucket_p: dict[str, dict] = {}

        for opt in opts_p:
            pid_o = opt["pick_id"]
            bkt = opt.get("tipo_apuesta") or CP.tipo_apuesta_bucket(opt.get("mercado"))
            dom_opt = dominio_de_opcion(opt)
            mot_dom_rej = (dominios_rechazados_map.get(p_up) or {}).get(dom_opt, "")
            es_of_este = bool(
                pick_of
                and opt.get("mercado") == pick_of.get("mercado")
                and opt.get("seleccion") == pick_of.get("seleccion")
            )
            ev_ia = eval_mercados_raw.get(pid_o)

            # Invariante 3: JAMÁS contaminar un mercado con la nota de otro dominio ni
            # sobrescribir un mercado APROBADO/CONSENSO_DOBLE_IA a DESCARTADO.
            if es_of_este:
                verd_f = "APROBADO"
                nota_f = (pick_of.get("razon") or (ev_ia or {}).get("nota_mercado") or "").strip()
            elif pick_of and CP.contradice_seleccion_partido(opt, pick_of):
                verd_f = "DESCARTADO"
                nota_f = f"Descartado por coherencia con la selección principal ({pick_of.get('seleccion')})."
            elif ev_ia is not None:
                verd_f = str(ev_ia.get("veredicto_conjunto") or "PRECAUCION").upper()
                nota_f = str(ev_ia.get("nota_mercado") or ev_ia.get("auditoria_nota") or "").strip()
            elif mot_dom_rej:
                # Este mercado pertenece específicamente a un dominio rechazado: usar SOLO la nota de ese dominio
                verd_f = "DESCARTADO"
                nota_f = mot_dom_rej
            elif es_evitar:
                verd_f = "DESCARTADO"
                nota_f = "Mercado sin respaldo suficiente en esta jornada."
            else:
                # Si el agente no emitió nota específica para esta familia pero pasa coherencia intra-partido
                verd_f = "APROBADO" if float(opt.get("probabilidad") or 0.0) >= 0.54 else "PRECAUCION"
                nota_f = ""

            item_mkt = {
                **opt,
                "veredicto_conjunto": verd_f,
                "nota_mercado": nota_f,
                "razon": nota_f,
                "riesgo": (pick_of.get("riesgo") if es_of_este and pick_of else ""),
                "es_pick_oficial": es_of_este,
                "auditoria_estado": (pick_of.get("auditoria_estado") if es_of_este and pick_of else (ev_ia or {}).get("auditoria_estado", "UNICO")),
                "auditoria_nota": (pick_of.get("auditoria_nota") if es_of_este and pick_of else (ev_ia or {}).get("auditoria_nota", "")),
            }
            mercados_eval_p.append(item_mkt)

            if not es_evitar and verd_f != "DESCARTADO":
                buckets_dest = [bkt]
                if bkt in ("OU25", "GOLES_OTROS"):
                    buckets_dest.append("GOLES")
                for bd in buckets_dest:
                    if bd not in por_mercado_consenso:
                        continue
                    prev = elegidos_bucket_p.get(bd)
                    if prev is None:
                        elegidos_bucket_p[bd] = item_mkt
                    else:
                        # Prioridad: pick oficial > APROBADO > mayor probabilidad
                        def _prio_b(x: dict):
                            return (
                                1 if x.get("es_pick_oficial") else 0,
                                2 if x.get("veredicto_conjunto") == "APROBADO" else 1,
                                float(x.get("probabilidad") or 0.0),
                            )
                        if _prio_b(item_mkt) > _prio_b(prev):
                            elegidos_bucket_p[bd] = item_mkt

        for bd, it_sel in elegidos_bucket_p.items():
            por_mercado_consenso[bd].append(it_sel)

        # Si el partido no fue evitado y no hubo cuota directa de tarjetas, incorporar la mejor proyección estadística calibrada en TARJETAS
        if not es_evitar and "TARJETAS" not in elegidos_bucket_p and gid_p:
            card_ref_t = next((cc for cc in (centro.get("partidos_cards") or []) if str(cc.get("game_id") or "") == gid_p), None)
            if card_ref_t:
                proys_t_ok = [
                    dict(pt)
                    for pt in (card_ref_t.get("proyecciones_tarjetas") or [])
                    if float(pt.get("probabilidad") or 0.0) >= 0.56
                ]
                if proys_t_ok:
                    top_t = proys_t_ok[0]
                    top_t.setdefault("veredicto_conjunto", "APROBADO")
                    top_t.setdefault("nota_mercado", top_t.get("nota_disciplina") or "")
                    por_mercado_consenso["TARJETAS"].append(top_t)

        # Ordenar mercados evaluados del partido: oficial primero, luego APROBADO, PRECAUCION, DESCARTADO
        ord_v = {"APROBADO": 0, "PRECAUCION": 1, "DESCARTADO": 2}
        mercados_eval_p.sort(
            key=lambda x: (
                0 if x.get("es_pick_oficial") else 1,
                ord_v.get(x.get("veredicto_conjunto"), 1),
                -(float(x.get("probabilidad") or 0.0)),
            )
        )
        entry_p = {
            "game_id": gid_p,
            "partido": p_str,
            "partido_completo": p_comp,
            "liga": liga_p,
            "liga_nombre": liga_nom_p,
            "evitar": es_evitar,
            "motivo_evitar": mot_evitar,
            "pick_oficial": pick_of,
            "mercados": mercados_eval_p,
        }
        if gid_p:
            por_partido_consenso[gid_p] = entry_p

    for bd in claves_mercado:
        por_mercado_consenso[bd].sort(
            key=lambda x: (
                0 if x.get("es_pick_oficial") else 1,
                0 if x.get("veredicto_conjunto") == "APROBADO" else 1,
                -(float(x.get("probabilidad") or 0.0)),
            )
        )

    ligas_cubiertas_real = sorted(
        {
            str(v.get("liga") or "").strip().lower()
            for v in por_partido_consenso.values()
            if v.get("liga")
        }
        | {
            str(p.get("liga") or "").strip().lower()
            for p in picks_oficiales_consenso
            if p.get("liga")
        }
    )
    resultado = {
        "ok": True,
        "version": "v12",
        "arquitectura_agente": "multi_agente_especialistas_v4",
        "prompt_version": PROMPT_VERSION,
        "especialistas_activos": list(especialistas_ok),
        "fingerprint": fp_jornada,
        "fecha": dossier["fecha"],
        "liga": liga,
        "ligas_analizadas": ligas_cubiertas_real,
        "cobertura_completa": set(ligas_dossier).issubset(set(ligas_cubiertas_real)),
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
        "combinada_alt_ia": combinada_alt_ia,
        "picks_oficiales": picks_oficiales_consenso,
        "selecciones": selecciones,
        "por_mercado": por_mercado_consenso,
        "por_partido": por_partido_consenso,
        "alertas_trampa": alertas[:MAX_ALERTAS_TRAMPA],
    }
    if not _es_sublote:
        if usar_bd:
            _persistir_analisis_en_bd(
                str(dossier["fecha"]),
                resultado,
                fingerprints_por_gid=fp_por_gid,
                congelados_por_gid=congelados_por_gid,
            )
        try:
            _escribir_json_atomico(cache_p, resultado)
        except Exception:
            pass
    return integrar_veredictos_congelados(resultado, congelados_por_gid, centro=centro, liga=liga) or resultado


def responder_chat_usuario(
    centro: dict,
    pregunta: str,
    *,
    historial_chat: list[dict] | None = None,
    riesgo_usuario: dict | None = None,
    bajas_por_partido: dict[str, dict] | None = None,
    memoria_sistema: dict | None = None,
    boleta_usuario: list[dict] | None = None,
    ligas_permitidas: set[str] | None = None,
    liga: str = "TODAS",
    partido_actual: str | None = None,
    modo: str = "consenso",
    usar_doble_agente: bool = True,
    perfil_usuario: dict | None = None,
) -> dict:
    """Chatbox Interactivo Doble IA (Analista + Auditor Escéptico) 100% conectado al motor matemático, V11 y V12."""
    q = str(pregunta or "").strip()
    if len(q) < 2:
        raise ValueError("Escribe una pregunta válida para el analista IA.")
    q = q[:600]

    modo_norm = str(modo or _leer_env("AGENTE_MODO", "consenso")).lower().strip()
    if modo_norm not in MODOS_AGENTE:
        modo_norm = "consenso"

    estado_provs = detectar_proveedores_disponibles(check_local=(modo_norm in ("consenso", "auto", "local", "ollama", "lmstudio")))
    if not estado_provs["activos"]:
        raise ValueError("No hay ningún proveedor IA configurado en el servidor (GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY u Ollama/LM Studio).")

    # Filtrar estrictamente el centro a las ligas permitidas por la suscripción del usuario
    centro_eff = centro
    if ligas_permitidas is not None:
        cards_all = centro.get("partidos_cards") or []
        centro_eff = dict(centro, partidos_cards=[c for c in cards_all if str(c.get("liga") or "") in ligas_permitidas])

    dossier, catalogo = _construir_dossier_jornada(
        centro_eff,
        None,
        liga=liga,
        perfil="equilibrado",
        bajas_por_partido=bajas_por_partido,
        memoria_sistema=memoria_sistema,
    )
    if not catalogo and not boleta_usuario:
        return {
            "ok": True,
            "respuesta": "No hay partidos disponibles con cuotas directas en tus ligas para esa fecha.",
            "picks": [],
            "combinada": None,
            "validacion_boleta": None,
            "auditoria_doble_ia": None,
            "modelo_ia": "motor_sin_catalogo",
        }

    # Enriquecer cada pata de la boleta enviada por el usuario con datos reales del motor + V11 + V12
    boleta_ctx: list[dict] = []
    if boleta_usuario:
        import centro_pronosticos as CP
        mem_mkt = (memoria_sistema or {}).get("por_mercado_global") or {}
        cards_by_p = {str(c.get("partido") or "").strip().upper(): c for c in (centro_eff.get("partidos_cards") or [])}
        for pt in boleta_usuario[:8]:
            p_nom = str(pt.get("partido") or "").strip()
            mkt_p = str(pt.get("mercado") or "").strip()
            sel_p = str(pt.get("seleccion") or "").strip()
            card_m = cards_by_p.get(p_nom.upper())
            mkt_real = None
            if card_m:
                for mm in card_m.get("mercados") or []:
                    if str(mm.get("mercado") or "").upper() == mkt_p.upper() and (not sel_p or str(mm.get("seleccion") or "").upper() == sel_p.upper()):
                        mkt_real = mm
                        break
            st_v11 = (mem_mkt.get(CP._mercado_memoria_key(mkt_p)) or {}).get("estado_acierto", "NEUTRO") if hasattr(CP, "_mercado_memoria_key") else "NEUTRO"
            boleta_ctx.append({
                "partido": p_nom,
                "mercado": mkt_p,
                "seleccion": sel_p,
                "cuota_usuario": pt.get("cuota") or (mkt_real.get("cuota_ejecutable") if mkt_real else None),
                "prob_modelo_pct": round(float(mkt_real["probabilidad"]) * 100, 1) if (mkt_real and mkt_real.get("probabilidad") is not None) else None,
                "ev_pct": round(float(mkt_real["ev_real"]) * 100, 1) if (mkt_real and mkt_real.get("ev_real") is not None) else None,
                "coherencia": (mkt_real.get("coherencia") or {}).get("estado") if mkt_real else None,
                "estado_mercado_v11": st_v11,
                "partido_cerrado_o_fin": bool(card_m and (card_m.get("completado") or card_m.get("en_juego_o_finalizado"))),
                "pick_oficial_motor": (card_m.get("pick_duro") or {}).get("seleccion") if (card_m and (card_m.get("pick_duro") or {}).get("disponible")) else None,
            })

    ctx_riesgo = {
        "bankroll": (riesgo_usuario or {}).get("bankroll"),
        "exposicion_disponible": (riesgo_usuario or {}).get("exposicion_disponible"),
        "riesgo_maximo_diario": (riesgo_usuario or {}).get("riesgo_maximo_diario"),
    }
    hist_corto = [
        {"rol": str(m.get("role") or "user"), "texto": str(m.get("contenido") or "")[:300]}
        for m in (historial_chat or [])[-6:]
    ]

    partido_enfoque = None
    if partido_actual:
        pa_s = str(partido_actual).strip()
        for p_doc in dossier.get("partidos") or []:
            if str(p_doc.get("game_id") or "") == pa_s or str(p_doc.get("partido") or "").upper() == pa_s.upper():
                partido_enfoque = {"game_id": p_doc.get("game_id"), "equipos": p_doc.get("equipos"), "liga": p_doc.get("liga")}
                break

    perfil_activo = bool(perfil_usuario and perfil_usuario.get("activo_ia"))
    perfil_ctx = None
    if perfil_activo:
        perfil_ctx = {
            "liquidados": perfil_usuario.get("liquidados"),
            "tasa_acierto": perfil_usuario.get("tasa_acierto"),
            "estilo_ticket": perfil_usuario.get("estilo_ticket"),
            "promedio_patas": perfil_usuario.get("promedio_patas"),
            "cuota_media_pata": perfil_usuario.get("cuota_media_pata"),
            "mercados_fuertes": perfil_usuario.get("mercados_fuertes") or [],
            "mercados_debiles": perfil_usuario.get("mercados_debiles") or [],
            "ligas_fuertes": perfil_usuario.get("ligas_fuertes") or [],
            "alertas_propias": perfil_usuario.get("alertas_propias") or [],
            "resumen": perfil_usuario.get("resumen_prompt") or "",
        }

    prompt = (
        "Eres el Analista Cuantitativo Interactivo de Fútbol Parley Lab. "
        "Responde al usuario en español claro y directo basándote EXCLUSIVAMENTE en los hechos reales del DOSSIER, "
        "la memoria histórica V11 (`ALTO_ACIERTO` / `CUARENTENA` / `patrones_fallo_7d`), la BOLETA_USUARIO (si existe) "
        "y el CATÁLOGO cerrado (IDs M1..Mn).\n"
        "REGLAS INVIOLABLES:\n"
        "1. JAMÁS inventes partidos, equipos, lesiones, cuotas ni probabilidades fuera del DOSSIER.\n"
        "2. Toda selección, aprobación o reemplazo recomendado debe usar EXCLUSIVAMENTE IDs exactos del catálogo (ej. 'M1', 'M4').\n"
        "3. En 'combinada_ids', NUNCA repitas dos IDs del mismo partido ni pongas más de 4 selecciones.\n"
        "4. Si viene BOLETA_USUARIO (o el usuario escribe picks para validar), evalúa CADA pata en 'evaluacion_patas' "
        "con veredicto 'APROBADO', 'PRECAUCION' o 'CAMBIAR' usando probabilidad real, coherencia, estado V11 y correlación; "
        "si una pata es débil o está en CUARENTENA, propón un 'reemplazo_id' exacto del catálogo.\n"
        "5. Si el usuario pregunta por TARJETAS, usa los datos reales de 'tarjetas_modelo' (tarjetas esperadas, disciplina de cada equipo, faltas, árbitro y probabilidades de Más/Menos 3.5, 4.5, 5.5 y Roja); aclara si la línea es proyección estadística del modelo cuando no haya cuota publicada.\n"
        "6. Usa SIEMPRE español ('Más de'/'Menos de', nunca 'Over'/'Under') y prioriza mercados 'ALTO_ACIERTO' evitando 'CUARENTENA'.\n"
        "7. Si PERFIL_PERSONAL_USUARIO no es null, adapta tus sugerencias y alertas al historial real de ese usuario "
        "(priorizando entre los picks sólidos del catálogo los mercados, ligas y tamaño de combinada donde mejor rinde, y advirtiéndole con tacto si incluye un mercado débil suyo), "
        "pero JAMÁS recomiendes una mala apuesta solo por costumbre del usuario.\n"
        "Devuelve SOLO un objeto JSON con esta estructura exacta:\n"
        "{\n"
        '  "respuesta": "Explicación clara y directa con los números reales del motor.",\n'
        '  "veredicto_boleta": "APROBADO | PRECAUCION | CAMBIAR_PATAS | null",\n'
        '  "evaluacion_patas": [\n'
        '    {"partido": "CHE vs AST", "mercado": "Total OVER 2.5", "seleccion": "Más de 2.5 Goles", "veredicto": "APROBADO", "motivo": "1 frase con datos reales.", "reemplazo_id": null}\n'
        "  ],\n"
        '  "picks_ids": ["M1", "M2"],\n'
        '  "combinada_ids": ["M1", "M3"],\n'
        '  "nota_combinada": "Breve opinión de solidez/riesgo o vacío si no aplica."\n'
        "}\n\n"
        f"PARTIDO_EN_PANTALLA_USUARIO: {json.dumps(partido_enfoque, ensure_ascii=False)}\n"
        f"PERFIL_PERSONAL_USUARIO: {json.dumps(perfil_ctx, ensure_ascii=False)}\n"
        f"BOLETA_USUARIO_A_VALIDAR: {json.dumps(boleta_ctx, ensure_ascii=False)}\n"
        f"HISTORIAL_RECIENTE: {json.dumps(hist_corto, ensure_ascii=False)}\n"
        f"PREGUNTA_USUARIO: {q}\n"
        f"DOSSIER_Y_CATALOGO_REAL: {json.dumps(dossier, ensure_ascii=False)}"
    )

    cadena_an, cadena_au = _resolver_cadenas_router(modo_norm, estado_provs)
    raw, modelo_usado, prov_usado = _llamar_router_json(
        prompt,
        cadena=cadena_an,
        rol="analista",
        temperatura=0.22,
    )

    def _hidratar_item(mid: str) -> dict | None:
        it = catalogo.get(str(mid or "").strip().upper())
        if not it:
            return None
        return {
            "id": str(mid).strip().upper(),
            "pick_id": str(mid).strip().upper(),
            "game_id": it.get("game_id"),
            "liga": it.get("liga"),
            "partido": it.get("partido"),
            "partido_completo": it.get("partido_completo") or it.get("partido"),
            "mercado": it.get("mercado"),
            "seleccion": it.get("seleccion"),
            "linea": it.get("linea"),
            "cuota_ejecutable": float(it.get("cuota_ejecutable") or 1.0),
            "probabilidad": float(it.get("probabilidad") or 0.0),
            "ev_real": it.get("ev_real"),
            "bookmaker": it.get("bookmaker"),
            "auditoria_estado": "APROBADO",
            "auditoria_nota": "",
        }

    picks_ok: list[dict] = []
    vistos_pk: set[str] = set()
    for mid in (raw.get("picks_ids") or [])[:8]:
        it = _hidratar_item(str(mid))
        if it and it["id"] not in vistos_pk:
            vistos_pk.add(it["id"])
            picks_ok.append(it)

    piernas_comb: list[dict] = []
    partidos_comb: set[str] = set()
    for mid in (raw.get("combinada_ids") or [])[:4]:
        it = _hidratar_item(str(mid))
        if not it:
            continue
        p_key = str(it.get("partido") or "")
        if p_key in partidos_comb:
            continue
        partidos_comb.add(p_key)
        piernas_comb.append(it)

    # Evaluacion estructurada de boleta del usuario (si aplica)
    validacion_boleta = None
    ev_patas_raw = raw.get("evaluacion_patas") or []
    verd_bol = str(raw.get("veredicto_boleta") or "").strip().upper()
    if boleta_ctx or ev_patas_raw:
        patas_val = []
        for ep in ev_patas_raw[:8]:
            if not isinstance(ep, dict):
                continue
            v_p = str(ep.get("veredicto") or "PRECAUCION").strip().upper()
            if v_p not in ("APROBADO", "PRECAUCION", "CAMBIAR"):
                v_p = "PRECAUCION"
            rep_id = str(ep.get("reemplazo_id") or "").strip().upper()
            rep_item = _hidratar_item(rep_id) if rep_id else None
            patas_val.append({
                "partido": str(ep.get("partido") or ""),
                "mercado": str(ep.get("mercado") or ""),
                "seleccion": str(ep.get("seleccion") or ""),
                "veredicto": v_p,
                "motivo": str(ep.get("motivo") or "").strip(),
                "reemplazo": rep_item,
            })
        if verd_bol not in ("APROBADO", "PRECAUCION", "CAMBIAR_PATAS"):
            if any(x["veredicto"] == "CAMBIAR" for x in patas_val):
                verd_bol = "CAMBIAR_PATAS"
            elif any(x["veredicto"] == "PRECAUCION" for x in patas_val):
                verd_bol = "PRECAUCION"
            else:
                verd_bol = "APROBADO"
        validacion_boleta = {
            "veredicto": verd_bol,
            "patas": patas_val,
        }

    # Paso 2 (DOBLE MODELO IA): Auditor Escéptico independiente sobre picks/combinada propuestos
    auditoria_doble_ia = None
    cands_audit_map: dict[str, dict] = {}
    for p in picks_ok + piernas_comb:
        cands_audit_map[p["id"]] = p
    if usar_doble_agente and cands_audit_map and cadena_au:
        try:
            comb_tmp = {"piernas": piernas_comb} if len(piernas_comb) >= 2 else None
            verds_aud, mdl_aud, tipo_aud = _ejecutar_auditor_esceptico(
                dossier=dossier,
                candidatos_auditar=list(cands_audit_map.values()),
                combinada_ia=comb_tmp,
                cadena_auditor=cadena_au,
                prov_analista=prov_usado,
                modelo_analista=modelo_usado,
            )
            vetados_ids: set[str] = set()
            for p in picks_ok + piernas_comb:
                va = verds_aud.get(p["id"])
                if va:
                    p["auditoria_estado"] = va["veredicto"]
                    p["auditoria_nota"] = va.get("nota") or ""
                    if va["veredicto"] == "VETADO":
                        vetados_ids.add(p["id"])
            if vetados_ids:
                piernas_comb = [p for p in piernas_comb if p["id"] not in vetados_ids]
            nota_aud_c = (verds_aud.get("_COMBINADA") or {}).get("nota") or ""
            auditoria_doble_ia = {
                "activo": True,
                "tipo": tipo_aud,
                "modelo_auditor": mdl_aud,
                "vetados": len(vetados_ids),
                "nota_combinada": nota_aud_c,
            }
        except Exception:
            auditoria_doble_ia = {"activo": False, "tipo": "UNICO", "vetados": 0, "nota_combinada": ""}

    combinada = None
    if len(piernas_comb) >= 2:
        ct = 1.0
        pc = 1.0
        for p in piernas_comb:
            ct *= float(p["cuota_ejecutable"])
            pc *= float(p["probabilidad"] or 0.5)
        nota_c = str(raw.get("nota_combinada") or "").strip()
        if auditoria_doble_ia and auditoria_doble_ia.get("nota_combinada"):
            nota_c = f"{nota_c} · Auditor: {auditoria_doble_ia['nota_combinada']}".strip(" ·")
        combinada = {
            "num_piernas": len(piernas_comb),
            "cuota_total": round(ct, 2),
            "probabilidad_conjunta": round(pc, 4),
            "ev_estimado": round(pc * ct - 1.0, 4),
            "nota": nota_c,
            "piernas": piernas_comb,
        }

    resp_txt = str(raw.get("respuesta") or "").strip()
    if not resp_txt:
        resp_txt = "Aquí tienes el análisis respaldado por las estadísticas y cuotas directas del motor."

    return {
        "ok": True,
        "respuesta": resp_txt,
        "picks": picks_ok,
        "combinada": combinada,
        "validacion_boleta": validacion_boleta,
        "auditoria_doble_ia": auditoria_doble_ia,
        "adaptado_usuario": perfil_activo,
        "modelo_ia": f"{prov_usado}:{modelo_usado}",
    }


def personalizar_picks_agente_para_usuario(res_ia: dict | None, perfil_usuario: dict | None) -> dict | None:
    """Agrega una capa ligera de adaptación personal (sin mutar la caché global ni gastar llamadas LLM extra)."""
    if not isinstance(res_ia, dict) or not res_ia.get("ok"):
        return res_ia
    if not isinstance(perfil_usuario, dict) or not perfil_usuario.get("activo_ia"):
        return res_ia

    fuertes = {str(m.get("mercado") or "").lower() for m in (perfil_usuario.get("mercados_fuertes") or [])}
    debiles = {str(m.get("mercado") or "").lower() for m in (perfil_usuario.get("mercados_debiles") or [])}
    ligas_f = {str(l.get("liga") or "").lower() for l in (perfil_usuario.get("ligas_fuertes") or [])}
    cuo_pref = perfil_usuario.get("cuota_media_pata")

    def _fam(mkt: str) -> str:
        u = str(mkt or "").upper()
        if u == "1X2":
            return "1x2"
        if "CÓRNER" in u or "CORNER" in u:
            return "córners"
        if "TARJETA" in u or "ROJA" in u:
            return "tarjetas"
        if "OVER" in u or "UNDER" in u or "MÁS DE" in u or "MENOS DE" in u:
            return "goles más/menos"
        if "AMBOS" in u or "BTTS" in u:
            return "ambos anotan"
        if "DOBLE" in u:
            return "doble oportunidad"
        if "SIN EMPATE" in u or "DNB" in u:
            return "sin empate"
        if "HÁNDICAP" in u or "HANDICAP" in u or u.startswith("AH"):
            return "hándicap"
        return u.lower()

    picks_base = list(res_ia.get("picks_oficiales") or res_ia.get("selecciones") or [])
    puntuados: list[tuple[float, dict]] = []
    for pk in picks_base:
        if not isinstance(pk, dict):
            continue
        sc = float(pk.get("probabilidad") or 0.5) * 100.0
        fm = _fam(pk.get("mercado") or "")
        lg_n = str(pk.get("liga_nombre") or pk.get("liga") or "").lower()
        if fm in fuertes:
            sc += 18.0
        elif fm in debiles:
            sc -= 15.0
        if lg_n and lg_n in ligas_f:
            sc += 8.0
        if cuo_pref and pk.get("cuota"):
            try:
                diff = abs(float(pk["cuota"]) - float(cuo_pref))
                if diff <= 0.35:
                    sc += 5.0
            except Exception:
                pass
        puntuados.append((sc, pk))
    puntuados.sort(key=lambda x: -x[0])
    afines = [p for _, p in puntuados[:3]]

    estilo_map = {
        "SIMPLE": "apuestas simples",
        "COMBINADA_CORTA": "combinadas cortas (2-3 patas)",
        "PARLEY_LARGO": "parleys largos (4+ patas)",
    }
    est_lbl = estilo_map.get(str(perfil_usuario.get("estilo_ticket") or ""), "tus tickets")
    ac_pct = round(float(perfil_usuario.get("tasa_acierto") or 0.0) * 100.0, 0)
    nota_parts = [f"Adaptado a tus {perfil_usuario.get('liquidados')} tickets liquidados ({ac_pct:.0f}% acierto · {est_lbl})."]
    if perfil_usuario.get("mercados_fuertes"):
        nota_parts.append(
            "Tus mercados fuertes: " + ", ".join(m["mercado"] for m in perfil_usuario["mercados_fuertes"][:2]) + "."
        )
    if perfil_usuario.get("alertas_propias"):
        nota_parts.append(perfil_usuario["alertas_propias"][0])

    out = dict(res_ia)
    out["adaptado_usuario"] = True
    out["recomendacion_personal"] = {
        "activo": True,
        "liquidados": perfil_usuario.get("liquidados"),
        "tasa_acierto": perfil_usuario.get("tasa_acierto"),
        "estilo_ticket": perfil_usuario.get("estilo_ticket"),
        "nota": " ".join(nota_parts),
        "picks_afines": afines,
        "alertas_propias": perfil_usuario.get("alertas_propias") or [],
    }
    return out


def fusionar_resultados_agente(
    resultados: list[dict],
    *,
    liga_objetivo: str | None = None,
    ligas_esperadas: list[str] | set[str] | None = None,
) -> dict | None:
    """Fusiona análisis V8/V12 de distintos lotes o ligas de la misma fecha en un único bloque coherente."""
    validos = [r for r in (resultados or []) if isinstance(r, dict) and r.get("ok")]
    if not validos:
        return None
    if len(validos) == 1:
        res0 = dict(validos[0])
        if not res0.get("ligas_analizadas"):
            res0["ligas_analizadas"] = sorted(
                {
                    str(v.get("liga") or "").strip().lower()
                    for v in (res0.get("por_partido") or {}).values()
                    if isinstance(v, dict) and v.get("liga")
                }
                | {
                    str(p.get("liga") or "").strip().lower()
                    for p in (res0.get("picks_oficiales") or [])
                    if isinstance(p, dict) and p.get("liga")
                }
            )
        if ligas_esperadas is not None:
            esp = {str(x).strip().lower() for x in ligas_esperadas if str(x).strip()}
            res0["cobertura_completa"] = esp.issubset(set(res0["ligas_analizadas"]))
        return res0

    # Ordenar del más reciente al más antiguo para que la última revisión de una liga mande
    claves_m = ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")
    por_partido: dict[str, dict] = {}
    trampas_map: dict[str, dict] = {}
    picks_map: dict[str, dict] = {}
    sels_map: dict[str, dict] = {}
    por_mkt_map: dict[str, dict[str, dict]] = {k: {} for k in claves_m}
    resumenes: list[str] = []
    ligas_fuente: list[str] = []
    ligas_reales: set[str] = set()

    for r in validos:
        lg = str(r.get("liga") or "TODAS")
        if lg not in ligas_fuente:
            ligas_fuente.append(lg)
        for lg_a in r.get("ligas_analizadas") or []:
            s_lg = str(lg_a or "").strip().lower()
            if s_lg and s_lg != "todas":
                ligas_reales.add(s_lg)
        rj = str(r.get("resumen_jornada") or "").strip()
        if rj and rj not in resumenes:
            resumenes.append(rj)
        gids_nuevos_este: set[str] = set()
        partidos_nuevos_este: set[str] = set()
        for gid, entry in (r.get("por_partido") or {}).items():
            gid_k = str(gid).strip()
            if gid_k and gid_k not in por_partido:
                por_partido[gid_k] = entry
                gids_nuevos_este.add(gid_k.upper())
                if isinstance(entry, dict):
                    if entry.get("liga"):
                        ligas_reales.add(str(entry["liga"]).strip().lower())
                    pk_e = str(entry.get("partido") or "").strip().upper()
                    if pk_e:
                        partidos_nuevos_este.add(pk_e)
        gids_autorizados = {str(g).strip().upper() for g in por_partido}
        partidos_autorizados = {
            str(e.get("partido") or "").strip().upper()
            for e in por_partido.values()
            if isinstance(e, dict) and e.get("partido")
        }
        for al in (r.get("alertas_trampa") or []):
            pk = str(al.get("partido") or "").strip().upper()
            if not pk or pk in trampas_map or pk in picks_map:
                continue
            # No dejar que una alerta vieja pise un partido ya decidido como jugable en un resultado más reciente
            if pk in partidos_autorizados and pk not in partidos_nuevos_este:
                continue
            trampas_map[pk] = al
        for p in (r.get("picks_oficiales") or []):
            pk_g = str(p.get("game_id") or p.get("partido") or "").strip().upper()
            pk_p = str(p.get("partido") or "").strip().upper()
            if not pk_g or pk_g in picks_map:
                continue
            if pk_g in gids_autorizados and pk_g not in gids_nuevos_este:
                continue
            picks_map[pk_g] = p
            if pk_p:
                trampas_map.pop(pk_p, None)
            if p.get("liga"):
                ligas_reales.add(str(p["liga"]).strip().lower())
        for s in (r.get("selecciones") or []):
            pk_g = str(s.get("game_id") or s.get("partido") or "").strip().upper()
            if not pk_g or pk_g in sels_map:
                continue
            if pk_g in gids_autorizados and pk_g not in gids_nuevos_este:
                continue
            sels_map[pk_g] = s
            if s.get("liga"):
                ligas_reales.add(str(s["liga"]).strip().lower())
        for k in claves_m:
            for item in (r.get("por_mercado") or {}).get(k) or []:
                pk_g = str(item.get("game_id") or item.get("partido") or "").strip().upper()
                pk_p = str(item.get("partido") or "").strip().upper()
                if not pk_g or pk_g in por_mkt_map[k] or pk_p in trampas_map:
                    continue
                if pk_g in gids_autorizados and pk_g not in gids_nuevos_este:
                    continue
                por_mkt_map[k][pk_g] = item

    ord_aud = {"CONSENSO_DOBLE_IA": 0, "PRECAUCION": 1, "UNICO": 2, "VETADO": 3}
    ord_conf = {"ALTA": 0, "MEDIA": 1, "MODERADA": 2}

    def _rank_pick_global(x: dict):
        return (
            ord_aud.get(str(x.get("auditoria_estado") or "UNICO"), 2),
            ord_conf.get(str(x.get("confianza") or "MEDIA").upper(), 1),
            0 if str(x.get("accion_ia") or "") != "MOTOR" else 1,
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("ev_real") or -1.0)),
        )

    from app.agents.guardrails import (
        clave_ranking_pick,
        construir_combinada_optima,
        seleccionar_mejor_pick_estrella,
    )

    perf_merge = str(validos[0].get("perfil") or "seguro")
    picks_of = sorted(picks_map.values(), key=lambda x: clave_ranking_pick(x, perfil=perf_merge))
    sels = sorted(sels_map.values(), key=lambda x: clave_ranking_pick(x, perfil=perf_merge))

    # Invariante absoluto: Pick Estrella JAMÁS puede contradecir al pick_oficial vigente del mismo partido
    # (impide que un snapshot antiguo en caché cuele un pick distinto al de por_partido[game_id]).
    cands_est: list[dict] = []
    for r in validos:
        pe_r = r.get("pick_estrella")
        if not isinstance(pe_r, dict):
            continue
        pk_g = str(pe_r.get("game_id") or pe_r.get("partido") or "").strip().upper()
        pk_p = str(pe_r.get("partido") or "").strip().upper()
        if not pk_g or pk_p in trampas_map:
            continue
        if str(pe_r.get("auditoria_estado") or "").upper() == "VETADO":
            continue
        vigente = picks_map.get(pk_g)
        if not vigente:
            continue
        if (
            str(vigente.get("mercado") or "") == str(pe_r.get("mercado") or "")
            and str(vigente.get("seleccion") or "") == str(pe_r.get("seleccion") or "")
        ):
            cands_est.append(vigente)
    pick_est = seleccionar_mejor_pick_estrella(
        cands_est + picks_of,
        perfil=perf_merge,
    )

    por_mercado = {
        k: sorted(
            por_mkt_map[k].values(),
            key=lambda x: (0 if x.get("es_pick_oficial") else 1, -(float(x.get("probabilidad") or 0.0))),
        )
        for k in claves_m
    }

    # Construir combinada principal diversificada por liga priorizando Consenso Doble IA + Confianza ALTA
    comb1 = construir_combinada_optima(
        picks_of,
        pick_estrella=pick_est,
        titulo="Combinada Recomendada",
        razon="Selecciones más sólidas y concordantes entre todas las competiciones analizadas.",
        perfil=perf_merge,
    )

    comb2 = None
    if len(picks_of) >= 4 and comb1:
        ya_c1 = {str(p.get("partido") or "") for p in comb1["piernas"]}
        if pick_est and pick_est.get("partido"):
            ya_c1.add(str(pick_est["partido"]))
        comb2 = construir_combinada_optima(
            picks_of,
            pick_estrella=None,
            titulo="Combinada Alternativa",
            razon="Segunda selección diversificada y concordante con el bloque oficial.",
            perfil=perf_merge,
            excluir_partidos=ya_c1,
        )

    # Consolidar métricas de auditoría reales de todos los lotes
    aud_activa = any(bool((r.get("auditoria") or {}).get("activa")) for r in validos)
    mdl_aud_real = next((str(r.get("modelo_auditor") or "") for r in validos if r.get("modelo_auditor")), "")
    tipo_aud_real = next(
        (str((r.get("auditoria") or {}).get("tipo") or "") for r in validos if (r.get("auditoria") or {}).get("activa")),
        "DESACTIVADA",
    )
    aud_global = {
        "activa": aud_activa,
        "tipo": tipo_aud_real,
        "modelo_analista": str(validos[0].get("modelo_ia") or ""),
        "modelo_auditor": mdl_aud_real,
        "aprobados": sum(1 for s in sels if s.get("auditoria_estado") == "CONSENSO_DOBLE_IA"),
        "reemplazados": sum(int((r.get("auditoria") or {}).get("reemplazados") or 0) for r in validos),
        "precaucion": sum(1 for s in sels if s.get("auditoria_estado") == "PRECAUCION"),
        "vetados": sum(int((r.get("auditoria") or {}).get("vetados") or 0) for r in validos),
    }

    fps_por_liga: dict[str, str] = {}
    for r in validos:
        lg_fp = str(r.get("liga") or "TODAS")
        if r.get("fingerprint") and lg_fp not in fps_por_liga:
            fps_por_liga[lg_fp] = str(r["fingerprint"])

    ligas_reales_ord = sorted(ligas_reales)
    if ligas_esperadas is not None:
        esp_set = {str(x).strip().lower() for x in ligas_esperadas if str(x).strip()}
        cobertura_ok = esp_set.issubset(ligas_reales)
    else:
        cobertura_ok = all(bool(r.get("cobertura_completa", True)) for r in validos)

    if liga_objetivo:
        liga_final = liga_objetivo
    elif "TODAS" in ligas_fuente:
        liga_final = "TODAS"
    elif len(ligas_reales_ord) == 1:
        liga_final = ligas_reales_ord[0]
    else:
        liga_final = "PARCIAL"

    from app.agents.types import DOMINIOS_ESPECIALISTAS

    esp_union_set: set[str] = set()
    for r in validos:
        for d_e in r.get("especialistas_activos") or []:
            if d_e:
                esp_union_set.add(str(d_e))
    esp_union = [d for d in DOMINIOS_ESPECIALISTAS if d in esp_union_set] or sorted(esp_union_set)

    base0 = dict(validos[0])
    base0.update({
        "ok": True,
        "version": "v12",
        "especialistas_activos": esp_union,
        "fingerprints_por_liga": fps_por_liga,
        "liga": liga_final,
        "ligas_analizadas": ligas_reales_ord,
        "cobertura_completa": cobertura_ok,
        "modelo_auditor": mdl_aud_real,
        "auditoria": aud_global,
        "from_cache": all(bool(r.get("from_cache")) for r in validos),
        "resumen_jornada": " ".join(resumenes[:2]),
        "pick_estrella": pick_est,
        "combinada_ia": comb1,
        "combinada_alt_ia": comb2,
        "picks_oficiales": picks_of,
        "selecciones": sels,
        "por_mercado": por_mercado,
        "por_partido": por_partido,
        "alertas_trampa": list(trampas_map.values())[:MAX_ALERTAS_TRAMPA],
    })
    return base0


def obtener_cache_agente_reciente(
    fecha: str,
    *,
    perfil: str = "seguro",
    liga: str = "TODAS",
    modo: str = "consenso",
    ttl_seg: int = 3600,
    ligas_esperadas: list[str] | set[str] | None = None,
    usar_bd: bool | None = None,
) -> dict | None:
    """Lee análisis vigente (< 50 ms, 0 llamadas externas) priorizando BD persistente (`analisis_partido_ia`).

    - Fuente primaria: tabla `analisis_partido_ia` en PostgreSQL 16 / SQLite (no caduca por reloj ni al reiniciar Docker).
    - Respaldo: archivos `cache/agente_ia_*.json` recientes fusionados cuando faltan registros en BD.
    - Si se solicita `liga='TODAS'` con `ligas_esperadas`, exige cobertura real de todas las ligas activas.
    """
    if not fecha:
        return None
    check_bd = (CACHE_DIR == _DEFAULT_CACHE_DIR) if usar_bd is None else bool(usar_bd)
    bd_res: dict | None = None
    if check_bd:
        try:
            from app.repositories.agent_analysis_repository import AgentAnalysisRepository

            bd_res = AgentAnalysisRepository().ensamblar_resultado_desde_bd(
                str(fecha),
                perfil=perfil,
                modo=modo,
                liga=liga,
                ligas_esperadas=ligas_esperadas,
            )
        except Exception:
            bd_res = None

    if bd_res and bd_res.get("ok"):
        # Fuente única de verdad: si BD (`analisis_partido_ia`) ya cubre el alcance solicitado,
        # devolverla directamente SIN mezclar archivos JSON zombis de corridas anteriores.
        if str(liga).upper() != "TODAS" or not ligas_esperadas or bool(bd_res.get("cobertura_completa")):
            return bd_res

    ahora = time.time()
    hallados_por_liga: dict[str, tuple[float, dict]] = {}
    if CACHE_DIR.exists():
        try:
            for p in CACHE_DIR.glob("agente_ia_*.json"):
                try:
                    mt = p.stat().st_mtime
                    if (ahora - mt) > ttl_seg:
                        continue
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if not isinstance(data, dict) or not data.get("ok"):
                        continue
                    if str(data.get("fecha") or "") != str(fecha):
                        continue
                    if data.get("version") != "v12":
                        continue
                    if str(data.get("perfil") or "seguro") != str(perfil):
                        continue
                    if str(data.get("modo") or "consenso") != str(modo):
                        continue
                    if str(data.get("instruccion") or "").strip():
                        continue
                    lg_d = str(data.get("liga") or "TODAS").upper()
                    if str(liga).upper() != "TODAS" and lg_d not in (str(liga).upper(), "TODAS"):
                        continue
                    data["from_cache"] = True
                    prev_lg = hallados_por_liga.get(lg_d)
                    if prev_lg is None or mt > prev_lg[0]:
                        hallados_por_liga[lg_d] = (mt, data)
                except Exception:
                    continue
        except Exception:
            pass

    hallados = sorted(hallados_por_liga.values(), key=lambda x: -x[0])
    if not bd_res and not hallados:
        return None
    fuentes_merge = ([bd_res] if bd_res else []) + [d for _, d in hallados]
    fusion = fusionar_resultados_agente(
        fuentes_merge,
        liga_objetivo=liga if str(liga).upper() != "TODAS" else None,
        ligas_esperadas=ligas_esperadas,
    )
    if not fusion:
        return None
    if bd_res and bd_res.get("from_db"):
        fusion["from_db"] = True
    if str(liga).upper() == "TODAS" and ligas_esperadas:
        esp_set = {str(x).strip().lower() for x in ligas_esperadas if str(x).strip()}
        cub_set = {str(x).strip().lower() for x in (fusion.get("ligas_analizadas") or []) if str(x).strip()}
        if esp_set and not esp_set.issubset(cub_set):
            return None
    return fusion


def integrar_veredictos_congelados(
    res_agente: dict | None,
    congelados_por_gid: dict[str, dict] | None,
    *,
    centro: dict | None = None,
    liga: str = "TODAS",
) -> dict | None:
    """Plan V12: inyecta e inmutabiliza los veredictos IA ya congelados (T-30m) dentro del bloque del Agente.

    - Un partido con veredicto congelado conserva EXACTAMENTE ese veredicto (pick_oficial, evitar, por_mercado).
    - Partidos ya iniciados o finalizados se preservan en `por_partido` (consulta), pero no se ofrecen en picks activos.
    - Si todos los partidos de la liga están en ventana congelada T-30m..T-2m, devuelve sus veredictos sin llamar al LLM.
    """
    if not isinstance(congelados_por_gid, dict) or not congelados_por_gid:
        return res_agente

    cards_idx = {
        str(c.get("game_id") or "").strip(): c
        for c in ((centro or {}).get("partidos_cards") or [])
        if c.get("game_id")
    }
    verds_validos: list[tuple[str, dict, bool]] = []
    for gid, snap in congelados_por_gid.items():
        if not isinstance(snap, dict):
            continue
        verd = snap.get("veredicto_agente")
        if not isinstance(verd, dict) or not verd.get("partido"):
            continue
        lg_v = str(verd.get("liga") or snap.get("liga") or "")
        if liga and liga != "TODAS" and lg_v != liga:
            continue
        card_c = cards_idx.get(str(gid))
        en_juego_o_fin = bool(card_c and (card_c.get("completado") or card_c.get("en_juego_o_finalizado")))
        verds_validos.append((str(gid), dict(verd), en_juego_o_fin))

    if not verds_validos:
        return res_agente

    activos_cong = [(g, v) for g, v, ejf in verds_validos if not ejf]
    if not isinstance(res_agente, dict) or not res_agente.get("ok"):
        if not activos_cong:
            return res_agente
        base = {
            "ok": True,
            "version": "v12",
            "fecha": (centro or {}).get("fecha") or "",
            "liga": liga,
            "perfil": "seguro",
            "modo": "consenso",
            "instruccion": "",
            "from_cache": True,
            "resumen_jornada": "Selecciones confirmadas para la jornada.",
            "pick_estrella": None,
            "combinada_ia": None,
            "combinada_alt_ia": None,
            "picks_oficiales": [],
            "selecciones": [],
            "por_mercado": {k: [] for k in ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")},
            "por_partido": {},
            "alertas_trampa": [],
        }
    else:
        base = dict(res_agente)
        base["por_partido"] = dict(res_agente.get("por_partido") or {})
        base["picks_oficiales"] = list(res_agente.get("picks_oficiales") or [])
        base["selecciones"] = list(res_agente.get("selecciones") or [])
        base["alertas_trampa"] = list(res_agente.get("alertas_trampa") or [])
        base["por_mercado"] = {
            k: list((res_agente.get("por_mercado") or {}).get(k) or [])
            for k in ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")
        }

    # Siempre conservar por_partido congelado (inmutable)
    for gid, verd, _ in verds_validos:
        base["por_partido"][gid] = verd

    if not activos_cong:
        return base

    import centro_pronosticos as CP

    picks_map = {str(p.get("partido") or "").strip().upper(): p for p in base["picks_oficiales"] if p.get("partido")}
    sels_map = {str(s.get("partido") or "").strip().upper(): s for s in base["selecciones"] if s.get("partido")}
    trampas_map = {str(a.get("partido") or "").strip().upper(): a for a in base["alertas_trampa"] if a.get("partido")}
    claves_m = ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")
    por_mkt_map = {
        k: {str(it.get("partido") or "").strip().upper(): it for it in base["por_mercado"].get(k) or [] if it.get("partido")}
        for k in claves_m
    }

    for _, verd in activos_cong:
        p_up = str(verd.get("partido") or "").strip().upper()
        if not p_up:
            continue
        if verd.get("evitar"):
            picks_map.pop(p_up, None)
            sels_map.pop(p_up, None)
            for k in claves_m:
                por_mkt_map[k].pop(p_up, None)
            trampas_map[p_up] = {"partido": verd.get("partido"), "motivo": verd.get("motivo_evitar") or "Partido descartado por alto riesgo."}
        else:
            trampas_map.pop(p_up, None)
            po = verd.get("pick_oficial")
            if isinstance(po, dict) and po.get("partido"):
                picks_map[p_up] = dict(po)
                sels_map[p_up] = dict(po)
            for opt in verd.get("mercados") or []:
                if not isinstance(opt, dict) or opt.get("veredicto_conjunto") == "DESCARTADO":
                    continue
                bkt = opt.get("tipo_apuesta") or CP.tipo_apuesta_bucket(opt.get("mercado"))
                dests = [bkt] + (["GOLES"] if bkt in ("OU25", "GOLES_OTROS") else [])
                for bd in dests:
                    if bd in por_mkt_map:
                        prev = por_mkt_map[bd].get(p_up)
                        if prev is None or (opt.get("es_pick_oficial") and not prev.get("es_pick_oficial")):
                            por_mkt_map[bd][p_up] = dict(opt)

    picks_ord = sorted(picks_map.values(), key=lambda x: -(float(x.get("probabilidad") or 0.0)))
    sels_ord = sorted(sels_map.values(), key=lambda x: -(float(x.get("probabilidad") or 0.0)))
    base["picks_oficiales"] = picks_ord
    base["selecciones"] = sels_ord
    base["alertas_trampa"] = list(trampas_map.values())[:6]
    base["por_mercado"] = {
        k: sorted(
            por_mkt_map[k].values(),
            key=lambda x: (0 if x.get("es_pick_oficial") else 1, -(float(x.get("probabilidad") or 0.0))),
        )
        for k in claves_m
    }
    pe = base.get("pick_estrella")
    if not pe or str(pe.get("partido") or "").strip().upper() not in picks_map:
        base["pick_estrella"] = picks_ord[0] if picks_ord else None

    if (not base.get("combinada_ia") or len((base.get("combinada_ia") or {}).get("piernas") or []) < 2) and len(picks_ord) >= 2:
        pts = picks_ord[:3]
        ct, pc = 1.0, 1.0
        for pt in pts:
            ct *= float(pt["cuota_ejecutable"])
            pc *= float(pt["probabilidad"])
        base["combinada_ia"] = {
            "titulo": "Combinada Recomendada",
            "razon": "Selecciones alineadas con el análisis principal de la jornada.",
            "cuota_total": round(ct, 2),
            "probabilidad_conjunta": round(pc, 4),
            "piernas": pts,
        }
    return base
