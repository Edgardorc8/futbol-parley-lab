import { IconBallFootball, IconCalendar, IconFlag } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { RecentResultItem, ResultadosApiResponse } from "../../types/centro";
import { CalendarCard } from "../navigation/CalendarCard";
import { LeaguePicker } from "../navigation/LeaguePicker";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";

export function ResultsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {
    selectedDate,
    setSelectedDate,
    selectedLeague,
    setSelectedLeague,
    searchText,
    leagues,
    getLeagueMeta,
    centro,
    cards,
    calendarDays,
  } = useWorkspace();

  const {
    legs,
    combinedOdds,
    combinedProb,
    replaceLegs,
    removeLeg,
    clearLegs,
  } = useBetSlip();

  const query = useQuery<ResultadosApiResponse>({
    queryKey: ["results", selectedDate, selectedLeague],
    queryFn: ({ signal }) => {
      const sp = new URLSearchParams({ fecha: selectedDate, dias: "5" });
      if (selectedLeague !== "TODAS") {
        sp.set("liga", selectedLeague);
      }
      return apiRequest<ResultadosApiResponse>(`/api/v1/resultados?${sp.toString()}`, {
        signal,
      });
    },
    staleTime: 60_000,
  });

  const filteredResults = useMemo(() => {
    const raw = query.data?.resultados ?? [];
    const q = searchText.trim().toLowerCase();
    if (!q) return raw;
    return raw.filter((item) => {
      const hay = `${item.home} ${item.away} ${item.liga_nombre || ""} ${item.fecha}`.toLowerCase();
      return hay.includes(q);
    });
  }, [query.data, searchText]);

  const groupedByDate = useMemo(() => {
    const map = new Map<string, RecentResultItem[]>();
    for (const item of filteredResults) {
      const key = item.fecha || selectedDate;
      const list = map.get(key) ?? [];
      list.push(item);
      map.set(key, list);
    }
    return [...map.entries()];
  }, [filteredResults, selectedDate]);

  const showSkeleton = useMinimumSkeleton(query.isLoading);
  const title =
    selectedLeague === "TODAS"
      ? "Resultados Recientes"
      : `Resultados · ${getLeagueMeta(selectedLeague).nombre}`;

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">{title}</h1>
            <p className="page-subtitle mono">Hasta {selectedDate} (últimos 5 días)</p>
          </div>
          {leagues.length > 0 ? (
            <div className="mobile-only-block">
              <LeaguePicker
                leagues={leagues}
                cards={cards}
                selectedLeague={selectedLeague}
                onSelectLeague={setSelectedLeague}
                allowAll
                fullWidth
              />
            </div>
          ) : null}
        </div>

        {showSkeleton ? (
          <Card padding="none">
            <Skeleton rows={7} label="Cargando resultados recientes..." />
          </Card>
        ) : query.error ? (
          <Banner
            variant="danger"
            codigo={toApiClientError(query.error).codigo}
            mensaje={toApiClientError(query.error).mensaje}
            accion={toApiClientError(query.error).accion}
            onRetry={() => void query.refetch()}
          />
        ) : (
          <Card padding="none">
            <div className="card-header">
              <h2 className="card-title">
                <IconFlag size={16} stroke={2} aria-hidden="true" />
                <span>Resultados Recientes ({filteredResults.length})</span>
              </h2>
              <Badge variant="success">Sincronizado</Badge>
            </div>

            {groupedByDate.length === 0 ? (
              <div className="empty-state">
                <IconFlag size={24} stroke={1.5} aria-hidden="true" />
                <p>No hay partidos finalizados en los últimos días para esta selección.</p>
              </div>
            ) : (
              <div>
                {groupedByDate.map(([fecha, list]) => (
                  <div key={fecha}>
                    <div className="res-date-hdr">
                      <IconCalendar size={16} stroke={1.5} aria-hidden="true" />
                      <span>{fecha}</span>
                    </div>
                    {list.map((ev) => {
                      const lgMeta = getLeagueMeta(ev.liga);
                      const hasModel = Boolean(ev.picks_modelo && ev.picks_modelo.total > 0);
                      return (
                        <button
                          key={`${ev.game_id}-${ev.fecha}`}
                          type="button"
                          className="res-row-btn"
                          onClick={() =>
                            navigate(
                              `/partido/${encodeURIComponent(ev.game_id)}?fecha=${encodeURIComponent(ev.fecha)}`,
                            )
                          }
                        >
                          <span className="res-row-top-mobile">
                            <span className="team-meta mono">{ev.hora || "FIN"}</span>
                            <span className="meta-inline">
                              {hasModel ? (
                                <>
                                  <Badge variant="success">
                                    {ev.picks_modelo?.ganadas ?? 0}G
                                  </Badge>
                                  <Badge variant="danger">
                                    {ev.picks_modelo?.perdidas ?? 0}P
                                  </Badge>
                                </>
                              ) : (
                                <span className="meta-inline team-meta mono">
                                  {lgMeta.logo ? (
                                    <span className="lg-badge lg-badge-sm">
                                      <img
                                        src={lgMeta.logo}
                                        alt={lgMeta.code}
                                        width={20}
                                        height={20}
                                        loading="lazy"
                                        decoding="async"
                                      />
                                    </span>
                                  ) : (
                                    <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
                                  )}
                                  <span>{lgMeta.code}</span>
                                </span>
                              )}
                            </span>
                          </span>

                          <span className="team-meta mono res-desktop-only">
                            {ev.hora || "FIN"}
                          </span>

                          <span className="res-row-main">
                            <span
                              className={`res-home ${ev.ganador === "home" ? "res-winner" : ""}`}
                            >
                              <span className="res-team-label">{ev.home}</span>
                              {ev.home_logo ? (
                                <img
                                  src={ev.home_logo}
                                  alt=""
                                  width={24}
                                  height={24}
                                  className="team-crest"
                                  loading="lazy"
                                  decoding="async"
                                />
                              ) : null}
                            </span>

                            <span className="res-score-col">
                              <span className="ft-score-box">{ev.marcador}</span>
                            </span>

                            <span
                              className={`res-away ${ev.ganador === "away" ? "res-winner" : ""}`}
                            >
                              {ev.away_logo ? (
                                <img
                                  src={ev.away_logo}
                                  alt=""
                                  width={24}
                                  height={24}
                                  className="team-crest"
                                  loading="lazy"
                                  decoding="async"
                                />
                              ) : null}
                              <span className="res-team-label">{ev.away}</span>
                            </span>
                          </span>

                          <span className="res-meta-col res-desktop-only">
                            {hasModel ? (
                              <>
                                <Badge variant="success">
                                  {ev.picks_modelo?.ganadas ?? 0}G
                                </Badge>
                                <Badge variant="danger">
                                  {ev.picks_modelo?.perdidas ?? 0}P
                                </Badge>
                              </>
                            ) : (
                              <span className="meta-inline team-meta mono">
                                {lgMeta.logo ? (
                                  <span className="lg-badge lg-badge-sm">
                                    <img
                                      src={lgMeta.logo}
                                      alt={lgMeta.code}
                                      width={20}
                                      height={20}
                                      loading="lazy"
                                      decoding="async"
                                    />
                                  </span>
                                ) : (
                                  <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
                                )}
                                <span>{lgMeta.code}</span>
                              </span>
                            )}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ))}
              </div>
            )}
          </Card>
        )}
      </div>

      <aside className="dashboard-aside" aria-label="Boleta, calendario y destacado">
        <TicketForm
          legs={legs}
          combinedOdds={combinedOdds}
          combinedProb={combinedProb}
          onRemoveLeg={removeLeg}
          onClearLegs={clearLegs}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ["tickets"] });
            void queryClient.invalidateQueries({ queryKey: ["centro-pronosticos", selectedDate] });
          }}
        />

        <CalendarCard
          selectedDate={selectedDate}
          calendarDays={calendarDays}
          onSelectDate={setSelectedDate}
        />

        <FeaturedCard
          centro={centro}
          cards={cards}
          selectedDate={selectedDate}
          selectedLeague={selectedLeague}
          onLoadCombinada={replaceLegs}
        />
      </aside>
    </div>
  );
}

export default ResultsPage;
