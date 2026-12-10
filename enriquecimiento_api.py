"""Capa de enriquecimiento gratuito permanente ($0) con caché persistente y control de cuota.

Comparativa técnica de APIs evaluadas ($0 permanente):
1. football-data.org (v4 Free Tier): $0 permanente, 10 req/min (sin límite de 100/día con API key gratuita),
   12 competiciones principales (CL, PL, PD, BL1, SA, FL1, DED, PPL, ELC, BSA, WC, EC), temporada actual,
   fixtures, clasificaciones (local/visita), plantillas y head-to-head (H2H). Elegida como API externa principal.
2. ESPN Public Site API (ya integrada en fuentes.py): $0 permanente sin clave, temporada actual,
   últimos 5 partidos, plantillas (tiros totales, tiros a puerta, atajadas) y resúmenes de partido
   (posesión, tiros, tiros a puerta, córners, faltas, tarjetas). Elegida como fuente complementaria gratuita.
3. API-Football (API-Sports Free): $0 permanente pero limitada a 100 req/día y bloquea temporadas activas
   recientes (ej. 2025/2026) en el plan gratuito. Soportada solo como proveedor opcional secundario si existe clave.
4. Sportmonks Free: $0 permanente pero restringida a 2 ligas fijas (Danish Superliga y Scottish Premiership).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

CACHE_DB = Path(__file__).resolve().parent / "enrichment_cache.db"
TIMEOUT_SEC = 8

# Mapeo de slugs internos a códigos oficiales de football-data.org v4 (plan gratuito)
FD_COMPETICIONES = {
    "uefa.champions": "CL",
    "eng.1": "PL",
    "esp.1": "PD",
    "ger.1": "BL1",
    "ita.1": "SA",
    "fra.1": "FL1",
    "ned.1": "DED",
    "por.1": "PPL",
    "eng.2": "ELC",
}

LIMITE_DIARIO_APIFOOTBALL = 90  # Margen de seguridad bajo el tope de 100/día
LIMITE_DIARIO_FOOTBALLDATA = 500  # Protección conservadora (plan gratuito: 10 req/min)


@contextlib.contextmanager
def _conn_cache():
    c = sqlite3.connect(str(CACHE_DB), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute(
            """CREATE TABLE IF NOT EXISTS api_enrichment_cache (
                clave TEXT PRIMARY KEY,
                proveedor TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                estado_dato TEXT NOT NULL,
                actualizado_at TEXT NOT NULL,
                ttl_segundos INTEGER NOT NULL
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS api_quota_diaria (
                fecha TEXT NOT NULL,
                proveedor TEXT NOT NULL,
                consumo INTEGER NOT NULL DEFAULT 0,
                limite INTEGER NOT NULL,
                actualizado_at TEXT NOT NULL,
                PRIMARY KEY (fecha, proveedor)
            )"""
        )
        c.commit()
        yield c
    finally:
        c.close()


def _ahora_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def obtener_consumo_diario(proveedor: str, fecha: str | None = None) -> dict:
    """Devuelve el consumo acumulado de hoy y la cuota restante para proteger el límite gratuito."""
    f_str = fecha or _ahora_utc().date().isoformat()
    lim = LIMITE_DIARIO_APIFOOTBALL if proveedor == "api_football" else LIMITE_DIARIO_FOOTBALLDATA
    with _conn_cache() as c:
        row = c.execute(
            "SELECT consumo, limite, actualizado_at FROM api_quota_diaria WHERE fecha=? AND proveedor=?",
            (f_str, proveedor),
        ).fetchone()
    usado = int(row["consumo"]) if row else 0
    lim_r = int(row["limite"]) if row else lim
    return {
        "fecha": f_str,
        "proveedor": proveedor,
        "consumo": usado,
        "limite": lim_r,
        "restantes": max(0, lim_r - usado),
        "bloqueado": usado >= lim_r,
    }


def _registrar_consumo(proveedor: str, limite: int) -> None:
    ahora = _ahora_utc()
    f_str = ahora.date().isoformat()
    iso = ahora.isoformat(timespec="seconds")
    with _conn_cache() as c:
        c.execute(
            """INSERT INTO api_quota_diaria (fecha, proveedor, consumo, limite, actualizado_at)
               VALUES (?, ?, 1, ?, ?)
               ON CONFLICT(fecha, proveedor) DO UPDATE SET
                 consumo = consumo + 1,
                 actualizado_at = excluded.actualizado_at""",
            (f_str, proveedor, limite, iso),
        )
        c.commit()


def leer_cache_enriquecimiento(clave: str) -> dict | None:
    """Lee caché persistente y marca explícitamente si el dato está vigente o es obsoleto."""
    with _conn_cache() as c:
        row = c.execute(
            "SELECT proveedor, payload_json, estado_dato, actualizado_at, ttl_segundos FROM api_enrichment_cache WHERE clave=?",
            (clave,),
        ).fetchone()
    if not row:
        return None
    try:
        ts = dt.datetime.fromisoformat(row["actualizado_at"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=dt.timezone.utc)
        edad = (_ahora_utc() - ts).total_seconds()
    except Exception:
        edad = 999999.0
    fresco = edad <= int(row["ttl_segundos"] or 3600)
    return {
        "proveedor": row["proveedor"],
        "datos": json.loads(row["payload_json"]),
        "estado_dato": row["estado_dato"] if fresco else "OBSOLETO",
        "actualizado_at": row["actualizado_at"],
        "fresco": fresco,
    }


def guardar_cache_enriquecimiento(clave: str, proveedor: str, datos: dict, estado_dato: str = "CONFIRMADO", ttl_segundos: int = 21600) -> dict:
    iso = _ahora_utc().isoformat(timespec="seconds")
    with _conn_cache() as c:
        c.execute(
            """INSERT INTO api_enrichment_cache (clave, proveedor, payload_json, estado_dato, actualizado_at, ttl_segundos)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(clave, ) DO UPDATE SET ...""",
            (clave, proveedor, json.dumps(datos, ensure_ascii=False), estado_dato, iso, ttl_segundos),
        ) if False else c.execute(
            """INSERT OR REPLACE INTO api_enrichment_cache (clave, proveedor, payload_json, estado_dato, actualizado_at, ttl_segundos)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (clave, proveedor, json.dumps(datos, ensure_ascii=False), estado_dato, iso, ttl_segundos),
        )
        c.commit()
    return {
        "proveedor": proveedor,
        "datos": datos,
        "estado_dato": estado_dato,
        "actualizado_at": iso,
        "fresco": True,
    }


