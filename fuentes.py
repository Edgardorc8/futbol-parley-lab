"""Ingesta robusta, matching verificable y contratos de cuotas para Fútbol Parley Lab (V3 — Bloque 2)."""
import datetime as dt
import difflib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import catalogo_ligas as CL

CACHE = Path(__file__).parent / "cache"
CACHE.mkdir(exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (uso personal; Futbol Parley Lab)"}
ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports/soccer"
VET = dt.timezone(dt.timedelta(hours=-4))

# Fuente única de verdad (catalogo_ligas.py): agregar una liga nueva allí la habilita en todo el sistema
LIGAS = CL.mapa_ligas_legacy()
ODDS_SPORT_KEY = CL.mapa_odds_sport_key()
BZZOIRO_LEAGUE_ID = CL.mapa_bzzoiro_league_id()

# Prioridad de operadores de referencia (sharpness) cuando el mercado está completo
BOOKMAKER_PRIORIDAD = (
    "pinnacle",
    "betfair_ex_eu",
    "bet365",
    "unibet_eu",
    "marathonbet",
    "williamhill",
)

# TTL de caché por mercado y antigüedad máxima admitida antes de marcar CUOTA OBSOLETA
TTL_POR_MERCADO = {
    "h2h": 3 * 3600,
    "totals": 3 * 3600,
    "btts": 4 * 3600,
    "bzzoiro": 3600,
}
MAX_EDAD_FRESCURA = {
    "h2h": 6 * 3600,
    "totals": 6 * 3600,
    "btts": 8 * 3600,
    "bzzoiro": 4 * 3600,
    "csv_manual": 48 * 3600,
}

CREDITOS_UMBRAL_MINIMO = 50
CREDITOS_UMBRAL_BTTS_EVENTO = 80
BZZOIRO_API_BASE = "https://sports.bzzoiro.com/api/v2"
BZZOIRO_PAGE_LIMIT = 200
BZZOIRO_MAX_PAGES_DEFAULT = 40
BZZOIRO_MAX_EVENTS_DEFAULT = 5000

MATCH_MIN_LADO = 0.78
MATCH_MIN_PROMEDIO = 0.82
MATCH_MARGEN_AMBIGUEDAD = 0.05
MATCH_MAX_HORAS_DIFF = 8.0

ALIAS_FILE = Path(__file__).parent / "alias_equipos.json"
CREDITS_FILE = CACHE / "oddsapi_credits.json"

_LOCK_TABLA = threading.Lock()
_LOCKS_CLAVE: dict[str, threading.Lock] = {}
_ESPN_BLOCKED_UNTIL: float = 0.0
_BZZ_ID_TO_SLUG: dict[int, str] = CL.mapa_bzzoiro_id_a_slug()
_BZZ_SEASON_MEM: dict[str, tuple[float, list[dict]]] = {}
LOGOS_FILE = Path(__file__).parent / "logos_equipos.json"
_LOGOS_CACHE: dict[str, str] | None = None
_LOGOS_NORM_CACHE: dict[str, str] | None = None


def _lock_para(clave: str) -> threading.Lock:
    with _LOCK_TABLA:
        lk = _LOCKS_CLAVE.get(clave)
        if lk is None:
            lk = threading.Lock()
            _LOCKS_CLAVE[clave] = lk
        return lk


def _sanitizar_texto(msg: object) -> str:
    """Elimina cualquier posible clave de API o token de trazas/errores."""
    s = str(msg or "")
    s = re.sub(r"(apiKey=)[^&\s'\"]+", r"\1***", s, flags=re.IGNORECASE)
    s = re.sub(r"(Token\s+)[A-Za-z0-9._-]+", r"\1***", s, flags=re.IGNORECASE)
    return s


def _ahora_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _parse_iso_utc(valor: str | None) -> dt.datetime | None:
    if not valor or not isinstance(valor, str):
        return None
    try:
        d = dt.datetime.fromisoformat(valor.strip().replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except Exception:
        return None


def clasificar_cotizacion_temporal(
    captured_at: str | None,
    inicio_iso: str | None,
    *,
    tipo_temporal_hint: str | None = None,
) -> str:
    """Separa CUOTA_APERTURA, CUOTA_PREPARTIDO_CAPTURADA, CUOTA_CIERRE, CUOTA_POSTPARTIDO y CUOTA_TEMPORALIDAD_DESCONOCIDA."""
    hint = str(tipo_temporal_hint or "").strip().upper()
    if hint in (
        "CUOTA_APERTURA",
        "CUOTA_PREPARTIDO_CAPTURADA",
        "CUOTA_CIERRE",
        "CUOTA_POSTPARTIDO",
        "CUOTA_TEMPORALIDAD_DESCONOCIDA",
    ):
        cap_dt = _parse_iso_utc(captured_at)
        ini_dt = _parse_iso_utc(inicio_iso)
        if cap_dt is not None and ini_dt is not None and cap_dt >= ini_dt:
            return "CUOTA_POSTPARTIDO"
        return hint

    cap_dt = _parse_iso_utc(captured_at)
    ini_dt = _parse_iso_utc(inicio_iso)
    if cap_dt is None:
        return "CUOTA_TEMPORALIDAD_DESCONOCIDA"
    if ini_dt is None:
        return "CUOTA_TEMPORALIDAD_DESCONOCIDA"
    if cap_dt >= ini_dt:
        return "CUOTA_POSTPARTIDO"
    return "CUOTA_PREPARTIDO_CAPTURADA"


def _resolver_corte_utc(fecha_corte: dt.date | dt.datetime | str | None) -> tuple[dt.datetime, bool]:
    """Devuelve (corte_utc, es_solo_fecha) para filtrado temporal estricto."""
    if fecha_corte is None:
        return _ahora_utc(), False
    if isinstance(fecha_corte, dt.datetime):
        d = fecha_corte if fecha_corte.tzinfo is not None else fecha_corte.replace(tzinfo=VET)
        return d.astimezone(dt.timezone.utc), False
    if isinstance(fecha_corte, dt.date):
        return dt.datetime.combine(fecha_corte, dt.time(0, 0), tzinfo=VET).astimezone(dt.timezone.utc), True
    s = str(fecha_corte).strip()
    if len(s) == 10:
        d = dt.date.fromisoformat(s)
        return dt.datetime.combine(d, dt.time(0, 0), tzinfo=VET).astimezone(dt.timezone.utc), True
    d_dt = _parse_iso_utc(s)
    if d_dt is None:
        raise ValueError(f"fecha_corte inválida: {fecha_corte}")
    return d_dt, False


def _evento_terminado_antes_de_corte(ev_dt: dt.datetime, corte_dt: dt.datetime, *, solo_fecha: bool) -> bool:
    """Exige estrictamente que el evento haya terminado antes del instante de corte."""
    if ev_dt >= corte_dt:
        return False
    ev_vet_d = ev_dt.astimezone(VET).date()
    corte_vet_d = corte_dt.astimezone(VET).date()
    if ev_vet_d == corte_vet_d:
        if solo_fecha:
            return False
        # Un partido dura ~2h + reposición; exigir >= 3h desde el inicio para demostrar finalización
        if (ev_dt + dt.timedelta(hours=3)) > corte_dt:
            return False
    return True


def construir_cotizacion(
    *,
    valor: float | None,
    fuente: str,
    bookmaker: str,
    mercado: str,
    clave: str,
    linea: float | None,
    seleccion: str,
    captured_at: str | None,
    es_directa: bool,
    es_sintetica: bool,
    es_estimada: bool = False,
    max_edad_seg: int | None = None,
    ahora_utc: dt.datetime | None = None,
    event_id: str | None = None,
    mercado_completo: bool = True,
    lados_operador: dict | None = None,
    mejor_ejecutable: float | None = None,
    mejor_bookmaker: str | None = None,
    inicio_iso: str | None = None,
    tipo_temporal_hint: str | None = None,
) -> dict | None:
    """Construye el contrato formal de una cotización separando DIRECTA, SINTETICA, ESTIMADA y OBSOLETA."""
    if valor is None:
        return None
    try:
        val = round(float(valor), 4)
    except (TypeError, ValueError):
        return None
    if val <= 1.0:
        return None

    ref_now = ahora_utc or _ahora_utc()
    cap_dt = _parse_iso_utc(captured_at)
    cap_iso = cap_dt.isoformat(timespec="seconds") if cap_dt else ref_now.isoformat(timespec="seconds")
    limite = max_edad_seg if max_edad_seg is not None else MAX_EDAD_FRESCURA.get(mercado, 6 * 3600)
    temporalidad = clasificar_cotizacion_temporal(
        cap_dt.isoformat(timespec="seconds") if cap_dt else None,
        inicio_iso,
        tipo_temporal_hint=tipo_temporal_hint,
    )
    es_post = temporalidad == "CUOTA_POSTPARTIDO" or temporalidad == "CUOTA_CIERRE"

    if es_estimada:
        es_fresca = False
        es_obsoleta = False
        es_directa_f = False
        es_sintetica_f = False
        tipo = "ESTIMADA"
    elif es_post:
        es_fresca = False
        es_obsoleta = True
        es_directa_f = bool(es_directa and not es_sintetica)
        es_sintetica_f = bool(es_sintetica)
        tipo = "OBSOLETA"
    else:
        edad = (ref_now - cap_dt).total_seconds() if cap_dt is not None else 0.0
        es_obsoleta = bool(cap_dt is None or edad > limite)
        es_fresca = not es_obsoleta
        es_directa_f = bool(es_directa and not es_sintetica)
        es_sintetica_f = bool(es_sintetica)
        if es_obsoleta:
            tipo = "OBSOLETA"
        elif es_sintetica_f:
            tipo = "SINTETICA"
        elif es_directa_f:
            tipo = "DIRECTA"
        else:
            tipo = "ESTIMADA"

    return {
        "valor": round(val, 3) if clave.startswith("ml_") else round(val, 2),
        "fuente": str(fuente),
        "bookmaker": str(bookmaker),
        "mercado": str(mercado),
        "clave": str(clave),
        "linea": float(linea) if linea is not None else None,
        "seleccion": str(seleccion),
        "captured_at": cap_iso,
        "inicio_iso": inicio_iso,
        "temporalidad_cuota": temporalidad,
        "es_directa": es_directa_f,
        "es_sintetica": es_sintetica_f,
        "es_estimada": bool(es_estimada),
        "es_fresca": es_fresca,
        "es_obsoleta": es_obsoleta,
        "tipo_cuota": tipo,
        "event_id": str(event_id) if event_id is not None else None,
        "mercado_completo": bool(mercado_completo),
        "lados_operador": dict(lados_operador) if lados_operador else None,
        "mejor_ejecutable": round(float(mejor_ejecutable), 3 if clave.startswith("ml_") else 2)
        if (mejor_ejecutable and float(mejor_ejecutable) > 1.0 and not es_post and es_directa_f and es_fresca)
        else (round(val, 3 if clave.startswith("ml_") else 2) if (es_directa_f and es_fresca and not es_post) else None),
        "mejor_bookmaker": str(mejor_bookmaker or bookmaker) if (es_directa_f and es_fresca and not es_post) else None,
    }


def extraer_mapa_plano(
    catalogo_partido: dict,
    *,
    incluir_sinteticas: bool = True,
    incluir_obsoletas: bool = False,
) -> dict[str, float]:
    """Convierte el catálogo de cotizaciones en {clave: float} excluyendo SIEMPRE cuotas obsoletas."""
    plano: dict[str, float] = {}
    for k, cot in (catalogo_partido or {}).items():
        if not isinstance(cot, dict):
            continue
        if cot.get("es_obsoleta") or not cot.get("es_fresca"):
            if not incluir_obsoletas:
                continue
        if cot.get("es_estimada"):
            continue
        if cot.get("es_sintetica") and not incluir_sinteticas:
            continue
        v = cot.get("valor")
        if v is not None and float(v) > 1.0:
            plano[k] = float(v)
    return plano


def _es_url_espn(url: str) -> bool:
    u = str(url or "")
    return u.startswith(ESPN) or u.startswith(ESPN_V2) or "api.espn.com" in u


def http(url, ttl=1800):
    """GET con caché en disco, bloqueo por clave contra llamadas concurrentes, circuit-breaker 403 ESPN y reintentos."""
    global _ESPN_BLOCKED_UNTIL
    cache_id = re.sub(r"\W", "_", url)[-150:]
    key = CACHE / (cache_id + ".cache")
    es_espn = _es_url_espn(url)
    with _lock_para(f"espn:{cache_id}"):
        if key.exists() and time.time() - key.stat().st_mtime < ttl:
            txt = key.read_text(encoding="utf-8")
        else:
            if es_espn and time.monotonic() < _ESPN_BLOCKED_UNTIL:
                if key.exists():
                    return json.loads(key.read_text(encoding="utf-8"))
                raise urllib.error.HTTPError(url, 403, "ESPN blocked (cooldown)", {}, None)
            txt = None
            for i in range(3):
                try:
                    req = urllib.request.Request(url, headers=UA)
                    txt = urllib.request.urlopen(req, timeout=20).read().decode("utf-8")
                    if es_espn:
                        _ESPN_BLOCKED_UNTIL = 0.0
                    break
                except urllib.error.HTTPError as e_http:
                    if es_espn and e_http.code == 403:
                        _ESPN_BLOCKED_UNTIL = time.monotonic() + 600.0
                        if key.exists():
                            txt = key.read_text(encoding="utf-8")
                            break
                        raise
                    if i == 2:
                        if key.exists():
                            txt = key.read_text(encoding="utf-8")
                            break
                        raise
                    time.sleep(2)
                except Exception:
                    if i == 2:
                        if key.exists():
                            txt = key.read_text(encoding="utf-8")
                            break
                        raise
                    time.sleep(2)
            else:
                raise RuntimeError("Fallo de descarga HTTP")
            if txt is not None:
                key.write_text(txt, encoding="utf-8")
        return json.loads(txt)


def _norm_logo_key(nombre: str) -> str:
    txt = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode("ascii").lower()
    txt = re.sub(r"[^a-z0-9\s]", " ", txt)
    stop = {"fc", "cf", "cd", "ud", "rc", "rcd", "ac", "as", "ss", "ssc", "us", "sc", "sv", "tsg", "vfb", "vfl", "fsv", "ogc", "aj", "afc", "de", "la", "a", "club", "deportivo"}
    toks = [t for t in txt.split() if t and t not in stop]
    return " ".join(toks) if toks else " ".join(txt.split())


def _bzzoiro_team_logo_url(bzz_team_id: int | str | None) -> str:
    """URL pública HD de escudo desde Bzzoiro CDN (funciona para las 102 ligas/copas sin API key)."""
    if bzz_team_id is None:
        return ""
    s = str(bzz_team_id).strip()
    if s.isdigit() and int(s) > 0:
        return f"https://sports.bzzoiro.com/img/team/{int(s)}/"
    return ""


_LOGOS_HOMONIMOS_CONMEBOL: dict[str, str] = {
    "liverpool": "https://a.espncdn.com/i/teamlogos/soccer/500/5492.png",
    "barcelona": "https://a.espncdn.com/i/teamlogos/soccer/500/2686.png",
    "nacional": "https://a.espncdn.com/i/teamlogos/soccer/500/2684.png",
}

_LOGOS_HOMONIMOS_EUROPA: dict[str, str] = {
    "liverpool": "https://a.espncdn.com/i/teamlogos/soccer/500/364.png",
    "barcelona": "https://a.espncdn.com/i/teamlogos/soccer/500/83.png",
}


def _buscar_logo_equipo(
    nombre: str,
    bzz_team_id: int | str | None = None,
    liga: str | None = None,
) -> str:
    """Resuelve el escudo oficial HD de un equipo (1° desambiguación por liga, 2° logos_equipos.json, 3° Bzzoiro CDN)."""
    global _LOGOS_CACHE, _LOGOS_NORM_CACHE
    nom = str(nombre or "").strip()
    if not nom:
        return _bzzoiro_team_logo_url(bzz_team_id)

    nk = _norm_logo_key(nom)
    lg_low = str(liga or "").strip().lower()
    if nk and lg_low:
        if lg_low.startswith(("conmebol.", "arg.", "uru.", "ecu.", "bra.", "col.", "chi.")):
            if nk in _LOGOS_HOMONIMOS_CONMEBOL:
                return _LOGOS_HOMONIMOS_CONMEBOL[nk]
        else:
            if nk in _LOGOS_HOMONIMOS_EUROPA:
                return _LOGOS_HOMONIMOS_EUROPA[nk]
            if nk == "nacional" and lg_low.startswith("por."):
                return "https://a.espncdn.com/i/teamlogos/soccer/500/3472.png"

    if _LOGOS_CACHE is None:
        raw_map: dict[str, str] = {}
        norm_map: dict[str, str] = {}
        try:
            if LOGOS_FILE.exists():
                d = json.loads(LOGOS_FILE.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    for k, v in d.items():
                        if k and v:
                            raw_map[str(k).strip().lower()] = str(v)
                            nk_k = _norm_logo_key(k)
                            if nk_k and nk_k not in norm_map:
                                norm_map[nk_k] = str(v)
        except Exception:
            pass
        _LOGOS_CACHE = raw_map
        _LOGOS_NORM_CACHE = norm_map

    hit = _LOGOS_CACHE.get(nom.lower())
    if hit:
        return hit
    if nk and _LOGOS_NORM_CACHE:
        hit = _LOGOS_NORM_CACHE.get(nk)
        if hit:
            return hit
        best_url, best_sc = "", 0.0
        for cand_k, cand_url in _LOGOS_NORM_CACHE.items():
            sc = difflib.SequenceMatcher(None, nk, cand_k).ratio()
            if sc > best_sc:
                best_sc, best_url = sc, cand_url
        if best_sc >= 0.82:
            _LOGOS_NORM_CACHE[nk] = best_url
            return best_url
    return _bzzoiro_team_logo_url(bzz_team_id)


def _bzz_abbr(nombre: str) -> str:
    """Genera abreviatura limpia de 3 letras a partir del nombre del equipo."""
    stop = {"fc", "cf", "cd", "ud", "rc", "rcd", "ac", "as", "ss", "ssc", "us", "sc", "sv", "svw", "tsg", "vfb", "vfl", "fsv", "rb", "ogc", "aj", "stade", "club", "real", "deportivo", "de", "la", "le", "les", "el", "los", "las", "olympique", "sporting", "atletico", "atlético", "borussia", "1."}
    txt = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode("ascii")
    toks = [re.sub(r"[^A-Za-z0-9]", "", t) for t in txt.split()]
    toks = [t for t in toks if t]
    signif = [t for t in toks if t.lower() not in stop and len(t) >= 2]
    base = signif[0] if signif else (toks[0] if toks else "EQP")
    return base[:3].upper()


def _bzz_status_info(status: str | None, minute=None) -> tuple[str, bool]:
    st = str(status or "").strip().lower()
    if st in ("finished", "ft", "after_extra_time", "after_penalties"):
        return "Finalizado", True
    if st in ("notstarted", "scheduled", ""):
        return "Programado", False
    if st in ("postponed", "canceled", "cancelled", "abandoned"):
        return "Pospuesto", False
    if minute:
        return f"{minute}'", False
    return "En juego", False


def _bzzoiro_get_json(path_or_url: str, *, api_key: str | None = None, timeout: int = 15, opener=urllib.request.urlopen) -> dict:
    key = api_key if api_key is not None else _bzzoiro_key()
    if not key:
        raise RuntimeError("BZZOIRO_API_KEY no configurada")
    url = path_or_url if path_or_url.startswith("http") else f"{BZZOIRO_API_BASE}/{path_or_url.lstrip('/')}"
    req = urllib.request.Request(url, headers={"Authorization": f"Token {key}", "User-Agent": UA["User-Agent"]})
    with opener(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _bzzoiro_season_id(slug: str, *, api_key: str | None = None, opener=urllib.request.urlopen) -> int | None:
    lid = BZZOIRO_LEAGUE_ID.get(slug)
    if not lid:
        return None
    cache_p = CACHE / f"bzzoiro_league_meta_{lid}.json"
    with _lock_para(f"bzz_league:{lid}"):
        if cache_p.exists() and (time.time() - cache_p.stat().st_mtime) < 86400:
            try:
                d = json.loads(cache_p.read_text(encoding="utf-8"))
                sid = (d.get("current_season") or {}).get("id")
                if sid:
                    return int(sid)
            except Exception:
                pass
        try:
            d = _bzzoiro_get_json(f"leagues/{lid}/", api_key=api_key, opener=opener)
            if isinstance(d, dict) and (d.get("current_season") or {}).get("id"):
                cache_p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                return int(d["current_season"]["id"])
        except Exception:
            if cache_p.exists():
                try:
                    d = json.loads(cache_p.read_text(encoding="utf-8"))
                    sid = (d.get("current_season") or {}).get("id")
                    if sid:
                        return int(sid)
                except Exception:
                    pass
    return None


def _bzzoiro_season_events(slug: str, *, ttl: int = 1800, api_key: str | None = None, opener=urllib.request.urlopen) -> list[dict]:
    """Descarga y cachea todos los partidos finalizados de la temporada actual de una liga desde Bzzoiro API v2."""
    now_m = time.monotonic()
    mem_hit = _BZZ_SEASON_MEM.get(slug)
    if mem_hit and (now_m - mem_hit[0]) < min(ttl, 300):
        return mem_hit[1]
    sid = _bzzoiro_season_id(slug, api_key=api_key, opener=opener)
    if not sid:
        return []
    cache_p = CACHE / f"bzzoiro_season_{slug}_{sid}.json"
    with _lock_para(f"bzz_season:{slug}:{sid}"):
        if cache_p.exists() and (time.time() - cache_p.stat().st_mtime) < ttl:
            try:
                evs = json.loads(cache_p.read_text(encoding="utf-8"))
                if isinstance(evs, list):
                    _BZZ_SEASON_MEM[slug] = (now_m, evs)
                    return evs
            except Exception:
                pass
        evs_out: list[dict] = []
        vistos: set[str] = set()
        next_url: str | None = f"events/?season={sid}&status=finished&limit=200"
        for _ in range(5):
            if not next_url:
                break
            try:
                d = _bzzoiro_get_json(next_url, api_key=api_key, opener=opener)
            except Exception:
                break
            for r in d.get("results") or []:
                eid = str(r.get("id") or "")
                if eid and eid not in vistos:
                    vistos.add(eid)
                    evs_out.append(r)
            next_url = d.get("next")
        if evs_out:
            try:
                cache_p.write_text(json.dumps(evs_out, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            _BZZ_SEASON_MEM[slug] = (now_m, evs_out)
            return evs_out
        if cache_p.exists():
            try:
                evs = json.loads(cache_p.read_text(encoding="utf-8"))
                if isinstance(evs, list):
                    _BZZ_SEASON_MEM[slug] = (now_m, evs)
                    return evs
            except Exception:
                pass
    return []


def _partidos_desde_bzzoiro(fecha) -> list[dict]:
    """Respaldo oficial completo desde Bzzoiro API v2 cuando ESPN devuelve 403/vacío (ej. en VPS)."""
    if isinstance(fecha, str):
        fecha = dt.date.fromisoformat(fecha[:10])
    elif isinstance(fecha, dt.datetime):
        fecha = fecha.date()
    info = descargar_eventos_bzzoiro(fecha)
    evs = info.get("eventos") or info.get("results") or []
    if not evs:
        return []
    out: list[dict] = []
    vistos: set[str] = set()
    now_iso = _ahora_utc().isoformat(timespec="seconds")
    for e in evs:
        lid = e.get("league_id")
        slug = _BZZ_ID_TO_SLUG.get(int(lid)) if lid is not None else None
        if not slug:
            continue
        st_raw = str(e.get("status") or "").strip().lower()
        if st_raw in ("canceled", "cancelled", "abandoned"):
            continue
        ev_dt = _parse_iso_utc(e.get("event_date"))
        if ev_dt is None:
            continue
        if st_raw == "postponed":
            # Algunos proveedores marcan erróneamente como 'postponed' partidos futuros con cuotas activas (ej. Chelsea vs Aston Villa)
            if not (ev_dt > _ahora_utc() and bool(e.get("realtime_odds"))):
                continue
            st_raw = "notstarted"
        hora_vet = ev_dt.astimezone(VET)
        if hora_vet.date() != fecha:
            continue
        eid = str(e.get("id") or "").strip()
        if not eid or eid in vistos:
            continue
        vistos.add(eid)
        h_nom = str(e.get("home_team") or "Local").strip()
        a_nom = str(e.get("away_team") or "Visitante").strip()
        h_abbr = _bzz_abbr(h_nom)
        a_abbr = _bzz_abbr(a_nom)
        est_txt, comp = _bzz_status_info(st_raw, e.get("current_minute"))
        nombre_liga = LIGAS[slug][0]
        g = dict(
            id=eid,
            bzzoiro_event_id=eid,
            liga=slug,
            liga_nombre=nombre_liga,
            hora=hora_vet.strftime("%I:%M %p"),
            inicio_iso=e.get("event_date"),
            partido=f"{h_abbr} vs {a_abbr}",
            estado=est_txt,
            completado=comp,
            marcador_home=str(e["home_score"]) if e.get("home_score") is not None else None,
            marcador_away=str(e["away_score"]) if e.get("away_score") is not None else None,
            fuente_partido="bzzoiro",
            home=dict(
                id=str(e.get("home_team_id") or ""),
                abbr=h_abbr,
                nombre=h_nom,
                short_nombre=h_nom,
                logo=_buscar_logo_equipo(h_nom, bzz_team_id=e.get("home_team_id"), liga=slug),
                logo_alt=_bzzoiro_team_logo_url(e.get("home_team_id")),
                record="",
                forma="",
            ),
            away=dict(
                id=str(e.get("away_team_id") or ""),
                abbr=a_abbr,
                nombre=a_nom,
                short_nombre=a_nom,
                logo=_buscar_logo_equipo(a_nom, bzz_team_id=e.get("away_team_id"), liga=slug),
                logo_alt=_bzzoiro_team_logo_url(e.get("away_team_id")),
                record="",
                forma="",
            ),
            dk=dict(
                total=2.5,
                total_open=None,
                ml_home=None,
                ml_away=None,
                ml_draw=None,
                tipo_temporal_open="CUOTA_TEMPORALIDAD_DESCONOCIDA",
                tipo_temporal_close="CUOTA_CIERRE",
                captured_at_utc=now_iso,
                es_ejecutable_prepartido=False,
            ),
        )
        out.append(g)
    out.sort(key=lambda x: (x.get("inicio_iso") or "", x["hora"]))
    return out


def _tabla_liga_desde_bzzoiro(slug: str, corte_dt: dt.datetime, solo_fecha: bool) -> tuple[dict, dict]:
    _, def_h, def_a = LIGAS.get(slug, ("Liga", 1.55, 1.25))
    evs = _bzzoiro_season_events(slug, ttl=1800)
    if not evs:
        return {}, dict(lg_home=def_h, lg_away=def_a, temporalidad="NO_VERIFICABLE")
    equipos: dict[str, dict] = {}
    tot_gf, tot_pj = 0.0, 0.0
    for e in evs:
        if e.get("home_score") is None or e.get("away_score") is None:
            continue
        ev_dt = _parse_iso_utc(e.get("event_date"))
        if ev_dt is None or not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
            continue
        hid = str(e.get("home_team_id") or "")
        aid = str(e.get("away_team_id") or "")
        if not hid or not aid:
            continue
        gh, ga = float(e["home_score"]), float(e["away_score"])
        for tid, gf_i, gc_i, pts_i in (
            (hid, gh, ga, 3 if gh > ga else (1 if gh == ga else 0)),
            (aid, ga, gh, 3 if ga > gh else (1 if gh == ga else 0)),
        ):
            acc = equipos.setdefault(tid, {"pj": 0, "gf": 0.0, "gc": 0.0, "pts": 0, "rank": 0})
            acc["pj"] += 1
            acc["gf"] += gf_i
            acc["gc"] += gc_i
            acc["pts"] += pts_i
        tot_gf += gh + ga
        tot_pj += 2.0
    orden = sorted(equipos.items(), key=lambda kv: (-kv[1]["pts"], -(kv[1]["gf"] - kv[1]["gc"]), -kv[1]["gf"]))
    for pos, (tid, acc) in enumerate(orden, start=1):
        pj = acc["pj"]
        acc["rank"] = pos
        acc["gf_pg"] = round(acc["gf"] / pj, 2) if pj else 0.0
        acc["gc_pg"] = round(acc["gc"] / pj, 2) if pj else 0.0
    if tot_pj > 0:
        avg_g = tot_gf / tot_pj
        lg = dict(lg_home=round(avg_g * 1.12, 2), lg_away=round(avg_g * 0.88, 2))
    else:
        lg = dict(lg_home=def_h, lg_away=def_a)
    lg["temporalidad"] = "EN_VIVO_VERIFICADO"
    lg["fuente"] = "bzzoiro"
    lg["captured_at_utc"] = _ahora_utc().isoformat(timespec="seconds")
    return equipos, lg


def _ultimos5_desde_bzzoiro(slug: str, team_id: str, corte_dt: dt.datetime, solo_fecha: bool) -> list[dict]:
    evs = _bzzoiro_season_events(slug, ttl=1800)
    tid_s = str(team_id)
    hechos = []
    for e in evs:
        if e.get("home_score") is None or e.get("away_score") is None:
            continue
        if str(e.get("home_team_id") or "") != tid_s and str(e.get("away_team_id") or "") != tid_s:
            continue
        ev_dt = _parse_iso_utc(e.get("event_date"))
        if ev_dt is None or not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
            continue
        hechos.append((ev_dt, e))
    hechos.sort(key=lambda par: par[0])
    out = []
    for _, e in hechos[-5:]:
        es_loc = str(e.get("home_team_id") or "") == tid_s
        pf = float(e["home_score"] if es_loc else e["away_score"])
        pa = float(e["away_score"] if es_loc else e["home_score"])
        rival_nom = str(e.get("away_team") if es_loc else e.get("home_team") or "?")
        out.append(dict(
            fecha=str(e.get("event_date") or "")[:10],
            inicio_iso=e.get("event_date"),
            rival=_bzz_abbr(rival_nom),
            cond="Local" if es_loc else "Visita",
            pf=pf,
            pa=pa,
        ))
    return out


def _historial_equipo_desde_bzzoiro(slug: str, team_id: str, n: int, corte_dt: dt.datetime, solo_fecha: bool) -> dict:
    evs = _bzzoiro_season_events(slug, ttl=1800)
    tid_s = str(team_id)
    hechos = []
    for e in evs:
        if e.get("home_score") is None or e.get("away_score") is None:
            continue
        if str(e.get("home_team_id") or "") != tid_s and str(e.get("away_team_id") or "") != tid_s:
            continue
        ev_dt = _parse_iso_utc(e.get("event_date"))
        if ev_dt is None or not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
            continue
        hechos.append((ev_dt, e))
    hechos.sort(key=lambda par: par[0], reverse=True)
    liga_c = LIGAS.get(slug, (slug,))[0][:3].upper()
    todos, en_casa, fuera = [], [], []
    for _, e in hechos:
        es_loc = str(e.get("home_team_id") or "") == tid_s
        h_nom = str(e.get("home_team") or "Local")
        a_nom = str(e.get("away_team") or "Visitante")
        hs = int(e["home_score"])
        as_ = int(e["away_score"])
        pf, pa = (hs, as_) if es_loc else (as_, hs)
        rival_nom = a_nom if es_loc else h_nom
        res = "G" if pf > pa else ("E" if pf == pa else "P")
        item = {
            "fecha": str(e.get("event_date") or "")[:10],
            "rival": _bzz_abbr(rival_nom),
            "rival_nombre": rival_nom,
            "cond": "Local" if es_loc else "Visita",
            "pf": pf,
            "pa": pa,
            "home_nombre": h_nom,
            "away_nombre": a_nom,
            "home_score": hs,
            "away_score": as_,
            "marcador": f"{hs}-{as_}",
            "resultado": res,
            "comp": liga_c,
        }
        if len(todos) < n:
            todos.append(item)
        if es_loc and len(en_casa) < n:
            en_casa.append(item)
        if (not es_loc) and len(fuera) < n:
            fuera.append(item)
        if len(todos) >= n and len(en_casa) >= n and len(fuera) >= n:
            break
    return {
        "todos": todos,
        "en_casa": en_casa,
        "fuera": fuera,
        "resumen_todos": _resumir_lista_partidos(todos),
        "resumen_casa": _resumir_lista_partidos(en_casa),
        "resumen_fuera": _resumir_lista_partidos(fuera),
    }


def _clasificacion_liga_desde_bzzoiro(slug: str) -> dict:
    nombre_liga = LIGAS.get(slug, (slug,))[0]
    evs = _bzzoiro_season_events(slug, ttl=1800)
    if not evs:
        return {"liga": slug, "liga_nombre": nombre_liga, "grupos": [], "tabla": []}
    eqs: dict[str, dict] = {}
    for e in evs:
        if e.get("home_score") is None or e.get("away_score") is None:
            continue
        hs, as_ = int(e["home_score"]), int(e["away_score"])
        for tid, nom, gf, gc in (
            (str(e.get("home_team_id") or ""), str(e.get("home_team") or "?"), hs, as_),
            (str(e.get("away_team_id") or ""), str(e.get("away_team") or "?"), as_, hs),
        ):
            if not tid:
                continue
            acc = eqs.setdefault(tid, {
                "team_id": tid, "equipo": nom, "abbr": _bzz_abbr(nom), "logo": _buscar_logo_equipo(nom, bzz_team_id=tid, liga=slug),
                "pts": 0, "pj": 0, "g": 0, "e": 0, "p": 0, "gf": 0, "gc": 0, "dg": 0,
            })
            acc["pj"] += 1
            acc["gf"] += gf
            acc["gc"] += gc
            if gf > gc:
                acc["g"] += 1
                acc["pts"] += 3
            elif gf == gc:
                acc["e"] += 1
                acc["pts"] += 1
            else:
                acc["p"] += 1
    filas = list(eqs.values())
    for f in filas:
        f["dg"] = f["gf"] - f["gc"]
    filas.sort(key=lambda x: (-x["pts"], -x["dg"], -x["gf"], x["equipo"]))
    for pos, f in enumerate(filas, start=1):
        f["pos"] = pos
    return {"liga": slug, "liga_nombre": nombre_liga, "grupos": [{"nombre": nombre_liga, "filas": filas}] if filas else [], "tabla": filas}


def _resultados_recientes_desde_bzzoiro(liga: str | None, fecha_ref: dt.date, dias: int) -> list[dict]:
    ligas_q = [liga] if (liga and liga in LIGAS) else list(LIGAS.keys())
    f_min = fecha_ref - dt.timedelta(days=max(1, min(14, int(dias))) - 1)
    salida: list[dict] = []
    vistos: set[str] = set()
    for slug in ligas_q:
        nombre_liga = LIGAS[slug][0]
        for e in _bzzoiro_season_events(slug, ttl=900):
            if e.get("home_score") is None or e.get("away_score") is None:
                continue
            ev_dt = _parse_iso_utc(e.get("event_date"))
            if ev_dt is None:
                continue
            loc_dt = ev_dt.astimezone(VET)
            if loc_dt.date() < f_min or loc_dt.date() > fecha_ref:
                continue
            gid = str(e.get("id") or "")
            if not gid or gid in vistos:
                continue
            vistos.add(gid)
            sh, sa = int(e["home_score"]), int(e["away_score"])
            h_nom = str(e.get("home_team") or "?")
            a_nom = str(e.get("away_team") or "?")
            salida.append({
                "game_id": gid,
                "fecha": loc_dt.date().isoformat(),
                "hora": loc_dt.strftime("%H:%M"),
                "liga": slug,
                "liga_nombre": nombre_liga,
                "home": h_nom,
                "home_abbr": _bzz_abbr(h_nom),
                "home_logo": _buscar_logo_equipo(h_nom, liga=slug),
                "away": a_nom,
                "away_abbr": _bzz_abbr(a_nom),
                "away_logo": _buscar_logo_equipo(a_nom, liga=slug),
                "home_score": sh,
                "away_score": sa,
                "marcador": f"{sh} - {sa}",
                "ganador": "home" if sh > sa else ("away" if sa > sh else "draw"),
            })
    salida.sort(key=lambda x: (x["fecha"], x["hora"]), reverse=True)
    return salida


def eventos_marcador_bzzoiro(fecha: dt.date, liga: str) -> dict[str, dict]:
    """Respaldo oficial para liquidación automática (`verificar_resultados`) cuando ESPN devuelve 403."""
    lid = BZZOIRO_LEAGUE_ID.get(liga)
    if not lid:
        return {}
    info = descargar_eventos_bzzoiro(fecha)
    ev_map: dict[str, dict] = {}
    for e in info.get("eventos") or info.get("results") or []:
        if e.get("league_id") != lid:
            continue
        gid = str(e.get("id") or "").strip()
        if not gid:
            continue
        est_txt, comp = _bzz_status_info(e.get("status"), e.get("current_minute"))
        hs, as_ = e.get("home_score"), e.get("away_score")
        marc = (int(hs), int(as_)) if (comp and hs is not None and as_ is not None) else None
        raw_st = str(e.get("status") or est_txt or "").strip().lower()
        if comp:
            est_norm = "completed"
        elif any(k in raw_st for k in ("postponed", "cancel", "suspend", "abandon")):
            est_norm = raw_st
        elif any(k in raw_st for k in ("inprogress", "in progress", "half", "live", "1st", "2nd")):
            est_norm = "in progress"
        else:
            est_norm = "scheduled"
        ev_map[gid] = {
            "completed": comp,
            "estado_texto": est_norm,
            "marcador": marc,
            "home_nombre": str(e.get("home_team") or "").strip(),
            "away_nombre": str(e.get("away_team") or "").strip(),
        }
    return ev_map


def am2dec(s):
    try:
        a = float(str(s).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if a == 0:
        return None
    return round(1 + (a / 100 if a > 0 else 100 / -a), 3)


def _num(x):
    m = re.search(r"-?\d*\.?\d+", str(x or ""))
    return float(m.group()) if m else None


def partidos(fecha):
    """Descarga todos los partidos del día en las competiciones activas (ESPN en paralelo + respaldo automático Bzzoiro v2)."""
    def _fetch_liga_espn(slug_item):
        slug, (nombre_liga, _, _) = slug_item
        try:
            s = http(f"{ESPN}/{slug}/scoreboard?dates={fecha:%Y%m%d}", ttl=900)
        except Exception:
            return []
        res_lg = []
        for e in s.get("events", []):
            c = e["competitions"][0]
            teams = {x["homeAway"]: x for x in c["competitors"]}
            hora = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(VET)
            g = dict(
                id=str(e["id"]),
                liga=slug,
                liga_nombre=nombre_liga,
                hora=hora.strftime("%I:%M %p"),
                inicio_iso=e["date"],
                partido=f"{teams['home']['team'].get('abbreviation', '?')} vs {teams['away']['team'].get('abbreviation', '?')}",
                estado=c["status"]["type"]["description"],
                completado=bool(c["status"]["type"].get("completed")),
                marcador_home=teams["home"].get("score"),
                marcador_away=teams["away"].get("score"),
            )
            for side in ("home", "away"):
                t = teams[side]["team"]
                rec = {r.get("name", r.get("type", "")).lower(): r.get("summary") for r in teams[side].get("records", [])}
                g[side] = dict(
                    id=str(t["id"]),
                    abbr=t.get("abbreviation", t["displayName"][:3].upper()),
                    nombre=t["displayName"],
                    short_nombre=t.get("shortDisplayName", ""),
                    logo=t.get("logo", ""),
                    record=rec.get("overall") or rec.get("total") or "",
                    forma=teams[side].get("form", ""),
                )
            o = ((c.get("odds") or [None])[0]) or {}
            ml = o.get("moneyline") or {}
            tot = o.get("total") or {}
            g["dk"] = dict(
                total=o.get("overUnder") or _num((tot.get("over") or {}).get("close", {}).get("line")) or 2.5,
                total_open=_num((tot.get("over") or {}).get("open", {}).get("line")),
                ml_home=am2dec((ml.get("home") or {}).get("close", {}).get("odds")) or am2dec((o.get("homeTeamOdds") or {}).get("moneyLine")),
                ml_away=am2dec((ml.get("away") or {}).get("close", {}).get("odds")) or am2dec((o.get("awayTeamOdds") or {}).get("moneyLine")),
                ml_draw=am2dec((ml.get("draw") or {}).get("close", {}).get("odds")) or am2dec((o.get("drawOdds") or {}).get("moneyLine")),
                tipo_temporal_open="CUOTA_APERTURA" if _num((tot.get("over") or {}).get("open", {}).get("line")) is not None else "CUOTA_TEMPORALIDAD_DESCONOCIDA",
                tipo_temporal_close="CUOTA_CIERRE",
                captured_at_utc=_ahora_utc().isoformat(timespec="seconds"),
                es_ejecutable_prepartido=False,
            )
            res_lg.append(g)
        return res_lg

    out = []
    if time.monotonic() >= _ESPN_BLOCKED_UNTIL:
        items_lg = list(LIGAS.items())
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(items_lg)))) as ex:
            for bloque in ex.map(_fetch_liga_espn, items_lg):
                out.extend(bloque)
    out.sort(key=lambda x: x["hora"])
    if not out:
        try:
            out = _partidos_desde_bzzoiro(fecha)
        except Exception:
            out = []
    return out


def tabla_liga(
    slug,
    *,
    fecha_corte: dt.date | dt.datetime | str | None = None,
    partidos_historicos: list[dict] | None = None,
):
    """Obtiene estadísticas de temporada con corte temporal obligatorio (sin fuga futura)."""
    _, def_h, def_a = LIGAS.get(slug, ("Liga", 1.55, 1.25))
    corte_dt, solo_fecha = _resolver_corte_utc(fecha_corte)

    # 1. Reconstrucción determinista sin leakage desde resultados históricos previos al corte
    if partidos_historicos is not None:
        equipos: dict[str, dict] = {}
        tot_gf, tot_pj = 0.0, 0.0
        for ev in partidos_historicos:
            if not ev.get("completed", True):
                continue
            ev_dt = _parse_iso_utc(ev.get("inicio_iso") or ev.get("fecha"))
            if ev_dt is None and ev.get("fecha"):
                try:
                    ev_dt = dt.datetime.combine(dt.date.fromisoformat(str(ev["fecha"])[:10]), dt.time(12, 0), tzinfo=VET).astimezone(dt.timezone.utc)
                except ValueError:
                    ev_dt = None
            if ev_dt is None or not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
                continue
            hid = str(ev["home_id"])
            aid = str(ev["away_id"])
            gh, ga = float(ev["gf"]), float(ev["ga"])
            for tid, gf_i, gc_i, pts_i in (
                (hid, gh, ga, 3 if gh > ga else (1 if gh == ga else 0)),
                (aid, ga, gh, 3 if ga > gh else (1 if gh == ga else 0)),
            ):
                acc = equipos.setdefault(tid, {"pj": 0, "gf": 0.0, "gc": 0.0, "pts": 0, "rank": 0})
                acc["pj"] += 1
                acc["gf"] += gf_i
                acc["gc"] += gc_i
                acc["pts"] += pts_i
            tot_gf += gh + ga
            tot_pj += 2.0
        for tid, acc in equipos.items():
            pj = acc["pj"]
            acc["gf_pg"] = round(acc["gf"] / pj, 2)
            acc["gc_pg"] = round(acc["gc"] / pj, 2)
        if tot_pj > 0:
            avg_g = tot_gf / tot_pj
            lg = dict(lg_home=round(avg_g * 1.12, 2), lg_away=round(avg_g * 0.88, 2))
        else:
            lg = dict(lg_home=def_h, lg_away=def_a)
        lg["temporalidad"] = "RECONSTRUIDA_PRE_CORTE"
        lg["corte_utc"] = corte_dt.isoformat(timespec="seconds")
        return equipos, lg

    # 2. Si es fecha pasada sin partidos históricos, nunca sustituir con standings actuales
    if fecha_corte is not None and corte_dt.astimezone(VET).date() < _ahora_utc().astimezone(VET).date():
        return {}, dict(
            lg_home=def_h,
            lg_away=def_a,
            temporalidad="NO_VERIFICABLE",
            motivo_no_verificable="PROVEEDOR_SIN_STANDINGS_HISTORICOS_CON_CORTE",
            corte_utc=corte_dt.isoformat(timespec="seconds"),
        )

    try:
        d = http(f"{ESPN_V2}/{slug}/standings", ttl=3600 * 6)
    except Exception:
        return _tabla_liga_desde_bzzoiro(slug, corte_dt, solo_fecha)

    equipos = {}
    tot_gf, tot_pj = 0.0, 0.0

    def _procesar(entries):
        nonlocal tot_gf, tot_pj
        for ent in entries:
            t = ent.get("team", {})
            tid = str(t.get("id", ""))
            st = {s["name"]: s.get("value", 0) for s in ent.get("stats", [])}
            pj = float(st.get("gamesPlayed", 0) or 0)
            gf = float(st.get("pointsFor", 0) or 0)
            gc = float(st.get("pointsAgainst", 0) or 0)
            pts = int(st.get("points", 0) or 0)
            rank = int(st.get("rank", 0) or 0)
            if pj > 0:
                equipos[tid] = dict(
                    pj=int(pj), gf=gf, gc=gc,
                    gf_pg=round(gf / pj, 2), gc_pg=round(gc / pj, 2),
                    pts=pts, rank=rank,
                )
                tot_gf += gf
                tot_pj += pj

    for child in d.get("children", [d]):
        _procesar(child.get("standings", {}).get("entries", []))

    if tot_pj > 0:
        avg_g = tot_gf / tot_pj
        lg = dict(lg_home=round(avg_g * 1.12, 2), lg_away=round(avg_g * 0.88, 2))
    else:
        lg = dict(lg_home=def_h, lg_away=def_a)
    lg["temporalidad"] = "EN_VIVO_VERIFICADO"
    lg["captured_at_utc"] = _ahora_utc().isoformat(timespec="seconds")
    return equipos, lg


def ultimos5(
    slug,
    team_id,
    *,
    fecha_corte: dt.date | dt.datetime | str | None = None,
    schedule_data: dict | None = None,
):
    """Últimos 5 partidos completados estrictamente anteriores al instante de corte."""
    corte_dt, solo_fecha = _resolver_corte_utc(fecha_corte)
    try:
        d = schedule_data if schedule_data is not None else http(f"{ESPN}/{slug}/teams/{team_id}/schedule", ttl=3600)
    except Exception:
        return _ultimos5_desde_bzzoiro(slug, str(team_id), corte_dt, solo_fecha)
    hechos = []
    for e in d.get("events", []):
        if not e["competitions"][0]["status"]["type"].get("completed"):
            continue
        ev_dt = _parse_iso_utc(e.get("date"))
        if ev_dt is None:
            continue
        if not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
            continue
        hechos.append((ev_dt, e))
    hechos.sort(key=lambda par: par[0])
    out = []
    for _, e in hechos[-5:]:
        c = e["competitions"][0]
        me = next((x for x in c["competitors"] if str(x["team"]["id"]) == str(team_id)), None)
        if not me:
            continue
        op = next((x for x in c["competitors"] if x is not me), None)
        if not op:
            continue
        try:
            pf = float(me["score"]["value"] if isinstance(me["score"], dict) else me["score"])
            pa = float(op["score"]["value"] if isinstance(op["score"], dict) else op["score"])
        except Exception:
            continue
        out.append(dict(
            fecha=e["date"][:10],
            inicio_iso=e["date"],
            rival=op["team"].get("abbreviation", op["team"]["displayName"][:3].upper()),
            cond="Local" if me["homeAway"] == "home" else "Visita",
            pf=pf,
            pa=pa,
        ))
    return out


def _resumir_lista_partidos(items: list[dict]) -> dict:
    n = len(items)
    v = sum(1 for x in items if x["resultado"] == "G")
    e = sum(1 for x in items if x["resultado"] == "E")
    d = sum(1 for x in items if x["resultado"] == "P")
    gf = sum(int(x["pf"]) for x in items)
    gc = sum(int(x["pa"]) for x in items)
    return {
        "n": n,
        "victorias": v,
        "empates": e,
        "derrotas": d,
        "pct_v": round(v * 100 / n) if n else 0,
        "pct_e": round(e * 100 / n) if n else 0,
        "pct_d": round(d * 100 / n) if n else 0,
        "gf": gf,
        "gc": gc,
    }


def historial_equipo_detallado(
    slug: str,
    team_id: str,
    *,
    n: int = 6,
    fecha_corte: dt.date | dt.datetime | str | None = None,
) -> dict:
    """Últimos N partidos globales, últimos N en casa y últimos N fuera usando el schedule cacheado de ESPN."""
    corte_dt, solo_fecha = _resolver_corte_utc(fecha_corte)
    try:
        d = http(f"{ESPN}/{slug}/teams/{team_id}/schedule", ttl=3600)
    except Exception:
        return _historial_equipo_desde_bzzoiro(slug, str(team_id), n, corte_dt, solo_fecha)

    hechos = []
    for e in d.get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue
        ev_dt = _parse_iso_utc(e.get("date"))
        if ev_dt is None or not _evento_terminado_antes_de_corte(ev_dt, corte_dt, solo_fecha=solo_fecha):
            continue
        hechos.append((ev_dt, e))
    hechos.sort(key=lambda par: par[0], reverse=True)

    todos: list[dict] = []
    en_casa: list[dict] = []
    fuera: list[dict] = []

    for _, e in hechos:
        c = e["competitions"][0]
        me = next((x for x in c["competitors"] if str(x["team"]["id"]) == str(team_id)), None)
        if not me:
            continue
        op = next((x for x in c["competitors"] if x is not me), None)
        if not op:
            continue
        try:
            pf = int(round(float(me["score"]["value"] if isinstance(me["score"], dict) else me["score"])))
            pa = int(round(float(op["score"]["value"] if isinstance(op["score"], dict) else op["score"])))
        except Exception:
            continue
        es_local = me.get("homeAway") == "home"
        res = "G" if pf > pa else ("E" if pf == pa else "P")
        liga_c = (e.get("league") or {}).get("abbreviation") or LIGAS.get(slug, (slug,))[0][:3].upper()
        item = {
            "fecha": e["date"][:10],
            "rival": op["team"].get("abbreviation", op["team"]["displayName"][:3].upper()),
            "rival_nombre": op["team"].get("displayName", "?"),
            "cond": "Local" if es_local else "Visita",
            "pf": pf,
            "pa": pa,
            "home_nombre": me["team"].get("displayName", "") if es_local else op["team"].get("displayName", ""),
            "away_nombre": op["team"].get("displayName", "") if es_local else me["team"].get("displayName", ""),
            "home_score": pf if es_local else pa,
            "away_score": pa if es_local else pf,
            "marcador": f"{pf}-{pa}" if es_local else f"{pa}-{pf}",
            "resultado": res,
            "comp": liga_c,
        }
        if len(todos) < n:
            todos.append(item)
        if es_local and len(en_casa) < n:
            en_casa.append(item)
        if (not es_local) and len(fuera) < n:
            fuera.append(item)
        if len(todos) >= n and len(en_casa) >= n and len(fuera) >= n:
            break

    return {
        "todos": todos,
        "en_casa": en_casa,
        "fuera": fuera,
        "resumen_todos": _resumir_lista_partidos(todos),
        "resumen_casa": _resumir_lista_partidos(en_casa),
        "resumen_fuera": _resumir_lista_partidos(fuera),
    }


def clasificacion_liga(slug: str) -> dict:
    """Devuelve tabla de clasificación completa de una liga desde ESPN standings (cacheada 6h)."""
    nombre_liga = LIGAS.get(slug, (slug,))[0]
    try:
        d = http(f"{ESPN_V2}/{slug}/standings", ttl=3600 * 6)
    except Exception:
        return _clasificacion_liga_desde_bzzoiro(slug)

    grupos = []
    tabla_completa = []
    for child in d.get("children", [d]):
        g_nom = child.get("name") or nombre_liga
        filas = []
        for idx, ent in enumerate(child.get("standings", {}).get("entries", []), start=1):
            t = ent.get("team", {})
            st = {s["name"]: s.get("value", 0) for s in ent.get("stats", [])}
            pj = int(float(st.get("gamesPlayed", 0) or 0))
            g_w = int(float(st.get("wins", 0) or 0))
            e_d = int(float(st.get("ties", 0) or 0))
            p_l = int(float(st.get("losses", 0) or 0))
            gf = int(float(st.get("pointsFor", 0) or 0))
            gc = int(float(st.get("pointsAgainst", 0) or 0))
            pts = int(float(st.get("points", 0) or 0))
            rank = int(float(st.get("rank", idx) or idx))
            logos = t.get("logos") or []
            logo = logos[0].get("href", "") if logos else t.get("logo", "")
            fila = {
                "pos": rank,
                "team_id": str(t.get("id", "")),
                "equipo": t.get("displayName", "?"),
                "abbr": t.get("abbreviation", ""),
                "logo": logo,
                "pts": pts,
                "pj": pj,
                "g": g_w,
                "e": e_d,
                "p": p_l,
                "gf": gf,
                "gc": gc,
                "dg": gf - gc,
            }
            filas.append(fila)
            tabla_completa.append(fila)
        filas.sort(key=lambda x: (x["pos"], -x["pts"], -x["dg"]))
        if filas:
            grupos.append({"nombre": g_nom, "filas": filas})

    tabla_completa.sort(key=lambda x: (x["pos"], -x["pts"], -x["dg"]))
    return {"liga": slug, "liga_nombre": nombre_liga, "grupos": grupos, "tabla": tabla_completa}


def resultados_recientes(
    *,
    liga: str | None = None,
    fecha_ref: dt.date | None = None,
    dias: int = 5,
) -> list[dict]:
    """Devuelve partidos finalizados recientes de las 7 ligas (o una liga específica) desde ESPN."""
    ref = fecha_ref or dt.datetime.now(VET).date()
    ligas_q = [liga] if (liga and liga in LIGAS) else list(LIGAS.keys())
    salida: list[dict] = []
    vistos: set[str] = set()

    for delta in range(max(1, min(14, int(dias)))):
        f = ref - dt.timedelta(days=delta)
        f_iso = f.isoformat()
        for slug in ligas_q:
            nombre_liga = LIGAS[slug][0]
            ttl_sb = 600 if delta == 0 else 3600 * 6
            try:
                sb = http(f"{ESPN}/{slug}/scoreboard?dates={f:%Y%m%d}", ttl=ttl_sb)
            except Exception:
                continue
            for ev in sb.get("events", []):
                gid = str(ev.get("id") or "")
                if not gid or gid in vistos:
                    continue
                comp = (ev.get("competitions") or [{}])[0]
                st_type = (comp.get("status") or {}).get("type") or {}
                if not st_type.get("completed"):
                    continue
                comps = {x.get("homeAway"): x for x in comp.get("competitors") or []}
                if "home" not in comps or "away" not in comps:
                    continue
                try:
                    sh = int(float(comps["home"].get("score")))
                    sa = int(float(comps["away"].get("score")))
                except Exception:
                    continue
                vistos.add(gid)
                hora_dt = _parse_iso_utc(ev.get("date"))
                hora_str = hora_dt.astimezone(VET).strftime("%H:%M") if hora_dt else ""
                th = comps["home"]["team"]
                ta = comps["away"]["team"]
                salida.append({
                    "game_id": gid,
                    "fecha": hora_dt.astimezone(VET).date().isoformat() if hora_dt else f_iso,
                    "hora": hora_str,
                    "liga": slug,
                    "liga_nombre": nombre_liga,
                    "home": th.get("displayName", "?"),
                    "home_abbr": th.get("abbreviation", ""),
                    "home_logo": th.get("logo", ""),
                    "away": ta.get("displayName", "?"),
                    "away_abbr": ta.get("abbreviation", ""),
                    "away_logo": ta.get("logo", ""),
                    "home_score": sh,
                    "away_score": sa,
                    "marcador": f"{sh} - {sa}",
                    "ganador": "home" if sh > sa else ("away" if sa > sh else "draw"),
                })

    salida.sort(key=lambda x: (x["fecha"], x["hora"]), reverse=True)
    if not salida:
        try:
            salida = _resultados_recientes_desde_bzzoiro(liga, ref, dias)
        except Exception:
            salida = []
    return salida


def plantilla(slug, team_id, *, fecha_corte: dt.date | dt.datetime | str | None = None):
    """Descarga estadísticas de remates y atajadas de porteros; devuelve [] si el corte es histórico."""
    corte_dt, _ = _resolver_corte_utc(fecha_corte)
    if fecha_corte is not None and corte_dt.astimezone(VET).date() < _ahora_utc().astimezone(VET).date():
        return []
    try:
        d = http(f"{ESPN}/{slug}/teams/{team_id}/roster", ttl=3600 * 6)
    except Exception:
        return []
    out = []
    for a in d.get("athletes", []):
        st = {}
        for cat in a.get("statistics", {}).get("splits", {}).get("categories", []):
            for s in cat.get("stats", []):
                if s["name"] in ("appearances", "totalShots", "shotsOnTarget", "totalGoals", "saves"):
                    st[s["name"]] = float(s.get("value", 0) or 0)
        pj = st.get("appearances", 0)
        sh = st.get("totalShots", 0)
        sot = st.get("shotsOnTarget", 0)
        sv = st.get("saves", 0)
        pos = (a.get("position") or {}).get("abbreviation", "")
        if pj >= 4 and (sh > 0 or sv > 0):
            out.append(dict(
                nombre=a.get("displayName", "?"),
                pos=pos,
                pj=int(pj),
                sh_pg=round(sh / pj, 2),
                sot_pg=round(sot / pj, 2),
                sv_pg=round(sv / pj, 2),
                goles=int(st.get("totalGoals", 0)),
            ))
    return out


# ---------------- Normalización, Alias y Matching Verificable ----------------

_CHAR_MAP = str.maketrans({
    "ø": "o", "Ø": "o", "ß": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe",
    "đ": "d", "Đ": "d", "ł": "l", "Ł": "l",
})
_AFIJOS_CLUB = re.compile(
    r"\b(fc|cf|sc|ac|as|sv|afc|rb|rc|ud|cd|ssc|ogc|vfb|vfl|tsg|fsv|losc|sk|fk|bk|bc|kv|if|ik|gnk|tc|jk)\b"
)

# Equivalencias canónicas verificadas ESPN <-> Bzzoiro / OddsAPI para clubes europeos
_CLUB_CANONICO = {
    "internazionale": "inter",
    "inter milan": "inter",
    "inter": "inter",
    "olympique de marseille": "marseille",
    "olympique marseille": "marseille",
    "marseille": "marseille",
    "olympique lyonnais": "lyon",
    "lyon": "lyon",
    "stade brestois 29": "brest",
    "stade brestois": "brest",
    "brest": "brest",
    "stade rennais": "rennes",
    "rennes": "rennes",
    "paris saint germain": "paris saint germain",
    "psg": "paris saint germain",
    "cologne": "koln",
    "koln": "koln",
    "mainz 05": "mainz",
    "mainz": "mainz",
    "bayern munich": "bayern munchen",
    "bayern munchen": "bayern munchen",
    "bayer 04 leverkusen": "bayer leverkusen",
    "bayer leverkusen": "bayer leverkusen",
    "borussia monchengladbach": "borussia monchengladbach",
    "m gladbach": "borussia monchengladbach",
    "deportivo alaves": "alaves",
    "alaves": "alaves",
    "deportivo de a coruna": "deportivo la coruna",
    "deportivo la coruna": "deportivo la coruna",
    "deportivo": "deportivo la coruna",
    "real racing club": "racing santander",
    "racing santander": "racing santander",
    "atletico de madrid": "atletico madrid",
    "atletico madrid": "atletico madrid",
    "athletic club": "athletic bilbao",
    "athletic bilbao": "athletic bilbao",
    "celta de vigo": "celta vigo",
    "celta vigo": "celta vigo",
    "wolverhampton wanderers": "wolves",
    "wolves": "wolves",
    "man united": "manchester united",
    "manchester united": "manchester united",
    "man city": "manchester city",
    "manchester city": "manchester city",
    "nottm forest": "nottingham forest",
    "nottingham forest": "nottingham forest",
    "tottenham hotspur": "tottenham",
    "tottenham": "tottenham",
    "spurs": "tottenham",
    "red bull salzburg": "salzburg",
    "salzburg": "salzburg",
    "sparta praha": "sparta prague",
    "sparta prague": "sparta prague",
    "slavia praha": "slavia prague",
    "slavia prague": "slavia prague",
    "royale union saint gilloise": "union saint gilloise",
    "union st gilloise": "union saint gilloise",
    "union saint gilloise": "union saint gilloise",
    "sporting cp": "sporting cp",
    "sporting lisbon": "sporting cp",
    "sporting clube de portugal": "sporting cp",
    "estrela": "estrela amadora",
    "estrela amadora": "estrela amadora",
    "estrela da amadora": "estrela amadora",
    "santa clara": "santa clara",
    "santa clara azores": "santa clara",
    "estoril": "estoril",
    "estoril praia": "estoril",
    "braga": "braga",
    "sporting braga": "braga",
    "sporting de braga": "braga",
    "vitoria": "vitoria guimaraes",
    "vitoria guimaraes": "vitoria guimaraes",
    "vitoria de guimaraes": "vitoria guimaraes",
    "avs": "avs",
    "avs futebol sad": "avs",
    "afs": "avs",
    "nacional": "nacional",
    "nacional da madeira": "nacional",
    "gil vicente": "gil vicente",
    "gil vicente barcelos": "gil vicente",
    "casa pia": "casa pia",
    "casa pia atletico clube": "casa pia",
    "crvena zvezda": "red star belgrade",
    "red star belgrade": "red star belgrade",
    "kobenhavn": "copenhagen",
    "copenhagen": "copenhagen",
    "ferencvarosi": "ferencvaros",
    "ferencvaros": "ferencvaros",
    "olympiakos": "olympiacos",
    "olympiacos piraeus": "olympiacos",
    "olympiacos": "olympiacos",
    "paok salonika": "paok",
    "paok": "paok",
}


def normalizar_nombre(nombre: str | None) -> str:
    """Normaliza nombres de clubes preservando marcadores de filiales/femenino (u23, u21, b, ii, women)."""
    raw = str(nombre or "").translate(_CHAR_MAP)
    s = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    # Quitar prefijos numéricos fundacionales tipo '1. fc koln' o '1899 hoffenheim' sin tocar 'u23'/'u19'
    s = re.sub(r"^\b(1|04|05|1899|1909|1860|1848)\b\.?", " ", s.strip())
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = _AFIJOS_CLUB.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return _CLUB_CANONICO.get(s, s)


def _cargar_alias(alias_path: Path | None = None) -> dict:
    p = Path(alias_path or ALIAS_FILE)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _guardar_alias(al: dict, alias_path: Path | None = None) -> None:
    p = Path(alias_path or ALIAS_FILE)
    try:
        p.write_text(json.dumps(al, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _resolver_entrada_alias(equipo_espn: dict, alias: dict, liga_slug: str | None) -> dict | None:
    """Busca la configuración de alias verificando ID de ESPN y competición cuando existen."""
    nom = equipo_espn.get("nombre") or ""
    tid = str(equipo_espn.get("id") or "")
    # 1. Búsqueda por espn_id oficial confirmado
    if tid:
        for _, cfg in alias.items():
            if isinstance(cfg, dict) and cfg.get("confirmado") and str(cfg.get("espn_id") or "") == tid:
                ligas_cfg = cfg.get("ligas")
                if not ligas_cfg or not liga_slug or liga_slug in ligas_cfg:
                    return cfg
    # 2. Búsqueda por nombre exacto en alias
    cfg = alias.get(nom)
    if isinstance(cfg, dict):
        espn_cfg = str(cfg.get("espn_id") or "")
        if espn_cfg and tid and espn_cfg != tid:
            return None
        ligas_cfg = cfg.get("ligas")
        if ligas_cfg and liga_slug and liga_slug not in ligas_cfg:
            return None
        return cfg
    return None


def _similitud_equipo(
    equipo_espn: dict,
    cand_nombre: str | None,
    cand_id: int | str | None,
    alias: dict,
    fuente: str,
    liga_slug: str | None,
) -> float:
    """Calcula similitud [0..1] de UN equipo individual dando prioridad a IDs oficiales confirmados."""
    if not cand_nombre:
        return 0.0
    cfg = _resolver_entrada_alias(equipo_espn, alias, liga_slug)

    # Prioridad 1: ID oficial confirmado para la fuente (ej. bzzoiro_id)
    if cfg and cfg.get("confirmado"):
        id_fuente = cfg.get(f"{fuente}_id")
        if id_fuente is not None and cand_id is not None and str(id_fuente) == str(cand_id):
            return 1.0

    variantes_espn = []
    if cfg:
        al_src = (cfg.get("aliases_confirmados") or {}).get(fuente)
        if al_src:
            variantes_espn.append(al_src)
        if cfg.get("mapear_a"):
            variantes_espn.append(cfg["mapear_a"])
    if equipo_espn.get("nombre"):
        variantes_espn.append(equipo_espn["nombre"])
    if equipo_espn.get("short_nombre"):
        variantes_espn.append(equipo_espn["short_nombre"])

    nc = normalizar_nombre(cand_nombre)
    if not nc:
        return 0.0

    # Bloquear falsos positivos con equipos juveniles, reservas o femeninos si el equipo ESPN no lo es
    marcadores_filial = {"u23", "u21", "u19", "u20", "ii", "women", "femenino", "ladies"}
    tokens_cand = set(nc.split())
    espn_base_tokens = set(normalizar_nombre(equipo_espn.get("nombre", "")).split())
    if (tokens_cand & marcadores_filial) and not (espn_base_tokens & marcadores_filial):
        return 0.0

    mejor = 0.0
    for v in variantes_espn:
        nv = normalizar_nombre(v)
        if not nv:
            continue
        if nv == nc:
            return 1.0
        sc = difflib.SequenceMatcher(None, nv, nc).ratio()
        if sc > mejor:
            mejor = sc
    return round(mejor, 4)


def _registrar_sugerencias_ordenadas(
    equipo_nombre: str,
    sugerencias_top3: list[dict],
    alias_path: Path | None = None,
) -> None:
    """Guarda hasta 3 sugerencias ordenadas por similitud real sin pisar alias confirmados ni rellenar mapear_a."""
    if not equipo_nombre:
        return
    al = _cargar_alias(alias_path)
    actual = al.get(equipo_nombre)
    if isinstance(actual, dict) and (actual.get("confirmado") or actual.get("mapear_a")):
        return
    al[equipo_nombre] = {
        "sugerencias": sugerencias_top3[:3],
        "mapear_a": actual.get("mapear_a", "") if isinstance(actual, dict) else "",
    }
    _guardar_alias(al, alias_path)


def match_evento_detallado(
    g: dict,
    eventos: list[dict],
    alias: dict | None = None,
    *,
    fuente: str = "oddsapi",
    min_lado: float = MATCH_MIN_LADO,
    min_promedio: float = MATCH_MIN_PROMEDIO,
    margen_ambiguedad: float = MATCH_MARGEN_AMBIGUEDAD,
    max_horas_diff: float = MATCH_MAX_HORAS_DIFF,
    registrar_no_match: bool = True,
    alias_path: Path | None = None,
) -> dict:
    """Evalúa matching estricto por local, visitante, orientación, competición, horario y ambigüedad."""
    alias_d = alias if alias is not None else _cargar_alias(alias_path)
    liga_slug = g.get("liga")
    dt_g = _parse_iso_utc(g.get("inicio_iso"))

    candidatos_validos = []
    candidatos_sugerencias = []
    motivo_rechazo_global = "SIN_CANDIDATOS"

    for ev in eventos or []:
        if not isinstance(ev, dict):
            continue
        # 1. Validación de competición
        if fuente == "oddsapi":
            sk_esp = ODDS_SPORT_KEY.get(liga_slug)
            sk_ev = ev.get("sport_key")
            if sk_esp and sk_ev and sk_ev != sk_esp:
                motivo_rechazo_global = "COMPETICION_DISTINTA"
                continue
        elif fuente == "bzzoiro":
            lid, is_women = _bzzoiro_league_info(ev)
            if is_women:
                continue
            bzz_id_esp = BZZOIRO_LEAGUE_ID.get(liga_slug)
            if bzz_id_esp is not None and lid is not None and lid != bzz_id_esp:
                motivo_rechazo_global = "COMPETICION_DISTINTA"
                continue

        ev_home = ev.get("home_team")
        ev_away = ev.get("away_team")
        ev_home_id = ev.get("home_team_id")
        if ev_home_id is None and isinstance(ev.get("home_team_obj"), dict):
            ev_home_id = ev["home_team_obj"].get("id")
        ev_away_id = ev.get("away_team_id")
        if ev_away_id is None and isinstance(ev.get("away_team_obj"), dict):
            ev_away_id = ev["away_team_obj"].get("id")

        sc_h = _similitud_equipo(g["home"], ev_home, ev_home_id, alias_d, fuente, liga_slug)
        sc_a = _similitud_equipo(g["away"], ev_away, ev_away_id, alias_d, fuente, liga_slug)
        sc_avg = round((sc_h + sc_a) / 2.0, 4)

        # Comprobación explícita de orientación invertida (local <-> visitante)
        sw_h = _similitud_equipo(g["home"], ev_away, ev_away_id, alias_d, fuente, liga_slug)
        sw_a = _similitud_equipo(g["away"], ev_home, ev_home_id, alias_d, fuente, liga_slug)
        if sw_h >= min_lado and sw_a >= min_lado and (sw_h + sw_a) > (sc_h + sc_a):
            motivo_rechazo_global = "ORIENTACION_INVERTIDA"
            candidatos_sugerencias.append({
                "candidato": f"{ev_home} vs {ev_away}",
                "home_team": ev_home,
                "away_team": ev_away,
                "score_home": sc_h,
                "score_away": sc_a,
                "score": sc_avg,
                "nota": "ORIENTACION_INVERTIDA",
            })
            continue

        # 2. Validación de fecha y horario
        dt_ev = _parse_iso_utc(ev.get("commence_time") or ev.get("event_date"))
        diff_h = abs((dt_ev - dt_g).total_seconds()) / 3600.0 if (dt_g and dt_ev) else 0.0
        if dt_g and dt_ev and diff_h > max_horas_diff:
            if sc_h >= min_lado and sc_a >= min_lado:
                motivo_rechazo_global = "HORARIO_FUERA_DE_VENTANA"
            candidatos_sugerencias.append({
                "candidato": f"{ev_home} vs {ev_away}",
                "home_team": ev_home,
                "away_team": ev_away,
                "score_home": sc_h,
                "score_away": sc_a,
                "score": sc_avg,
                "nota": f"DIFF_HORAS_{diff_h:.1f}",
            })
            continue

        candidatos_sugerencias.append({
            "candidato": f"{ev_home} vs {ev_away}",
            "home_team": ev_home,
            "away_team": ev_away,
            "score_home": sc_h,
            "score_away": sc_a,
            "score": sc_avg,
        })

        if sc_h >= min_lado and sc_a >= min_lado and sc_avg >= min_promedio:
            candidatos_validos.append({
                "evento": ev,
                "score_home": sc_h,
                "score_away": sc_a,
                "score": sc_avg,
                "diff_horas": round(diff_h, 2),
            })

    # Ordenar sugerencias reales por mayor puntuación descendente (deduplicadas)
    candidatos_sugerencias.sort(key=lambda x: (-x["score"], -x["score_home"], str(x.get("candidato"))))
    sugerencias_unicas = []
    vistos_sug = set()
    for s in candidatos_sugerencias:
        k_s = s["candidato"]
        if k_s not in vistos_sug:
            vistos_sug.add(k_s)
            sugerencias_unicas.append(s)
        if len(sugerencias_unicas) >= 3:
            break

    candidatos_validos.sort(key=lambda x: (-x["score"], x["diff_horas"]))

    if not candidatos_validos:
        if registrar_no_match and sugerencias_unicas:
            sug_h = [
                {"equipo": s["home_team"], "score": s["score_home"]}
                for s in sorted(candidatos_sugerencias, key=lambda x: -x["score_home"])
                if s.get("home_team")
            ]
            dedup_h = []
            vh = set()
            for sh_item in sug_h:
                if sh_item["equipo"] not in vh:
                    vh.add(sh_item["equipo"])
                    dedup_h.append(sh_item)
                if len(dedup_h) >= 3:
                    break
            _registrar_sugerencias_ordenadas(g["home"]["nombre"], dedup_h, alias_path=alias_path)
        return {
            "ok": False,
            "estado": motivo_rechazo_global if motivo_rechazo_global != "SIN_CANDIDATOS" else "SIN_COINCIDENCIA",
            "evento": None,
            "sugerencias": sugerencias_unicas,
        }

    # Detección de ambigüedad: bloquear si existen 2 candidatos distintos casi empatados
    mejor = candidatos_validos[0]
    if len(candidatos_validos) >= 2:
        segundo = candidatos_validos[1]
        id1 = mejor["evento"].get("id")
        id2 = segundo["evento"].get("id")
        if (id1 is None or id2 is None or str(id1) != str(id2)) and (mejor["score"] - segundo["score"]) < margen_ambiguedad:
            return {
                "ok": False,
                "estado": "BLOQUEADO_AMBIGUO",
                "evento": None,
                "candidatos_ambiguos": [
                    {"candidato": f"{c['evento'].get('home_team')} vs {c['evento'].get('away_team')}", "score": c["score"]}
                    for c in candidatos_validos[:2]
                ],
                "sugerencias": sugerencias_unicas,
            }

    return {
        "ok": True,
        "estado": "EMPAREJADO",
        "evento": mejor["evento"],
        "score_home": mejor["score_home"],
        "score_away": mejor["score_away"],
        "score": mejor["score"],
        "diff_horas": mejor["diff_horas"],
        "sugerencias": sugerencias_unicas,
    }


def _match_evento(g, eventos, alias):
    """Wrapper compatible hacia atrás que devuelve el evento o None."""
    r = match_evento_detallado(g, eventos, alias, fuente="oddsapi")
    return r["evento"] if r["ok"] else None


# ---------------- Control Mensual de Créditos y Caché con Metadatos (The Odds API v4) ----------------

def _odds_api_key():
    k = os.environ.get("ODDS_API_KEY", "").strip()
    if k:
        return k
    env_p = Path(__file__).parent / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("ODDS_API_KEY="):
                return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def estado_creditos_oddsapi(
    ahora_utc: dt.datetime | None = None,
    credits_file: Path | None = None,
    umbral_minimo: int = CREDITOS_UMBRAL_MINIMO,
) -> dict:
    """Lee el contador persistente del mes YYYY-MM actual sin resetearlo al cambiar de día."""
    now = ahora_utc or _ahora_utc()
    periodo_actual = now.strftime("%Y-%m")
    cf = Path(credits_file or CREDITS_FILE)
    if not cf.exists():
        return {"ok": True, "periodo": periodo_actual, "remaining": None, "used": None, "motivo": "SIN_HISTORIAL_CREDITOS"}
    try:
        d = json.loads(cf.read_text(encoding="utf-8"))
        per = d.get("periodo_mensual") or str(d.get("fecha") or "")[:7]
        rem = d.get("remaining")
        used = d.get("used")
        if per == periodo_actual and rem is not None:
            rem_i = int(float(rem))
            ok = rem_i >= umbral_minimo
            return {
                "ok": ok,
                "periodo": periodo_actual,
                "remaining": rem_i,
                "used": int(float(used)) if used is not None else None,
                "updated_at": d.get("updated_at"),
                "motivo": "OK" if ok else f"CREDITOS_BAJOS ({rem_i} < {umbral_minimo})",
            }
        # Nuevo mes de facturación: permitir consulta para refrescar cabeceras del nuevo periodo
        return {"ok": True, "periodo": periodo_actual, "remaining": None, "used": None, "motivo": "NUEVO_PERIODO_MENSUAL"}
    except Exception:
        return {"ok": True, "periodo": periodo_actual, "remaining": None, "used": None, "motivo": "LECTURA_FALLIDA"}


def registrar_creditos_oddsapi(
    remaining: int | float | str | None,
    used: int | float | str | None = None,
    ahora_utc: dt.datetime | None = None,
    credits_file: Path | None = None,
) -> None:
    if remaining is None:
        return
    now = ahora_utc or _ahora_utc()
    cf = Path(credits_file or CREDITS_FILE)
    payload = {
        "periodo_mensual": now.strftime("%Y-%m"),
        "fecha": now.date().isoformat(),
        "updated_at": now.isoformat(timespec="seconds"),
        "remaining": int(float(remaining)),
        "used": int(float(used)) if used is not None else None,
    }
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _creditos_ok(umbral_minimo: int = CREDITOS_UMBRAL_MINIMO) -> bool:
    return estado_creditos_oddsapi(umbral_minimo=umbral_minimo)["ok"]


def _leer_sobre_cache(path: Path) -> tuple[object, str | None]:
    """Lee un archivo de caché soportando tanto el sobre V3 como listas/dicts heredados."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("_cache_schema") == "v3":
        return raw.get("payload"), raw.get("captured_at")
    mtime_iso = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
    return raw, mtime_iso


def _escribir_sobre_cache(path: Path, payload: object, captured_at: str, ttl: int) -> None:
    sobre = {
        "_cache_schema": "v3",
        "captured_at": captured_at,
        "ttl_seconds": int(ttl),
        "payload": payload,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_p.write_text(json.dumps(sobre, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_p, path)
    finally:
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except Exception:
                pass


def _http_odds_con_meta(
    url: str,
    cache_name: str,
    *,
    mercado: str = "h2h",
    ttl: int | None = None,
    umbral_creditos: int = CREDITOS_UMBRAL_MINIMO,
    ahora_utc: dt.datetime | None = None,
    cache_dir: Path | None = None,
    credits_file: Path | None = None,
    opener=urllib.request.urlopen,
) -> dict:
    """Obtiene datos de The Odds API separando TTL de caché, guardia mensual de créditos y frescura real."""
    now = ahora_utc or _ahora_utc()
    ttl_eff = ttl if ttl is not None else TTL_POR_MERCADO.get(mercado, 3 * 3600)
    max_edad = MAX_EDAD_FRESCURA.get(mercado, 6 * 3600)
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    key = cdir / f"{cache_name}.json"

    with _lock_para(f"oddsapi:{cache_name}"):
        if key.exists():
            try:
                payload_c, cap_iso = _leer_sobre_cache(key)
                cap_dt = _parse_iso_utc(cap_iso)
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                if edad < ttl_eff:
                    return {
                        "payload": payload_c,
                        "captured_at": cap_iso,
                        "from_cache": True,
                        "from_fallback": False,
                        "es_fresca": edad <= max_edad,
                        "motivo": "CACHE_VIGENTE",
                    }
            except Exception:
                pass

        est_cred = estado_creditos_oddsapi(ahora_utc=now, credits_file=credits_file, umbral_minimo=umbral_creditos)
        if not est_cred["ok"]:
            if key.exists():
                try:
                    payload_fb, cap_iso = _leer_sobre_cache(key)
                    cap_dt = _parse_iso_utc(cap_iso)
                    edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                    return {
                        "payload": payload_fb,
                        "captured_at": cap_iso,
                        "from_cache": True,
                        "from_fallback": True,
                        "es_fresca": edad <= max_edad,
                        "motivo": f"FALLBACK_{est_cred['motivo']}",
                    }
                except Exception:
                    pass
            return {
                "payload": [],
                "captured_at": None,
                "from_cache": False,
                "from_fallback": True,
                "es_fresca": False,
                "motivo": est_cred["motivo"],
            }

        try:
            req = urllib.request.Request(url, headers=UA)
            with opener(req, timeout=20) as resp:
                txt = resp.read().decode("utf-8")
                hdrs = getattr(resp, "headers", {}) or {}
                rem = hdrs.get("x-requests-remaining")
                used = hdrs.get("x-requests-used")
                if rem is not None:
                    registrar_creditos_oddsapi(rem, used, ahora_utc=now, credits_file=credits_file)
            payload_new = json.loads(txt)
            cap_now = now.isoformat(timespec="seconds")
            _escribir_sobre_cache(key, payload_new, cap_now, ttl_eff)
            return {
                "payload": payload_new,
                "captured_at": cap_now,
                "from_cache": False,
                "from_fallback": False,
                "es_fresca": True,
                "motivo": "DESCARGA_EN_VIVO",
            }
        except Exception as e:
            err_limpio = _sanitizar_texto(e)
            print(f"[The Odds API] Fallback por error: {err_limpio}")
            if key.exists():
                try:
                    payload_fb, cap_iso = _leer_sobre_cache(key)
                    cap_dt = _parse_iso_utc(cap_iso)
                    edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                    return {
                        "payload": payload_fb,
                        "captured_at": cap_iso,
                        "from_cache": True,
                        "from_fallback": True,
                        "es_fresca": edad <= max_edad,
                        "motivo": f"FALLBACK_ERROR_RED: {err_limpio}",
                    }
                except Exception:
                    pass
            return {
                "payload": [],
                "captured_at": None,
                "from_cache": False,
                "from_fallback": True,
                "es_fresca": False,
                "motivo": f"ERROR_SIN_CACHE: {err_limpio}",
            }


# ---------------- Selección Rigurosa de Bookmaker y Mercados Completos (Tarea 4) ----------------

def _rango_prioridad_bm(bm_key: str) -> int:
    try:
        return BOOKMAKER_PRIORIDAD.index(bm_key)
    except ValueError:
        return 999


def seleccionar_mercado_bookmakers(
    bookmakers: list[dict],
    *,
    market_key: str,
    home_team_ev: str | None = None,
    away_team_ev: str | None = None,
    linea_exacta: float | None = None,
    captured_fallback: str | None = None,
    ahora_utc: dt.datetime | None = None,
) -> dict:
    """Extrae un mercado garantizando lados del MISMO bookmaker para referencia/devigging y mejor precio ejecutable."""
    now = ahora_utc or _ahora_utc()
    max_edad = MAX_EDAD_FRESCURA.get(market_key if market_key in MAX_EDAD_FRESCURA else "totals", 6 * 3600)
    nh_ev = normalizar_nombre(home_team_ev)
    na_ev = normalizar_nombre(away_team_ev)

    completos = []
    incompletos = []
    mejores_frescos: dict[str, tuple[float, str]] = {}

    for bm in bookmakers or []:
        bm_key = str(bm.get("key") or "unknown")
        bm_upd = bm.get("last_update") or captured_fallback
        bm_dt = _parse_iso_utc(bm_upd)
        es_fresco_bm = bool(bm_dt and (now - bm_dt).total_seconds() <= max_edad)

        for mkt in bm.get("markets") or []:
            if mkt.get("key") != market_key:
                continue
            mkt_upd = mkt.get("last_update") or bm_upd
            outs = mkt.get("outcomes") or []

            if market_key == "h2h":
                lados = {}
                for o in outs:
                    pr = o.get("price")
                    if pr is None or float(pr) <= 1.0:
                        continue
                    nm = normalizar_nombre(o.get("name"))
                    if nm == "draw":
                        lados["empate"] = float(pr)
                    elif nh_ev and (nm == nh_ev or difflib.SequenceMatcher(None, nm, nh_ev).ratio() >= 0.80):
                        lados["local"] = float(pr)
                    elif na_ev and (nm == na_ev or difflib.SequenceMatcher(None, nm, na_ev).ratio() >= 0.80):
                        lados["visita"] = float(pr)
                if es_fresco_bm:
                    for k_l, v_l in lados.items():
                        if k_l not in mejores_frescos or v_l > mejores_frescos[k_l][0]:
                            mejores_frescos[k_l] = (v_l, bm_key)
                if {"local", "empate", "visita"}.issubset(lados.keys()):
                    overround = (1.0 / lados["local"]) + (1.0 / lados["empate"]) + (1.0 / lados["visita"])
                    completos.append({
                        "bookmaker": bm_key, "last_update": mkt_upd, "es_fresco": es_fresco_bm,
                        "lados": lados, "overround": round(overround, 5),
                    })
                elif lados:
                    incompletos.append({"bookmaker": bm_key, "last_update": mkt_upd, "lados": lados})

            elif market_key == "totals" and linea_exacta is not None:
                lados = {}
                for o in outs:
                    pt = o.get("point")
                    pr = o.get("price")
                    # Validación estricta: no mezclar líneas distintas (ej. 2.25 vs 2.5)
                    if pt is None or abs(float(pt) - float(linea_exacta)) > 1e-6:
                        continue
                    if pr is None or float(pr) <= 1.0:
                        continue
                    side_nm = str(o.get("name") or "").strip().lower()
                    if side_nm in ("over", "under"):
                        lados[side_nm] = float(pr)
                if es_fresco_bm:
                    for k_l, v_l in lados.items():
                        if k_l not in mejores_frescos or v_l > mejores_frescos[k_l][0]:
                            mejores_frescos[k_l] = (v_l, bm_key)
                if {"over", "under"}.issubset(lados.keys()):
                    overround = (1.0 / lados["over"]) + (1.0 / lados["under"])
                    completos.append({
                        "bookmaker": bm_key, "last_update": mkt_upd, "es_fresco": es_fresco_bm,
                        "lados": lados, "overround": round(overround, 5), "linea": float(linea_exacta),
                    })
                elif lados:
                    incompletos.append({"bookmaker": bm_key, "last_update": mkt_upd, "lados": lados, "linea": float(linea_exacta)})

            elif market_key == "btts":
                lados = {}
                for o in outs:
                    pr = o.get("price")
                    if pr is None or float(pr) <= 1.0:
                        continue
                    side_nm = str(o.get("name") or "").strip().lower()
                    if side_nm == "yes":
                        lados["si"] = float(pr)
                    elif side_nm == "no":
                        lados["no"] = float(pr)
                if es_fresco_bm:
                    for k_l, v_l in lados.items():
                        if k_l not in mejores_frescos or v_l > mejores_frescos[k_l][0]:
                            mejores_frescos[k_l] = (v_l, bm_key)
                if {"si", "no"}.issubset(lados.keys()):
                    overround = (1.0 / lados["si"]) + (1.0 / lados["no"])
                    completos.append({
                        "bookmaker": bm_key, "last_update": mkt_upd, "es_fresco": es_fresco_bm,
                        "lados": lados, "overround": round(overround, 5),
                    })
                elif lados:
                    incompletos.append({"bookmaker": bm_key, "last_update": mkt_upd, "lados": lados})

    if not completos:
        return {
            "disponible": False,
            "mercado_completo": False,
            "referencia": None,
            "mejores_ejecutables": mejores_frescos,
            "incompletos": incompletos,
        }

    # Priorizar primero bookmakers frescos, luego prioridad sharpness, luego menor margen (overround)
    completos.sort(key=lambda c: (0 if c["es_fresco"] else 1, _rango_prioridad_bm(c["bookmaker"]), c["overround"]))
    return {
        "disponible": True,
        "mercado_completo": True,
        "referencia": completos[0],
        "alternativos_completos": len(completos),
        "mejores_ejecutables": mejores_frescos,
        "incompletos": incompletos,
    }


def _mejor_bookmaker(bms):
    """Mantenida por compatibilidad directa."""
    for pref in BOOKMAKER_PRIORIDAD:
        for b in bms or []:
            if b.get("key") == pref:
                return b
    return bms[0] if bms else None


def obtener_cuotas_oddsapi_detalladas(
    juegos: list[dict],
    *,
    partidos_con_btts_externo: set[str] | None = None,
    ahora_utc: dt.datetime | None = None,
) -> dict[str, dict[str, dict]]:
    """Obtiene catálogo detallado de cotizaciones desde The Odds API v4 separando directas, sintéticas y obsoletas."""
    api_key = _odds_api_key()
    if not api_key or not juegos:
        return {}
    now = ahora_utc or _ahora_utc()
    alias = _cargar_alias()
    ligas = {g["liga"] for g in juegos if g["liga"] in ODDS_SPORT_KEY}
    por_liga_meta = {}
    for slug in ligas:
        sk = ODDS_SPORT_KEY[slug]
        url = f"https://api.the-odds-api.com/v4/sports/{sk}/odds/?apiKey={api_key}&regions=eu&markets=h2h,totals&oddsFormat=decimal"
        por_liga_meta[slug] = _http_odds_con_meta(url, f"oddsapi_{sk}", mercado="h2h", ahora_utc=now)

    evitar_btts = partidos_con_btts_externo or set()
    out: dict[str, dict[str, dict]] = {}

    for g in juegos:
        slug = g["liga"]
        meta_liga = por_liga_meta.get(slug) or {}
        evs = meta_liga.get("payload") or []
        m_res = match_evento_detallado(g, evs, alias, fuente="oddsapi")
        if not m_res["ok"] or not m_res["evento"]:
            continue
        ev = m_res["evento"]
        ev_id = str(ev.get("id") or "")
        bms = ev.get("bookmakers") or []
        cap_base = meta_liga.get("captured_at")
        cat: dict[str, dict] = {}

        # 1. Mercado 1X2 (h2h) + Doble Oportunidad SINTÉTICA (dutching)
        sel_h2h = seleccionar_mercado_bookmakers(
            bms, market_key="h2h", home_team_ev=ev.get("home_team"), away_team_ev=ev.get("away_team"),
            captured_fallback=cap_base, ahora_utc=now,
        )
        if sel_h2h["mercado_completo"] and sel_h2h["referencia"]:
            ref = sel_h2h["referencia"]
            lados = ref["lados"]
            mej = sel_h2h["mejores_ejecutables"]
            for k_side, k_dest, lbl in (
                ("local", "ml_local", f"{g['home']['nombre']} Ganador"),
                ("empate", "ml_empate", "Empate"),
                ("visita", "ml_visita", f"{g['away']['nombre']} Ganador"),
            ):
                mj = mej.get(k_side)
                cot = construir_cotizacion(
                    valor=lados[k_side], fuente="oddsapi", bookmaker=ref["bookmaker"],
                    mercado="h2h", clave=k_dest, linea=None, seleccion=lbl,
                    captured_at=ref["last_update"], es_directa=True, es_sintetica=False,
                    ahora_utc=now, event_id=ev_id, mercado_completo=True, lados_operador=lados,
                    mejor_ejecutable=mj[0] if mj else None, mejor_bookmaker=mj[1] if mj else None,
                )
                if cot:
                    cat[k_dest] = cot

            # Doble Oportunidad derivada de 1X2 del MISMO operador -> SINTÉTICA (no directa)
            o1, ox, o2 = lados["local"], lados["empate"], lados["visita"]
            dc1x_val = (o1 * ox) / (o1 + ox)
            dcx2_val = (o2 * ox) / (o2 + ox)
            for k_dc, val_dc, lbl_dc in (
                ("dc_1x", dc1x_val, f"{g['home']['nombre']} o Empate (1X)"),
                ("dc_x2", dcx2_val, f"{g['away']['nombre']} o Empate (X2)"),
            ):
                cot_dc = construir_cotizacion(
                    valor=val_dc, fuente="oddsapi", bookmaker=ref["bookmaker"],
                    mercado="h2h", clave=k_dc, linea=None, seleccion=lbl_dc,
                    captured_at=ref["last_update"], es_directa=False, es_sintetica=True,
                    ahora_utc=now, event_id=ev_id, mercado_completo=True,
                    lados_operador={"ml_local": o1, "ml_empate": ox, "ml_visita": o2},
                )
                if cot_dc:
                    cat[k_dc] = cot_dc

        # 2. Totales por línea exacta (1.5, 2.5, 3.5) sin mezclar líneas ni operadores
        for ln in (1.5, 2.5, 3.5):
            suf = int(ln * 10)
            sel_tot = seleccionar_mercado_bookmakers(
                bms, market_key="totals", linea_exacta=ln, captured_fallback=cap_base, ahora_utc=now,
            )
            if sel_tot["mercado_completo"] and sel_tot["referencia"]:
                ref_t = sel_tot["referencia"]
                lados_t = ref_t["lados"]
                mej_t = sel_tot["mejores_ejecutables"]
                for side_t, k_dest, lbl_t in (
                    ("over", f"over{suf}", f"Over {ln} Goles"),
                    ("under", f"under{suf}", f"Under {ln} Goles"),
                ):
                    mj = mej_t.get(side_t)
                    cot_t = construir_cotizacion(
                        valor=lados_t[side_t], fuente="oddsapi", bookmaker=ref_t["bookmaker"],
                        mercado="totals", clave=k_dest, linea=ln, seleccion=lbl_t,
                        captured_at=ref_t["last_update"], es_directa=True, es_sintetica=False,
                        ahora_utc=now, event_id=ev_id, mercado_completo=True, lados_operador=lados_t,
                        mejor_ejecutable=mj[0] if mj else None, mejor_bookmaker=mj[1] if mj else None,
                    )
                    if cot_t:
                        cat[k_dest] = cot_t

        # 3. BTTS por evento: solo si el partido es futuro, no cubierto ya por fuente primaria fresca, y créditos >= umbral secundario
        dt_ini = _parse_iso_utc(g.get("inicio_iso"))
        es_futuro = bool(dt_ini is None or dt_ini > now)
        if es_futuro and ev_id and g["partido"] not in evitar_btts and _creditos_ok(CREDITOS_UMBRAL_BTTS_EVENTO):
            sk = ODDS_SPORT_KEY[slug]
            u_ev = f"https://api.the-odds-api.com/v4/sports/{sk}/events/{ev_id}/odds?apiKey={api_key}&regions=eu&markets=btts&oddsFormat=decimal"
            meta_btts = _http_odds_con_meta(
                u_ev, f"oddsapi_btts_{ev_id}", mercado="btts", umbral_creditos=CREDITOS_UMBRAL_BTTS_EVENTO, ahora_utc=now,
            )
            ev_btts = meta_btts.get("payload")
            bms_b = (ev_btts.get("bookmakers") if isinstance(ev_btts, dict) else None) or []
            sel_b = seleccionar_mercado_bookmakers(
                bms_b, market_key="btts", captured_fallback=meta_btts.get("captured_at"), ahora_utc=now,
            )
            if sel_b["mercado_completo"] and sel_b["referencia"]:
                ref_b = sel_b["referencia"]
                lados_b = ref_b["lados"]
                mej_b = sel_b["mejores_ejecutables"]
                for side_b, k_dest, lbl_b in (
                    ("si", "btts_si", "Ambos Marcan — SÍ"),
                    ("no", "btts_no", "Ambos Marcan — NO"),
                ):
                    mj = mej_b.get(side_b)
                    cot_b = construir_cotizacion(
                        valor=lados_b[side_b], fuente="oddsapi", bookmaker=ref_b["bookmaker"],
                        mercado="btts", clave=k_dest, linea=None, seleccion=lbl_b,
                        captured_at=ref_b["last_update"], es_directa=True, es_sintetica=False,
                        ahora_utc=now, event_id=ev_id, mercado_completo=True, lados_operador=lados_b,
                        mejor_ejecutable=mj[0] if mj else None, mejor_bookmaker=mj[1] if mj else None,
                    )
                    if cot_b:
                        cat[k_dest] = cot_b

        if cat:
            out[g["partido"]] = cat
    return out


def obtener_cuotas_reales(juegos):
    """Wrapper compatible que devuelve {partido: {clave: valor}} excluyendo cuotas obsoletas."""
    det = obtener_cuotas_oddsapi_detalladas(juegos)
    return {p: extraer_mapa_plano(c) for p, c in det.items() if extraer_mapa_plano(c)}


# ---------------- Bzzoiro Sports Data (API v2 — Paginación Completa y Cuotas) ----------------

def _bzzoiro_key():
    k = os.environ.get("BZZOIRO_API_KEY", "").strip()
    if k:
        return k
    env_p = Path(__file__).parent / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("BZZOIRO_API_KEY="):
                return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _bzzoiro_league_info(ev: dict) -> tuple[int | None, bool]:
    """Extrae (league_id, is_women) soportando tanto v2 (league_id plano) como v1 (league dict)."""
    lg_obj = ev.get("league")
    if isinstance(lg_obj, dict):
        lid = lg_obj.get("id")
        try:
            return (int(lid) if lid is not None else None), bool(lg_obj.get("is_women") is True)
        except (TypeError, ValueError):
            return None, bool(lg_obj.get("is_women") is True)
    lid = ev.get("league_id")
    try:
        return (int(lid) if lid is not None else None), bool(ev.get("is_women") is True)
    except (TypeError, ValueError):
        return None, bool(ev.get("is_women") is True)


def _filtrar_eventos_bzzoiro_por_ligas(evs: list[dict], ligas_objetivo: set[int] | None) -> list[dict]:
    if not ligas_objetivo:
        return list(evs or [])
    out = []
    for e in evs or []:
        if not isinstance(e, dict):
            continue
        lid, is_women = _bzzoiro_league_info(e)
        if is_women:
            continue
        if lid is None or lid in ligas_objetivo:
            out.append(e)
    return out


def _parsear_cuotas_bzzoiro_v2(rows: list[dict]) -> dict[str, float]:
    """Convierte filas de /api/v2/odds/ (preferencia consensus, pre-partido) al mapa plano odds_*."""
    out: dict[str, float] = {}
    if not rows:
        return out

    elegibles = [r for r in rows if isinstance(r, dict) and r.get("is_live") is not True]
    cons = [r for r in elegibles if str(r.get("bookmaker_slug") or "").strip().lower() == "consensus"]
    fuente_rows = cons if cons else elegibles

    for r in fuente_rows:
        try:
            val = float(r.get("decimal_odds"))
        except (TypeError, ValueError):
            continue
        if val <= 1.0:
            continue
        mkt = str(r.get("market") or "").strip().lower()
        outcome = str(r.get("outcome") or "").strip().lower()
        if mkt == "1x2":
            if outcome == "home":
                out["odds_home"] = val
            elif outcome == "draw":
                out["odds_draw"] = val
            elif outcome == "away":
                out["odds_away"] = val
        elif mkt == "double_chance":
            if outcome == "1x":
                out["odds_dc_1x"] = val
            elif outcome == "x2":
                out["odds_dc_x2"] = val
            elif outcome == "12":
                out["odds_dc_12"] = val
        elif mkt == "btts":
            if outcome == "yes":
                out["odds_btts_yes"] = val
            elif outcome == "no":
                out["odds_btts_no"] = val
        elif mkt in ("over_under_05", "over_under_15", "over_under_25", "over_under_35"):
            suf = mkt.rsplit("_", 1)[-1]
            if outcome == "over":
                out[f"odds_over_{suf}"] = val
            elif outcome == "under":
                out[f"odds_under_{suf}"] = val
        elif mkt == "asian_handicap":
            ln_raw = r.get("line")
            try:
                ln_f = float(ln_raw)
            except (TypeError, ValueError):
                continue
            # En Bzzoiro v2, `line` siempre está expresada desde el equipo LOCAL.
            # Para el visitante, la línea real del visitante es `-line`.
            side = "home" if outcome == "home" else ("away" if outcome == "away" else "")
            if side:
                ln_eff = -ln_f if side == "away" else ln_f
                if abs(ln_eff) in (0.5, 1.5):
                    sign = "+" if ln_eff > 0 else ""
                    out[f"ah_{side}_{sign}{ln_eff:g}"] = val
        elif mkt == "draw_no_bet":
            if outcome == "home":
                out["odds_dnb_home"] = val
            elif outcome == "away":
                out["odds_dnb_away"] = val
        elif mkt == "total_corners":
            ln_raw = r.get("line")
            try:
                ln_f = float(ln_raw)
            except (TypeError, ValueError):
                continue
            if ln_f in (7.5, 8.5, 9.5, 10.5, 11.5):
                suf = str(int(round(ln_f * 10)))
                if outcome == "over":
                    out[f"odds_corners_over_{suf}"] = val
                elif outcome == "under":
                    out[f"odds_corners_under_{suf}"] = val
        elif mkt == "corners_1x2":
            if outcome == "home":
                out["odds_corners_home"] = val
            elif outcome == "draw":
                out["odds_corners_draw"] = val
            elif outcome == "away":
                out["odds_corners_away"] = val
        elif mkt in ("total_cards", "yellow_cards", "total_yellow_cards", "cards_over_under"):
            ln_raw = r.get("line")
            try:
                ln_f = float(ln_raw)
            except (TypeError, ValueError):
                continue
            if ln_f in (2.5, 3.5, 4.5, 5.5, 6.5):
                suf = str(int(round(ln_f * 10)))
                if outcome == "over":
                    out[f"odds_cards_over_{suf}"] = val
                elif outcome == "under":
                    out[f"odds_cards_under_{suf}"] = val
        elif mkt in ("red_card", "total_red_cards"):
            ln_raw = r.get("line")
            ln_ok = (ln_raw is None) or (abs(float(ln_raw) - 0.5) < 1e-6)
            if ln_ok:
                if outcome in ("yes", "over"):
                    out["odds_red_yes"] = val
                elif outcome in ("no", "under"):
                    out["odds_red_no"] = val

    # Guardrail matemático anti-cuotas corruptas/en vivo en Hándicap Asiático:
    # 1) Un par 2-way válido SIEMPRE tiene suma implícita (1/a + 1/b) en [0.95, 1.22].
    # 2) +1.5 siempre es más fácil que 1X/X2; +0.5 equivale a 1X/X2 (no puede discrepar >25%).
    dc_1x = out.get("odds_dc_1x")
    dc_x2 = out.get("odds_dc_x2")
    for k_a, k_b in (
        ("ah_home_-1.5", "ah_away_+1.5"),
        ("ah_home_+1.5", "ah_away_-1.5"),
        ("ah_home_-0.5", "ah_away_+0.5"),
        ("ah_home_+0.5", "ah_away_-0.5"),
    ):
        va, vb = out.get(k_a), out.get(k_b)
        if va and vb:
            ov = (1.0 / va) + (1.0 / vb)
            if not (0.95 <= ov <= 1.22):
                out.pop(k_a, None)
                out.pop(k_b, None)
    if dc_1x and dc_1x > 1.0:
        if out.get("ah_home_+1.5") and out["ah_home_+1.5"] > dc_1x * 1.08:
            out.pop("ah_home_+1.5", None)
            out.pop("ah_away_-1.5", None)
        if out.get("ah_home_+0.5") and (out["ah_home_+0.5"] > dc_1x * 1.25 or out["ah_home_+0.5"] < dc_1x * 0.75):
            out.pop("ah_home_+0.5", None)
            out.pop("ah_away_-0.5", None)
    if dc_x2 and dc_x2 > 1.0:
        if out.get("ah_away_+1.5") and out["ah_away_+1.5"] > dc_x2 * 1.08:
            out.pop("ah_away_+1.5", None)
            out.pop("ah_home_-1.5", None)
        if out.get("ah_away_+0.5") and (out["ah_away_+0.5"] > dc_x2 * 1.25 or out["ah_away_+0.5"] < dc_x2 * 0.75):
            out.pop("ah_away_+0.5", None)
            out.pop("ah_home_-0.5", None)
    return out


def obtener_arbitro_bzzoiro(
    referee_id: int | str | None,
    *,
    api_key: str | None = None,
    cache_dir: Path | None = None,
    opener=urllib.request.urlopen,
) -> dict | None:
    """Descarga y cachea (7 días) estadísticas reales de un árbitro desde Bzzoiro API v2."""
    if referee_id is None or str(referee_id).strip() == "":
        return None
    rid = str(referee_id).strip()
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    cp = cdir / f"bzzoiro_ref_{rid}.json"
    if cp.exists() and (time.time() - cp.stat().st_mtime) < 7 * 86400:
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except Exception:
            pass
    key = api_key if api_key is not None else _bzzoiro_key()
    if not key:
        return None
    hdrs = {"Authorization": f"Token {key}", "User-Agent": UA["User-Agent"]}
    try:
        req = urllib.request.Request(f"{BZZOIRO_API_BASE}/referees/{rid}/", headers=hdrs)
        with opener(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("name"):
            cp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
    except Exception:
        return None
    return None


def obtener_estadisticas_evento_bzzoiro(
    event_id: int | str | None,
    *,
    api_key: str | None = None,
    ttl: int = 3600,
    cache_dir: Path | None = None,
    opener=urllib.request.urlopen,
) -> dict | None:
    """Descarga estadísticas reales (córners, tarjetas, xG, remates) de un evento desde Bzzoiro API v2."""
    if event_id is None or str(event_id).strip() == "":
        return None
    eid = str(event_id).strip()
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    cp = cdir / f"bzzoiro_stats_{eid}.json"
    if cp.exists() and (time.time() - cp.stat().st_mtime) < ttl:
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except Exception:
            pass
    key = api_key if api_key is not None else _bzzoiro_key()
    if not key:
        return None
    hdrs = {"Authorization": f"Token {key}", "User-Agent": UA["User-Agent"]}
    try:
        req = urllib.request.Request(f"{BZZOIRO_API_BASE}/events/{eid}/stats/", headers=hdrs)
        with opener(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict):
            cp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
    except Exception:
        return None
    return None


def _extraer_tarjetas_faltas_de_stats(stats_data: dict | None) -> tuple[dict, dict] | None:
    """Extrae (amarillas, rojas, faltas) de local y visitante desde /events/{id}/stats/ de Bzzoiro v2."""
    if not isinstance(stats_data, dict):
        return None
    st = stats_data.get("stats") if isinstance(stats_data.get("stats"), dict) else stats_data
    if not isinstance(st, dict):
        return None
    h = st.get("home") if isinstance(st.get("home"), dict) else None
    a = st.get("away") if isinstance(st.get("away"), dict) else None
    if not h or not a:
        return None

    def _num(d: dict, *keys: str) -> float | None:
        for k in keys:
            v = d.get(k)
            if isinstance(v, dict):
                v = v.get("value")
            if v is not None:
                try:
                    return float(v)
                except (TypeError, ValueError):
                    pass
        return None

    hy = _num(h, "yellow_cards", "yellowCards", "yellow_card")
    hr = _num(h, "red_cards", "redCards", "red_card")
    hf = _num(h, "fouls", "fouls_committed")
    ay = _num(a, "yellow_cards", "yellowCards", "yellow_card")
    ar = _num(a, "red_cards", "redCards", "red_card")
    af = _num(a, "fouls", "fouls_committed")
    if hy is None and ay is None and hr is None and ar is None:
        return None
    return (
        {"amarillas": hy or 0.0, "rojas": hr or 0.0, "tarjetas": (hy or 0.0) + (hr or 0.0), "faltas": hf},
        {"amarillas": ay or 0.0, "rojas": ar or 0.0, "tarjetas": (ay or 0.0) + (ar or 0.0), "faltas": af},
    )


def obtener_disciplina_equipo_bzzoiro(
    slug: str,
    team_id: int | str | None,
    *,
    n_ultimos: int = 4,
    api_key: str | None = None,
    ttl: int = 3600 * 6,
    cache_dir: Path | None = None,
) -> dict | None:
    """Calcula y cachea (6h) el promedio real de tarjetas amarillas, rojas y faltas de un equipo."""
    if not slug or team_id is None or str(team_id).strip() == "":
        return None
    tid = str(team_id).strip()
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    cp = cdir / f"bzzoiro_disc_{slug}_{tid}.json"
    if cp.exists() and (time.time() - cp.stat().st_mtime) < ttl:
        try:
            d = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("n_partidos", 0) > 0:
                return d
        except Exception:
            pass

    evs = _bzzoiro_season_events(slug, ttl=3600)
    if not evs:
        return None
    recientes: list[tuple[str, str, bool]] = []
    for e in evs:
        if e.get("home_score") is None or e.get("away_score") is None:
            continue
        ht = str(e.get("home_team_id") or "")
        at = str(e.get("away_team_id") or "")
        if ht != tid and at != tid:
            continue
        eid = str(e.get("id") or "")
        if eid:
            recientes.append((str(e.get("event_date") or ""), eid, ht == tid))
    recientes.sort(key=lambda x: x[0], reverse=True)
    recientes = recientes[: max(1, int(n_ultimos))]
    if not recientes:
        return None

    am_l: list[float] = []
    rj_l: list[float] = []
    tj_l: list[float] = []
    fl_l: list[float] = []
    for _, eid, es_loc in recientes:
        st_raw = obtener_estadisticas_evento_bzzoiro(eid, api_key=api_key, ttl=86400 * 7, cache_dir=cdir)
        ext = _extraer_tarjetas_faltas_de_stats(st_raw)
        if not ext:
            continue
        mine = ext[0] if es_loc else ext[1]
        am_l.append(float(mine["amarillas"]))
        rj_l.append(float(mine["rojas"]))
        tj_l.append(float(mine["tarjetas"]))
        if mine.get("faltas") is not None:
            fl_l.append(float(mine["faltas"]))
    if not tj_l:
        return None

    res = {
        "team_id": tid,
        "n_partidos": len(tj_l),
        "amarillas_pp": round(sum(am_l) / len(am_l), 2),
        "rojas_pp": round(sum(rj_l) / len(rj_l), 2),
        "tarjetas_pp": round(sum(tj_l) / len(tj_l), 2),
        "faltas_pp": round(sum(fl_l) / len(fl_l), 1) if fl_l else None,
    }
    try:
        cp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return res


def descargar_eventos_bzzoiro(
    fecha: dt.date,
    *,
    api_key: str | None = None,
    ligas_objetivo: set[int] | None = None,
    max_pages: int = BZZOIRO_MAX_PAGES_DEFAULT,
    max_events: int = BZZOIRO_MAX_EVENTS_DEFAULT,
    ttl: int = TTL_POR_MERCADO["bzzoiro"],
    ahora_utc: dt.datetime | None = None,
    cache_dir: Path | None = None,
    opener=urllib.request.urlopen,
) -> dict:
    """Descarga TODAS las páginas de Bzzoiro API v2 deduplicando IDs, detectando bucles e informando truncamientos."""
    key = api_key if api_key is not None else _bzzoiro_key()
    now = ahora_utc or _ahora_utc()
    max_edad = MAX_EDAD_FRESCURA["bzzoiro"]
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    if isinstance(fecha, str):
        fecha = dt.datetime.strptime(fecha[:10], "%Y-%m-%d").date()
    elif hasattr(fecha, "date") and callable(fecha.date):
        fecha = fecha.date()
    cache_p = cdir / f"bzzoiro_{fecha:%Y%m%d}.json"

    def _leer_cache_bzz() -> dict | None:
        if not cache_p.exists():
            return None
        try:
            raw = json.loads(cache_p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("_cache_schema") == "bzzoiro_v3":
                return raw
            # Formato antiguo (lista truncada a 6 páginas): marcar expresamente como incompleto
            if isinstance(raw, list):
                mtime_iso = dt.datetime.fromtimestamp(cache_p.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
                return {
                    "_cache_schema": "bzzoiro_legacy",
                    "captured_at": mtime_iso,
                    "completo": False,
                    "truncado": True,
                    "motivo_truncado": "CACHE_HEREDADA_SIN_ESTADO_COMPLETO",
                    "paginas_descargadas": None,
                    "results": raw,
                }
        except Exception:
            return None
        return None

    with _lock_para(f"bzzoiro:{fecha:%Y%m%d}"):
        prev = _leer_cache_bzz()
        # Regla 10: solo reutilizar caché sin red si la descarga previa fue COMPLETA y está dentro del TTL
        if prev and prev.get("completo") is True:
            cap_dt = _parse_iso_utc(prev.get("captured_at"))
            edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
            if edad < ttl:
                evs_c = _filtrar_eventos_bzzoiro_por_ligas(prev.get("results") or [], ligas_objetivo)
                return {
                    "eventos": evs_c,
                    "captured_at": prev.get("captured_at"),
                    "completo": True,
                    "truncado": False,
                    "motivo_truncado": None,
                    "paginas": prev.get("paginas_descargadas", 0),
                    "es_fresca": edad <= max_edad,
                    "from_cache": True,
                }

        if not key:
            if prev:
                cap_dt = _parse_iso_utc(prev.get("captured_at"))
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                return {
                    "eventos": _filtrar_eventos_bzzoiro_por_ligas(prev.get("results") or [], ligas_objetivo),
                    "captured_at": prev.get("captured_at"),
                    "completo": bool(prev.get("completo")),
                    "truncado": bool(prev.get("truncado", True)),
                    "motivo_truncado": prev.get("motivo_truncado") or "SIN_API_KEY_FALLBACK",
                    "paginas": prev.get("paginas_descargadas", 0),
                    "es_fresca": edad <= max_edad,
                    "from_cache": True,
                }
            return {
                "eventos": [], "captured_at": None, "completo": False, "truncado": False,
                "motivo_truncado": "SIN_API_KEY", "paginas": 0, "es_fresca": False, "from_cache": False,
            }

        f_prev = (fecha - dt.timedelta(days=1)).isoformat()
        f_next = (fecha + dt.timedelta(days=1)).isoformat()
        next_url: str | None = f"{BZZOIRO_API_BASE}/events/?date_from={f_prev}&date_to={f_next}&limit={BZZOIRO_PAGE_LIMIT}"
        hdrs = {"Authorization": f"Token {key}", "User-Agent": UA["User-Agent"]}

        urls_visitadas: set[str] = set()
        ids_vistos: set[str] = set()
        recolectados: list[dict] = []
        paginas = 0
        truncado = False
        motivo_truncado = None

        try:
            while next_url:
                if next_url in urls_visitadas:
                    truncado = True
                    motivo_truncado = "PAGINA_REPETIDA_DETECTADA"
                    print(f"[Bzzoiro API] AVISO: paginación detenida por bucle de URL repetida en página {paginas + 1}.")
                    break
                if paginas >= max_pages:
                    truncado = True
                    motivo_truncado = f"LIMITE_SEGURIDAD_PAGINAS ({max_pages})"
                    print(f"[Bzzoiro API] AVISO: descarga truncada al alcanzar max_pages={max_pages}.")
                    break

                urls_visitadas.add(next_url)
                req = urllib.request.Request(next_url, headers=hdrs)
                with opener(req, timeout=20) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                paginas += 1

                items = d.get("results") if isinstance(d, dict) else (d if isinstance(d, list) else [])
                if not items:
                    next_url = None
                    break

                for ev in items:
                    if not isinstance(ev, dict):
                        continue
                    eid = ev.get("id")
                    k_id = str(eid) if eid is not None else f"{ev.get('home_team')}|{ev.get('away_team')}|{ev.get('event_date')}"
                    if k_id in ids_vistos:
                        continue
                    ids_vistos.add(k_id)
                    recolectados.append(ev)
                    if len(recolectados) >= max_events:
                        break

                siguiente = d.get("next") if isinstance(d, dict) else None
                if len(recolectados) >= max_events and siguiente:
                    truncado = True
                    motivo_truncado = f"LIMITE_SEGURIDAD_EVENTOS ({max_events})"
                    print(f"[Bzzoiro API] AVISO: descarga truncada al alcanzar max_events={max_events}.")
                    break
                next_url = urllib.parse.urljoin(next_url, siguiente) if isinstance(siguiente, str) and siguiente else None
        except Exception as e:
            err_s = _sanitizar_texto(e)
            print(f"[Bzzoiro API] Error tras {paginas} páginas: {err_s}")
            truncado = True
            motivo_truncado = f"INTERRUPCION_RED: {err_s}"
            # Si falló sin datos útiles o truncó severamente, preferir caché previa si tenía más cobertura
            if prev and len(prev.get("results") or []) > len(recolectados):
                cap_dt = _parse_iso_utc(prev.get("captured_at"))
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                return {
                    "eventos": _filtrar_eventos_bzzoiro_por_ligas(prev.get("results") or [], ligas_objetivo),
                    "captured_at": prev.get("captured_at"),
                    "completo": False,
                    "truncado": True,
                    "motivo_truncado": motivo_truncado,
                    "paginas": paginas,
                    "es_fresca": edad <= max_edad,
                    "from_cache": True,
                }

        completo = not truncado
        cap_now = now.isoformat(timespec="seconds")
        # Solo persistir en disco si hay datos; marcar explícitamente completo=True/False para nunca confundirlos
        if recolectados or completo:
            sobre = {
                "_cache_schema": "bzzoiro_v3",
                "captured_at": cap_now,
                "fecha_consulta": fecha.isoformat(),
                "completo": completo,
                "truncado": truncado,
                "motivo_truncado": motivo_truncado,
                "paginas_descargadas": paginas,
                "total_deduplicados": len(recolectados),
                "results": recolectados,
            }
            cache_p.write_text(json.dumps(sobre, ensure_ascii=False), encoding="utf-8")

        evs_out = _filtrar_eventos_bzzoiro_por_ligas(recolectados, ligas_objetivo)

        return {
            "eventos": evs_out,
            "captured_at": cap_now,
            "completo": completo,
            "truncado": truncado,
            "motivo_truncado": motivo_truncado,
            "paginas": paginas,
            "es_fresca": True,
            "from_cache": False,
        }


LOCK_PREPARTIDO_SEG = 1800.0   # Plan V12: congelamiento total 30 min antes del inicio
KICKOFF_INICIO_SEG = 120.0     # Pitazo inicial / en juego (<= 2 min antes del inicio)


def estado_ventana_partido(
    inicio_iso: str | None,
    ahora_utc: dt.datetime | None = None,
    *,
    completado: bool = False,
) -> dict:
    """Evalúa el ciclo de vida exacto de un partido (Plan V12).

    - `congelado_prepartido`: True si está completado o faltan <= 30 min (`LOCK_PREPARTIDO_SEG`).
      Desde este instante quedan congelados cuotas, bajas, modelo matemático y Agente IA.
    - `en_juego_o_finalizado`: True si está completado o faltan <= 2 min (`KICKOFF_INICIO_SEG`).
      Desde este instante el partido deja de ofrecerse como pick apostable nuevo.
    """
    if completado:
        return {
            "completado": True,
            "congelado_prepartido": True,
            "en_juego_o_finalizado": True,
            "faltan_seg": 0.0,
        }
    if not inicio_iso:
        return {
            "completado": False,
            "congelado_prepartido": False,
            "en_juego_o_finalizado": False,
            "faltan_seg": None,
        }
    kick_dt = _parse_iso_utc(inicio_iso)
    if kick_dt is None:
        return {
            "completado": False,
            "congelado_prepartido": False,
            "en_juego_o_finalizado": False,
            "faltan_seg": None,
        }
    now = ahora_utc or _ahora_utc()
    faltan_seg = (kick_dt - now).total_seconds()
    return {
        "completado": False,
        "congelado_prepartido": faltan_seg <= LOCK_PREPARTIDO_SEG,
        "en_juego_o_finalizado": faltan_seg <= KICKOFF_INICIO_SEG,
        "faltan_seg": faltan_seg,
    }


def calcular_ttl_adaptativo_cuotas(
    inicio_iso: str | None,
    ahora_utc: dt.datetime | None = None,
    *,
    completado: bool = False,
    ttl_default: int = 900,
) -> tuple[int, bool]:
    """Calcula (ttl_segundos, kickoff_locked) según el ciclo de vida real del partido (Plan V10/V12).

    - FINALIZADO o a <= 30 min del inicio (`ahora >= inicio - 1800s`): `(0, True)` -> Congelamiento Pre-Partido (prohibido cambiar cuotas).
    - PRE-PARTIDO 1h a 30m: `180s` (3 min, captura alineaciones oficiales T-60m/T-45m).
    - PRE-PARTIDO 3h a 1h: `300s` (5 min, ventana de movimiento fuerte de cuotas).
    - PRE-PARTIDO > 3h: `900s` (15 min).
    """
    est = estado_ventana_partido(inicio_iso, ahora_utc, completado=completado)
    if est["congelado_prepartido"]:
        return 0, True
    faltan_seg = est["faltan_seg"]
    if faltan_seg is None:
        return min(int(ttl_default or 900), 900), False
    if faltan_seg <= 3600.0:
        return 180, False
    if faltan_seg <= 10800.0:
        return 300, False
    return 900, False


def descargar_cuotas_evento_bzzoiro(
    event_id: int | str,
    *,
    api_key: str | None = None,
    ttl: int | None = None,
    ahora_utc: dt.datetime | None = None,
    cache_dir: Path | None = None,
    opener=urllib.request.urlopen,
    inicio_iso: str | None = None,
    completado: bool = False,
) -> dict:
    """Descarga y cachea cuotas de mercado de un evento desde Bzzoiro API v2 con Kickoff Lock y TTL adaptativo."""
    ev_id_s = str(event_id or "").strip()
    now = ahora_utc or _ahora_utc()
    max_edad = MAX_EDAD_FRESCURA["bzzoiro"]
    if not ev_id_s:
        return {"odds": {}, "captured_at": None, "es_fresca": False, "from_cache": False, "kickoff_locked": False}

    ttl_adapt, kickoff_locked = calcular_ttl_adaptativo_cuotas(
        inicio_iso, now, completado=completado, ttl_default=TTL_POR_MERCADO["bzzoiro"]
    )
    ttl_eff = int(ttl) if ttl is not None else ttl_adapt

    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
    cache_p = cdir / f"bzzoiro_odds_v3_{ev_id_s}.json"
    snap_p = cdir / f"prekickoff_bzz_{ev_id_s}.json"

    with _lock_para(f"bzzoiro_odds:{ev_id_s}"):
        # KICKOFF LOCK (Plan V10): si el partido ya inició o terminó, JAMÁS descargar cuotas en vivo.
        if kickoff_locked:
            if snap_p.exists():
                try:
                    sp_pay, sp_cap = _leer_sobre_cache(snap_p)
                    if isinstance(sp_pay, dict) and sp_pay:
                        return {
                            "odds": sp_pay,
                            "captured_at": sp_cap,
                            "es_fresca": True,
                            "from_cache": True,
                            "kickoff_locked": True,
                        }
                except Exception:
                    pass
            if cache_p.exists():
                try:
                    prev_pay, prev_cap = _leer_sobre_cache(cache_p)
                    kick_dt = _parse_iso_utc(inicio_iso) if inicio_iso else None
                    cap_dt = _parse_iso_utc(prev_cap)
                    # Solo congelar el caché previo si fue capturado ANTES del inicio (nunca cuotas live)
                    es_pre = (kick_dt is None) or (cap_dt is not None and cap_dt <= kick_dt)
                    if isinstance(prev_pay, dict) and prev_pay and es_pre:
                        _escribir_sobre_cache(snap_p, prev_pay, prev_cap or now.isoformat(timespec="seconds"), 86400 * 7)
                        return {
                            "odds": prev_pay,
                            "captured_at": prev_cap,
                            "es_fresca": True,
                            "from_cache": True,
                            "kickoff_locked": True,
                        }
                except Exception:
                    pass
            return {"odds": {}, "captured_at": None, "es_fresca": False, "from_cache": False, "kickoff_locked": True}

        prev_payload = None
        prev_cap = None
        if cache_p.exists():
            try:
                prev_payload, prev_cap = _leer_sobre_cache(cache_p)
                cap_dt = _parse_iso_utc(prev_cap)
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                if isinstance(prev_payload, dict) and edad < ttl_eff:
                    return {
                        "odds": prev_payload,
                        "captured_at": prev_cap,
                        "es_fresca": edad <= max_edad,
                        "from_cache": True,
                        "kickoff_locked": False,
                    }
            except Exception:
                prev_payload = None
                prev_cap = None

        key = api_key if api_key is not None else _bzzoiro_key()
        if not key:
            if isinstance(prev_payload, dict):
                cap_dt = _parse_iso_utc(prev_cap)
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                return {"odds": prev_payload, "captured_at": prev_cap, "es_fresca": edad <= max_edad, "from_cache": True, "kickoff_locked": False}
            return {"odds": {}, "captured_at": None, "es_fresca": False, "from_cache": False, "kickoff_locked": False}

        hdrs = {"Authorization": f"Token {key}", "User-Agent": UA["User-Agent"]}
        next_url: str | None = (
            f"{BZZOIRO_API_BASE}/odds/?event_id={ev_id_s}&bookmaker_slug=consensus&limit={BZZOIRO_PAGE_LIMIT}"
        )
        visitadas: set[str] = set()
        filas: list[dict] = []
        paginas = 0
        try:
            while next_url and paginas < 5:
                if next_url in visitadas:
                    break
                visitadas.add(next_url)
                req = urllib.request.Request(next_url, headers=hdrs)
                with opener(req, timeout=20) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                paginas += 1
                items = d.get("results") if isinstance(d, dict) else (d if isinstance(d, list) else [])
                if not items:
                    break
                filas.extend(x for x in items if isinstance(x, dict))
                sig = d.get("next") if isinstance(d, dict) else None
                next_url = urllib.parse.urljoin(next_url, sig) if isinstance(sig, str) and sig else None
        except Exception as e:
            err_s = _sanitizar_texto(e)
            print(f"[Bzzoiro API] Error al descargar cuotas del evento {ev_id_s}: {err_s}")
            if isinstance(prev_payload, dict):
                cap_dt = _parse_iso_utc(prev_cap)
                edad = (now - cap_dt).total_seconds() if cap_dt else 999999.0
                return {"odds": prev_payload, "captured_at": prev_cap, "es_fresca": edad <= max_edad, "from_cache": True, "kickoff_locked": False}
            return {"odds": {}, "captured_at": None, "es_fresca": False, "from_cache": False, "kickoff_locked": False}

        parsed = _parsear_cuotas_bzzoiro_v2(filas)
        cap_now = now.isoformat(timespec="seconds")
        _escribir_sobre_cache(cache_p, parsed, cap_now, ttl_eff)
        # Guardar siempre el último snapshot pre-partido válido antes del pitazo inicial
        if parsed:
            _escribir_sobre_cache(snap_p, parsed, cap_now, 86400 * 7)
        return {"odds": parsed, "captured_at": cap_now, "es_fresca": True, "from_cache": False, "kickoff_locked": False}


def obtener_cuotas_bzzoiro_detalladas(
    fecha: dt.date,
    juegos: list[dict],
    *,
    ahora_utc: dt.datetime | None = None,
    api_key: str | None = None,
    cache_dir: Path | None = None,
    opener=urllib.request.urlopen,
) -> tuple[dict[str, dict[str, dict]], dict]:
    """Obtiene catálogo detallado de Bzzoiro API v2 validando pares 2-way/3-way completos."""
    if not juegos:
        return {}, {"completo": True, "truncado": False, "paginas": 0}
    now = ahora_utc or _ahora_utc()
    ligas_req = {BZZOIRO_LEAGUE_ID[g["liga"]] for g in juegos if g.get("liga") in BZZOIRO_LEAGUE_ID}
    desc = descargar_eventos_bzzoiro(
        fecha,
        api_key=api_key,
        ligas_objetivo=ligas_req,
        ahora_utc=now,
        cache_dir=cache_dir,
        opener=opener,
    )
    evs = desc["eventos"]
    cap_at = desc["captured_at"]
    if not evs:
        return {}, desc

    alias = _cargar_alias()
    emparejados: list[tuple[dict, dict]] = []
    contexto_bzz: dict[str, dict] = {}
    ref_ids_unicos: set[str] = set()
    for g in juegos:
        m_res = match_evento_detallado(g, evs, alias, fuente="bzzoiro")
        if m_res["ok"] and m_res["evento"]:
            ev_m = m_res["evento"]
            emparejados.append((g, ev_m))
            rid = ev_m.get("referee_id")
            if rid is not None:
                ref_ids_unicos.add(str(rid))
            contexto_bzz[str(g.get("id") or g.get("partido"))] = {
                "bzzoiro_event_id": ev_m.get("id"),
                "liga": g.get("liga") or "",
                "home_team_id": ev_m.get("home_team_id"),
                "away_team_id": ev_m.get("away_team_id"),
                "referee_id": rid,
                "referee": None,
                "home_discipline": None,
                "away_discipline": None,
                "weather": ev_m.get("weather"),
                "travel_distance_km": ev_m.get("travel_distance_km"),
                "round_label": ev_m.get("round_label") or ev_m.get("stage_name") or "",
                "is_local_derby": ev_m.get("is_local_derby"),
                "is_neutral_ground": ev_m.get("is_neutral_ground"),
                "head_to_head": ev_m.get("head_to_head"),
                "home_coach": (ev_m.get("home_coach") or {}).get("name") if isinstance(ev_m.get("home_coach"), dict) else None,
                "away_coach": (ev_m.get("away_coach") or {}).get("name") if isinstance(ev_m.get("away_coach"), dict) else None,
            }
    if ref_ids_unicos and opener is urllib.request.urlopen:
        refs_map: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=min(6, len(ref_ids_unicos))) as ex_r:
            futs_r = {rid: ex_r.submit(obtener_arbitro_bzzoiro, rid, api_key=api_key, cache_dir=cache_dir) for rid in ref_ids_unicos}
            for rid, fr in futs_r.items():
                try:
                    rd = fr.result()
                    if rd:
                        refs_map[rid] = {
                            "id": rd.get("id"),
                            "nombre": rd.get("name"),
                            "pais": rd.get("country"),
                            "partidos": rd.get("matches"),
                            "amarillas_pp": rd.get("avg_yellow_per_match"),
                            "rojas_pp": rd.get("avg_red_per_match"),
                            "faltas_pp": rd.get("avg_fouls_per_match"),
                            "goles_pp": rd.get("avg_goals_per_match"),
                        }
                except Exception:
                    pass
        for ctx_item in contexto_bzz.values():
            rid_i = ctx_item.get("referee_id")
            if rid_i is not None and str(rid_i) in refs_map:
                ctx_item["referee"] = refs_map[str(rid_i)]

    # Disciplina real por equipo (tarjetas amarillas/rojas/faltas en últimos 4 partidos, cacheada 6h)
    if contexto_bzz and opener is urllib.request.urlopen:
        pares_disc: set[tuple[str, str]] = set()
        for ctx_item in contexto_bzz.values():
            lg_d = str(ctx_item.get("liga") or "")
            if not lg_d:
                continue
            if ctx_item.get("home_team_id"):
                pares_disc.add((lg_d, str(ctx_item["home_team_id"])))
            if ctx_item.get("away_team_id"):
                pares_disc.add((lg_d, str(ctx_item["away_team_id"])))
        if pares_disc:
            disc_map: dict[tuple[str, str], dict] = {}
            with ThreadPoolExecutor(max_workers=min(8, len(pares_disc))) as ex_d:
                futs_d = {
                    par: ex_d.submit(obtener_disciplina_equipo_bzzoiro, par[0], par[1], api_key=api_key, cache_dir=cache_dir)
                    for par in pares_disc
                }
                for par, fd in futs_d.items():
                    try:
                        res_d = fd.result()
                        if res_d:
                            disc_map[par] = res_d
                    except Exception:
                        pass
            for ctx_item in contexto_bzz.values():
                lg_d = str(ctx_item.get("liga") or "")
                ht_d = str(ctx_item.get("home_team_id") or "")
                at_d = str(ctx_item.get("away_team_id") or "")
                if (lg_d, ht_d) in disc_map:
                    ctx_item["home_discipline"] = disc_map[(lg_d, ht_d)]
                if (lg_d, at_d) in disc_map:
                    ctx_item["away_discipline"] = disc_map[(lg_d, at_d)]
    desc["contexto_por_partido"] = contexto_bzz

    if not emparejados:
        return {}, desc

    # En API v2 las cuotas vienen en /api/v2/odds/?event_id=... (en v1 venían inline en el evento)
    _claves_inline = (
        "odds_home", "odds_draw", "odds_away",
        "odds_over_15", "odds_under_15", "odds_over_25", "odds_under_25",
        "odds_over_35", "odds_under_35", "odds_btts_yes", "odds_btts_no",
    )
    ids_a_descargar: list[tuple[str, str | None, bool]] = []
    vistos_ev_dl: set[str] = set()
    for g, ev in emparejados:
        ev_id = str(ev.get("id") or "").strip()
        if ev_id and ev_id not in vistos_ev_dl and not any(ev.get(k) is not None for k in _claves_inline):
            vistos_ev_dl.add(ev_id)
            ids_a_descargar.append((ev_id, g.get("inicio_iso") or ev.get("event_date"), bool(g.get("completado"))))

    cuotas_por_ev: dict[str, dict] = {}
    if ids_a_descargar:
        with ThreadPoolExecutor(max_workers=min(6, len(ids_a_descargar))) as ex:
            futs = {
                eid: ex.submit(
                    descargar_cuotas_evento_bzzoiro,
                    eid,
                    api_key=api_key,
                    ahora_utc=now,
                    cache_dir=cache_dir,
                    opener=opener,
                    inicio_iso=ini_iso,
                    completado=es_comp,
                )
                for eid, ini_iso, es_comp in ids_a_descargar
            }
            for eid, fut in futs.items():
                try:
                    cuotas_por_ev[eid] = fut.result()
                except Exception as e:
                    print(f"[Bzzoiro API] Error interno en cuotas evento {eid}: {_sanitizar_texto(e)}")

    out: dict[str, dict[str, dict]] = {}

    def _val(ev_obj: dict, field: str) -> float | None:
        v = ev_obj.get(field)
        if v is None:
            return None
        try:
            fv = float(v)
            return fv if fv > 1.0 else None
        except (TypeError, ValueError):
            return None

    for g, ev in emparejados:
        ev_id = str(ev.get("id") or "")
        odds_meta = cuotas_por_ev.get(ev_id) or {}
        odds_src = odds_meta.get("odds") if odds_meta.get("odds") else ev
        cap_ev = odds_meta.get("captured_at") or cap_at
        ini_g = g.get("inicio_iso")
        cap_ev_dt = _parse_iso_utc(cap_ev)
        ini_g_dt = _parse_iso_utc(ini_g)
        ini_pre = ini_g if (cap_ev_dt is not None and ini_g_dt is not None and cap_ev_dt < ini_g_dt) else None
        cat: dict[str, dict] = {}

        # 1. 1X2 (requiere los 3 lados válidos del proveedor Bzzoiro para mercado completo)
        o1, ox, o2 = _val(odds_src, "odds_home"), _val(odds_src, "odds_draw"), _val(odds_src, "odds_away")
        h2h_completo = bool(o1 and ox and o2)
        lados_1x2 = {"local": o1, "empate": ox, "visita": o2} if h2h_completo else None
        for v_m, k_dest, lbl_m in (
            (o1, "ml_local", f"{g['home']['nombre']} Ganador"),
            (ox, "ml_empate", "Empate"),
            (o2, "ml_visita", f"{g['away']['nombre']} Ganador"),
        ):
            if v_m and h2h_completo:
                cot = construir_cotizacion(
                    valor=v_m, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=None, seleccion=lbl_m,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_1x2,
                    inicio_iso=ini_pre,
                )
                if cot:
                    cat[k_dest] = cot

        # Doble Oportunidad: usar cuota directa de mercado v2 si existe; si no, derivación SINTÉTICA desde 1X2
        dc1x_dir, dcx2_dir, dc12_dir = _val(odds_src, "odds_dc_1x"), _val(odds_src, "odds_dc_x2"), _val(odds_src, "odds_dc_12")
        lados_dc = {"ml_local": o1, "ml_empate": ox, "ml_visita": o2} if h2h_completo else None
        for k_dc, val_dir, val_sint, lbl_dc in (
            ("dc_1x", dc1x_dir, ((o1 * ox) / (o1 + ox)) if h2h_completo else None, f"{g['home']['nombre']} o Empate (1X)"),
            ("dc_x2", dcx2_dir, ((o2 * ox) / (o2 + ox)) if h2h_completo else None, f"{g['away']['nombre']} o Empate (X2)"),
            ("dc_12", dc12_dir, None, f"{g['home']['nombre']} o {g['away']['nombre']} (12)"),
        ):
            if val_dir:
                cot_dc = construir_cotizacion(
                    valor=val_dir, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dc, linea=None, seleccion=lbl_dc,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=h2h_completo,
                    lados_operador=lados_dc, inicio_iso=ini_pre,
                )
                if cot_dc:
                    cat[k_dc] = cot_dc
            elif val_sint:
                cot_dc = construir_cotizacion(
                    valor=val_sint, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dc, linea=None, seleccion=lbl_dc,
                    captured_at=cap_ev, es_directa=False, es_sintetica=True,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True,
                    lados_operador=lados_dc,
                )
                if cot_dc:
                    cat[k_dc] = cot_dc

        # 2. Over/Under 0.5, 1.5, 2.5, 3.5 (exige ambos lados > 1.0 en la misma línea para mercado_completo=True)
        for ln, suf in ((0.5, "05"), (1.5, "15"), (2.5, "25"), (3.5, "35")):
            vo = _val(odds_src, f"odds_over_{suf}")
            vu = _val(odds_src, f"odds_under_{suf}")
            par_ok = bool(vo and vu)
            if par_ok:
                lados_ou = {"over": vo, "under": vu}
                for side_v, k_dest, lbl_ou in (
                    (vo, f"over{suf}", f"Over {ln} Goles"),
                    (vu, f"under{suf}", f"Under {ln} Goles"),
                ):
                    cot_ou = construir_cotizacion(
                        valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                        mercado="bzzoiro", clave=k_dest, linea=ln, seleccion=lbl_ou,
                        captured_at=cap_ev, es_directa=True, es_sintetica=False,
                        max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                        event_id=ev_id, mercado_completo=True, lados_operador=lados_ou,
                        inicio_iso=ini_pre,
                    )
                    if cot_ou:
                        cat[k_dest] = cot_ou

        # 3. BTTS 2-way (exige ambos lados > 1.0)
        vbs, vbn = _val(odds_src, "odds_btts_yes"), _val(odds_src, "odds_btts_no")
        if vbs and vbn:
            lados_bt = {"si": vbs, "no": vbn}
            for side_v, k_dest, lbl_bt in (
                (vbs, "btts_si", "Ambos Marcan — SÍ"),
                (vbn, "btts_no", "Ambos Marcan — NO"),
            ):
                cot_bt = construir_cotizacion(
                    valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=None, seleccion=lbl_bt,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_bt,
                    inicio_iso=ini_pre,
                )
                if cot_bt:
                    cat[k_dest] = cot_bt

        # 4. Hándicap Asiático binario directo (.5 / 1.5) desde Bzzoiro v2
        for side_ah, opp_ah, eq_nom in (
            ("home", "away", g["home"]["nombre"]),
            ("away", "home", g["away"]["nombre"]),
        ):
            for ln_ah in (-1.5, -0.5, 0.5, 1.5):
                sign = "+" if ln_ah > 0 else ""
                k_ah = f"ah_{side_ah}_{sign}{ln_ah:g}"
                opp_ln = -ln_ah
                opp_sign = "+" if opp_ln > 0 else ""
                k_opp = f"ah_{opp_ah}_{opp_sign}{opp_ln:g}"
                vah = _val(odds_src, k_ah)
                vopp = _val(odds_src, k_opp)
                if vah and vopp:
                    # Validar overround 2-way real y consistencia frente a Doble Oportunidad
                    ov_ah = (1.0 / vah) + (1.0 / vopp)
                    dc_ref = _val(odds_src, "odds_dc_1x") if side_ah == "home" else _val(odds_src, "odds_dc_x2")
                    incons_dc = False
                    if dc_ref and dc_ref > 1.0:
                        if ln_ah == 1.5 and vah > dc_ref * 1.08:
                            incons_dc = True
                        elif ln_ah == 0.5 and (vah > dc_ref * 1.25 or vah < dc_ref * 0.75):
                            incons_dc = True
                    if not (0.95 <= ov_ah <= 1.22) or incons_dc:
                        continue
                    cot_ah = construir_cotizacion(
                        valor=vah, fuente="bzzoiro", bookmaker="bzzoiro_market",
                        mercado="bzzoiro", clave=k_ah, linea=ln_ah,
                        seleccion=f"{eq_nom} {sign}{ln_ah:g} Goles",
                        captured_at=cap_ev, es_directa=True, es_sintetica=False,
                        max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                        event_id=ev_id, mercado_completo=True,
                        lados_operador={side_ah: vah, opp_ah: vopp}, inicio_iso=ini_pre,
                    )
                    if cot_ah:
                        cat[k_ah] = cot_ah

        # 5. Apuesta Sin Empate (Draw No Bet) 2-way directo
        vdh, vda = _val(odds_src, "odds_dnb_home"), _val(odds_src, "odds_dnb_away")
        if vdh and vda:
            lados_dnb = {"local": vdh, "visita": vda}
            for side_v, k_dest, lbl_dnb in (
                (vdh, "dnb_local", f"{g['home']['nombre']} (Sin Empate)"),
                (vda, "dnb_visita", f"{g['away']['nombre']} (Sin Empate)"),
            ):
                cot_dnb = construir_cotizacion(
                    valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=0.0, seleccion=lbl_dnb,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_dnb,
                    inicio_iso=ini_pre,
                )
                if cot_dnb:
                    cat[k_dest] = cot_dnb

        # 6. Córners Más/Menos (8.5, 9.5, 10.5) 2-way directo
        for ln_c, suf_c in ((8.5, "85"), (9.5, "95"), (10.5, "105")):
            vco = _val(odds_src, f"odds_corners_over_{suf_c}")
            vcu = _val(odds_src, f"odds_corners_under_{suf_c}")
            if vco and vcu:
                lados_c = {"over": vco, "under": vcu}
                for side_v, k_dest, lbl_c in (
                    (vco, f"corners_over{suf_c}", f"Más de {ln_c} Córners"),
                    (vcu, f"corners_under{suf_c}", f"Menos de {ln_c} Córners"),
                ):
                    cot_c = construir_cotizacion(
                        valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                        mercado="bzzoiro", clave=k_dest, linea=ln_c, seleccion=lbl_c,
                        captured_at=cap_ev, es_directa=True, es_sintetica=False,
                        max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                        event_id=ev_id, mercado_completo=True, lados_operador=lados_c,
                        inicio_iso=ini_pre,
                    )
                    if cot_c:
                        cat[k_dest] = cot_c

        # 7. Córners 1X2 (Quién saca más córners) 3-way directo
        vc1, vcx, vc2 = _val(odds_src, "odds_corners_home"), _val(odds_src, "odds_corners_draw"), _val(odds_src, "odds_corners_away")
        if vc1 and vcx and vc2:
            lados_c1x2 = {"local": vc1, "empate": vcx, "visita": vc2}
            for side_v, k_dest, lbl_c1 in (
                (vc1, "corners_local", f"Más Córners — {g['home']['nombre']}"),
                (vc2, "corners_visita", f"Más Córners — {g['away']['nombre']}"),
            ):
                cot_c1 = construir_cotizacion(
                    valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=None, seleccion=lbl_c1,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_c1x2,
                    inicio_iso=ini_pre,
                )
                if cot_c1:
                    cat[k_dest] = cot_c1

        # 8. Tarjetas Más/Menos (3.5, 4.5, 5.5) 2-way directo (si existe en el mercado)
        for ln_t, suf_t in ((3.5, "35"), (4.5, "45"), (5.5, "55")):
            vto = _val(odds_src, f"odds_cards_over_{suf_t}")
            vtu = _val(odds_src, f"odds_cards_under_{suf_t}")
            if vto and vtu:
                lados_t = {"over": vto, "under": vtu}
                for side_v, k_dest, lbl_t in (
                    (vto, f"tarjetas_over{suf_t}", f"Más de {ln_t} Tarjetas"),
                    (vtu, f"tarjetas_under{suf_t}", f"Menos de {ln_t} Tarjetas"),
                ):
                    cot_t = construir_cotizacion(
                        valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                        mercado="bzzoiro", clave=k_dest, linea=ln_t, seleccion=lbl_t,
                        captured_at=cap_ev, es_directa=True, es_sintetica=False,
                        max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                        event_id=ev_id, mercado_completo=True, lados_operador=lados_t,
                        inicio_iso=ini_pre,
                    )
                    if cot_t:
                        cat[k_dest] = cot_t

        # 9. Tarjeta Roja 2-way directo (si existe en el mercado)
        vry, vrn = _val(odds_src, "odds_red_yes"), _val(odds_src, "odds_red_no")
        if vry and vrn:
            lados_r = {"si": vry, "no": vrn}
            for side_v, k_dest, lbl_r in (
                (vry, "red_card_si", "Tarjeta Roja — SÍ"),
                (vrn, "red_card_no", "Tarjeta Roja — NO"),
            ):
                cot_r = construir_cotizacion(
                    valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=0.5, seleccion=lbl_r,
                    captured_at=cap_ev, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_r,
                    inicio_iso=ini_pre,
                )
                if cot_r:
                    cat[k_dest] = cot_r

        if cat:
            out[g["partido"]] = cat
    return out, desc


def obtener_cuotas_bzzoiro(fecha, juegos):
    """Wrapper compatible que devuelve {partido: {clave: valor}} excluyendo cuotas obsoletas."""
    det, _ = obtener_cuotas_bzzoiro_detalladas(fecha, juegos)
    return {p: extraer_mapa_plano(c) for p, c in det.items() if extraer_mapa_plano(c)}


def obtener_bajas_y_alineaciones_partido(liga: str, game_id: str, ttl: int = 1800, *, solo_cache: bool = False) -> dict:
    """Radar gratuito de bajas/lesiones y alineaciones confirmadas por partido (cacheado y congelado a T-30m)."""
    out = {"bajas_local": [], "bajas_visita": [], "alineaciones_confirmadas": False}
    if not liga or not game_id:
        return out
    url = f"{ESPN}/{liga}/summary?event={game_id}"
    try:
        if solo_cache:
            k = re.sub(r"[^A-Za-z0-9_]", "_", url)
            p = CACHE / f"{k}.cache"
            if not p.exists():
                return out
            sm = json.loads(p.read_text(encoding="utf-8"))
        else:
            if time.monotonic() < _ESPN_BLOCKED_UNTIL:
                return out
            sm = http(url, ttl=ttl)
    except Exception:
        return out
    if not isinstance(sm, dict):
        return out

    # Determinar IDs de equipo local y visitante desde el header
    home_id, away_id = "", ""
    try:
        comps = ((sm.get("header") or {}).get("competitions") or [{}])[0].get("competitors") or []
        for c in comps:
            tid = str((c.get("team") or {}).get("id") or c.get("id") or "")
            if c.get("homeAway") == "home":
                home_id = tid
            elif c.get("homeAway") == "away":
                away_id = tid
    except Exception:
        pass

    # Extraer bajas / lesiones / sancionados si existen en el summary
    est_tr = {"out": "Baja", "injured": "Lesión", "suspended": "Sanción", "doubtful": "Duda", "questionable": "Duda"}
    for blk in sm.get("injuries") or []:
        if not isinstance(blk, dict):
            continue
        tid = str((blk.get("team") or {}).get("id") or "")
        dest = "bajas_local" if (home_id and tid == home_id) else ("bajas_visita" if (away_id and tid == away_id) else None)
        if not dest:
            continue
        for inj in (blk.get("injuries") or [])[:6]:
            if not isinstance(inj, dict):
                continue
            ath = inj.get("athlete") or {}
            nom = str(ath.get("displayName") or ath.get("shortName") or "").strip()
            st_raw = str(inj.get("status") or "").strip().lower()
            st_es = est_tr.get(st_raw, "Baja" if st_raw else "Lesión")
            if nom:
                out[dest].append(f"{nom} ({st_es})")

    # Detectar si ya hay alineaciones titulares confirmadas (>=11 titulares por equipo)
    rosters = sm.get("rosters") or []
    tit_eq = 0
    for r in rosters:
        if not isinstance(r, dict):
            continue
        roster_list = r.get("roster") or []
        starters = sum(1 for p in roster_list if isinstance(p, dict) and p.get("starter") is True)
        if starters >= 11:
            tit_eq += 1
    out["alineaciones_confirmadas"] = tit_eq >= 2
    return out


def obtener_bajas_jornada(partidos_cards: list[dict], max_workers: int = 6) -> dict[str, dict]:
    """Consulta en paralelo y con TTL adaptativo (15m / 5m / 3m antes del inicio; congelado a T-30m) bajas y alineaciones."""
    if time.monotonic() < _ESPN_BLOCKED_UNTIL:
        return {}
    now = _ahora_utc()
    pares = []
    for c in partidos_cards or []:
        if c.get("completado"):
            continue
        lg = str(c.get("liga") or "").strip()
        gid = str(c.get("game_id") or "").strip()
        if lg and gid:
            ttl_b, locked = calcular_ttl_adaptativo_cuotas(c.get("inicio_iso"), now, completado=False, ttl_default=900)
            pares.append((lg, gid, 3600 if locked else max(180, ttl_b), locked))
    if not pares:
        return {}
    out: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(pares))) as ex:
        futs = {
            gid: ex.submit(obtener_bajas_y_alineaciones_partido, lg, gid, ttl_b, solo_cache=locked)
            for lg, gid, ttl_b, locked in pares
        }
        for gid, fut in futs.items():
            try:
                res = fut.result(timeout=6)
                if res and (res.get("bajas_local") or res.get("bajas_visita") or res.get("alineaciones_confirmadas")):
                    out[gid] = res
            except Exception:
                pass
    return out
