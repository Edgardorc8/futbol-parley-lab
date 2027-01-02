import {
  IconAlertTriangle,
  IconBallFootball,
  IconCalendar,
  IconCards,
  IconCheck,
  IconFlag,
  IconPlus,
  IconStar,
} from "@tabler/icons-react";
import { useMemo } from "react";
import type { ApiClientError } from "../../api/errors";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { TicketLeg } from "../../types/api";
import type {
  CentroMatchCard,
  CentroPronosticosResponse,
  LeagueMeta,
  MarketTabId,
} from "../../types/centro";
import { resolveCardConsensus, type ConsensusMatchInfo } from "../../utils/centroHelpers";
import { formatEs, formatOdds, formatPct } from "../../utils/format";

export interface MatchesTableProps {
  cards: CentroMatchCard[];
  centro?: CentroPronosticosResponse;
  marketTab: MarketTabId;
  onChangeMarketTab: (tab: MarketTabId) => void;
  getLeagueMeta: (slug: string) => LeagueMeta;
  isLoading?: boolean;
  error?: ApiClientError | null;
  onRetry?: () => void;
  onOpenMatch: (gameId: string) => void;
  onToggleLeg: (leg: TicketLeg) => void;
  hasLeg: (leg: Pick<TicketLeg, "partido" | "mercado" | "seleccion">) => boolean;
  selectedDate: string;
  emptyMessage?: string;
}

interface MarketCellInfo {
  probs: { label: string; isHigh: boolean }[];
  predLabel: string;
  predMid: boolean;
  odds: number | null;
  probReal: number | null;
  mktKey: string;
  selKey: string;
  isCardProjection: boolean;
}

const MARKET_TABS: { id: MarketTabId; label: string; icon?: "flag" | "cards" | "star" }[] = [
  { id: "1x2", label: "1X2 (Ganador)" },
  { id: "ou25", label: "Menos/Más de 2.5" },
  { id: "btts", label: "Ambos equipos anotan" },
  { id: "dc", label: "Doble oportunidad" },
  { id: "dnb", label: "Sin Empate" },
  { id: "corners", label: "Córners 9.5", icon: "flag" },
  { id: "tarjetas", label: "Tarjetas 4.5", icon: "cards" },
  { id: "best", label: "Mejor Pick", icon: "star" },
];

function shortPickLabel(mercado: string, seleccion: string): string {
  const u = mercado.toUpperCase();
  const su = seleccion.toUpperCase();
  if (u === "1X2") return "1X2";
  if (u === "DOBLE OPORTUNIDAD") {
    return su.includes("1X") ? "1X" : su.includes("X2") ? "X2" : "12";
  }
  if (u === "APUESTA SIN EMPATE") return "Sin Empate";
  if (u.startsWith("TOTAL OVER ")) return `Más ${u.replace("TOTAL OVER ", "").trim()}`;
  if (u.startsWith("TOTAL UNDER ")) return `Menos ${u.replace("TOTAL UNDER ", "").trim()}`;
  if (u.includes("AMBOS MARCAN")) return su.includes("NO") ? "Ambos No" : "Ambos Sí";
  if (u.includes("CÓRNERS") || u.includes("CORNERS")) return "Córners";
  if (u.includes("TARJETA") || u.includes("ROJA")) return "Tarjetas";
  if (u.includes("HÁNDICAP") || u.includes("HANDICAP")) return "Hándicap";
  return formatEs(mercado).slice(0, 11);
}

