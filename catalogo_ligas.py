"""Catálogo Modular de Ligas (Fuente Única de Verdad) — Plan Escalamiento Multi-Liga y Suscripciones.

Para agregar una liga nueva en el futuro basta añadir 1 entrada a `CATALOGO_LIGAS`
(o actualizar su `tier_minimo` / `activa` dinámicamente desde BD/Panel Admin).
"""
from __future__ import annotations

TIER_ORDEN: dict[str, int] = {
    "basico": 1,
    "pro": 2,
    "vip": 3,
}

# Catálogo oficial de competiciones soportadas (Bzzoiro API v2 + ESPN + OddsAPI)
CATALOGO_LIGAS: tuple[dict, ...] = (
    # --- PLAN BÁSICO (3 ligas top base) ---
    {
        "slug": "eng.1",
        "nombre": "Premier League",
        "pais": "Inglaterra",
        "pais_code": "gb-eng",
        "pais_flag": "https://flagcdn.com/w40/gb-eng.png",
        "pais_orden": 2,
        "tipo": "liga",
        "code": "PL",
        "bzzoiro_id": 1,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_epl",
        "lg_home": 1.60,
        "lg_away": 1.30,
        "avg_cards_liga": 3.85,
        "avg_corners_liga": 10.40,
        "tier_minimo": "basico",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/23.png",
        "orden": 10,
        "activa": True,
    },
    {
        "slug": "esp.1",
        "nombre": "LaLiga",
        "pais": "España",
        "pais_code": "es",
        "pais_flag": "https://flagcdn.com/w40/es.png",
        "pais_orden": 3,
        "tipo": "liga",
        "code": "LL",
        "bzzoiro_id": 3,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_spain_la_liga",
        "lg_home": 1.45,
        "lg_away": 1.12,
        "avg_cards_liga": 4.95,
        "avg_corners_liga": 9.40,
        "tier_minimo": "basico",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/15.png",
        "orden": 20,
        "activa": True,
    },
    {
        "slug": "ita.1",
        "nombre": "Serie A",
        "pais": "Italia",
        "pais_code": "it",
        "pais_flag": "https://flagcdn.com/w40/it.png",
        "pais_orden": 4,
        "tipo": "liga",
        "code": "SA",
        "bzzoiro_id": 4,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_italy_serie_a",
        "lg_home": 1.46,
        "lg_away": 1.16,
        "avg_cards_liga": 4.45,
        "avg_corners_liga": 9.50,
        "tier_minimo": "basico",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/12.png",
        "orden": 30,
        "activa": True,
    },
    # --- PLAN PRO (+6 = 9 ligas: Top 5 Europa + Champions + Europa + Portugal + Eredivisie) ---
    {
        "slug": "ger.1",
        "nombre": "Bundesliga",
        "pais": "Alemania",
        "pais_code": "de",
        "pais_flag": "https://flagcdn.com/w40/de.png",
        "pais_orden": 5,
        "tipo": "liga",
        "code": "BL",
        "bzzoiro_id": 5,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_germany_bundesliga",
        "lg_home": 1.72,
        "lg_away": 1.36,
        "avg_cards_liga": 3.95,
        "avg_corners_liga": 10.00,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/10.png",
        "orden": 40,
        "activa": True,
    },
    {
        "slug": "fra.1",
        "nombre": "Ligue 1",
        "pais": "Francia",
        "pais_code": "fr",
        "pais_flag": "https://flagcdn.com/w40/fr.png",
        "pais_orden": 6,
        "tipo": "liga",
        "code": "L1",
        "bzzoiro_id": 6,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_france_ligue_one",
        "lg_home": 1.50,
        "lg_away": 1.18,
        "avg_cards_liga": 4.05,
        "avg_corners_liga": 9.50,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/9.png",
        "orden": 50,
        "activa": True,
    },
    {
        "slug": "uefa.champions",
        "nombre": "Champions League",
        "pais": "Europa",
        "pais_code": "eu",
        "pais_flag": "https://flagcdn.com/w40/eu.png",
        "pais_orden": 1,
        "tipo": "copa",
        "code": "UCL",
        "bzzoiro_id": 7,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_uefa_champs_league",
        "lg_home": 1.65,
        "lg_away": 1.25,
        "avg_cards_liga": 4.25,
        "avg_corners_liga": 9.90,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/2.png",
        "orden": 1,
        "activa": True,
    },
    {
        "slug": "uefa.europa",
        "nombre": "Europa League",
        "pais": "Europa",
        "pais_code": "eu",
        "pais_flag": "https://flagcdn.com/w40/eu.png",
        "pais_orden": 1,
        "tipo": "copa",
        "code": "UEL",
        "bzzoiro_id": 8,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_uefa_europa_league",
        "lg_home": 1.58,
        "lg_away": 1.22,
        "avg_cards_liga": 4.45,
        "avg_corners_liga": 9.80,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/2310.png",
        "orden": 2,
        "activa": True,
    },
    {
        "slug": "por.1",
        "nombre": "Liga Portugal",
        "pais": "Portugal",
        "pais_code": "pt",
        "pais_flag": "https://flagcdn.com/w40/pt.png",
        "pais_orden": 7,
        "tipo": "liga",
        "code": "LP",
        "bzzoiro_id": 2,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_portugal_primeira_liga",
        "lg_home": 1.52,
        "lg_away": 1.15,
        "avg_cards_liga": 5.15,
        "avg_corners_liga": 9.80,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/14.png",
        "orden": 60,
        "activa": True,
    },
    {
        "slug": "ned.1",
        "nombre": "Eredivisie",
        "pais": "Países Bajos",
        "pais_code": "nl",
        "pais_flag": "https://flagcdn.com/w40/nl.png",
        "pais_orden": 8,
        "tipo": "liga",
        "code": "ERE",
        "bzzoiro_id": 10,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_netherlands_eredivisie",
        "lg_home": 1.78,
        "lg_away": 1.38,
        "avg_cards_liga": 3.45,
        "avg_corners_liga": 10.10,
        "tier_minimo": "pro",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/11.png",
        "orden": 70,
        "activa": True,
    },
    # --- PLAN VIP (+8 = 17 ligas: Todas + Championship + América + Copas Nacionales) ---
    {
        "slug": "eng.2",
        "nombre": "Championship",
        "pais": "Inglaterra",
        "pais_code": "gb-eng",
        "pais_flag": "https://flagcdn.com/w40/gb-eng.png",
        "pais_orden": 2,
        "tipo": "liga",
        "code": "CHA",
        "bzzoiro_id": 12,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_efl_champ",
        "lg_home": 1.48,
        "lg_away": 1.16,
        "avg_cards_liga": 4.15,
        "avg_corners_liga": 10.70,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/24.png",
        "orden": 15,
        "activa": True,
    },
    {
        "slug": "bra.1",
        "nombre": "Brasileirão",
        "pais": "Brasil",
        "pais_code": "br",
        "pais_flag": "https://flagcdn.com/w40/br.png",
        "pais_orden": 9,
        "tipo": "liga",
        "code": "BRA",
        "bzzoiro_id": 9,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_brazil_campeonato",
        "lg_home": 1.48,
        "lg_away": 1.05,
        "avg_cards_liga": 5.25,
        "avg_corners_liga": 10.20,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/85.png",
        "orden": 90,
        "activa": True,
    },
    {
        "slug": "mex.1",
        "nombre": "Liga MX",
        "pais": "México",
        "pais_code": "mx",
        "pais_flag": "https://flagcdn.com/w40/mx.png",
        "pais_orden": 10,
        "tipo": "liga",
        "code": "LMX",
        "bzzoiro_id": 19,
        "bzzoiro_ids_extra": (20,),  # Apertura + Clausura
        "odds_key": "soccer_mexico_ligamx",
        "lg_home": 1.56,
        "lg_away": 1.18,
        "avg_cards_liga": 4.70,
        "avg_corners_liga": 9.80,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/22.png",
        "orden": 100,
        "activa": True,
    },
    {
        "slug": "usa.1",
        "nombre": "MLS",
        "pais": "Estados Unidos",
        "pais_code": "us",
        "pais_flag": "https://flagcdn.com/w40/us.png",
        "pais_orden": 11,
        "tipo": "liga",
        "code": "MLS",
        "bzzoiro_id": 18,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_usa_mls",
        "lg_home": 1.68,
        "lg_away": 1.24,
        "avg_cards_liga": 4.10,
        "avg_corners_liga": 10.00,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/19.png",
        "orden": 110,
        "activa": True,
    },
    {
        "slug": "conmebol.libertadores",
        "nombre": "Copa Libertadores",
        "pais": "Sudamérica",
        "pais_code": "conmebol",
        "pais_flag": "https://a.espncdn.com/i/leaguelogos/soccer/500/13.png",
        "pais_orden": 12,
        "tipo": "copa",
        "code": "LIB",
        "bzzoiro_id": 32,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_conmebol_copa_libertadores",
        "lg_home": 1.55,
        "lg_away": 1.02,
        "avg_cards_liga": 5.65,
        "avg_corners_liga": 9.90,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/13.png",
        "orden": 120,
        "activa": True,
    },
    {
        "slug": "eng.fa",
        "nombre": "FA Cup",
        "pais": "Inglaterra",
        "pais_code": "gb-eng",
        "pais_flag": "https://flagcdn.com/w40/gb-eng.png",
        "pais_orden": 2,
        "tipo": "copa",
        "code": "FAC",
        "bzzoiro_id": 39,
        "bzzoiro_ids_extra": (),
        "odds_key": "soccer_fa_cup",
        "lg_home": 1.62,
        "lg_away": 1.26,
        "avg_cards_liga": 3.90,
        "avg_corners_liga": 10.30,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/40.png",
        "orden": 18,
        "activa": True,
    },
    {
        "slug": "esp.copa_del_rey",
        "nombre": "Copa del Rey",
        "pais": "España",
        "pais_code": "es",
        "pais_flag": "https://flagcdn.com/w40/es.png",
        "pais_orden": 3,
        "tipo": "copa",
        "code": "CDR",
        "bzzoiro_id": 41,
        "bzzoiro_ids_extra": (),
        "odds_key": "",
        "lg_home": 1.55,
        "lg_away": 1.20,
        "avg_cards_liga": 4.85,
        "avg_corners_liga": 9.50,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/80.png",
        "orden": 25,
        "activa": True,
    },
    {
        "slug": "fra.coupe_de_france",
        "nombre": "Copa de Francia",
        "pais": "Francia",
        "pais_code": "fr",
        "pais_flag": "https://flagcdn.com/w40/fr.png",
        "pais_orden": 6,
        "tipo": "copa",
        "code": "CDF",
        "bzzoiro_id": 44,
        "bzzoiro_ids_extra": (),
        "odds_key": "",
        "lg_home": 1.55,
        "lg_away": 1.20,
        "avg_cards_liga": 4.00,
        "avg_corners_liga": 9.60,
        "tier_minimo": "vip",
        "logo": "https://a.espncdn.com/i/leaguelogos/soccer/500/182.png",
        "orden": 55,
        "activa": True,
    },
)

