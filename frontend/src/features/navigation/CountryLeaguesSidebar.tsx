import {
  IconBallFootball,
  IconChevronDown,
  IconChevronRight,
  IconWorld,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import type { CentroMatchCard, LeagueMeta } from "../../types/centro";

export interface CountryLeaguesSidebarProps {
  leagues: LeagueMeta[];
  cards: CentroMatchCard[];
  selectedLeague: string;
  onSelectLeague: (slug: string) => void;
}

interface CountryGroup {
  pais: string;
  flag: string;
  orden: number;
  totalMatches: number;
  items: LeagueMeta[];
}

export function CountryLeaguesSidebar({
  leagues,
  cards,
  selectedLeague,
  onSelectLeague,
}: CountryLeaguesSidebarProps) {
  const [manualToggle, setManualToggle] = useState<Record<string, boolean>>({});

  const counts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const c of cards) {
      map[c.liga] = (map[c.liga] ?? 0) + 1;
    }
    return map;
  }, [cards]);

  const groups = useMemo<CountryGroup[]>(() => {
    const byCountry = new Map<string, CountryGroup>();
    for (const lg of leagues) {
      const pais = lg.pais || "Internacional";
      const existing = byCountry.get(pais);
      const matchCount = counts[lg.slug] ?? 0;
      if (!existing) {
        byCountry.set(pais, {
          pais,
          flag: lg.pais_flag || "",
          orden: lg.pais_orden ?? 99,
          totalMatches: matchCount,
          items: [lg],
        });
      } else {
        existing.totalMatches += matchCount;
        existing.items.push(lg);
      }
    }
    return [...byCountry.values()]
      .map((gr) => ({
        ...gr,
        items: gr.items
          .slice()
          .sort((a, b) => (a.tipo === "copa" ? 1 : 0) - (b.tipo === "copa" ? 1 : 0)),
      }))
      .sort(
        (a, b) =>
          (b.totalMatches > 0 ? 1 : 0) - (a.totalMatches > 0 ? 1 : 0) ||
          a.orden - b.orden ||
          a.pais.localeCompare(b.pais),
      );
  }, [leagues, counts]);

  const toggleCountry = (pais: string, currentlyOpen: boolean) => {
    setManualToggle((prev) => ({ ...prev, [pais]: !currentlyOpen }));
  };

  return (
    <div className="card">
      <div className="nav-group-label">Mis Ligas</div>

      <button
        type="button"
        className={`league-item ${selectedLeague === "TODAS" ? "is-active" : ""}`}
        onClick={() => onSelectLeague("TODAS")}
      >
        <span className="league-item-left">
          <IconWorld size={16} stroke={2} aria-hidden="true" />
          <span className="league-item-name">Todas las competiciones</span>
        </span>
        <span className="cnt-pill">{cards.length}</span>
      </button>

      {groups.map((gr) => {
        // Por defecto solo se despliegan los países que tienen partidos ese día
        const isOpen =
          manualToggle[gr.pais] !== undefined ? manualToggle[gr.pais] : gr.totalMatches > 0;
        return (
          <div key={gr.pais} className="country-group">
            <button
              type="button"
              className="country-hdr"
              aria-expanded={isOpen}
              onClick={() => toggleCountry(gr.pais, Boolean(isOpen))}
            >
              <span className="country-hdr-left">
                {gr.flag ? (
                  <img
                    className="country-flag"
                    src={gr.flag}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    width={22}
                    height={16}
                  />
                ) : (
                  <IconWorld size={16} stroke={2} aria-hidden="true" />
                )}
                <span>{gr.pais}</span>
              </span>
              <span className="app-topbar-actions">
                {gr.totalMatches > 0 ? <span className="cnt-pill">{gr.totalMatches}</span> : null}
                {isOpen ? (
                  <IconChevronDown size={16} stroke={2} aria-hidden="true" />
                ) : (
                  <IconChevronRight size={16} stroke={2} aria-hidden="true" />
                )}
              </span>
            </button>

            {isOpen ? (
              <div className="country-body">
                {gr.items.map((lg) => {
                  const cnt = counts[lg.slug] ?? 0;
                  return (
                    <button
                      key={lg.slug}
                      type="button"
                      className={`league-item ${selectedLeague === lg.slug ? "is-active" : ""}`}
                      onClick={() => onSelectLeague(lg.slug)}
                    >
                      <span className="league-item-left">
                        {lg.logo ? (
                          <span className="lg-badge lg-badge-sm">
                            <img
                              src={lg.logo}
                              alt=""
                              loading="lazy"
                              decoding="async"
                              width={20}
                              height={20}
                            />
                          </span>
                        ) : (
                          <IconBallFootball size={16} stroke={2} aria-hidden="true" />
                        )}
                        <span className="league-item-name">{lg.nombre}</span>
                        {lg.tipo === "copa" ? <span className="cup-tag">Copa</span> : null}
                      </span>
                      {cnt > 0 ? <span className="cnt-pill">{cnt}</span> : null}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