def _http_json_seguro(url: str, headers: dict[str, str], proveedor: str, limite: int) -> dict | None:
    """Ejecuta GET protegiendo cuota diaria y sin filtrar claves en excepciones."""
    cuota = obtener_consumo_diario(proveedor)
    if cuota["bloqueado"]:
        return None
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            _registrar_consumo(proveedor, limite)
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        _registrar_consumo(proveedor, limite)
        return None


def _norm_txt(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum() or ch == " ").strip()


def _extraer_rosters_summary(data: dict, estado_etiqueta: str = "CONFIRMADO", fecha_ref: str = "") -> list[dict]:
    out = []
    for ro in (data.get("rosters") or [])[:2]:
        tm_obj = ro.get("team") or {}
        tm = tm_obj.get("displayName") or ""
        tid = str(tm_obj.get("id") or "")
        form = ro.get("formation") or ""
        titulares = []
        for p in (ro.get("roster") or []):
            if not p.get("starter"):
                continue
            nom = (p.get("athlete") or {}).get("displayName")
            if not nom:
                continue
            pos = ((p.get("position") or {}).get("abbreviation") or "").upper()
            titulares.append(f"{nom} ({pos})" if pos else nom)
        if tm and len(titulares) >= 7:
            out.append({
                "equipo": tm,
                "team_id": tid,
                "formacion": form,
                "titulares": titulares[:11],
                "confirmada": estado_etiqueta == "CONFIRMADO",
                "estado": estado_etiqueta,
                "fecha_ref": fecha_ref,
            })
    return out


def _obtener_ultimo_xi_equipo(slug: str, team_id: str, team_name: str, last_event_id: str, fecha_ref: str) -> dict | None:
    if not (slug and team_id and last_event_id):
        return None
    clave = f"espn_last_xi:{slug}:{team_id}:{last_event_id}"
    cached = leer_cache_enriquecimiento(clave)
    if cached and cached["fresco"]:
        return cached["datos"]
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={last_event_id}"
    data = _http_json_seguro(url, {"User-Agent": "FutbolParleyLab/3.0"}, "espn_public", 2000)
    if not data:
        return None
    ros = _extraer_rosters_summary(data, estado_etiqueta="ULTIMO_XI_REFERENCIA", fecha_ref=fecha_ref)
    for r in ros:
        if r.get("team_id") == str(team_id) or _norm_txt(r.get("equipo")) == _norm_txt(team_name):
            guardar_cache_enriquecimiento(clave, "espn_public", r, estado_dato="REFERENCIA", ttl_segundos=86400)
            return r
    return None