CATALOGO_POR_SLUG: dict[str, dict] = {x["slug"]: x for x in CATALOGO_LIGAS}


def media_tarjetas_liga(slug: str | None) -> float:
    """Devuelve la media histórica de tarjetas totales por partido para una liga/copa."""
    info = CATALOGO_POR_SLUG.get(str(slug or "").strip())
    if info and info.get("avg_cards_liga"):
        return float(info["avg_cards_liga"])
    return 4.20


def media_corners_liga(slug: str | None) -> float:
    """Devuelve la media histórica de córners totales por partido para una liga/copa."""
    info = CATALOGO_POR_SLUG.get(str(slug or "").strip())
    if info and info.get("avg_corners_liga"):
        return float(info["avg_corners_liga"])
    return 9.80


def es_copa_eliminatoria(slug: str | None) -> bool:
    info = CATALOGO_POR_SLUG.get(str(slug or "").strip())
    return bool(info and str(info.get("tipo") or "").lower() == "copa")


def ligas_activas() -> list[dict]:
    """Devuelve todas las ligas activas ordenadas para UI y backend."""
    return sorted([dict(x) for x in CATALOGO_LIGAS if x.get("activa", True)], key=lambda x: x.get("orden", 999))


def mapa_ligas_legacy() -> dict[str, tuple[str, float, float]]:
    return {x["slug"]: (x["nombre"], float(x["lg_home"]), float(x["lg_away"])) for x in CATALOGO_LIGAS if x.get("activa", True)}