function buildMarketCell(
  card: CentroMatchCard,
  tab: MarketTabId,
  consensus: ConsensusMatchInfo,
): MarketCellInfo {
  const rt = card.resumen_tabla ?? {};
  const cuo = rt.cuotas ?? {};
  const mkts = card.mercados ?? [];
  const homeName = card.home?.nombre || "Local";
  const awayName = card.away?.nombre || "Visitante";

  if (tab === "1x2") {
    const p1 = rt.p1 ?? 0;
    const px = rt.px ?? 0;
    const p2 = rt.p2 ?? 0;
    const pred = (rt.pred_1x2 as "1" | "X" | "2" | undefined) ?? "1";
    const selNom = pred === "1" ? homeName : pred === "2" ? awayName : "Empate";
    const mObj =
      mkts.find((m) => m.mercado === "1X2" && m.seleccion === selNom) ??
      mkts.find((m) => m.mercado === "1X2");
    const hi = Math.max(p1, px, p2);
    return {
      probs: [
        { label: String(p1), isHigh: p1 === hi },
        { label: String(px), isHigh: px === hi },
        { label: String(p2), isHigh: p2 === hi },
      ],
      predLabel: pred,
      predMid: hi < 55,
      odds: cuo[pred] ?? mObj?.cuota_ejecutable ?? null,
      probReal: hi / 100,
      mktKey: "1X2",
      selKey: selNom,
      isCardProjection: false,
    };
  }

  if (tab === "ou25") {
    const po = rt.p_o25 ?? 50;
    const pu = rt.p_u25 ?? 50;
    const isOver = po >= pu;
    const mktKey = isOver ? "Total OVER 2.5" : "Total UNDER 2.5";
    const selKey = isOver ? "Over 2.5 Goles" : "Under 2.5 Goles";
    const mObj = mkts.find((m) => m.mercado === mktKey);
    return {
      probs: [
        { label: `${pu}%`, isHigh: !isOver },
        { label: `${po}%`, isHigh: isOver },
      ],
      predLabel: isOver ? "Más" : "Menos",
      predMid: Math.max(po, pu) < 58,
      odds: (isOver ? cuo.over25 : cuo.under25) ?? mObj?.cuota_ejecutable ?? null,
      probReal: Math.max(po, pu) / 100,
      mktKey,
      selKey,
      isCardProjection: false,
    };
  }

  if (tab === "btts") {
    const psi = rt.p_btts_si ?? 50;
    const pno = rt.p_btts_no ?? 50;
    const isYes = psi >= pno;
    const selKey = isYes ? "Ambos Marcan — SÍ" : "Ambos Marcan — NO";
    const mObj =
      mkts.find((m) => m.mercado === "Ambos Marcan" && m.seleccion === selKey) ??
      mkts.find((m) => m.mercado === "Ambos Marcan");
    return {
      probs: [
        { label: `${psi}%`, isHigh: isYes },
        { label: `${pno}%`, isHigh: !isYes },
      ],
      predLabel: isYes ? "SÍ" : "NO",
      predMid: Math.max(psi, pno) < 58,
      odds: (isYes ? cuo.btts_si : cuo.btts_no) ?? mObj?.cuota_ejecutable ?? null,
      probReal: Math.max(psi, pno) / 100,
      mktKey: "Ambos Marcan",
      selKey,
      isCardProjection: false,
    };
  }

  if (tab === "dc") {
    const p1x = rt.p_1x ?? 50;
    const px2 = rt.p_x2 ?? 50;
    const is1x = p1x >= px2;
    const selFallback = is1x ? `${homeName} o Empate (1X)` : `${awayName} o Empate (X2)`;
    const mObj = mkts.find(
      (m) =>
        m.mercado === "Doble Oportunidad" &&
        (is1x ? m.seleccion.includes("1X") : m.seleccion.includes("X2")),
    );
    return {
      probs: [
        { label: `${p1x}%`, isHigh: is1x },
        { label: `${px2}%`, isHigh: !is1x },
      ],
      predLabel: is1x ? "1X" : "X2",
      predMid: Math.max(p1x, px2) < 70,
      odds: (is1x ? cuo.dc_1x : cuo.dc_x2) ?? mObj?.cuota_ejecutable ?? null,
      probReal: Math.max(p1x, px2) / 100,
      mktKey: "Doble Oportunidad",
      selKey: mObj?.seleccion || selFallback,
      isCardProjection: false,
    };
  }

  if (tab === "dnb") {
    const ph = rt.p_dnb_h ?? 50;
    const pa = 100 - ph;
    const isHome = ph >= pa;
    const selFallback = isHome ? `${homeName} (Sin Empate)` : `${awayName} (Sin Empate)`;
    const mObj = mkts.find(
      (m) => m.mercado === "Apuesta Sin Empate" && m.seleccion === selFallback,
    );
    return {
      probs: [
        { label: `${ph}%`, isHigh: isHome },
        { label: `${pa}%`, isHigh: !isHome },
      ],
      predLabel: isHome ? "1 SE" : "2 SE",
      predMid: Math.max(ph, pa) < 60,
      odds: (isHome ? cuo.dnb_local : cuo.dnb_visita) ?? mObj?.cuota_ejecutable ?? null,
      probReal: Math.max(ph, pa) / 100,
      mktKey: "Apuesta Sin Empate",
      selKey: mObj?.seleccion || selFallback,
      isCardProjection: false,
    };
  }

  if (tab === "corners") {
    const po = rt.p_corners_o95 ?? 50;
    const pu = rt.p_corners_u95 ?? 50;
    const isOver = po >= pu;
    const mktKey = isOver ? "Córners OVER 9.5" : "Córners UNDER 9.5";
    const selKey = isOver ? "Más de 9.5 Córners" : "Menos de 9.5 Córners";
    const mObj = mkts.find((m) => m.mercado === mktKey);
    return {
      probs: [
        { label: `${pu}%`, isHigh: !isOver },
        { label: `${po}%`, isHigh: isOver },
      ],
      predLabel: isOver ? "+9.5" : "-9.5",
      predMid: Math.max(po, pu) < 58,
      odds: (isOver ? cuo.corners_o95 : cuo.corners_u95) ?? mObj?.cuota_ejecutable ?? null,
      probReal: Math.max(po, pu) / 100,
      mktKey,
      selKey,
      isCardProjection: false,
    };
  }

  if (tab === "tarjetas") {
    const po = rt.p_tarjetas_o45 ?? 50;
    const pu = rt.p_tarjetas_u45 ?? 50;
    const isOver = po >= pu;
    const mktKey = isOver ? "Tarjetas OVER 4.5" : "Tarjetas UNDER 4.5";
    const selKey = isOver ? "Más de 4.5 Tarjetas" : "Menos de 4.5 Tarjetas";
    const mObj = mkts.find((m) => m.mercado === mktKey);
    const odds = (isOver ? cuo.tarjetas_o45 : cuo.tarjetas_u45) ?? mObj?.cuota_ejecutable ?? null;
    return {
      probs: [
        { label: `${pu}%`, isHigh: !isOver },
        { label: `${po}%`, isHigh: isOver },
      ],
      predLabel: isOver ? "+4.5" : "-4.5",
      predMid: Math.max(po, pu) < 58,
      odds,
      probReal: Math.max(po, pu) / 100,
      mktKey,
      selKey,
      isCardProjection: !(odds != null && odds > 1.0),
    };
  }

  // Mejor Pick: 100% concordante con el veredicto conjunto (modelo + consenso verificado)
  if (consensus.evitar) {
    return {
      probs: [{ label: "—", isHigh: false }],
      predLabel: "Evitar",
      predMid: true,
      odds: null,
      probReal: null,
      mktKey: "",
      selKey: "",
      isCardProjection: false,
    };
  }
  const pk = consensus.pickOficial
    ? { ...consensus.pickOficial, disponible: true }
    : card.pick_duro;
  return {
    probs: [{ label: pk?.disponible ? formatPct(pk.probabilidad) : "—", isHigh: true }],
    predLabel:
      pk?.disponible && pk.mercado && pk.seleccion
        ? shortPickLabel(pk.mercado, pk.seleccion)
        : "—",
    predMid: !(consensus.pickOficial || pk?.es_valor_positivo),
    odds: pk?.cuota_ejecutable ?? null,
    probReal: pk?.probabilidad ?? null,
    mktKey: pk?.mercado || "",
    selKey: pk?.seleccion || "",
    isCardProjection: false,
  };
}