def obtener_enriquecimiento_espn_partido(slug: str, event_id: str | None) -> dict | None:
    """Consulta resumen público gratuito ($0 sin clave) de ESPN: alineaciones (o último XI), figuras, sede y H2H."""
    if not slug or not event_id:
        return None
    clave = f"espn_summary_v3:{slug}:{event_id}"
    cached = leer_cache_enriquecimiento(clave)
    if cached and cached["fresco"]:
        return cached
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={event_id}"
    data = _http_json_seguro(url, {"User-Agent": "FutbolParleyLab/3.0"}, "espn_public", 2000)
    if not data:
        return cached

    gi = data.get("gameInfo") or {}
    estadio = (gi.get("venue") or {}).get("fullName") or ""
    arbitros = [o.get("fullName") for o in (gi.get("officials") or []) if o.get("fullName")]

    # 1. Alineaciones confirmadas del partido actual
    alineaciones = _extraer_rosters_summary(data, estado_etiqueta="CONFIRMADO")

    # 2. Si el partido aún no tiene XI confirmado, extraer Último XI oficial desde lastFiveGames
    if len(alineaciones) < 2:
        ya_ids = {a.get("team_id") for a in alineaciones}
        for l5_blk in (data.get("lastFiveGames") or [])[:2]:
            tm_obj = l5_blk.get("team") or {}
            tid = str(tm_obj.get("id") or "")
            tnom = tm_obj.get("displayName") or ""
            if not tid or tid in ya_ids:
                continue
            evs = l5_blk.get("events") or []
            if evs:
                last_ev = evs[0]
                last_id = str(last_ev.get("id") or "")
                f_ref = str(last_ev.get("gameDate") or "")[:10]
                xi_ref = _obtener_ultimo_xi_equipo(slug, tid, tnom, last_id, f_ref)
                if xi_ref:
                    alineaciones.append(xi_ref)

    # 3. Figuras / Líderes reales del torneo (goleadores y asistidores)
    figuras = []
    for l_blk in (data.get("leaders") or [])[:2]:
        tnom = (l_blk.get("team") or {}).get("displayName") or ""
        jugs = []
        for cat_l in (l_blk.get("leaders") or [])[:2]:
            cat_nom = cat_l.get("displayName") or cat_l.get("name") or ""
            top_l = (cat_l.get("leaders") or [None])[0]
            if top_l:
                jnom = (top_l.get("athlete") or {}).get("displayName") or ""
                jval = top_l.get("displayValue") or ""
                if jnom:
                    jugs.append({"categoria": cat_nom, "jugador": jnom, "detalle": jval})
        if tnom and jugs:
            figuras.append({"equipo": tnom, "lideres": jugs})

    h2h_raw = data.get("headToHeadGames") or []
    h2h_list = []
    for blk in h2h_raw:
        for ev in (blk.get("events") or [])[:5]:
            h2h_list.append({
                "fecha": str(ev.get("gameDate") or "")[:10],
                "marcador": ev.get("score") or "",
                "local": (ev.get("homeTeam") or {}).get("displayName") or "",
                "visitante": (ev.get("awayTeam") or {}).get("displayName") or "",
            })

    payload = {
        "estadio": estadio,
        "arbitro": arbitros[0] if arbitros else "",
        "alineaciones": alineaciones,
        "figuras": figuras,
        "h2h": h2h_list,
        "fuente_costo": "$0 permanente (ESPN Public Site API)",
    }
    return guardar_cache_enriquecimiento(clave, "espn_public", payload, estado_dato="CONFIRMADO", ttl_segundos=21600)


