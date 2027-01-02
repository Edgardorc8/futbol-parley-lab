import {
  IconAlertTriangle,
  IconBallFootball,
  IconCheck,
  IconClock,
  IconCpu,
  IconPlus,
  IconRobot,
  IconStar,
  IconTicket,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import type { TicketLeg } from "../../types/api";
import type {
  AgenteCachePayload,
  AgenteJobResponse,
  AgentePicksStartResponse,
  AgenteProgresoResponse,
  CentroCombinada,
  CentroPickDestacado,
} from "../../types/centro";
import { resolveMatchTitle, resolveUnifiedSource } from "../../utils/centroHelpers";
import {
  formatEs,
  formatMarketTag,
  formatOdds,
  formatPct,
  formatSelectionClean,
} from "../../utils/format";
import { CalendarCard } from "../navigation/CalendarCard";
import { LeaguePicker } from "../navigation/LeaguePicker";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";

type AnalystProfileId =
  | "seguro"
  | "equilibrado"
  | "valor"
  | "1x2"
  | "goles"
  | "corners"
  | "tarjetas";

type AnalystMarketTabId =
  | "RESUMEN"
  | "1X2"
  | "OU25"
  | "GOLES"
  | "BTTS"
  | "DO_SE"
  | "HANDICAP"
  | "CORNERS"
  | "TARJETAS";

const PROFILES: { id: AnalystProfileId; label: string }[] = [
  { id: "seguro", label: "Máxima Seguridad" },
  { id: "equilibrado", label: "Equilibrado" },
  { id: "valor", label: "Valor Alto" },
  { id: "1x2", label: "Ganador 1X2" },
  { id: "goles", label: "Goles" },
  { id: "corners", label: "Córners" },
  { id: "tarjetas", label: "Tarjetas" },
];

const MARKET_TABS: { id: AnalystMarketTabId; label: string }[] = [
  { id: "RESUMEN", label: "Resumen" },
  { id: "1X2", label: "1X2" },
  { id: "OU25", label: "Más/Menos 2.5" },
  { id: "GOLES", label: "Todos los Goles" },
  { id: "BTTS", label: "Ambos Anotan" },
  { id: "DO_SE", label: "Doble / Sin Empate" },
  { id: "HANDICAP", label: "Hándicap" },
  { id: "CORNERS", label: "Córners" },
  { id: "TARJETAS", label: "Tarjetas" },
];

const STEPS = [
  "1. Partidos, cuotas y bajas",
  "2. Análisis por partido y mercado",
  "3. Verificación de riesgos y trampas",
  "4. Bloque final sin contradicciones",
];

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

export function AnalystJornadaPage() {
  const navigate = useNavigate();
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
    addLeg,
    replaceLegs,
    removeLeg,
    clearLegs,
    hasLeg,
  } = useBetSlip();

  const [profile, setProfile] = useState<AnalystProfileId>("seguro");
  const [prompt, setPrompt] = useState("");
  const [marketTab, setMarketTab] = useState<AnalystMarketTabId>("RESUMEN");
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [manualResult, setManualResult] = useState<AgenteCachePayload | null>(null);
  const [runError, setRunError] = useState<ApiClientError | null>(null);

  // Al cambiar de fecha o competición, limpiar resultado manual parcial para leer el bloque unificado de BD
  useEffect(() => {
    setManualResult(null);
    setActiveJobId(null);
    setRunError(null);
  }, [selectedDate, selectedLeague]);

  const startMutation = useMutation<
    AgentePicksStartResponse,
    unknown,
    { perfil: AnalystProfileId; refrescar: boolean }
  >({
    mutationFn: ({ perfil, refrescar }) =>
      apiRequest<AgentePicksStartResponse>("/api/v1/agente/picks", {
        method: "POST",
        body: {
          fecha: selectedDate,
          perfil,
          modo: "consenso",
          instruccion: prompt.trim(),
          liga: selectedLeague,
          refrescar,
          asincrono: true,
        },
      }),
    onMutate: () => {
      setRunError(null);
    },
    onSuccess: (res) => {
      if (res.en_progreso && res.job_id) {
        setActiveJobId(res.job_id);
        return;
      }
      setActiveJobId(null);
      setManualResult(res.bloque_global?.ok ? res.bloque_global : res);
      void queryClient.invalidateQueries({ queryKey: ["centro-pronosticos", selectedDate] });
      void queryClient.invalidateQueries({ queryKey: ["match-detail"] });
    },
    onError: (err) => {
      setActiveJobId(null);
      setRunError(toApiClientError(err));
    },
  });

  // Polling con TanStack Query (AGENTS.md §17: sin setInterval manual)
  const jobQuery = useQuery<AgenteJobResponse>({
    queryKey: ["agente-job", activeJobId],
    queryFn: ({ signal }) =>
      apiRequest<AgenteJobResponse>(
        `/api/v1/agente/job/${encodeURIComponent(activeJobId ?? "")}`,
        { signal },
      ),
    enabled: Boolean(activeJobId),
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === "DONE" || st === "ERROR" ? false : 1500;
    },
    refetchIntervalInBackground: false,
  });

  const progressQuery = useQuery<AgenteProgresoResponse>({
    queryKey: ["agente-progreso", activeJobId],
    queryFn: ({ signal }) =>
      apiRequest<AgenteProgresoResponse>("/api/v1/agente/progreso", { signal }),
    enabled: Boolean(activeJobId),
    refetchInterval: 1500,
    refetchIntervalInBackground: false,
  });

  useEffect(() => {
    if (!activeJobId || !jobQuery.data) return;
    if (jobQuery.data.status === "DONE") {
      const doneRes = jobQuery.data.result ?? null;
      setManualResult(doneRes?.bloque_global?.ok ? doneRes.bloque_global : doneRes);
      setActiveJobId(null);
      void queryClient.invalidateQueries({ queryKey: ["centro-pronosticos", selectedDate] });
      void queryClient.invalidateQueries({ queryKey: ["match-detail"] });
    } else if (jobQuery.data.status === "ERROR") {
      setRunError(
        new ApiClientError({
          codigo: "ERR_ANALISTA_JOB",
          mensaje:
            jobQuery.data.error ||
            "No pudimos completar el análisis de la jornada en este momento.",
          accion: "Intenta de nuevo en unos segundos.",
          status: 502,
        }),
      );
      setActiveJobId(null);
    }
  }, [activeJobId, jobQuery.data, queryClient, selectedDate]);

  const isAnalyzing = startMutation.isPending || Boolean(activeJobId);

  const activeLeaguesToday = useMemo(() => {
    const counts = new Map<string, number>();
    for (const c of cards) {
      counts.set(c.liga, (counts.get(c.liga) ?? 0) + 1);
    }
    return leagues
      .filter((lg) => (counts.get(lg.slug) ?? 0) > 0)
      .map((lg) => ({ ...lg, count: counts.get(lg.slug) ?? 0 }));
  }, [cards, leagues]);

  const activeData = useMemo<AgenteCachePayload | null>(() => {
    if (manualResult) return manualResult;
    if (centro?.agente_cache?.ok) return centro.agente_cache;
    return null;
  }, [manualResult, centro?.agente_cache]);

  const unified = useMemo(
    () => resolveUnifiedSource(centro, selectedLeague),
    [centro, selectedLeague],
  );

  const leagueLabel =
    selectedLeague === "TODAS" ? "Jornada" : getLeagueMeta(selectedLeague).nombre;

  const cardsInLeague = useMemo(
    () =>
      selectedLeague === "TODAS" ? cards : cards.filter((c) => c.liga === selectedLeague),
    [cards, selectedLeague],
  );

  const { hasResultsForScope, leagueAlreadyAnalyzed } = useMemo(() => {
    if (!activeData?.ok) {
      return { hasResultsForScope: false, leagueAlreadyAnalyzed: false };
    }
    const playable = cardsInLeague.filter((c) => !c.completado);
    if (playable.length === 0) {
      return { hasResultsForScope: true, leagueAlreadyAnalyzed: true };
    }
    const byPart = activeData.por_partido ?? {};
    const list = activeData.picks_oficiales?.length
      ? activeData.picks_oficiales
      : (activeData.selecciones ?? []);
    const trampasSet = new Set(
      (activeData.alertas_trampa ?? []).map((t) => String(t.partido ?? "").trim().toUpperCase()),
    );
    const coveredLeagues = new Set<string>();
    for (const entry of Object.values(byPart)) {
      if (entry?.liga) coveredLeagues.add(String(entry.liga).toLowerCase());
    }
    for (const p of list) {
      if (p?.liga) coveredLeagues.add(String(p.liga).toLowerCase());
    }
    const hasAny = playable.some(
      (c) =>
        Boolean(byPart[String(c.game_id)]) ||
        coveredLeagues.has(String(c.liga).toLowerCase()) ||
        trampasSet.has(String(c.partido ?? "").trim().toUpperCase()),
    );
    if (selectedLeague === "TODAS") {
      const leaguesWithPlayable = Array.from(
        new Set(playable.map((c) => String(c.liga).toLowerCase())),
      );
      const allCovered =
        leaguesWithPlayable.length > 0 &&
        leaguesWithPlayable.every((lg) => coveredLeagues.has(lg));
      return { hasResultsForScope: hasAny, leagueAlreadyAnalyzed: allCovered };
    }
    const cardCovered = (c: (typeof playable)[number]) =>
      Boolean(byPart[String(c.game_id)]) ||
      list.some((p) => String(p.game_id) === String(c.game_id)) ||
      trampasSet.has(String(c.partido ?? "").trim().toUpperCase());
    const nCovered = playable.filter(cardCovered).length;
    return {
      hasResultsForScope: hasAny,
      leagueAlreadyAnalyzed: nCovered > 0 && nCovered >= Math.ceil(playable.length * 0.8),
    };
  }, [activeData, cardsInLeague, selectedLeague]);

  const trampas = useMemo(() => {
    const raw = activeData?.alertas_trampa ?? [];
    if (selectedLeague === "TODAS") return raw;
    return raw.filter((t) => {
      const card = cards.find(
        (c) =>
          String(c.partido || "").trim().toUpperCase() ===
          String(t.partido || "").trim().toUpperCase(),
      );
      return !card || card.liga === selectedLeague;
    });
  }, [activeData?.alertas_trampa, cards, selectedLeague]);

  const trampasSet = useMemo(
    () => new Set(trampas.map((t) => String(t.partido || "").trim().toUpperCase())),
    [trampas],
  );

  const picksSummary = useMemo(() => {
    if (!activeData?.ok || !hasResultsForScope) return [];
    const raw = activeData.picks_oficiales?.length
      ? activeData.picks_oficiales
      : (activeData.selecciones ?? []);
    const out: CentroPickDestacado[] = [];
    const seen = new Set<string>();
    for (const s of raw) {
      const pk = String(s.partido || "").trim().toUpperCase();
      if (!pk || seen.has(pk) || trampasSet.has(pk)) continue;
      if (selectedLeague !== "TODAS" && s.liga !== selectedLeague) continue;
      seen.add(pk);
      out.push(s);
    }
    return out;
  }, [activeData, hasResultsForScope, selectedLeague, trampasSet]);

  const pickEstrella = useMemo(() => {
    if (selectedLeague === "TODAS") {
      const pe = activeData?.pick_estrella;
      if (pe && !trampasSet.has(String(pe.partido || "").trim().toUpperCase())) {
        return pe;
      }
      return picksSummary[0] ?? null;
    }
    return picksSummary[0] ?? null;
  }, [activeData?.pick_estrella, picksSummary, selectedLeague, trampasSet]);

  const combinadaRec = useMemo(() => {
    if (unified.comb1?.disponible && (unified.comb1.piernas?.length ?? 0) >= 2) {
      return {
        ...unified.comb1,
        titulo: activeData?.combinada_ia?.titulo,
        razon: activeData?.combinada_ia?.razon,
      };
    }
    if (selectedLeague === "TODAS" && (activeData?.combinada_ia?.piernas?.length ?? 0) >= 2) {
      return activeData?.combinada_ia ?? null;
    }
    return null;
  }, [unified.comb1, activeData?.combinada_ia, selectedLeague]);

  const marketTabPicks = useMemo(() => {
    if (!activeData?.ok || marketTab === "RESUMEN") return [];
    return (activeData.por_mercado?.[marketTab] ?? []).filter((x) => {
      const pk = String(x.partido || "").trim().toUpperCase();
      if (!pk || trampasSet.has(pk)) return false;
      return selectedLeague === "TODAS" || x.liga === selectedLeague;
    });
  }, [activeData, marketTab, selectedLeague, trampasSet]);

  const handleAnalyzeSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isAnalyzing) return;
    // Si la liga aún tiene partidos sin analizar y no hay petición custom, usar Análisis Delta (reutiliza BD)
    const forceRefresh = Boolean(prompt.trim()) || leagueAlreadyAnalyzed;
    startMutation.mutate({ perfil: profile, refrescar: forceRefresh });
  };

  const handleSelectProfile = (nextProfile: AnalystProfileId) => {
    setProfile(nextProfile);
    if (!isAnalyzing) {
      startMutation.mutate({ perfil: nextProfile, refrescar: false });
    }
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

  const isPickInSlip = (pick: CentroPickDestacado) => {
    if (!pick.partido || !pick.mercado || !pick.seleccion) return false;
    return hasLeg({
      partido: resolveMatchTitle(pick),
      mercado: pick.mercado,
      seleccion: formatEs(pick.seleccion),
    });
  };

  const handleLoadCombinada = (comb: CentroCombinada) => {
    const newLegs: TicketLeg[] = (comb.piernas ?? []).map((pt) => ({
      partido: resolveMatchTitle(pt),
      mercado: pt.mercado,
      seleccion: formatEs(pt.seleccion),
      cuota: Number(pt.cuota_ejecutable ?? pt.cuota ?? 1.0),
      fecha: pt.fecha || selectedDate,
      game_id: pt.game_id,
      prob_real: pt.probabilidad ?? null,
    }));
    if (newLegs.length > 0) {
      replaceLegs(newLegs);
    }
  };

  const openMatchDetail = (gameId?: string | null) => {
    if (!gameId) return;
    const gid = String(gameId);
    const params = new URLSearchParams({ fecha: selectedDate });
    if (profile !== "seguro") {
      params.set("perfil", profile);
    }
    const entry = activeData?.por_partido?.[gid];
    const shouldCarryOverride =
      Boolean(entry) && (profile !== "seguro" || prompt.trim().length > 0 || Boolean(manualResult));
    const navState = shouldCarryOverride && entry
      ? {
          consensoOverride: {
            analizado: true,
            evitar: Boolean(entry.evitar),
            motivo_evitar: entry.motivo_evitar ?? "",
            pick_oficial: entry.evitar ? null : (entry.pick_oficial ?? null),
            mercados: entry.mercados ?? [],
          },
        }
      : undefined;
    navigate(`/partido/${encodeURIComponent(gid)}?${params.toString()}`, { state: navState });
  };

  const renderGroupedPickCards = (list: CentroPickDestacado[], subtitle: string) => {
    if (list.length === 0) {
      return (
        <Card padding="md">
          <p className="team-meta">
            No hay selecciones aprobadas en este filtro para {leagueLabel}.
          </p>
        </Card>
      );
    }

    const groups = new Map<string, CentroPickDestacado[]>();
    for (const item of list) {
      const slug = item.liga || "otras";
      const arr = groups.get(slug) ?? [];
      arr.push(item);
      groups.set(slug, arr);
    }

    return [...groups.entries()].map(([slug, arr]) => {
      const meta = getLeagueMeta(slug);
      return (
        <Card key={slug} padding="none">
          <div className="card-header">
            <h3 className="card-title">
              {meta.logo ? (
                <span className="lg-badge">
                  <img
                    src={meta.logo}
                    alt={meta.code}
                    width={16}
                    height={16}
                    loading="lazy"
                    decoding="async"
                  />
                </span>
              ) : (
                <IconBallFootball size={16} stroke={1.5} aria-hidden="true" />
              )}
              <span>
                {meta.nombre} · {arr.length} {arr.length === 1 ? "partido" : "partidos"}
              </span>
            </h3>
            <span className="team-meta">{subtitle}</span>
          </div>

          <div className="card-stack">
            {arr.map((m, idx) => {
              const isProj = Boolean(
                m.proyeccion_solo_modelo ||
                  !(typeof m.cuota_ejecutable === "number" && m.cuota_ejecutable > 1.0),
              );
              const inSlip = !isProj && isPickInSlip(m);
              const note = m.nota_mercado || m.nota_disciplina || m.razon || "";
              return (
                <div
                  key={`${slug}-${m.game_id ?? m.partido ?? idx}`}
                  className={`analyst-pick-card ${
                    m.es_pick_oficial ? "analyst-pick-card-official" : ""
                  }`}
                >
                  <div className="featured-row">
                    <button
                      type="button"
                      className="team-row-btn"
                      onClick={() => openMatchDetail(m.game_id)}
                    >
                      <span className="match-inline-row">
                        <strong className="team-name">{resolveMatchTitle(m)}</strong>
                        <Badge variant="info">{formatMarketTag(m.mercado)}</Badge>
                        <span className="pick-sel-highlight">
                          {m.es_pick_oficial && marketTab !== "RESUMEN" ? (
                            <IconStar size={16} stroke={2} aria-hidden="true" />
                          ) : null}
                          <span>{formatSelectionClean(m.mercado, m.seleccion)}</span>
                        </span>
                      </span>
                    </button>

                    <div className="meta-inline">
                      <span className="team-meta mono">
                        Prob.{" "}
                        <strong className="text-positive">{formatPct(m.probabilidad)}</strong>
                      </span>
                      {isProj ? (
                        <Badge variant="info">Proyección</Badge>
                      ) : (
                        <>
                          <span className="odds-chip">@{formatOdds(m.cuota_ejecutable)}</span>
                          <Button
                            variant={inSlip ? "secondary" : "primary"}
                            size="sm"
                            onClick={() => togglePick(m)}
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
                        </>
                      )}
                    </div>
                  </div>
                  {note ? <p className="prop-card-reason">{formatEs(note)}</p> : null}
                </div>
              );
            })}
          </div>
        </Card>
      );
    });
  };

  const prog = progressQuery.data;
  const progPct = Math.max(10, Math.min(96, Number(prog?.pct ?? 18)));
  const progStep = Number(prog?.paso ?? 1);
  const elapsedSec = Number(prog?.transcurrido_seg ?? 0);
  const etaSec = Number(prog?.eta_total_seg ?? 35);

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">Analista de Jornada · {leagueLabel}</h1>
            <p className="page-subtitle mono">{selectedDate}</p>
          </div>
        </div>

        <Card padding="none">
          <div className="card-header">
            <h2 className="card-title">
              <IconRobot size={16} stroke={2} aria-hidden="true" />
              <span>Analista de Jornada · {leagueLabel}</span>
            </h2>
            <Badge
              variant={isAnalyzing ? "warning" : leagueAlreadyAnalyzed ? "success" : "info"}
            >
              {isAnalyzing
                ? "Analizando..."
                : leagueAlreadyAnalyzed
                  ? activeData?.from_cache
                    ? "Listo"
                    : `Listo${activeData?.duracion_seg != null ? ` · ${activeData.duracion_seg}s` : ""}`
                  : "Listo"}
            </Badge>
          </div>

          <div className="card-stack">
            {activeLeaguesToday.length > 1 ? (
              <LeaguePicker
                leagues={activeLeaguesToday}
                cards={cards}
                selectedLeague={selectedLeague}
                onSelectLeague={setSelectedLeague}
                allowAll
                labelPrefix="Competición"
              />
            ) : null}

            <div className="sub-tab-group" role="group" aria-label="Perfil de análisis">
              {PROFILES.map((pf) => (
                <Button
                  key={pf.id}
                  variant={profile === pf.id ? "primary" : "ghost"}
                  size="sm"
                  disabled={isAnalyzing}
                  onClick={() => handleSelectProfile(pf.id)}
                >
                  {pf.label}
                </Button>
              ))}
            </div>

            <form className="analyst-prompt-row" onSubmit={handleAnalyzeSubmit}>
              <input
                type="text"
                className="input analyst-prompt-input"
                value={prompt}
                aria-label="Petición opcional para el analista"
                placeholder="Petición opcional (ej: prioriza Más de 2.5 o córners en esta liga)..."
                onChange={(e) => setPrompt(e.target.value)}
                disabled={isAnalyzing}
              />
              <Button type="submit" variant="primary" disabled={isAnalyzing}>
                <IconCpu size={16} stroke={2} aria-hidden="true" />
                <span>Analizar {leagueLabel}</span>
              </Button>
            </form>
          </div>
        </Card>

        {runError ? (
          <Banner
            variant="danger"
            codigo={runError.codigo}
            mensaje={runError.mensaje}
            accion={runError.accion}
            onRetry={() => startMutation.mutate({ perfil: profile, refrescar: true })}
          />
        ) : null}

        {isAnalyzing ? (
          <Card padding="md">
            <div className="card-stack" role="status" aria-live="polite">
              <div className="featured-row">
                <div className="match-inline-row">
                  <IconRobot size={24} stroke={1.5} aria-hidden="true" />
                  <div>
                    <div className="prop-card-title">
                      {prog?.etapa || "Preparando análisis completo..."}
                    </div>
                    <div className="team-meta">
                      {prog?.detalle ||
                        "Revisando partidos, cuotas reales, bajas y todos los tipos de apuesta"}
                    </div>
                  </div>
                </div>
                <div className="col-num">
                  <div className="meta-inline mono text-accent">
                    <IconClock size={16} stroke={2} aria-hidden="true" />
                    <strong>{formatClock(elapsedSec)}</strong>
                  </div>
                  <div className="team-meta mono">
                    ~{Math.max(1, Math.round(etaSec - elapsedSec))}s restantes (aprox.{" "}
                    {Math.round(etaSec)}s)
                  </div>
                </div>
              </div>

              <progress
                className="ticket-progress"
                value={progPct}
                max={100}
                aria-label={`Progreso en vivo ${progPct}%`}
              />

              <div className="featured-row team-meta">
                <span>Progreso en vivo</span>
                <strong className="mono text-positive">{progPct}%</strong>
              </div>

              <div className="analyst-steps-grid">
                {STEPS.map((label, idx) => {
                  const stepNum = idx + 1;
                  const cls =
                    stepNum < progStep
                      ? "analyst-step-done"
                      : stepNum === progStep
                        ? "analyst-step-active"
                        : "analyst-step-idle";
                  return (
                    <div key={label} className={cls}>
                      {label}
                    </div>
                  );
                })}
              </div>
            </div>
          </Card>
        ) : activeData && !activeData.ok ? (
          <Banner
            variant="warning"
            codigo="ERR_ANALISTA_SIN_RESULTADO"
            mensaje={activeData.motivo || "No se pudo generar el análisis de esta jornada."}
            accion="Intenta con otro perfil o selecciona otra fecha."
          />
        ) : activeData && !hasResultsForScope ? (
          <Card padding="md">
            <div className="featured-row">
              <div>
                <div className="prop-card-title">
                  {leagueLabel} aún no ha sido analizada hoy.
                </div>
                <p className="team-meta">
                  Ejecuta el análisis para sincronizar resultados con Predicciones y Mejores Picks.
                </p>
              </div>
              <Button
                variant="primary"
                onClick={() => startMutation.mutate({ perfil: profile, refrescar: false })}
              >
                <IconCpu size={16} stroke={2} aria-hidden="true" />
                <span>Analizar {leagueLabel}</span>
              </Button>
            </div>
          </Card>
        ) : activeData?.ok ? (
          <>
            {!leagueAlreadyAnalyzed && selectedLeague === "TODAS" ? (
              <Card padding="sm">
                <div className="featured-row">
                  <span className="team-meta">
                    Faltan competiciones activas de hoy por incluir en el análisis completo.
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => startMutation.mutate({ perfil: profile, refrescar: false })}
                  >
                    <IconCpu size={16} stroke={2} aria-hidden="true" />
                    <span>Completar jornada</span>
                  </Button>
                </div>
              </Card>
            ) : null}
            <div className="mkt-bar" role="tablist" aria-label="Filtrar resultados del analista">
              {MARKET_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={marketTab === tab.id}
                  className={`mkt-tab ${marketTab === tab.id ? "is-active" : ""}`}
                  onClick={() => setMarketTab(tab.id)}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            {marketTab === "RESUMEN" ? (
              <>
                {activeData.resumen_jornada ? (
                  <Card padding="md" className="analyst-summary-card">
                    <div className="kpi-label">Lectura de {leagueLabel}</div>
                    <p className="narrative-text">{formatEs(activeData.resumen_jornada)}</p>
                  </Card>
                ) : null}

                <div className="two-col-grid">
                  <div className="prop-card prop-card-featured">
                    <div className="featured-row">
                      <Badge variant="success">
                        <IconStar size={16} stroke={2} aria-hidden="true" />
                        <span>PICK ESTRELLA</span>
                      </Badge>
                      {pickEstrella ? (
                        <span className="odds-chip">
                          @{formatOdds(pickEstrella.cuota_ejecutable)}
                        </span>
                      ) : null}
                    </div>
                    {pickEstrella ? (
                      <>
                        <div>
                          <div className="team-meta">
                            {pickEstrella.liga_nombre || ""}
                            {pickEstrella.hora ? ` · ${pickEstrella.hora}` : ""}
                          </div>
                          <div className="prop-card-title">
                            {resolveMatchTitle(pickEstrella)} —{" "}
                            {formatSelectionClean(
                              pickEstrella.mercado,
                              pickEstrella.seleccion,
                            )}
                          </div>
                          <div className="team-meta">
                            {formatMarketTag(pickEstrella.mercado)} · Prob.{" "}
                            <strong className="mono text-positive">
                              {formatPct(pickEstrella.probabilidad)}
                            </strong>
                          </div>
                        </div>
                        {pickEstrella.razon ? (
                          <p className="prop-card-reason">{formatEs(pickEstrella.razon)}</p>
                        ) : null}
                        <div className="prop-card-actions">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => openMatchDetail(pickEstrella.game_id)}
                          >
                            Ver partido
                          </Button>
                          <Button
                            variant={isPickInSlip(pickEstrella) ? "secondary" : "primary"}
                            size="sm"
                            className="btn-grow"
                            onClick={() => togglePick(pickEstrella)}
                          >
                            {isPickInSlip(pickEstrella) ? "En Boleta" : "+ Agregar a Boleta"}
                          </Button>
                        </div>
                      </>
                    ) : (
                      <p className="team-meta">Sin selección destacada para {leagueLabel}.</p>
                    )}
                  </div>

                  <div className="prop-card">
                    <div className="featured-row">
                      <Badge variant="info">
                        <IconTicket size={16} stroke={2} aria-hidden="true" />
                        <span>{formatEs(combinadaRec?.titulo || "COMBINADA RECOMENDADA")}</span>
                      </Badge>
                      {combinadaRec ? (
                        <span className="odds-chip">@{formatOdds(combinadaRec.cuota_total)}</span>
                      ) : null}
                    </div>

                    {combinadaRec ? (
                      <>
                        <div className="slip-list">
                          {(combinadaRec.piernas ?? []).map((pt, idx) => (
                            <div key={`comb-ag-${idx}`} className="leg-row">
                              <div>
                                <strong>{resolveMatchTitle(pt)}</strong>
                                {" · "}
                                <span className="leg-row-sel">
                                  {formatSelectionClean(pt.mercado, pt.seleccion)}
                                </span>{" "}
                                <span className="team-meta">
                                  ({formatMarketTag(pt.mercado)})
                                </span>
                              </div>
                              <strong className="mono">
                                @{formatOdds(pt.cuota_ejecutable ?? pt.cuota)}
                              </strong>
                            </div>
                          ))}
                        </div>
                        <div className="team-meta">
                          Prob. conjunta:{" "}
                          <strong className="mono">
                            {formatPct(combinadaRec.probabilidad_conjunta)}
                          </strong>
                        </div>
                        {combinadaRec.razon ? (
                          <p className="prop-card-reason">{formatEs(combinadaRec.razon)}</p>
                        ) : null}
                        <div className="prop-card-actions">
                          <Button
                            variant="primary"
                            size="sm"
                            className="btn-grow"
                            onClick={() => handleLoadCombinada(combinadaRec)}
                          >
                            + Cargar Combinada en Boleta
                          </Button>
                        </div>
                      </>
                    ) : (
                      <p className="team-meta">
                        Se requieren al menos 2 partidos aprobados para armar combinada en{" "}
                        {leagueLabel}.
                      </p>
                    )}
                  </div>
                </div>

                {renderGroupedPickCards(picksSummary, "1 selección principal por partido")}

                {trampas.length > 0 ? (
                  <Card padding="none">
                    <div className="card-header">
                      <h3 className="card-title">
                        <IconAlertTriangle size={16} stroke={2} aria-hidden="true" />
                        <span>Partidos a Evitar Hoy ({trampas.length})</span>
                      </h3>
                    </div>
                    <div className="card-stack">
                      {trampas.map((t, idx) => (
                        <div key={`trampa-${idx}`} className="leg-row">
                          <strong>{t.partido}</strong>
                          <span className="team-meta">{formatEs(t.motivo)}</span>
                        </div>
                      ))}
                    </div>
                  </Card>
                ) : null}
              </>
            ) : (
              renderGroupedPickCards(marketTabPicks, "Filtro conjunto por tipo de apuesta")
            )}
          </>
        ) : (
          <Card padding="md">
            <div className="empty-state">
              <IconRobot size={24} stroke={1.5} aria-hidden="true" />
              <p>Selecciona un perfil y pulsa Analizar {leagueLabel} para consultar la jornada.</p>
            </div>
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

export default AnalystJornadaPage;
