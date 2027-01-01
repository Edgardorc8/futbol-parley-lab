-- =============================================================================
-- Futbol Parley Lab — Migración 003 (Sprint 2): Estadísticas Reales Post-Partido
-- 100% idempotente. Cumple AGENTS.md §2.6:
--   - Relación 1:1 con `eventos_partidos(game_id)` (PK natural documentada + FK CASCADE)
--   - CHECKs explícitos en contadores (>= 0), posesión (0..100) y xG (>= 0)
--   - TIMESTAMPTZ con zona horaria y índices en fecha/liga, equipos y árbitro
-- =============================================================================

CREATE TABLE IF NOT EXISTS evento_estadisticas_reales (
    game_id                VARCHAR(80) PRIMARY KEY
                           REFERENCES eventos_partidos(game_id)
                           ON DELETE CASCADE ON UPDATE CASCADE,
    fecha                  DATE NOT NULL,
    liga                   VARCHAR(40) NOT NULL,
    home_nombre            VARCHAR(120),
    away_nombre            VARCHAR(120),
    goles_home             SMALLINT CHECK (goles_home IS NULL OR goles_home >= 0),
    goles_away             SMALLINT CHECK (goles_away IS NULL OR goles_away >= 0),
    corners_home           SMALLINT CHECK (corners_home IS NULL OR corners_home >= 0),
    corners_away           SMALLINT CHECK (corners_away IS NULL OR corners_away >= 0),
    amarillas_home         SMALLINT CHECK (amarillas_home IS NULL OR amarillas_home >= 0),
    amarillas_away         SMALLINT CHECK (amarillas_away IS NULL OR amarillas_away >= 0),
    rojas_home             SMALLINT CHECK (rojas_home IS NULL OR rojas_home >= 0),
    rojas_away             SMALLINT CHECK (rojas_away IS NULL OR rojas_away >= 0),
    faltas_home            SMALLINT CHECK (faltas_home IS NULL OR faltas_home >= 0),
    faltas_away            SMALLINT CHECK (faltas_away IS NULL OR faltas_away >= 0),
    remates_home           SMALLINT CHECK (remates_home IS NULL OR remates_home >= 0),
    remates_away           SMALLINT CHECK (remates_away IS NULL OR remates_away >= 0),
    remates_puerta_home    SMALLINT CHECK (remates_puerta_home IS NULL OR remates_puerta_home >= 0),
    remates_puerta_away    SMALLINT CHECK (remates_puerta_away IS NULL OR remates_puerta_away >= 0),
    grandes_ocasiones_home SMALLINT CHECK (grandes_ocasiones_home IS NULL OR grandes_ocasiones_home >= 0),
    grandes_ocasiones_away SMALLINT CHECK (grandes_ocasiones_away IS NULL OR grandes_ocasiones_away >= 0),
    posesion_home          NUMERIC(5,2) CHECK (posesion_home IS NULL OR (posesion_home >= 0 AND posesion_home <= 100)),
    posesion_away          NUMERIC(5,2) CHECK (posesion_away IS NULL OR (posesion_away >= 0 AND posesion_away <= 100)),
    xg_home                NUMERIC(6,3) CHECK (xg_home IS NULL OR xg_home >= 0),
    xg_away                NUMERIC(6,3) CHECK (xg_away IS NULL OR xg_away >= 0),
    arbitro_nombre         VARCHAR(120),
    fuente                 VARCHAR(40) NOT NULL DEFAULT 'bzzoiro',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ev_stats_fecha_liga
    ON evento_estadisticas_reales (fecha DESC, liga);

CREATE INDEX IF NOT EXISTS idx_ev_stats_home
    ON evento_estadisticas_reales (LOWER(home_nombre), fecha DESC);

CREATE INDEX IF NOT EXISTS idx_ev_stats_away
    ON evento_estadisticas_reales (LOWER(away_nombre), fecha DESC);

CREATE INDEX IF NOT EXISTS idx_ev_stats_arbitro
    ON evento_estadisticas_reales (LOWER(arbitro_nombre))
    WHERE arbitro_nombre IS NOT NULL;
