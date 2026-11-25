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


def obtener_enriquecimiento_espn_partido(slug: str, event_id: str | None) -> dict | None:
    """Consulta resumen público gratuito ($0 sin clave) de ESPN: alineaciones, formaciones, sede y H2H."""
    if not slug or not event_id:
        return None
    clave = f"espn_summary_v2:{slug}:{event_id}"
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

    alineaciones = []
    for ro in (data.get("rosters") or [])[:2]:
        tm = (ro.get("team") or {}).get("displayName") or ""
        form = ro.get("formation") or ""
        titulares = [
            (p.get("athlete") or {}).get("displayName")
            for p in (ro.get("roster") or [])
            if p.get("starter") and (p.get("athlete") or {}).get("displayName")
        ]
        if tm and (form or titulares):
            alineaciones.append({
                "equipo": tm,
                "formacion": form,
                "titulares": titulares[:11],
                "confirmada": len(titulares) >= 7,
            })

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
        "h2h": h2h_list,
        "fuente_costo": "$0 permanente (ESPN Public Site API)",
    }
    return guardar_cache_enriquecimiento(clave, "espn_public", payload, estado_dato="CONFIRMADO", ttl_segundos=21600)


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
