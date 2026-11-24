"""Ingesta robusta, matching verificable y contratos de cuotas para Fútbol Parley Lab (V3 — Bloque 2)."""
import datetime as dt
import difflib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

CACHE = Path(__file__).parent / "cache"
CACHE.mkdir(exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (uso personal; Futbol Parley Lab)"}
ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports/soccer"
VET = dt.timezone(dt.timedelta(hours=-4))

LIGAS = {
    "eng.1": ("Premier League", 1.60, 1.30),
    "esp.1": ("LaLiga", 1.45, 1.12),
    "ita.1": ("Serie A", 1.46, 1.16),
    "ger.1": ("Bundesliga", 1.72, 1.36),
    "fra.1": ("Ligue 1", 1.50, 1.18),
    "uefa.champions": ("Champions League", 1.65, 1.25),
    "uefa.europa": ("Europa League", 1.58, 1.22),
}

# Identificadores oficiales verificados en las 7 competiciones objetivo
ODDS_SPORT_KEY = {
    "eng.1": "soccer_epl",
    "esp.1": "soccer_spain_la_liga",
    "ita.1": "soccer_italy_serie_a",
    "ger.1": "soccer_germany_bundesliga",
    "fra.1": "soccer_france_ligue_one",
    "uefa.champions": "soccer_uefa_champs_league",
    "uefa.europa": "soccer_uefa_europa_league",
}

BZZOIRO_LEAGUE_ID = {
    "eng.1": 1,
    "esp.1": 3,
    "ita.1": 4,
    "ger.1": 5,
    "fra.1": 6,
    "uefa.champions": 7,
    "uefa.europa": 8,
}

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


def http(url, ttl=1800):
    """GET con caché en disco, bloqueo por clave contra llamadas concurrentes y reintentos."""
    cache_id = re.sub(r"\W", "_", url)[-150:]
    key = CACHE / (cache_id + ".cache")
    with _lock_para(f"espn:{cache_id}"):
        if key.exists() and time.time() - key.stat().st_mtime < ttl:
            txt = key.read_text(encoding="utf-8")
        else:
            txt = None
            for i in range(3):
                try:
                    req = urllib.request.Request(url, headers=UA)
                    txt = urllib.request.urlopen(req, timeout=20).read().decode("utf-8")
                    break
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
    """Descarga todos los partidos del día en las 7 competiciones europeas desde ESPN."""
    out = []
    for slug, (nombre_liga, _, _) in LIGAS.items():
        try:
            s = http(f"{ESPN}/{slug}/scoreboard?dates={fecha:%Y%m%d}", ttl=900)
        except Exception:
            continue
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
            out.append(g)
    out.sort(key=lambda x: x["hora"])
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
        return {}, dict(lg_home=def_h, lg_away=def_a, temporalidad="NO_VERIFICABLE")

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
        return []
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
    r"\b(fc|cf|sc|ac|as|sv|afc|rb|rc|ud|cd|ssc|ogc|vfb|vfl|tsg|fsv|losc|sk|fk|bk|bc|kv|if|ik)\b"
)


def normalizar_nombre(nombre: str | None) -> str:
    """Normaliza nombres de clubes preservando marcadores de filiales/femenino (u23, u21, b, ii, women)."""
    raw = str(nombre or "").translate(_CHAR_MAP)
    s = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    # Quitar prefijos numéricos fundacionales tipo '1. fc koln' o '1899 hoffenheim' sin tocar 'u23'/'u19'
    s = re.sub(r"^\b(1|04|05|1899|1909|1860|1848)\b\.?", " ", s.strip())
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = _AFIJOS_CLUB.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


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
            lg_obj = ev.get("league")
            if isinstance(lg_obj, dict):
                if lg_obj.get("is_women") is True:
                    continue
                bzz_id_esp = BZZOIRO_LEAGUE_ID.get(liga_slug)
                if bzz_id_esp is not None and lg_obj.get("id") is not None and int(lg_obj["id"]) != bzz_id_esp:
                    motivo_rechazo_global = "COMPETICION_DISTINTA"
                    continue

        ev_home = ev.get("home_team")
        ev_away = ev.get("away_team")
        ev_home_id = (ev.get("home_team_obj") or {}).get("id") if isinstance(ev.get("home_team_obj"), dict) else None
        ev_away_id = (ev.get("away_team_obj") or {}).get("id") if isinstance(ev.get("away_team_obj"), dict) else None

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
    path.write_text(json.dumps(sobre, ensure_ascii=False), encoding="utf-8")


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