def redactar_analisis_ia_opcional(clave_partido: str, hechos: dict) -> str | None:
    """Redacción opcional por partido (solo si FPL_IA_PREVIAS=1 y GEMINI_API_KEY en .env); el Agente IA usa agente_ia.py."""
    if os.getenv("FPL_IA_PREVIAS", "").strip() != "1":
        return None
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        env_p = Path(__file__).parent / ".env"
        if env_p.exists():
            for ln in env_p.read_text(encoding="utf-8").splitlines():
                if ln.strip().startswith("GEMINI_API_KEY="):
                    api_key = ln.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not api_key or not clave_partido:
        return None
    ckey = f"gemini_previa:{clave_partido}"
    cached = leer_cache_enriquecimiento(ckey)
    if cached and cached["fresco"]:
        return (cached.get("datos") or {}).get("texto")
    prompt = (
        "Eres analista de fútbol. Redacta en español un párrafo claro y natural de 3-4 frases sobre este partido "
        "usando EXCLUSIVAMENTE los datos proporcionados (no inventes lesiones, fichajes ni cifras, y usa Más/Menos en lugar de Over/Under): "
        + json.dumps(hechos, ensure_ascii=False)
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={api_key}"
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        txt = out["candidates"][0]["content"]["parts"][0]["text"].strip()
        if txt:
            guardar_cache_enriquecimiento(ckey, "gemini_api", {"texto": txt}, estado_dato="IA_VERIFICADA", ttl_segundos=43200)
            return txt
    except Exception:
        return None
    return None


def obtener_standings_football_data(slug: str) -> dict | None:
    """Consulta standings de football-data.org v4 ($0 permanente) si FOOTBALL_DATA_API_KEY está configurada."""
    comp = FD_COMPETICIONES.get(slug)
    api_key = os.getenv("FOOTBALL_DATA_API_KEY", "").strip()
    if not comp or not api_key:
        return None
    clave = f"fd_standings:{comp}"
    cached = leer_cache_enriquecimiento(clave)
    if cached and cached["fresco"]:
        return cached
    url = f"https://api.football-data.org/v4/competitions/{comp}/standings"
    data = _http_json_seguro(url, {"X-Auth-Token": api_key, "User-Agent": "FutbolParleyLab/3.0"}, "football_data", LIMITE_DIARIO_FOOTBALLDATA)
    if not data:
        return cached
    tabla = {}
    for st in data.get("standings") or []:
        tipo = st.get("type")  # TOTAL, HOME, AWAY
        for row in st.get("table") or []:
            nom = _norm_txt((row.get("team") or {}).get("shortName") or (row.get("team") or {}).get("name"))
            if not nom:
                continue
            ent = tabla.setdefault(nom, {})
            ent[tipo] = {
                "pos": row.get("position"),
                "pj": row.get("playedGames"),
                "gf": row.get("goalsFor"),
                "gc": row.get("goalsAgainst"),
                "pts": row.get("points"),
            }
    return guardar_cache_enriquecimiento(
        clave,
        "football-data.org",
        {"competicion": comp, "equipos": tabla, "fuente_costo": "$0 permanente (Free Tier)"},
        estado_dato="CONFIRMADO",
        ttl_segundos=21600,
    )


def enriquecer_partido(a: dict) -> dict:
    """Enriquece el análisis de un partido sin bloquear ni fallar si no hay API key o red."""
    g = a.get("g") or {}
    slug = str(g.get("liga") or "")
    home_nom = (g.get("home") or {}).get("nombre") or ""
    away_nom = (g.get("away") or {}).get("nombre") or ""

    espn_res = obtener_enriquecimiento_espn_partido(slug, g.get("id"))
    fd_res = obtener_standings_football_data(slug)

    espn_d = (espn_res or {}).get("datos") or {}
    h2h = espn_d.get("h2h") or []
    alineaciones = espn_d.get("alineaciones") or []
    figuras = espn_d.get("figuras") or []
    estadio = espn_d.get("estadio") or ""
    arbitro = espn_d.get("arbitro") or ""
    fd_eqs = (fd_res or {}).get("datos", {}).get("equipos") or {}
    fd_home = fd_eqs.get(_norm_txt(home_nom))
    fd_away = fd_eqs.get(_norm_txt(away_nom))

    fuentes = []
    if espn_res:
        fuentes.append({"proveedor": espn_res["proveedor"], "estado": espn_res["estado_dato"], "actualizado_at": espn_res["actualizado_at"], "costo": "$0"})
    if fd_res:
        fuentes.append({"proveedor": fd_res["proveedor"], "estado": fd_res["estado_dato"], "actualizado_at": fd_res["actualizado_at"], "costo": "$0"})

    return {
        "costo_api": "$0 permanente",
        "fuentes": fuentes,
        "estadio": estadio,
        "arbitro": arbitro,
        "alineaciones": alineaciones,
        "figuras": figuras,
        "h2h": h2h,
        "standings_fd_home": fd_home,
        "standings_fd_away": fd_away,
        "datos_no_disponibles": [
            d for d, ok in (
                ("Enfrentamientos directos (H2H)", bool(h2h)),
                ("Alineaciones oficiales prepartido", bool(alineaciones)),
                ("xG / xGA oficial de proveedor externo", False),
            ) if not ok
        ],
    }