function probHeaderLabel(tab: MarketTabId): string {
  switch (tab) {
    case "1x2":
      return "Prob. % (1 X 2)";
    case "ou25":
      return "Prob. % (-2.5 / +2.5)";
    case "btts":
      return "Prob. % (Sí / No)";
    case "dc":
      return "Prob. % (1X / X2)";
    case "dnb":
      return "Prob. % (1 / 2)";
    case "corners":
      return "Prob. % (-9.5 / +9.5)";
    case "tarjetas":
      return "Prob. % (-4.5 / +4.5)";
    default:
      return "Prob. Pick";
  }
}

export function MatchesTable({
  cards,
  centro,
  marketTab,
  onChangeMarketTab,
  getLeagueMeta,
  isLoading = false,
  error = null,
  onRetry,
  onOpenMatch,
  onToggleLeg,
  hasLeg,
  selectedDate,
  emptyMessage = "No hay partidos programados para esta fecha.",
}: MatchesTableProps) {
  const showSkeleton = useMinimumSkeleton(isLoading, 200);

  const { grouped, hiddenWithoutOdds } = useMemo(() => {
    type Entry = { card: CentroMatchCard; cell: MarketCellInfo; consensus: ConsensusMatchInfo };
    const visible: Entry[] = [];
    let hidden = 0;

    for (const card of cards) {
      const consensus = resolveCardConsensus(centro, card);
      const cell = buildMarketCell(card, marketTab, consensus);
      const hasOdds = cell.odds !== null && cell.odds > 1.0;
      const isCardProj =
        marketTab === "tarjetas" && Number(card.resumen_tabla?.tarjetas_esperadas || 0) > 0;
      const isBestTrap = marketTab === "best" && consensus.evitar;
      if (hasOdds || card.completado || isCardProj || isBestTrap) {
        visible.push({ card, cell, consensus });
      } else {
        hidden += 1;
      }
    }

    const byLeague = new Map<string, Entry[]>();
    for (const entry of visible) {
      const arr = byLeague.get(entry.card.liga);
      if (arr) {
        arr.push(entry);
      } else {
        byLeague.set(entry.card.liga, [entry]);
      }
    }

    return { grouped: [...byLeague.entries()], hiddenWithoutOdds: hidden };
  }, [cards, centro, marketTab]);

  return (
    <div className="dashboard-primary">
      <div className="mkt-bar" role="tablist" aria-label="Mercados de predicción">
        {MARKET_TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={marketTab === tab.id}
            className={`mkt-tab ${marketTab === tab.id ? "is-active" : ""}`}
            onClick={() => onChangeMarketTab(tab.id)}
          >
            {tab.icon === "flag" ? <IconFlag size={16} stroke={2} aria-hidden="true" /> : null}
            {tab.icon === "cards" ? <IconCards size={16} stroke={2} aria-hidden="true" /> : null}
            {tab.icon === "star" ? <IconStar size={16} stroke={2} aria-hidden="true" /> : null}
            <span>{tab.label}</span>
          </button>
        ))}
      </div>

      {showSkeleton && cards.length === 0 ? (
        <Card padding="none">
          <Skeleton rows={7} label="Cargando partidos de la jornada..." />
        </Card>
      ) : error ? (
        <Banner
          variant="danger"
          codigo={error.codigo}
          mensaje={error.mensaje}
          accion={error.accion}
          onRetry={onRetry}
        />
      ) : grouped.length === 0 ? (
        <Card padding="none">
          <div className="empty-state">
            <IconCalendar size={24} stroke={1.5} aria-hidden="true" />
            <p>{emptyMessage}</p>
          </div>
        </Card>
      ) : (
        <Card padding="none">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Equipo local / visitante</th>
                  <th scope="col" className="col-num">
                    {probHeaderLabel(marketTab)}
                  </th>
                  <th scope="col">Pred.</th>
                  <th scope="col" className="col-num col-hide-sm">
                    Marcador Pred.
                  </th>
                  <th scope="col" className="col-num col-hide-sm">
                    {marketTab === "tarjetas"
                      ? "Prom. Tarj."
                      : marketTab === "corners"
                        ? "Prom. Córn."
                        : "Prom. Goles"}
                  </th>
                  <th scope="col" className="col-num">
                    Cuota
                  </th>
                  <th scope="col" className="col-hide-sm">
                    Hora / Marcador
                  </th>
                  <th scope="col">Boleta</th>
                </tr>
              </thead>
              <tbody>
                {grouped.map(([slug, items]) => {
                  const meta = getLeagueMeta(slug);
                  return [
                    <tr key={`lg-${slug}`} className="lg-divider">
                      <td colSpan={8}>
                        <span className="lg-divider-inner">
                          {meta.logo ? (
                            <span className="lg-badge">
                              <img
                                src={meta.logo}
                                alt=""
                                loading="lazy"
                                decoding="async"
                                width={22}
                                height={22}
                              />
                            </span>
                          ) : (
                            <IconBallFootball size={16} stroke={2} aria-hidden="true" />
                          )}
                          <span>{meta.nombre}</span>
                          <span className="team-meta">
                            {items.length} partido{items.length === 1 ? "" : "s"}
                          </span>
                        </span>
                      </td>
                    </tr>,
                    ...items.map(({ card, cell, consensus }) => {
                      const rt = card.resumen_tabla ?? {};
                      const promVal =
                        marketTab === "tarjetas"
                          ? Number(rt.tarjetas_esperadas || 0)
                          : marketTab === "corners"
                            ? Number(rt.corners_total || 0)
                            : Number(rt.xg_total || 0);
                      const matchTitle =
                        card.home?.nombre && card.away?.nombre
                          ? `${card.home.nombre} vs ${card.away.nombre}`
                          : card.partido;
                      const legCandidate: TicketLeg = {
                        partido: matchTitle,
                        mercado: cell.mktKey,
                        seleccion: formatEs(cell.selKey),
                        cuota: cell.odds ?? 1.0,
                        fecha: card.fecha || selectedDate,
                        game_id: card.game_id,
                        prob_real: cell.probReal,
                      };
                      const inSlip =
                        Boolean(cell.mktKey) &&
                        !card.completado &&
                        hasLeg({
                          partido: legCandidate.partido,
                          mercado: legCandidate.mercado,
                          seleccion: legCandidate.seleccion,
                        });
                      const pl = card.completado ? card.pick_liquidado : null;
                      const isTrap = !card.completado && consensus.evitar;
                      const cellEval = consensus.mercados.find(
                        (em) => em.mercado === cell.mktKey && em.seleccion === cell.selKey,
                      );
                      const isCellDiscarded = Boolean(
                        !card.completado &&
                          (marketTab === "best"
                            ? isTrap
                            : cellEval
                              ? cellEval.veredicto_conjunto === "DESCARTADO"
                              : isTrap),
                      );
                      const blockAction = marketTab === "best" ? isTrap : isCellDiscarded;
                      const blockReason =
                        (marketTab !== "best" ? cellEval?.nota_mercado : undefined) ||
                        consensus.motivoEvitar ||
                        undefined;
                      const hintPick = consensus.pickOficial
                        ? consensus.pickOficial
                        : card.pick_duro?.disponible
                          ? card.pick_duro
                          : null;

                      return (
                        <tr
                          key={card.game_id}
                          className={`row-clickable ${isCellDiscarded ? "row-muted" : ""}`}
                        >
                          <td>
                            <div className="match-teams-cell">
                              <div className="match-lg-col">
                                {meta.logo ? (
                                  <span className="lg-badge">
                                    <img
                                      src={meta.logo}
                                      alt=""
                                      loading="lazy"
                                      decoding="async"
                                      width={22}
                                      height={22}
                                    />
                                  </span>
                                ) : (
                                  <IconBallFootball size={16} stroke={2} aria-hidden="true" />
                                )}
                                <span className="match-lg-code">{meta.code}</span>
                              </div>

                              <div className="match-names-col">
                                <button
                                  type="button"
                                  className="team-row-btn"
                                  onClick={() => onOpenMatch(card.game_id)}
                                >
                                  <span className="team-line">
                                    {card.home?.logo ? (
                                      <img
                                        className="team-crest"
                                        src={card.home.logo}
                                        alt=""
                                        loading="lazy"
                                        decoding="async"
                                        width={24}
                                        height={24}
                                      />
                                    ) : null}
                                    <span>{card.home?.nombre || card.partido}</span>
                                  </span>
                                  <span className="team-line">
                                    {card.away?.logo ? (
                                      <img
                                        className="team-crest"
                                        src={card.away.logo}
                                        alt=""
                                        loading="lazy"
                                        decoding="async"
                                        width={24}
                                        height={24}
                                      />
                                    ) : null}
                                    <span>{card.away?.nombre || ""}</span>
                                  </span>
                                </button>
                                <span className="match-hint">
                                  {card.hora || ""}
                                  {pl?.seleccion ? (
                                    <>
                                      {" · "}
                                      <span
                                        className={
                                          pl.resultado === "GANADA"
                                            ? "match-hint-ok"
                                            : pl.resultado === "PERDIDA"
                                              ? "match-hint-bad"
                                              : "match-hint-muted"
                                        }
                                      >
                                        {formatEs(pl.seleccion)}
                                      </span>
                                    </>
                                  ) : isTrap ? (
                                    <>
                                      {" · "}
                                      <span className="match-hint-warn" title={consensus.motivoEvitar || undefined}>
                                        <IconAlertTriangle size={16} stroke={2} aria-hidden="true" />
                                        <span>Evitar hoy</span>
                                      </span>
                                    </>
                                  ) : hintPick?.seleccion ? (
                                    <>
                                      {" · "}
                                      <span className="match-hint-ok">
                                        {formatEs(hintPick.seleccion)}
                                      </span>
                                    </>
                                  ) : null}
                                </span>
                              </div>
                            </div>
                          </td>

                          <td className="col-num">
                            <span className="probs-trio">
                              {cell.probs.map((p, idx) => (
                                <span key={idx} className={p.isHigh ? "is-hi" : ""}>
                                  {p.label}
                                </span>
                              ))}
                            </span>
                          </td>

                          <td>
                            <span
                              className={`pred-pill ${cell.predMid || isCellDiscarded ? "is-mid" : ""}`}
                              title={blockReason}
                            >
                              {cell.predLabel}
                            </span>
                          </td>

                          <td className="col-num col-hide-sm">{rt.marcador_pred || "—"}</td>

                          <td className="col-num col-hide-sm">
                            <span className={promVal >= 2.4 ? "text-positive" : "text-muted"}>
                              {promVal > 0 ? promVal.toFixed(2) : "—"}
                            </span>
                          </td>

                          <td className="col-num">
                            {cell.odds ? (
                              <span className="odds-chip">{formatOdds(cell.odds)}</span>
                            ) : isTrap ? (
                              <span className="team-meta">—</span>
                            ) : (
                              <Badge variant="info">Proy.</Badge>
                            )}
                          </td>

                          <td className="col-hide-sm">
                            {card.completado && card.marcador_home != null ? (
                              <span className="ft-score-box">
                                FIN {card.marcador_home} - {card.marcador_away}
                              </span>
                            ) : (
                              <span className="team-meta mono">{card.hora || "—"}</span>
                            )}
                          </td>

                          <td>
                            {card.completado ? (
                              pl?.resultado === "GANADA" ? (
                                <Badge variant="success">OK</Badge>
                              ) : pl?.resultado === "PERDIDA" ? (
                                <Badge variant="danger">NO</Badge>
                              ) : (
                                <span className="team-meta">FIN</span>
                              )
                            ) : blockAction ? (
                              <span title={blockReason}>
                                <Badge variant="warning">
                                  <IconAlertTriangle size={16} stroke={2} aria-hidden="true" />
                                  <span>Evitar</span>
                                </Badge>
                              </span>
                            ) : cell.isCardProjection || !cell.mktKey ? (
                              <Badge variant="info">Proy.</Badge>
                            ) : (
                              <Button
                                variant={inSlip ? "primary" : "secondary"}
                                size="sm"
                                aria-label={
                                  inSlip
                                    ? `Quitar ${legCandidate.seleccion} de la boleta`
                                    : `Agregar ${legCandidate.seleccion} a la boleta`
                                }
                                onClick={() => onToggleLeg(legCandidate)}
                              >
                                {inSlip ? (
                                  <IconCheck size={16} stroke={2} aria-hidden="true" />
                                ) : (
                                  <IconPlus size={16} stroke={2} aria-hidden="true" />
                                )}
                              </Button>
                            )}
                          </td>
                        </tr>
                      );
                    }),
                  ];
                })}
              </tbody>
            </table>
          </div>
          {hiddenWithoutOdds > 0 ? (
            <div className="card-header">
              <span className="team-meta">
                Se omitieron {hiddenWithoutOdds} partido(s) sin cuota directa publicada todavía para este mercado.
              </span>
            </div>
          ) : null}
        </Card>
      )}
    </div>
  );
}
