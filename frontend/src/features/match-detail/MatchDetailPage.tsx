import {
  IconActivity,
  IconAlertTriangle,
  IconArrowLeft,
  IconBallFootball,
  IconCards,
  IconChartLine,
  IconCheck,
  IconFileText,
  IconFlag,
  IconPlus,
  IconStar,
  IconSwords,
  IconTrophy,
  IconUser,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { useOddsStream } from "../../api/useOddsStream";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type {
  AgenteMercadoEval,
  CentroMercadoItem,
  ConsensoPartidoPayload,
  H2HMatchRow,
  PartidoDetalleResponse,
} from "../../types/centro";
import { resolveCardConsensus } from "../../utils/centroHelpers";
import {
  formatEs,
  formatMarketTag,
  formatOdds,
  formatPct,
  formatSelectionClean,
} from "../../utils/format";
import { CalendarCard } from "../navigation/CalendarCard";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";
import { MatchHero } from "./MatchHero";
import { RecentMatchesCard } from "./RecentMatchesCard";

type MatchMarketSubTab =
  | "todos"
  | "1x2"
  | "ou"
  | "btts"
  | "dc"
  | "corners"
  | "tarjetas"
  | "ah";

const MATCH_SUB_TABS: { id: MatchMarketSubTab; label: string }[] = [
  { id: "todos", label: "Todos" },
  { id: "1x2", label: "1X2" },
  { id: "ou", label: "Más/Menos" },
  { id: "btts", label: "Ambos Anotan" },
  { id: "dc", label: "Doble / Sin Empate" },
  { id: "corners", label: "Córners" },
  { id: "tarjetas", label: "Tarjetas" },
  { id: "ah", label: "Hándicap" },
];

function matchesSubTab(mercado: string, tab: MatchMarketSubTab): boolean {
  const u = mercado.toUpperCase();
  if (tab === "1x2") return u === "1X2";
  if (tab === "ou") return u.includes("TOTAL ") && (u.includes("OVER") || u.includes("UNDER"));
  if (tab === "btts") return u.includes("AMBOS MARCAN");
  if (tab === "dc") return u.includes("DOBLE") || u.includes("SIN EMPATE");
  if (tab === "corners") return u.includes("CÓRNERS") || u.includes("CORNERS");
  if (tab === "tarjetas") return u.includes("TARJETA") || u.includes("ROJA");
  if (tab === "ah") return u.includes("HÁNDICAP") || u.includes("HANDICAP");
  return true;
}

function extractConsensoOverride(state: unknown): ConsensoPartidoPayload | null {
  if (!state || typeof state !== "object") return null;
  const candidate = (state as { consensoOverride?: unknown }).consensoOverride;
  if (!candidate || typeof candidate !== "object") return null;
  const obj = candidate as Partial<ConsensoPartidoPayload>;
  return obj.analizado ? (obj as ConsensoPartidoPayload) : null;
}

export function MatchDetailPage() {
  const { gameId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const {
    selectedDate,
    setSelectedDate,
    selectedLeague,
    getLeagueMeta,
    centro,
    cards,
    calendarDays,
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

  const [marketSubTab, setMarketSubTab] = useState<MatchMarketSubTab>("todos");
  const effectiveDate = searchParams.get("fecha") || selectedDate;
  const effectiveProfile = searchParams.get("perfil") || "seguro";
  const consensoOverride = useMemo(
    () => extractConsensoOverride(location.state),
    [location.state],
  );

  const detailQuery = useQuery<PartidoDetalleResponse>({
    queryKey: ["match-detail", gameId, effectiveDate, effectiveProfile],
    queryFn: ({ signal }) => {
      const qsParams = new URLSearchParams();
      if (effectiveDate) qsParams.set("fecha", effectiveDate);
      if (effectiveProfile !== "seguro") qsParams.set("perfil", effectiveProfile);
      const qs = qsParams.toString() ? `?${qsParams.toString()}` : "";
      return apiRequest<PartidoDetalleResponse>(
        `/api/v1/partido/${encodeURIComponent(gameId)}${qs}`,
        { signal },
      );
    },
    enabled: Boolean(gameId),
    staleTime: 30_000,
  });

  // Stream SSE exclusivo del partido abierto; se cierra automáticamente al salir (§17)
  const stream = useOddsStream(gameId || null);

  const fallbackCard = useMemo(
    () => cards.find((c) => String(c.game_id) === String(gameId)),
    [cards, gameId],
  );
  const card = detailQuery.data?.partido ?? fallbackCard;
  const showSkeleton = useMinimumSkeleton(detailQuery.isLoading && !card);

  // Mapa de cuotas frescas desde SSE para actualizar cuotas directas sin ruido visual
  const liveOddsMap = useMemo(() => {
    const map = new Map<string, number>();
    for (const snap of stream.snapshots) {
      if (typeof snap.cuota === "number" && snap.cuota > 1.0) {
        map.set(
          `${String(snap.mercado).trim().toUpperCase()}|${String(snap.seleccion).trim().toUpperCase()}`,
          snap.cuota,
        );
      }
    }
    return map;
  }, [stream.snapshots]);

  const consensus = useMemo(
    () =>
      resolveCardConsensus(
        centro,
        card ?? null,
        consensoOverride ?? detailQuery.data?.consenso_partido ?? null,
      ),
    [centro, card, consensoOverride, detailQuery.data?.consenso_partido],
  );

  const pickDuro = useMemo(() => {
    if (!card) return null;
    if (consensus.evitar) return null;
    if (consensus.pickOficial) {
      return { ...consensus.pickOficial, disponible: true };
    }
    return card.pick_duro?.disponible ? card.pick_duro : null;
  }, [card, consensus]);

  const consensusEvalMap = useMemo(() => {
    const map = new Map<string, AgenteMercadoEval>();
    for (const em of consensus.mercados) {
      map.set(`${em.mercado}|${em.seleccion}`, em);
    }
    return map;
  }, [consensus.mercados]);

  const filteredMarkets = useMemo<CentroMercadoItem[]>(() => {
    if (!card) return [];
    const rankOrder = (m: CentroMercadoItem): number => {
      const isOfficial = Boolean(
        pickDuro?.disponible &&
          m.mercado === pickDuro.mercado &&
          m.seleccion === pickDuro.seleccion,
      );
      if (isOfficial) return 0;
      const ev = consensusEvalMap.get(`${m.mercado}|${m.seleccion}`);
      if (ev?.veredicto_conjunto === "APROBADO") return 1;
      if (ev?.veredicto_conjunto === "PRECAUCION") return 2;
      if (ev?.veredicto_conjunto === "DESCARTADO") return 4;
      return 3;
    };

    const directMarkets = (card.mercados ?? [])
      .filter(
        (m) =>
          typeof m.cuota_ejecutable === "number" &&
          m.cuota_ejecutable > 1.0 &&
          String(m.tipo_cuota || "").toUpperCase() === "DIRECTA",
      )
      .map((m) => {
        const liveKey = `${m.mercado.trim().toUpperCase()}|${m.seleccion.trim().toUpperCase()}`;
        const liveQuota = liveOddsMap.get(liveKey);
        return liveQuota ? { ...m, cuota_ejecutable: liveQuota } : m;
      })
      .sort(
        (a, b) =>
          rankOrder(a) - rankOrder(b) ||
          (b.autorizado_operativamente ? 1 : 0) - (a.autorizado_operativamente ? 1 : 0) ||
          Number(b.probabilidad ?? 0) - Number(a.probabilidad ?? 0),
      );

    const byTab = directMarkets.filter((m) => matchesSubTab(m.mercado, marketSubTab));
    if (marketSubTab === "tarjetas" && byTab.length === 0) {
      return card.proyecciones_tarjetas ?? [];
    }
    return byTab;
  }, [card, consensus.evitar, consensusEvalMap, liveOddsMap, marketSubTab, pickDuro]);

  const h2hRows = useMemo<H2HMatchRow[]>(() => {
    if (!card) return [];
    const enrH2h = card.enriquecimiento?.h2h;
    if (Array.isArray(enrH2h) && enrH2h.length > 0) {
      return enrH2h.slice(0, 6);
    }
    const bzzRecent = card.contexto_bzzoiro?.head_to_head?.recent_matches;
    if (Array.isArray(bzzRecent) && bzzRecent.length > 0) {
      return bzzRecent.slice(0, 6).map((m) => ({
        fecha: String(m.date || "").slice(0, 10),
        local: m.home || "",
        marcador:
          m.score ||
          (m.home_score != null && m.away_score != null
            ? `${m.home_score}-${m.away_score}`
            : ""),
        visitante: m.away || "",
      }));
    }
    return [];
  }, [card]);

  const toggleMarketLeg = (mercado: string, seleccion: string, cuota: number, prob?: number | null) => {
    if (!card || cuota <= 1.0) return;
    addLeg({
      partido: card.partido,
      mercado,
      seleccion: formatEs(seleccion),
      cuota,
      fecha: card.fecha || effectiveDate,
      game_id: card.game_id,
      prob_real: prob ?? null,
    });
  };

  const isLegSelected = (mercado: string, seleccion: string): boolean => {
    if (!card) return false;
    return hasLeg({
      partido: card.partido,
      mercado,
      seleccion: formatEs(seleccion),
    });
  };

  const lgMeta = card ? getLeagueMeta(card.liga) : null;
  const pf = card?.perfil ?? {};
  const ap = card?.analisis_previo ?? {};
  const bzz = card?.contexto_bzzoiro ?? {};
  const h2hBzz = bzz.head_to_head ?? null;
  const ctxAmp = card?.contexto_ampliado ?? {};
  const referee = ctxAmp.arbitro ?? bzz.referee ?? null;
  const standings = (detailQuery.data?.clasificacion?.tabla ?? []).slice(0, 20);
  const homeId = String(card?.home?.id ?? "");
  const awayId = String(card?.away?.id ?? "");

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <Button variant="secondary" size="sm" onClick={() => navigate("/dashboard")}>
            <IconArrowLeft size={16} stroke={2} aria-hidden="true" />
            <span>Volver a Predicciones</span>
          </Button>

          <div className="filter-bar">
            {card ? (
              <span className="match-inline-row team-meta">
                {lgMeta?.logo ? (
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
                <strong className="team-name">{card.liga_nombre || lgMeta?.nombre}</strong>
                {bzz.round_label ? <span>· {formatEs(bzz.round_label)}</span> : null}
                {card.hora ? <span>· {card.hora}</span> : null}
              </span>
            ) : null}

            <Badge
              variant={
                stream.state === "open"
                  ? "success"
                  : stream.state === "failed"
                    ? "danger"
                    : "warning"
              }
            >
              <IconActivity size={16} stroke={2} aria-hidden="true" />
              <span>
                {stream.state === "open"
                  ? "Cuotas en vivo"
                  : stream.state === "reconnecting"
                    ? `Reconectando (${stream.retryCount}/5)`
                    : stream.state === "failed"
                      ? "Stream desconectado"
                      : "Conectando..."}
              </span>
            </Badge>
          </div>
        </div>

        {stream.retriesExhausted ? (
          <Banner
            variant="warning"
            codigo="ERR_SSE_DESCONECTADO"
            mensaje="Se alcanzó el límite de 5 reintentos para cuotas en vivo."
            accion="Reconecta manualmente para reanudar las actualizaciones."
            onRetry={stream.reconnect}
            retryLabel="Reconectar"
          />
        ) : null}

        {showSkeleton ? (
          <Card padding="none">
            <Skeleton rows={6} label="Cargando análisis completo del partido..." />
          </Card>
        ) : detailQuery.error && !card ? (
          <Banner
            variant="danger"
            codigo={toApiClientError(detailQuery.error).codigo}
            mensaje={toApiClientError(detailQuery.error).mensaje}
            accion={toApiClientError(detailQuery.error).accion}
            onRetry={() => void detailQuery.refetch()}
          />
        ) : card ? (
          <>
            <MatchHero
              card={card}
              historialLocal={detailQuery.data?.historial_local}
              historialVisitante={detailQuery.data?.historial_visitante}
              pickDuro={pickDuro}
              evitar={consensus.evitar}
              motivoEvitar={consensus.motivoEvitar}
              isPickInSlip={Boolean(
                pickDuro?.disponible &&
                  pickDuro.mercado &&
                  pickDuro.seleccion &&
                  isLegSelected(pickDuro.mercado, pickDuro.seleccion),
              )}
              onTogglePickDuro={() => {
                if (
                  pickDuro?.disponible &&
                  pickDuro.mercado &&
                  pickDuro.seleccion &&
                  typeof pickDuro.cuota_ejecutable === "number"
                ) {
                  toggleMarketLeg(
                    pickDuro.mercado,
                    pickDuro.seleccion,
                    pickDuro.cuota_ejecutable,
                    pickDuro.probabilidad,
                  );
                }
              }}
            />

            <Card padding="none">
              <div className="card-header">
                <h2 className="card-title">
                  <IconChartLine size={16} stroke={2} aria-hidden="true" />
                  <span>Mercados y Cuotas Reales</span>
                </h2>
                <div className="sub-tab-group" role="tablist" aria-label="Filtrar mercados del partido">
                  {MATCH_SUB_TABS.map((tab) => (
                    <Button
                      key={tab.id}
                      variant={marketSubTab === tab.id ? "primary" : "ghost"}
                      size="sm"
                      role="tab"
                      aria-selected={marketSubTab === tab.id}
                      onClick={() => setMarketSubTab(tab.id)}
                    >
                      {tab.label}
                    </Button>
                  ))}
                </div>
              </div>

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Mercado</th>
                      <th scope="col">Selección</th>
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
                    {filteredMarkets.length === 0 ? (
                      <tr>
                        <td colSpan={5}>
                          <div className="empty-state">
                            <p>No hay cuotas directas disponibles en esta pestaña para este partido.</p>
                          </div>
                        </td>
                      </tr>
                    ) : (
                      filteredMarkets.map((m, idx) => {
                        const isProjection = Boolean(
                          m.proyeccion_solo_modelo ||
                            !(typeof m.cuota_ejecutable === "number" && m.cuota_ejecutable > 1.0),
                        );
                        const inSlip = !isProjection && isLegSelected(m.mercado, m.seleccion);
                        const isOfficial = Boolean(
                          !isProjection &&
                            pickDuro?.disponible &&
                            m.mercado === pickDuro.mercado &&
                            m.seleccion === pickDuro.seleccion,
                        );
                        const ev = consensusEvalMap.get(`${m.mercado}|${m.seleccion}`);
                        const isDiscarded = Boolean(ev?.veredicto_conjunto === "DESCARTADO");
                        const isApproved = Boolean(
                          !isDiscarded && (isOfficial || ev?.veredicto_conjunto === "APROBADO"),
                        );
                        const isCaution = Boolean(
                          !isDiscarded && !isApproved && ev?.veredicto_conjunto === "PRECAUCION",
                        );
                        const rowNote =
                          (isOfficial
                            ? pickDuro?.razon || ev?.nota_mercado
                            : ev?.nota_mercado || m.nota_disciplina || m.nota_mercado) || "";

                        const rowCls = isOfficial
                          ? "row-highlight-pick"
                          : isDiscarded
                            ? "row-muted"
                            : "";

                        return (
                          <tr key={`${m.mercado}-${m.seleccion}-${idx}`} className={rowCls}>
                            <td>
                              <strong>{formatMarketTag(m.mercado)}</strong>
                            </td>
                            <td>
                              <div className={isOfficial ? "pick-sel-highlight" : "pick-sel-main"}>
                                {isOfficial ? (
                                  <IconStar size={16} stroke={2} aria-hidden="true" />
                                ) : isApproved ? (
                                  <IconCheck size={16} stroke={2} aria-hidden="true" />
                                ) : isCaution ? (
                                  <IconAlertTriangle size={16} stroke={2} aria-hidden="true" />
                                ) : null}
                                <span>{formatSelectionClean(m.mercado, m.seleccion)}</span>
                              </div>
                              {rowNote ? (
                                <div
                                  className={`pick-note ${isDiscarded ? "pick-note-warn" : ""}`}
                                >
                                  {formatEs(rowNote)}
                                </div>
                              ) : null}
                            </td>
                            <td className="col-num mono">{formatPct(m.probabilidad)}</td>
                            <td className="col-num">
                              {isProjection ? (
                                <Badge variant="info">Proyección</Badge>
                              ) : (
                                <span className="odds-chip">
                                  {formatOdds(m.cuota_ejecutable)}
                                </span>
                              )}
                            </td>
                            <td>
                              {isProjection ? (
                                <span className="team-meta">Sin cuota API</span>
                              ) : (
                                <Button
                                  variant={
                                    inSlip ? "secondary" : isDiscarded ? "ghost" : "primary"
                                  }
                                  size="sm"
                                  onClick={() =>
                                    toggleMarketLeg(
                                      m.mercado,
                                      m.seleccion,
                                      m.cuota_ejecutable ?? 1.0,
                                      m.probabilidad,
                                    )
                                  }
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
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </Card>

            <div className="two-col-grid">
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconSwords size={16} stroke={2} aria-hidden="true" />
                    <span>Cara a Cara y Contexto</span>
                  </h2>
                </div>
                <div className="card-stack">
                  {h2hBzz && (h2hBzz.home_wins != null || h2hBzz.total_matches) ? (
                    <div className="wdl-stats">
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.home?.nombre || "Local"}</span>
                        <span className="wdl-stat-val text-positive">
                          {h2hBzz.home_wins ?? 0}
                        </span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">Empates</span>
                        <span className="wdl-stat-val text-accent">{h2hBzz.draws ?? 0}</span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.away?.nombre || "Visitante"}</span>
                        <span className="wdl-stat-val">{h2hBzz.away_wins ?? 0}</span>
                      </div>
                    </div>
                  ) : null}

                  {h2hRows.length > 0 ? (
                    <div>
                      {h2hRows.map((x, idx) => (
                        <div key={`h2h-${idx}`} className="h2h-row">
                          <span className="team-meta mono">{x.fecha || ""}</span>
                          <strong>
                            {x.partido ||
                              `${x.local || ""} ${x.marcador || ""} ${x.visitante || ""}`.trim()}
                          </strong>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="team-meta">Sin historial reciente cara a cara disponible.</p>
                  )}

                  {bzz.home_coach || bzz.away_coach ? (
                    <div className="meta-split">
                      <span>
                        DT Local: <strong>{bzz.home_coach || "—"}</strong>
                      </span>
                      <span>
                        DT Visita: <strong>{bzz.away_coach || "—"}</strong>
                      </span>
                    </div>
                  ) : null}
                </div>
              </Card>

              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconFileText size={16} stroke={2} aria-hidden="true" />
                    <span>Introducción y Lectura del Partido</span>
                  </h2>
                </div>
                <div className="card-stack">
                  <p className="narrative-text">
                    {ap.conclusion || pf.lectura_tactica || "Sin narrativa previa."}
                  </p>
                  {ap.claves_partido && ap.claves_partido.length > 0 ? (
                    <ul className="bullets-list">
                      {ap.claves_partido.map((clave, idx) => (
                        <li key={`clave-${idx}`}>{clave}</li>
                      ))}
                    </ul>
                  ) : null}
                  <div className="filter-bar">
                    <Badge variant="info">{pf.ritmo_clasificacion || "Ritmo medio"}</Badge>
                    <Badge variant="neutral">
                      Goles esp. totales: {Number(pf.goles_esperados_totales ?? 0).toFixed(2)}
                    </Badge>
                    {pf.contexto_fatiga ? (
                      <Badge variant="neutral">{pf.contexto_fatiga}</Badge>
                    ) : null}
                  </div>
                </div>
              </Card>
            </div>

            {typeof ctxAmp.corners_total === "number" && ctxAmp.corners_total > 0 ? (
              <div className="two-col-grid">
                <Card padding="none">
                  <div className="card-header">
                    <h2 className="card-title">
                      <IconFlag size={16} stroke={2} aria-hidden="true" />
                      <span>Proyección de Córners</span>
                    </h2>
                    <Badge variant="info">{ctxAmp.corners_total.toFixed(1)} esp.</Badge>
                  </div>
                  <div className="card-stack">
                    <div className="wdl-stats">
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.home?.nombre || "Local"}</span>
                        <span className="wdl-stat-val text-positive">
                          {Number(ctxAmp.corners_local ?? 0).toFixed(1)}
                        </span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">Total esp.</span>
                        <span className="wdl-stat-val">{ctxAmp.corners_total.toFixed(1)}</span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.away?.nombre || "Visitante"}</span>
                        <span className="wdl-stat-val text-accent">
                          {Number(ctxAmp.corners_visita ?? 0).toFixed(1)}
                        </span>
                      </div>
                    </div>
                    <div className="meta-split mono">
                      <span>
                        +8.5: <strong>{formatPct(ctxAmp.p_corners_o85)}</strong>
                      </span>
                      <span>
                        +9.5: <strong>{formatPct(ctxAmp.p_corners_o95)}</strong>
                      </span>
                      <span>
                        +10.5: <strong>{formatPct(ctxAmp.p_corners_o105)}</strong>
                      </span>
                    </div>
                  </div>
                </Card>

                <Card padding="none">
                  <div className="card-header">
                    <h2 className="card-title">
                      <IconCards size={16} stroke={2} aria-hidden="true" />
                      <span>Disciplina, Tarjetas y Árbitro</span>
                    </h2>
                    <Badge variant="warning">
                      {Number(ctxAmp.tarjetas_esperadas ?? 0).toFixed(1)} tarj. esp.
                    </Badge>
                  </div>
                  <div className="card-stack">
                    <div className="wdl-stats">
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.home?.nombre || "Local"}</span>
                        <span className="wdl-stat-val text-accent">
                          {Number(ctxAmp.tarjetas_local ?? 0).toFixed(1)}
                        </span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">Total esp.</span>
                        <span className="wdl-stat-val">
                          {Number(ctxAmp.tarjetas_esperadas ?? 0).toFixed(1)}
                        </span>
                      </div>
                      <div className="wdl-stat-box">
                        <span className="team-meta">{card.away?.nombre || "Visitante"}</span>
                        <span className="wdl-stat-val text-accent">
                          {Number(ctxAmp.tarjetas_visita ?? 0).toFixed(1)}
                        </span>
                      </div>
                    </div>

                    {ctxAmp.home_discipline || ctxAmp.away_discipline ? (
                      <div className="meta-split">
                        <span>
                          Media local:{" "}
                          <strong className="mono">
                            {ctxAmp.home_discipline?.tarjetas_pp ?? "—"} tarj/p
                          </strong>
                        </span>
                        <span>
                          Media visita:{" "}
                          <strong className="mono">
                            {ctxAmp.away_discipline?.tarjetas_pp ?? "—"} tarj/p
                          </strong>
                        </span>
                      </div>
                    ) : null}

                    {referee?.nombre ? (
                      <div className="meta-inline team-meta">
                        <IconUser size={16} stroke={1.5} aria-hidden="true" />
                        <strong className="team-name">{referee.nombre}</strong>
                        <span>
                          ({referee.pais || "Internacional"}) ·{" "}
                          {Number(referee.amarillas_pp ?? 0).toFixed(2)} am/p ·{" "}
                          {Number(referee.rojas_pp ?? 0).toFixed(2)} rj/p
                        </span>
                      </div>
                    ) : (
                      <p className="team-meta">
                        Árbitro por confirmar · Proyección combinada de clubes y liga.
                      </p>
                    )}

                    <div className="meta-split mono">
                      <span>
                        +3.5: <strong>{formatPct(ctxAmp.p_tarjetas_o35)}</strong>
                      </span>
                      <span>
                        +4.5: <strong>{formatPct(ctxAmp.p_tarjetas_o45)}</strong>
                      </span>
                      <span>
                        +5.5: <strong>{formatPct(ctxAmp.p_tarjetas_o55)}</strong>
                      </span>
                      <span>
                        Roja:{" "}
                        <strong className="text-negative">{formatPct(ctxAmp.p_roja_si)}</strong>
                      </span>
                    </div>
                  </div>
                </Card>
              </div>
            ) : null}

            {detailQuery.isLoading ? (
              <Card padding="none">
                <Skeleton rows={4} label="Cargando últimos 6 partidos y clasificación..." />
              </Card>
            ) : detailQuery.data ? (
              <>
                <div className="two-col-grid">
                  <RecentMatchesCard
                    title="ÚLTIMOS 6 PARTIDOS"
                    teamName={card.home?.nombre || "Local"}
                    teamLogo={card.home?.logo}
                    items={detailQuery.data.historial_local?.todos}
                    resumen={detailQuery.data.historial_local?.resumen_todos}
                  />
                  <RecentMatchesCard
                    title="ÚLTIMOS 6 PARTIDOS"
                    teamName={card.away?.nombre || "Visitante"}
                    teamLogo={card.away?.logo}
                    items={detailQuery.data.historial_visitante?.todos}
                    resumen={detailQuery.data.historial_visitante?.resumen_todos}
                  />
                </div>

                <div className="two-col-grid">
                  <RecentMatchesCard
                    title="PARTIDOS EN CASA"
                    teamName={card.home?.nombre || "Local"}
                    teamLogo={card.home?.logo}
                    items={detailQuery.data.historial_local?.en_casa}
                    resumen={detailQuery.data.historial_local?.resumen_casa}
                  />
                  <RecentMatchesCard
                    title="PARTIDOS FUERA"
                    teamName={card.away?.nombre || "Visitante"}
                    teamLogo={card.away?.logo}
                    items={detailQuery.data.historial_visitante?.fuera}
                    resumen={detailQuery.data.historial_visitante?.resumen_fuera}
                  />
                </div>
              </>
            ) : null}

            {standings.length > 0 ? (
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconTrophy size={16} stroke={2} aria-hidden="true" />
                    <span>
                      Clasificación —{" "}
                      {detailQuery.data?.clasificacion?.liga_nombre ||
                        card.liga_nombre ||
                        lgMeta?.nombre}
                    </span>
                  </h2>
                  <span className="team-meta">Equipos del partido resaltados</span>
                </div>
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
                        <th scope="col" className="col-num col-hide-xs">
                          G
                        </th>
                        <th scope="col" className="col-num col-hide-xs">
                          E
                        </th>
                        <th scope="col" className="col-num col-hide-xs">
                          P
                        </th>
                        <th scope="col" className="col-num col-hide-sm">
                          GF
                        </th>
                        <th scope="col" className="col-num col-hide-sm">
                          GC
                        </th>
                        <th scope="col" className="col-num">
                          +/-
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {standings.map((row) => {
                        const isMatchTeam =
                          (homeId && String(row.team_id ?? "") === homeId) ||
                          (awayId && String(row.team_id ?? "") === awayId);
                        const posCls =
                          row.pos <= 4
                            ? "pos-badge pos-badge-top4"
                            : row.pos <= 8
                              ? "pos-badge pos-badge-eur"
                              : "pos-badge";
                        const dgCls =
                          row.dg > 0
                            ? "col-num mono text-positive"
                            : row.dg < 0
                              ? "col-num mono text-negative"
                              : "col-num mono team-meta";
                        return (
                          <tr
                            key={`${row.pos}-${row.equipo}`}
                            className={isMatchTeam ? "hl-team" : undefined}
                          >
                            <td>
                              <span className={posCls}>{row.pos}</span>
                            </td>
                            <td>
                              <span className="standing-team-cell">
                                {row.logo ? (
                                  <img
                                    src={row.logo}
                                    alt=""
                                    width={24}
                                    height={24}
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
                            <td className="col-num mono col-hide-xs">{row.g}</td>
                            <td className="col-num mono col-hide-xs">{row.e}</td>
                            <td className="col-num mono col-hide-xs">{row.p}</td>
                            <td className="col-num mono col-hide-sm">{row.gf}</td>
                            <td className="col-num mono col-hide-sm">{row.gc}</td>
                            <td className={dgCls}>
                              {row.dg > 0 ? `+${row.dg}` : String(row.dg)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </Card>
            ) : null}
          </>
        ) : null}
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

export default MatchDetailPage;
