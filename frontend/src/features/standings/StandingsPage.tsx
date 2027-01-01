import { IconBallFootball, IconTrophy } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Banner } from "../../components/ui/Banner";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { StandingsApiResponse } from "../../types/centro";
import { CalendarCard } from "../navigation/CalendarCard";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";

export function StandingsPage() {
  const queryClient = useQueryClient();
  const {
    selectedDate,
    setSelectedDate,
    selectedLeague,
    setSelectedLeague,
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

  const activeSlug = useMemo(() => {
    if (selectedLeague !== "TODAS") return selectedLeague;
    if (cards[0]?.liga) return cards[0].liga;
    if (leagues[0]?.slug) return leagues[0].slug;
    return "eng.1";
  }, [selectedLeague, cards, leagues]);

  const activeMeta = getLeagueMeta(activeSlug);

  const query = useQuery<StandingsApiResponse>({
    queryKey: ["standings", activeSlug],
    queryFn: ({ signal }) =>
      apiRequest<StandingsApiResponse>(
        `/api/v1/liga/${encodeURIComponent(activeSlug)}/clasificacion`,
        { signal },
      ),
    enabled: Boolean(activeSlug),
    staleTime: 60_000,
  });

  const rows = query.data?.tabla ?? query.data?.clasificacion ?? [];
  const showSkeleton = useMinimumSkeleton(query.isLoading);
  const leagueTitle = query.data?.liga_nombre || activeMeta.nombre;

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">Clasificación</h1>
            <p className="page-subtitle">Tabla general oficial por competición</p>
          </div>
        </div>

        {leagues.length > 0 ? (
          <div className="mkt-bar" role="tablist" aria-label="Seleccionar competición">
            {leagues.map((lg) => (
              <button
                key={lg.slug}
                type="button"
                role="tab"
                aria-selected={activeSlug === lg.slug}
                className={`mkt-tab ${activeSlug === lg.slug ? "is-active" : ""}`}
                onClick={() => setSelectedLeague(lg.slug)}
              >
                {lg.logo ? (
                  <span className="lg-badge">
                    <img
                      src={lg.logo}
                      alt={lg.code}
                      width={16}
                      height={16}
                      loading="lazy"
                      decoding="async"
                    />
                  </span>
                ) : (
                  <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
                )}
                <span>{lg.nombre}</span>
              </button>
            ))}
          </div>
        ) : null}

        {showSkeleton ? (
          <Card padding="none">
            <Skeleton rows={8} label="Cargando clasificación..." />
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
                {activeMeta.logo ? (
                  <span className="lg-badge">
                    <img
                      src={activeMeta.logo}
                      alt={activeMeta.code}
                      width={16}
                      height={16}
                      loading="lazy"
                      decoding="async"
                    />
                  </span>
                ) : (
                  <IconTrophy size={16} stroke={2} aria-hidden="true" />
                )}
                <span>Tabla General — {leagueTitle}</span>
              </h2>
              <span className="team-meta mono">{rows.length} equipos</span>
            </div>

            {rows.length === 0 ? (
              <div className="empty-state">
                <IconTrophy size={24} stroke={1.5} aria-hidden="true" />
                <p>Clasificación no disponible para esta competición.</p>
              </div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">#</th>
                      <th scope="col">Equipo</th>
                      <th scope="col" className="col-num">
                        PTS
                      </th>
                      <th scope="col" className="col-num">
                        PJ
                      </th>
                      <th scope="col" className="col-num">
                        G
                      </th>
                      <th scope="col" className="col-num">
                        E
                      </th>
                      <th scope="col" className="col-num">
                        P
                      </th>
                      <th scope="col" className="col-num">
                        GF
                      </th>
                      <th scope="col" className="col-num">
                        GC
                      </th>
                      <th scope="col" className="col-num">
                        +/-
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, idx) => {
                      const pos = row.pos ?? idx + 1;
                      const posCls =
                        pos <= 4
                          ? "pos-badge pos-badge-top4"
                          : pos <= 8
                            ? "pos-badge pos-badge-eur"
                            : pos >= rows.length - 2 && rows.length >= 16
                              ? "pos-badge pos-badge-rel"
                              : "pos-badge";
                      const dg = row.dg ?? 0;
                      const dgCls =
                        dg > 0
                          ? "col-num mono text-positive"
                          : dg < 0
                            ? "col-num mono text-negative"
                            : "col-num mono team-meta";
                      return (
                        <tr key={`${row.team_id ?? row.equipo}-${pos}`}>
                          <td>
                            <span className={posCls}>{pos}</span>
                          </td>
                          <td>
                            <span className="standing-team-cell">
                              {row.logo ? (
                                <img
                                  src={row.logo}
                                  alt=""
                                  width={16}
                                  height={16}
                                  className="team-crest"
                                  loading="lazy"
                                  decoding="async"
                                />
                              ) : null}
                              <span>{row.equipo}</span>
                            </span>
                          </td>
                          <td className="col-num mono">
                            <strong>{row.pts}</strong>
                          </td>
                          <td className="col-num mono">{row.pj}</td>
                          <td className="col-num mono">{row.g}</td>
                          <td className="col-num mono">{row.e}</td>
                          <td className="col-num mono">{row.p}</td>
                          <td className="col-num mono">{row.gf}</td>
                          <td className="col-num mono">{row.gc}</td>
                          <td className={dgCls}>{dg > 0 ? `+${dg}` : String(dg)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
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

export default StandingsPage;
