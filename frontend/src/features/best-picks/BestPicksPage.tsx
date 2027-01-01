import {
  IconBallFootball,
  IconCalendar,
  IconCards,
  IconCheck,
  IconFlag,
  IconPlus,
  IconStar,
  IconTarget,
  IconTicket,
} from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { TicketItem, TicketLeg } from "../../types/api";
import type {
  CentroCombinada,
  CentroMatchCard,
  CentroPickDestacado,
} from "../../types/centro";
import {
  getResultBadge,
  resolveMatchTitle,
  resolveUnifiedSource,
} from "../../utils/centroHelpers";
import {
  formatEs,
  formatMarketTag,
  formatOdds,
  formatPct,
  formatSelectionClean,
  formatUsd,
} from "../../utils/format";
import { CalendarCard } from "../navigation/CalendarCard";
import { LeaguePicker } from "../navigation/LeaguePicker";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";

type BestMarketFilterId =
  | "TODOS"
  | "1X2"
  | "OU25"
  | "GOLES"
  | "BTTS"
  | "DO_SE"
  | "HANDICAP"
  | "CORNERS"
  | "TARJETAS";

const BEST_MARKET_TABS: {
  id: BestMarketFilterId;
  label: string;
  icon?: "flag" | "cards";
}[] = [
  { id: "TODOS", label: "Todos · 1 por partido" },
  { id: "1X2", label: "1X2" },
  { id: "OU25", label: "Más/Menos 2.5" },
  { id: "GOLES", label: "Todos los Goles" },
  { id: "BTTS", label: "Ambos Anotan" },
  { id: "DO_SE", label: "Doble / Sin Empate" },
  { id: "HANDICAP", label: "Hándicap" },
  { id: "CORNERS", label: "Córners", icon: "flag" },
  { id: "TARJETAS", label: "Tarjetas", icon: "cards" },
];