def mapa_odds_sport_key() -> dict[str, str]:
    return {x["slug"]: x["odds_key"] for x in CATALOGO_LIGAS if x.get("activa", True) and x.get("odds_key")}


def mapa_bzzoiro_league_id() -> dict[str, int]:
    return {x["slug"]: int(x["bzzoiro_id"]) for x in CATALOGO_LIGAS if x.get("activa", True) and x.get("bzzoiro_id")}


def mapa_bzzoiro_id_a_slug() -> dict[int, str]:
    out: dict[int, str] = {}
    for x in CATALOGO_LIGAS:
        if not x.get("activa", True):
            continue
        if x.get("bzzoiro_id"):
            out[int(x["bzzoiro_id"])] = x["slug"]
        for ex_id in x.get("bzzoiro_ids_extra") or ():
            out[int(ex_id)] = x["slug"]
    return out


def slugs_por_tier(plan_code: str) -> list[str]:
    """Devuelve los slugs de ligas permitidos por defecto para un plan (basico / pro / vip)."""
    nivel = TIER_ORDEN.get(str(plan_code or "basico").strip().lower(), 1)
    return [
        x["slug"]
        for x in ligas_activas()
        if TIER_ORDEN.get(str(x.get("tier_minimo") or "vip").lower(), 3) <= nivel
    ]


def resolver_ligas_permitidas_usuario(user: dict | None) -> set[str]:
    """Resuelve el conjunto exacto de slugs de ligas permitidos para un usuario autenticado.

    - Los administradores (`role == 'admin'`) siempre tienen acceso a TODAS las ligas activas.
    - Si `plan.features['ligas_permitidas']` tiene `'ALL'`, tiene acceso a TODAS las ligas activas.
    - Si tiene una lista explícita de slugs (editada desde Panel Admin), respeta exactamente esa lista.
    - De lo contrario usa los slugs por defecto del tier del plan (`basico`, `pro`, `vip`).
    """
    activas = {x["slug"] for x in ligas_activas()}
    if not isinstance(user, dict):
        return activas
    if str(user.get("role") or "").lower() == "admin":
        return activas
    sub = user.get("subscription") or {}
    pcode = str(sub.get("plan_code") or "basico").strip().lower()
    feats = sub.get("features") or {}
    ligas_feat = feats.get("ligas_permitidas")
    if isinstance(ligas_feat, list) and ligas_feat:
        if any(str(x).strip().upper() == "ALL" for x in ligas_feat):
            return activas
        especificas = {str(x).strip() for x in ligas_feat if str(x).strip() in activas}
        if especificas:
            return especificas
    return set(slugs_por_tier(pcode)) & activas
