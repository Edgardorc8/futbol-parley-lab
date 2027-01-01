import {
  IconBallFootball,
  IconChevronDown,
  IconWorld,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { CentroMatchCard, LeagueMeta } from "../../types/centro";

export interface LeaguePickerProps {
  leagues: LeagueMeta[];
  cards?: CentroMatchCard[];
  selectedLeague: string;
  onSelectLeague: (slug: string) => void;
  allowAll?: boolean;
  align?: "left" | "right";
  fullWidth?: boolean;
  labelPrefix?: string;
}

interface CountryGroup {
  pais: string;
  flag: string;
  orden: number;
  items: LeagueMeta[];
}

export function LeaguePicker({
  leagues,
  cards = [],
  selectedLeague,
  onSelectLeague,
  allowAll = false,
  align = "left",
  fullWidth = false,
  labelPrefix = "",
}: LeaguePickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const counts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const c of cards) {
      map[c.liga] = (map[c.liga] ?? 0) + 1;
    }
    return map;
  }, [cards]);

  const activeLeague = useMemo(
    () => leagues.find((lg) => lg.slug === selectedLeague) ?? null,
    [leagues, selectedLeague],
  );

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    window.setTimeout(() => searchRef.current?.focus(), 10);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const groupedLeagues = useMemo<CountryGroup[]>(() => {
    const q = query.trim().toLowerCase();
    const filtered = leagues.filter((lg) => {
      if (!q) return true;
      return `${lg.nombre} ${lg.pais} ${lg.code} ${lg.slug}`.toLowerCase().includes(q);
    });

    const map = new Map<string, CountryGroup>();
    for (const lg of filtered) {
      const pais = lg.pais || "Internacional";
      const cur = map.get(pais);
      if (!cur) {
        map.set(pais, {
          pais,
          flag: lg.pais_flag || "",
          orden: lg.pais_orden ?? 99,
          items: [lg],
        });
      } else {
        cur.items.push(lg);
      }
    }

    return [...map.values()]
      .map((gr) => ({
        ...gr,
        items: gr.items
          .slice()
          .sort((a, b) => (a.tipo === "copa" ? 1 : 0) - (b.tipo === "copa" ? 1 : 0)),
      }))
      .sort((a, b) => a.orden - b.orden || a.pais.localeCompare(b.pais));
  }, [leagues, query]);

  const handleChoose = (slug: string) => {
    onSelectLeague(slug);
    setOpen(false);
    setQuery("");
  };

  const isAllSelected = allowAll && selectedLeague === "TODAS";
  const displayName = isAllSelected
    ? "Todas las competiciones"
    : (activeLeague?.nombre ?? selectedLeague);
  const subtitle = isAllSelected
    ? `${leagues.length} competiciones activas`
    : `${activeLeague?.pais || "Competición"} · Cambiar liga (${leagues.length})`;

  return (
    <div
      ref={rootRef}
      className={`league-picker ${fullWidth ? "league-picker-full" : ""}`}
    >
      <button
        type="button"
        className="league-picker-trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label="Seleccionar competición"
        onClick={() => setOpen((prev) => !prev)}
      >
        <span className="league-picker-main">
          {isAllSelected ? (
            <IconWorld size={24} stroke={1.5} aria-hidden="true" />
          ) : activeLeague?.logo ? (
            <span className="lg-badge">
              <img
                src={activeLeague.logo}
                alt={activeLeague.code}
                width={22}
                height={22}
                loading="lazy"
                decoding="async"
              />
            </span>
          ) : (
            <IconBallFootball size={24} stroke={1.5} aria-hidden="true" />
          )}

          <span className="league-picker-text">
            <span className="league-picker-name">
              {labelPrefix ? `${labelPrefix} · ${displayName}` : displayName}
            </span>
            <span className="league-picker-sub">
              {!isAllSelected && activeLeague?.pais_flag ? (
                <img
                  src={activeLeague.pais_flag}
                  alt=""
                  width={18}
                  height={13}
                  className="country-flag"
                  loading="lazy"
                  decoding="async"
                />
              ) : null}
              <span>{subtitle}</span>
            </span>
          </span>
        </span>

        <IconChevronDown size={16} stroke={2} aria-hidden="true" />
      </button>

      {open ? (
        <div
          className={`league-picker-popover ${
            align === "right" ? "league-picker-popover-right" : ""
          }`}
          role="dialog"
          aria-label="Buscador de competiciones"
        >
          <div className="league-picker-search-wrap">
            <input
              ref={searchRef}
              type="search"
              className="input league-picker-search"
              aria-label="Buscar país o competición"
              placeholder="Buscar país o competición..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          <div className="league-picker-list" role="listbox" aria-label="Competiciones">
            {allowAll && !query.trim() ? (
              <button
                type="button"
                role="option"
                aria-selected={selectedLeague === "TODAS"}
                className={`league-item ${selectedLeague === "TODAS" ? "is-active" : ""}`}
                onClick={() => handleChoose("TODAS")}
              >
                <span className="league-item-left">
                  <IconWorld size={20} stroke={1.5} aria-hidden="true" />
                  <span className="league-item-name">Todas las competiciones</span>
                </span>
                {cards.length > 0 ? <span className="cnt-pill">{cards.length}</span> : null}
              </button>
            ) : null}

            {groupedLeagues.length === 0 ? (
              <div className="empty-state">
                <p>No se encontraron competiciones para &ldquo;{query}&rdquo;.</p>
              </div>
            ) : (
              groupedLeagues.map((gr) => (
                <div key={gr.pais}>
                  <div className="league-picker-group-hdr">
                    {gr.flag ? (
                      <img
                        src={gr.flag}
                        alt=""
                        width={22}
                        height={16}
                        className="country-flag"
                        loading="lazy"
                        decoding="async"
                      />
                    ) : (
                      <IconWorld size={16} stroke={1.5} aria-hidden="true" />
                    )}
                    <span>{gr.pais}</span>
                  </div>
                  {gr.items.map((lg) => {
                    const cnt = counts[lg.slug] ?? 0;
                    const isActive = selectedLeague === lg.slug;
                    return (
                      <button
                        key={lg.slug}
                        type="button"
                        role="option"
                        aria-selected={isActive}
                        className={`league-item ${isActive ? "is-active" : ""}`}
                        onClick={() => handleChoose(lg.slug)}
                      >
                        <span className="league-item-left">
                          {lg.logo ? (
                            <span className="lg-badge lg-badge-sm">
                              <img
                                src={lg.logo}
                                alt=""
                                width={20}
                                height={20}
                                loading="lazy"
                                decoding="async"
                              />
                            </span>
                          ) : (
                            <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
                          )}
                          <span className="league-item-name">{lg.nombre}</span>
                          {lg.tipo === "copa" ? <span className="cup-tag">Copa</span> : null}
                        </span>
                        {cnt > 0 ? <span className="cnt-pill">{cnt}</span> : null}
                      </button>
                    );
                  })}
                </div>
              ))
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