function MyDayTicketsSection({
  tickets,
  onGoHistory,
}: {
  tickets: TicketItem[];
  onGoHistory: () => void;
}) {
  if (tickets.length === 0) return null;

  return (
    <Card padding="none" className="card-accent-border">
      <div className="card-header">
        <h2 className="card-title">
          <IconTicket size={16} stroke={2} aria-hidden="true" />
          <span>Mi Ticket del Día ({tickets.length})</span>
        </h2>
        <Button variant="ghost" size="sm" onClick={onGoHistory}>
          Ver todos en Historial
        </Button>
      </div>
      <div className="card-stack">
        {tickets.map((tk) => {
          const patas = tk.piernas_estado?.length ? tk.piernas_estado : tk.patas;
          const tipo = patas.length === 1 ? "SIMPLE" : `COMBINADA (${patas.length})`;
          const nGan = patas.filter((p) => {
            const st = String(p.estado_liquidacion ?? p.estado ?? "").toUpperCase();
            return st === "GANADA" || st === "MEDIA_GANADA";
          }).length;
          const nPer = patas.filter((p) => {
            const st = String(p.estado_liquidacion ?? p.estado ?? "").toUpperCase();
            return st === "PERDIDA" || st === "MEDIA_PERDIDA";
          }).length;
          const resBadge = getResultBadge(tk.resultado);

          return (
            <div key={tk.id} className="ticket-day-card">
              <div className="featured-row">
                <div className="filter-bar">
                  <Badge variant="info">
                    {tipo} #{tk.id}
                  </Badge>
                  {tk.notas ? <span className="featured-match-name">{tk.notas}</span> : null}
                  <span className="team-meta mono">
                    Cuota @{formatOdds(tk.cuota_total)} ·{" "}
                    {tk.stake > 0 ? formatUsd(tk.stake) : "Solo seguimiento"} · {nGan}/
                    {patas.length} acert.
                    {nPer > 0 ? ` · ${nPer} fall.` : ""}
                  </span>
                </div>
                <Badge variant={resBadge.variant}>{resBadge.label}</Badge>
              </div>
              <div className="slip-list">
                {patas.map((pt, idx) => {
                  const legBadge = getResultBadge(pt.estado_liquidacion ?? pt.estado ?? "PENDIENTE");
                  return (
                    <div key={`${tk.id}-${idx}`} className="leg-row">
                      <div>
                        <strong>{resolveMatchTitle(pt)}</strong>
                        {pt.marcador ? (
                          <span className="team-meta mono"> · {pt.marcador}</span>
                        ) : null}
                        {" · "}
                        <span>{formatSelectionClean(pt.mercado, pt.seleccion)}</span>
                      </div>
                      <div className="meta-inline">
                        <strong className="mono">@{formatOdds(pt.cuota)}</strong>
                        <Badge variant={legBadge.variant}>{legBadge.label}</Badge>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

export function BestPicksPage() {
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
    isLoadingCentro,
    centroError,
    refetchCentro,
  } = useWorkspace();

  const {
    legs,
    combinedOdds,
    combinedProb,
    addLeg,
    replaceLegs,
    removeLeg,
    clearLegs,
    hasLeg,
  } = useBetSlip();

  const [marketFilter, setMarketFilter] = useState<BestMarketFilterId>("TODOS");
  const showSkeleton = useMinimumSkeleton(isLoadingCentro);

  const cardsByLeague = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return cards.filter((c) => {
      if (selectedLeague !== "TODAS" && c.liga !== selectedLeague) return false;
      if (!q) return true;
      const hay = `${c.partido} ${c.home?.nombre || ""} ${c.away?.nombre || ""} ${c.liga_nombre || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [cards, selectedLeague, searchText]);

  const cardLookup = useMemo(() => {
    const byId = new Map<string, CentroMatchCard>();
    const byName = new Map<string, CentroMatchCard>();
    for (const c of cards) {
      byId.set(String(c.game_id), c);
      byName.set(String(c.partido || "").trim().toUpperCase(), c);
    }
    return { byId, byName };
  }, [cards]);

  const finishedCards = useMemo(
    () => cardsByLeague.filter((c) => Boolean(c.completado)),
    [cardsByLeague],
  );
  const pendingCards = useMemo(
    () => cardsByLeague.filter((c) => !c.completado),
    [cardsByLeague],
  );

  const unified = useMemo(
    () => resolveUnifiedSource(centro, selectedLeague),
    [centro, selectedLeague],
  );

  const tablePicks = useMemo(() => {
    const finishedSet = new Set(
      finishedCards.map((c) => String(c.partido || "").trim().toUpperCase()),
    );
    const q = searchText.trim().toLowerCase();
    const source =
      marketFilter === "TODOS"
        ? unified.picksOficiales
        : (unified.porMercado[marketFilter] ?? []);

    const out: CentroPickDestacado[] = [];
    const seen = new Set<string>();
    for (const item of source) {
      const pk = String(item.partido || "").trim().toUpperCase();
      if (!pk || seen.has(pk) || finishedSet.has(pk)) continue;
      if (q) {
        const hay = `${resolveMatchTitle(item)} ${item.liga_nombre || ""} ${item.seleccion || ""}`.toLowerCase();
        if (!hay.includes(q)) continue;
      }
      seen.add(pk);
      out.push(item);
    }
    return out;
  }, [finishedCards, marketFilter, searchText, unified]);

  const myTickets = centro?.mis_tickets_dia ?? [];

  const openMatch = (gameId?: string) => {
    if (!gameId) return;
    navigate(`/partido/${encodeURIComponent(gameId)}?fecha=${encodeURIComponent(selectedDate)}`);
  };

  const togglePick = (pick: CentroPickDestacado) => {
    if (!pick.partido || !pick.mercado || !pick.seleccion) return;
    const cuota = Number(pick.cuota_ejecutable ?? 0);
    if (cuota <= 1.0) return;
    addLeg({
      partido: resolveMatchTitle(pick),
      mercado: pick.mercado,
      seleccion: formatEs(pick.seleccion),
      cuota,
      fecha: pick.fecha || selectedDate,
      game_id: pick.game_id,
      prob_real: pick.probabilidad ?? null,
    });
  };

  const isPickInSlip = (pick: CentroPickDestacado): boolean => {
    if (!pick.partido || !pick.mercado || !pick.seleccion) return false;
    return hasLeg({
      partido: resolveMatchTitle(pick),
      mercado: pick.mercado,
      seleccion: formatEs(pick.seleccion),
    });
  };

  const loadCombinada = (comb: CentroCombinada) => {
    const legsList: TicketLeg[] = (comb.piernas ?? []).map((pt) => ({
      partido: resolveMatchTitle(pt),
      mercado: pt.mercado,
      seleccion: formatEs(pt.seleccion),
      cuota: Number(pt.cuota_ejecutable ?? pt.cuota ?? 1.0),
      fecha: pt.fecha || selectedDate,
      game_id: pt.game_id,
      prob_real: pt.probabilidad ?? null,
    }));
    if (legsList.length > 0) {
      replaceLegs(legsList);
    }
  };

  const renderCombinadaCard = (
    comb: CentroCombinada | null,
    titulo: string,
    subtitulo: string,
  ) => {
    if (!comb?.disponible || !(comb.piernas?.length)) {
      return (
        <div className="prop-card">
          <div className="featured-row">
            <Badge variant="info">{titulo}</Badge>
            <span className="team-meta">{subtitulo}</span>
          </div>
          <p className="prop-card-reason">
            {comb?.motivo || "No hay al menos 2 partidos con cuota directa para esta combinada."}
          </p>
        </div>
      );
    }

    const stakeSug = comb.stake_sugerido ?? comb.monto_sugerido ?? 0;

    return (
      <div className="prop-card">
        <div className="featured-row">
          <Badge variant="info">{titulo}</Badge>
          <span className="odds-chip">@{formatOdds(comb.cuota_total)}</span>
        </div>
        <div className="slip-list">
          {(comb.piernas ?? []).map((pt, idx) => (
            <div key={`${titulo}-${idx}`} className="leg-row">
              <div>
                <strong>{resolveMatchTitle(pt)}</strong>
                {" · "}
                <span className="leg-row-sel">
                  {formatSelectionClean(pt.mercado, pt.seleccion)}
                </span>{" "}
                <span className="team-meta">({formatMarketTag(pt.mercado)})</span>
              </div>
              <strong className="mono">@{formatOdds(pt.cuota_ejecutable ?? pt.cuota)}</strong>
            </div>
          ))}
        </div>
        <div className="featured-row">
          <span className="team-meta">
            Prob. conjunta:{" "}
            <strong className="mono">{formatPct(comb.probabilidad_conjunta)}</strong>
          </span>
          {stakeSug > 0 ? (
            <span className="team-meta">
              Monto sug.: <strong className="mono">{formatUsd(stakeSug)}</strong>
            </span>
          ) : null}
        </div>
        <div className="prop-card-actions">
          <Button
            variant="primary"
            size="sm"
            className="btn-grow"
            onClick={() => loadCombinada(comb)}
          >
            + Cargar {titulo} en Boleta
          </Button>
        </div>
      </div>
    );
  };

  const renderFinishedBlock = () => {
    if (finishedCards.length === 0) return null;
    const ganadas = finishedCards.filter((c) => c.pick_liquidado?.resultado === "GANADA").length;
    const perdidas = finishedCards.filter((c) => c.pick_liquidado?.resultado === "PERDIDA").length;
    const pushCount = finishedCards.filter((c) => c.pick_liquidado?.resultado === "PUSH").length;

    return (
      <Card padding="none">
        <div className="card-header">
          <h2 className="card-title">
            <IconFlag size={16} stroke={2} aria-hidden="true" />
            <span>Partidos Finalizados de la Jornada ({finishedCards.length})</span>
          </h2>
          <div className="filter-bar">
            <Badge variant="success">
              {ganadas} {ganadas === 1 ? "Acertado" : "Acertados"}
            </Badge>
            <Badge variant="danger">
              {perdidas} {perdidas === 1 ? "Fallado" : "Fallados"}
            </Badge>
            {pushCount > 0 ? <Badge variant="info">{pushCount} Devolución</Badge> : null}
          </div>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Partido (Local vs Visitante)</th>
                <th scope="col" className="col-num">
                  Marcador
                </th>
                <th scope="col">Pick del Día</th>
                <th scope="col" className="col-num">
                  Cuota
                </th>
                <th scope="col">Resultado</th>
              </tr>
            </thead>
            <tbody>
              {finishedCards.map((c) => {
                const lgMeta = getLeagueMeta(c.liga);
                const pl = c.pick_liquidado;
                const score =
                  c.marcador_home != null
                    ? `${c.marcador_home} - ${c.marcador_away}`
                    : (pl?.marcador ?? "FIN");
                const resBadge = pl?.resultado ? getResultBadge(pl.resultado) : null;

                return (
                  <tr key={c.game_id}>
                    <td>
                      <button
                        type="button"
                        className="team-row-btn"
                        onClick={() => openMatch(c.game_id)}
                      >
                        <span className="match-inline-row">
                          {lgMeta.logo ? (
                            <span className="lg-badge">
                              <img
                                src={lgMeta.logo}
                                alt={lgMeta.code}
                                width={16}
                                height={16}
                                loading="lazy"
                                decoding="async"
                              />
                            </span>
                          ) : (
                            <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
                          )}
                          {c.home?.logo ? (
                            <img
                              src={c.home.logo}
                              alt=""
                              width={16}
                              height={16}
                              className="team-crest"
                              loading="lazy"
                              decoding="async"
                            />
                          ) : null}
                          <span className="team-name">{resolveMatchTitle(c)}</span>
                          {c.away?.logo ? (
                            <img
                              src={c.away.logo}
                              alt=""
                              width={16}
                              height={16}
                              className="team-crest"
                              loading="lazy"
                              decoding="async"
                            />
                          ) : null}
                        </span>
                        <span className="team-meta">
                          {c.liga_nombre || lgMeta.nombre}
                          {c.hora ? ` · ${c.hora}` : ""}
                        </span>
                      </button>
                    </td>
                    <td className="col-num">
                      <span className="ft-score-box">
                        <span className="team-meta">FIN</span>
                        <span>{score}</span>
                      </span>
                    </td>
                    <td>
                      {pl ? (
                        <div className="match-inline-row">
                          <Badge variant={pl.mercado === "1X2" ? "info" : "neutral"}>
                            {formatMarketTag(pl.mercado)}
                          </Badge>
                          <span className="team-name">
                            {formatSelectionClean(pl.mercado, pl.seleccion)}
                          </span>
                        </div>
                      ) : (
                        <span className="team-meta">Sin pick registrado</span>
                      )}
                    </td>
                    <td className="col-num">
                      {pl?.cuota_ejecutable ? (
                        <span className="odds-chip">{formatOdds(pl.cuota_ejecutable)}</span>
                      ) : (
                        <span className="team-meta">—</span>
                      )}
                    </td>
                    <td>
                      {resBadge ? (
                        <Badge variant={resBadge.variant}>{resBadge.label}</Badge>
                      ) : (
                        <Badge variant="neutral">FIN</Badge>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    );
  };

  const title =
    selectedLeague === "TODAS"
      ? "Mejores Picks"
      : `Mejores Picks · ${getLeagueMeta(selectedLeague).nombre}`;

  const pickDuro = unified.pickDuro;
  const pickDuroInSlip = pickDuro?.disponible ? isPickInSlip(pickDuro) : false;

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">{title}</h1>
            <p className="page-subtitle mono">{selectedDate}</p>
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
            <Skeleton rows={6} label="Cargando mejores picks de la jornada..." />
          </Card>
        ) : centroError ? (
          <Banner
            variant="danger"
            codigo={centroError.codigo}
            mensaje={centroError.mensaje}
            accion={centroError.accion}
            onRetry={refetchCentro}
          />
        ) : cardsByLeague.length === 0 ? (
          <Card padding="none">
            <div className="empty-state">
              <IconCalendar size={24} stroke={1.5} aria-hidden="true" />
              <p>
                {selectedLeague !== "TODAS"
                  ? `No hay partidos programados de ${getLeagueMeta(selectedLeague).nombre} para esta fecha.`
                  : "No hay partidos programados para esta fecha."}
              </p>
              {selectedLeague !== "TODAS" ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setSelectedLeague("TODAS")}
                >
                  Ver todas las competiciones
                </Button>
              ) : null}
            </div>
          </Card>
        ) : pendingCards.length === 0 ? (
          <>
            {renderFinishedBlock()}
            <MyDayTicketsSection
              tickets={myTickets}
              onGoHistory={() => navigate("/historial")}
            />
          </>
        ) : (
          <>
            <div className="split-3">
              <div className="prop-card prop-card-featured">
                <div className="featured-row">
                  <Badge variant="success">
                    <IconStar size={16} stroke={2} aria-hidden="true" />
                    <span>PICK DURO</span>
                  </Badge>
                  {pickDuro?.disponible ? (
                    <span className="odds-chip">@{formatOdds(pickDuro.cuota_ejecutable)}</span>
                  ) : null}
                </div>
                {pickDuro?.disponible ? (
                  <>
                    <div>
                      <div className="team-meta">
                        {pickDuro.liga_nombre || ""}
                        {pickDuro.hora ? ` · ${pickDuro.hora}` : ""}
                      </div>
                      <div className="prop-card-title">
                        {resolveMatchTitle(pickDuro)} —{" "}
                        {formatSelectionClean(pickDuro.mercado, pickDuro.seleccion)}
                      </div>
                      <div className="team-meta">
                        {formatMarketTag(pickDuro.mercado)} · Prob.{" "}
                        <strong className="mono text-positive">
                          {formatPct(pickDuro.probabilidad)}
                        </strong>
                      </div>
                    </div>
                    {pickDuro.razon ? (
                      <p className="prop-card-reason">{formatEs(pickDuro.razon)}</p>
                    ) : null}
                    <div className="prop-card-actions">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => openMatch(pickDuro.game_id)}
                      >
                        Ver partido
                      </Button>
                      <Button
                        variant={pickDuroInSlip ? "secondary" : "primary"}
                        size="sm"
                        className="btn-grow"
                        onClick={() => togglePick(pickDuro)}
                      >
                        {pickDuroInSlip ? (
                          <>
                            <IconCheck size={16} stroke={2} aria-hidden="true" />
                            <span>En Boleta</span>
                          </>
                        ) : (
                          <span>+ Agregar PICK DURO</span>
                        )}
                      </Button>
                    </div>
                  </>
                ) : (
                  <p className="prop-card-reason">
                    Sin Pick Duro disponible para esta jornada.
                  </p>
                )}
              </div>

              {renderCombinadaCard(unified.comb1, "COMBINADA 1", "Selección principal")}
              {renderCombinadaCard(unified.comb2, "COMBINADA 2", "Perfil alternativo")}
            </div>

            <div className="mkt-bar" role="tablist" aria-label="Filtrar picks por mercado">
              {BEST_MARKET_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={marketFilter === tab.id}
                  className={`mkt-tab ${marketFilter === tab.id ? "is-active" : ""}`}
                  onClick={() => setMarketFilter(tab.id)}
                >
                  {tab.icon === "flag" ? (
                    <IconFlag size={16} stroke={1.5} aria-hidden="true" />
                  ) : null}
                  {tab.icon === "cards" ? (
                    <IconCards size={16} stroke={1.5} aria-hidden="true" />
                  ) : null}
                  <span>{tab.label}</span>
                </button>
              ))}
            </div>

            <Card padding="none">
              <div className="card-header">
                <h2 className="card-title">
                  <IconTarget size={16} stroke={2} aria-hidden="true" />
                  <span>Picks de la Jornada ({tablePicks.length})</span>
                </h2>
                <span className="team-meta">1 selección filtrada por partido</span>
              </div>

              {tablePicks.length === 0 ? (
                <div className="empty-state">
                  <IconTarget size={24} stroke={1.5} aria-hidden="true" />
                  <p>
                    El modelo no ha encontrado oportunidades que cumplan todos los criterios
                    actuales en este mercado.
                  </p>
                  {marketFilter !== "TODOS" ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setMarketFilter("TODOS")}
                    >
                      Ver todos los mercados
                    </Button>
                  ) : null}
                </div>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Partido (Local vs Visitante)</th>
                        <th scope="col">Mercado / Selección</th>
                        <th scope="col" className="col-num">
                          Prob.
                        </th>
                        <th scope="col" className="col-num">
                          Cuota
                        </th>
                        <th scope="col">Acción</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tablePicks.map((item, idx) => {
                        const matchedCard =
                          (item.game_id ? cardLookup.byId.get(String(item.game_id)) : undefined) ??
                          cardLookup.byName.get(String(item.partido || "").trim().toUpperCase());
                        const leagueSlug = item.liga || matchedCard?.liga || "";
                        const lgMeta = getLeagueMeta(leagueSlug);
                        const homeLogo = item.home?.logo ?? matchedCard?.home?.logo;
                        const awayLogo = item.away?.logo ?? matchedCard?.away?.logo;
                        const isProjection = Boolean(
                          item.proyeccion_solo_modelo ||
                            !(
                              typeof item.cuota_ejecutable === "number" &&
                              item.cuota_ejecutable > 1.0
                            ),
                        );
                        const inSlip = !isProjection && isPickInSlip(item);
                        const note = item.nota_mercado || item.nota_disciplina || item.razon || "";
                        const rowKey = `${item.game_id ?? item.partido ?? idx}-${item.mercado ?? ""}-${item.seleccion ?? ""}`;

                        return (
                          <tr key={rowKey}>
                            <td>
                              <button
                                type="button"
                                className="team-row-btn"
                                onClick={() => openMatch(item.game_id ?? matchedCard?.game_id)}
                              >
                                <span className="match-inline-row">
                                  {lgMeta.logo ? (
                                    <span className="lg-badge">
                                      <img
                                        src={lgMeta.logo}
                                        alt={lgMeta.code}
                                        width={16}
                                        height={16}
                                        loading="lazy"
                                        decoding="async"
                                      />
                                    </span>
                                  ) : (
                                    <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
                                  )}
                                  {homeLogo ? (
                                    <img
                                      src={homeLogo}
                                      alt=""
                                      width={24}
                                      height={24}
                                      className="team-crest"
                                      loading="lazy"
                                      decoding="async"
                                    />
                                  ) : null}
                                  <span className="team-name">{resolveMatchTitle(item)}</span>
                                  {awayLogo ? (
                                    <img
                                      src={awayLogo}
                                      alt=""
                                      width={24}
                                      height={24}
                                      className="team-crest"
                                      loading="lazy"
                                      decoding="async"
                                    />
                                  ) : null}
                                </span>
                                <span className="team-meta">
                                  {item.liga_nombre || lgMeta.nombre}
                                  {item.hora ? ` · ${item.hora}` : ""}
                                </span>
                                {note ? <span className="pick-note">{formatEs(note)}</span> : null}
                              </button>
                            </td>
                            <td>
                              <div className="match-inline-row">
                                <Badge variant={item.mercado === "1X2" ? "info" : "neutral"}>
                                  {formatMarketTag(item.mercado)}
                                </Badge>
                                <span className="pick-sel-main">
                                  {item.es_pick_oficial && marketFilter !== "TODOS" ? (
                                    <IconStar size={16} stroke={2} aria-hidden="true" />
                                  ) : null}
                                  <span>
                                    {formatSelectionClean(item.mercado, item.seleccion)}
                                  </span>
                                </span>
                              </div>
                            </td>
                            <td className="col-num mono text-positive">
                              {formatPct(item.probabilidad)}
                            </td>
                            <td className="col-num">
                              {isProjection ? (
                                <Badge variant="info">Proyección</Badge>
                              ) : (
                                <span className="odds-chip">
                                  {formatOdds(item.cuota_ejecutable)}
                                </span>
                              )}
                            </td>
                            <td>
                              {isProjection ? (
                                <span className="team-meta">Modelo</span>
                              ) : (
                                <Button
                                  variant={inSlip ? "secondary" : "primary"}
                                  size="sm"
                                  aria-label={
                                    inSlip
                                      ? `Quitar ${resolveMatchTitle(item)} de la boleta`
                                      : `Agregar ${resolveMatchTitle(item)} a la boleta`
                                  }
                                  onClick={() => togglePick(item)}
                                >
                                  {inSlip ? (
                                    <>
                                      <IconCheck size={16} stroke={2} aria-hidden="true" />
                                      <span>En Boleta</span>
                                    </>
                                  ) : (
                                    <>
                                      <IconPlus size={16} stroke={2} aria-hidden="true" />
                                      <span>Agregar</span>
                                    </>
                                  )}
                                </Button>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>

            {renderFinishedBlock()}
            <MyDayTicketsSection
              tickets={myTickets}
              onGoHistory={() => navigate("/historial")}
            />
          </>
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
          cards={cardsByLeague}
          selectedDate={selectedDate}
          selectedLeague={selectedLeague}
          onLoadCombinada={replaceLegs}
        />
      </aside>
    </div>
  );
}

export default BestPicksPage;