# ---------------- Bzzoiro Sports Data (Paginación Completa y Validada — Tarea 1) ----------------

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
    """Descarga TODAS las páginas de Bzzoiro deduplicando IDs, detectando bucles e informando truncamientos."""
    key = api_key if api_key is not None else _bzzoiro_key()
    now = ahora_utc or _ahora_utc()
    max_edad = MAX_EDAD_FRESCURA["bzzoiro"]
    cdir = Path(cache_dir or CACHE)
    cdir.mkdir(parents=True, exist_ok=True)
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
                evs_c = prev.get("results") or []
                if ligas_objetivo:
                    evs_c = [
                        e for e in evs_c
                        if not isinstance(e.get("league"), dict)
                        or (not e["league"].get("is_women") and e["league"].get("id") in ligas_objetivo)
                    ]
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
                    "eventos": prev.get("results") or [],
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
        next_url: str | None = f"https://sports.bzzoiro.com/api/events/?date_from={f_prev}&date_to={f_next}"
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
                next_url = siguiente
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
                    "eventos": prev.get("results") or [],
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

        evs_out = recolectados
        if ligas_objetivo:
            evs_out = [
                e for e in evs_out
                if not isinstance(e.get("league"), dict)
                or (not e["league"].get("is_women") and e["league"].get("id") in ligas_objetivo)
            ]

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


def obtener_cuotas_bzzoiro_detalladas(
    fecha: dt.date,
    juegos: list[dict],
    *,
    ahora_utc: dt.datetime | None = None,
) -> tuple[dict[str, dict[str, dict]], dict]:
    """Obtiene catálogo detallado de Bzzoiro validando pares 2-way/3-way completos y marcando DO como SINTÉTICA."""
    if not juegos:
        return {}, {"completo": True, "truncado": False, "paginas": 0}
    now = ahora_utc or _ahora_utc()
    ligas_req = {BZZOIRO_LEAGUE_ID[g["liga"]] for g in juegos if g.get("liga") in BZZOIRO_LEAGUE_ID}
    desc = descargar_eventos_bzzoiro(fecha, ligas_objetivo=ligas_req, ahora_utc=now)
    evs = desc["eventos"]
    cap_at = desc["captured_at"]
    if not evs:
        return {}, desc

    alias = _cargar_alias()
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

    for g in juegos:
        m_res = match_evento_detallado(g, evs, alias, fuente="bzzoiro")
        if not m_res["ok"] or not m_res["evento"]:
            continue
        ev = m_res["evento"]
        ev_id = str(ev.get("id") or "")
        cat: dict[str, dict] = {}

        # 1. 1X2 (requiere los 3 lados válidos del proveedor Bzzoiro para mercado completo)
        o1, ox, o2 = _val(ev, "odds_home"), _val(ev, "odds_draw"), _val(ev, "odds_away")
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
                    captured_at=cap_at, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_1x2,
                )
                if cot:
                    cat[k_dest] = cot

        # Doble Oportunidad derivada de 1X2 -> SINTÉTICA (es_directa=False, es_sintetica=True)
        if h2h_completo:
            for k_dc, val_dc, lbl_dc in (
                ("dc_1x", (o1 * ox) / (o1 + ox), f"{g['home']['nombre']} o Empate (1X)"),
                ("dc_x2", (o2 * ox) / (o2 + ox), f"{g['away']['nombre']} o Empate (X2)"),
            ):
                cot_dc = construir_cotizacion(
                    valor=val_dc, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dc, linea=None, seleccion=lbl_dc,
                    captured_at=cap_at, es_directa=False, es_sintetica=True,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True,
                    lados_operador={"ml_local": o1, "ml_empate": ox, "ml_visita": o2},
                )
                if cot_dc:
                    cat[k_dc] = cot_dc

        # 2. Over/Under 1.5, 2.5, 3.5 (exige ambos lados > 1.0 en la misma línea para mercado_completo=True)
        for ln, suf in ((1.5, "15"), (2.5, "25"), (3.5, "35")):
            vo = _val(ev, f"odds_over_{suf}")
            vu = _val(ev, f"odds_under_{suf}")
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
                        captured_at=cap_at, es_directa=True, es_sintetica=False,
                        max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                        event_id=ev_id, mercado_completo=True, lados_operador=lados_ou,
                    )
                    if cot_ou:
                        cat[k_dest] = cot_ou

        # 3. BTTS 2-way (exige ambos lados > 1.0)
        vbs, vbn = _val(ev, "odds_btts_yes"), _val(ev, "odds_btts_no")
        if vbs and vbn:
            lados_bt = {"si": vbs, "no": vbn}
            for side_v, k_dest, lbl_bt in (
                (vbs, "btts_si", "Ambos Marcan — SÍ"),
                (vbn, "btts_no", "Ambos Marcan — NO"),
            ):
                cot_bt = construir_cotizacion(
                    valor=side_v, fuente="bzzoiro", bookmaker="bzzoiro_market",
                    mercado="bzzoiro", clave=k_dest, linea=None, seleccion=lbl_bt,
                    captured_at=cap_at, es_directa=True, es_sintetica=False,
                    max_edad_seg=MAX_EDAD_FRESCURA["bzzoiro"], ahora_utc=now,
                    event_id=ev_id, mercado_completo=True, lados_operador=lados_bt,
                )
                if cot_bt:
                    cat[k_dest] = cot_bt

        if cat:
            out[g["partido"]] = cat
    return out, desc


def obtener_cuotas_bzzoiro(fecha, juegos):
    """Wrapper compatible que devuelve {partido: {clave: valor}} excluyendo cuotas obsoletas."""
    det, _ = obtener_cuotas_bzzoiro_detalladas(fecha, juegos)
    return {p: extraer_mapa_plano(c) for p, c in det.items() if extraer_mapa_plano(c)}
