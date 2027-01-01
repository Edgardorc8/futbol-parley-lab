import {
  IconBallFootball,
  IconCalendar,
  IconChartBar,
  IconClock,
  IconRobot,
  IconScale,
  IconStar,
  IconTicket,
  IconTrash,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Modal } from "../../components/ui/Modal";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { TicketItem } from "../../types/api";
import type {
  HistorialAgenteFechaResponse,
  HistorialCompletoResponse,
  HistorialPickRow,
} from "../../types/centro";
import { getResultBadge, resolveMatchTitle } from "../../utils/centroHelpers";
import {
  formatEs,
  formatMarketTag,
  formatOdds,
  formatPct,
  formatSelectionClean,
  formatUsd,
  shiftIsoDate,
  todayIsoDate,
} from "../../utils/format";
import { CalendarCard } from "../navigation/CalendarCard";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { FeaturedCard } from "../predictions/FeaturedCard";
import { useBetSlip } from "./BetSlipContext";
import { TicketForm } from "./TicketForm";

type HistoryTabId = "mis_apuestas" | "analista" | "modelo" | "mercados";
type TicketFilterId = "TODOS" | "PENDIENTE" | "GANADA" | "PERDIDA";

interface ModelMatchGroup {
  key: string;
  fecha: string;
  liga: string;
  partido: string;
  home_nombre?: string;
  away_nombre?: string;
  marcador: string;
  tieneDecidido: boolean;
  items: HistorialPickRow[];
}

export function HistoryPage() {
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
    replaceLegs,
    removeLeg,
    clearLegs,
  } = useBetSlip();

  const todayIso = useMemo(() => todayIsoDate(), []);
  const yesterdayIso = useMemo(() => shiftIsoDate(-1), []);

  const [activeTab, setActiveTab] = useState<HistoryTabId>("mis_apuestas");
  const [ticketFilter, setTicketFilter] = useState<TicketFilterId>("TODOS");
  const [agentDate, setAgentDate] = useState<string>(todayIso);
  const [modelDate, setModelDate] = useState<string>(todayIso);
  const [pendingDelete, setPendingDelete] = useState<TicketItem | null>(null);

  const historialQuery = useQuery<HistorialCompletoResponse>({
    queryKey: ["historial-completo"],
    queryFn: ({ signal }) =>
      apiRequest<HistorialCompletoResponse>("/api/v1/historial", { signal }),
    staleTime: 60_000,
  });

  const agentDayQuery = useQuery<HistorialAgenteFechaResponse>({
    queryKey: ["historial-agente", agentDate],
    queryFn: ({ signal }) =>
      apiRequest<HistorialAgenteFechaResponse>(
        `/api/v1/historial/agente?fecha=${encodeURIComponent(agentDate)}`,
        { signal },
      ),
    enabled: activeTab === "analista",
    staleTime: 60_000,
  });

  const deleteMutation = useMutation({
    mutationFn: (tid: number) => apiRequest(`/api/v1/tickets/${tid}`, { method: "DELETE" }),
    onSuccess: () => {
      setPendingDelete(null);
      void queryClient.invalidateQueries({ queryKey: ["historial-completo"] });
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
      void queryClient.invalidateQueries({ queryKey: ["centro-pronosticos", selectedDate] });
    },
  });

  const hist = historialQuery.data;
  const showSkeleton = useMinimumSkeleton(historialQuery.isLoading);

  const tickets = useMemo(() => hist?.tickets_resumen?.tickets ?? [], [hist]);
  const tkRes = hist?.tickets_resumen;
  const tkGan = tkRes?.ganadas ?? 0;
  const tkPer = tkRes?.perdidas ?? 0;
  const tkPen = tkRes?.pendientes ?? 0;
  const tkAc =
    tkRes?.tasa_acierto != null
      ? tkRes.tasa_acierto
      : tkGan + tkPer > 0
        ? tkGan / (tkGan + tkPer)
        : null;
  const tkConMonto =
    tkRes?.con_monto ?? tickets.filter((x) => Number(x.stake || 0) > 0).length;

  const filteredTickets = useMemo(() => {
    if (ticketFilter === "TODOS") return tickets;
    return tickets.filter(
      (t) => String(t.resultado || "PENDIENTE").toUpperCase() === ticketFilter,
    );
  }, [tickets, ticketFilter]);

  const universo = hist?.universo_analitico ?? hist;
  const ganMod = universo?.ganadas ?? hist?.ganadas ?? 0;
  const perMod = universo?.perdidas ?? hist?.perdidas ?? 0;
  const penMod = universo?.pendientes ?? hist?.pendientes ?? 0;
  const acMod =
    universo?.acierto ??
    hist?.acierto ??
    (ganMod + perMod > 0 ? ganMod / (ganMod + perMod) : null);

  const agentSummary = hist?.agente_resumen;
  const agentGlobal = agentSummary?.global;
  const agentConsensus = agentSummary?.consenso;
  const agentAvailableDates = useMemo(
    () => agentSummary?.fechas_disponibles ?? [],
    [agentSummary],
  );
  const nearestAgentDate = useMemo(
    () => agentAvailableDates.find((fd) => fd.fecha && fd.fecha !== agentDate) ?? null,
    [agentAvailableDates, agentDate],
  );

  const agentPicks = useMemo(() => {
    if (agentDayQuery.data?.picks) return agentDayQuery.data.picks;
    return (agentSummary?.picks_recientes ?? []).filter((p) => p.fecha === agentDate);
  }, [agentDayQuery.data, agentSummary, agentDate]);

  const agentDayStats = useMemo(() => {
    if (agentDayQuery.data?.resumen) return agentDayQuery.data.resumen;
    return {
      total: agentPicks.length,
      ganadas: agentPicks.filter((p) => p.resultado === "GANADA").length,
      perdidas: agentPicks.filter((p) => p.resultado === "PERDIDA").length,
      pendientes: agentPicks.filter((p) => !p.resultado || p.resultado === "PENDIENTE").length,
    };
  }, [agentDayQuery.data, agentPicks]);

  const modelGroupsAll = useMemo<ModelMatchGroup[]>(() => {
    const picksLiq = (hist?.picks ?? []).filter(
      (p) => p.resultado && p.resultado !== "REVISION_MANUAL",
    );
    const map = new Map<string, ModelMatchGroup>();
    for (const p of picksLiq) {
      const key = `${p.fecha}|${p.partido}`;
      let entry = map.get(key);
      if (!entry) {
        entry = {
          key,
          fecha: p.fecha,
          liga: p.liga || "",
          partido: p.partido,
          home_nombre: p.home_nombre,
          away_nombre: p.away_nombre,
          marcador: p.marcador || "Por jugar",
          tieneDecidido: false,
          items: [],
        };
        map.set(key, entry);
      }
      if (p.marcador && entry.marcador === "Por jugar") {
        entry.marcador = p.marcador;
      }
      if (p.resultado === "GANADA" || p.resultado === "PERDIDA" || p.resultado === "PUSH") {
        entry.tieneDecidido = true;
      }
      entry.items.push(p);
    }
    return [...map.values()].sort(
      (a, b) =>
        b.fecha.localeCompare(a.fecha) ||
        (b.tieneDecidido ? 1 : 0) - (a.tieneDecidido ? 1 : 0),
    );
  }, [hist?.picks]);

  const modelGroupsVisible = useMemo(() => {
    if (modelDate === "TODAS") return modelGroupsAll.slice(0, 60);
    return modelGroupsAll.filter((g) => g.fecha === modelDate);
  }, [modelGroupsAll, modelDate]);

  const marketPerformance = hist?.por_mercado ?? [];

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">Historial y Mis Picks</h1>
            <p className="page-subtitle">
              Seguimiento de tickets, historial del analista y resultados liquidados
            </p>
          </div>
        </div>

        {deleteMutation.error ? (
          <Banner
            variant="danger"
            codigo={toApiClientError(deleteMutation.error).codigo}
            mensaje={toApiClientError(deleteMutation.error).mensaje}
            accion={toApiClientError(deleteMutation.error).accion}
          />
        ) : null}

        {showSkeleton ? (
          <Card padding="none">
            <Skeleton rows={7} label="Cargando historial unificado..." />
          </Card>
        ) : historialQuery.error ? (
          <Banner
            variant="danger"
            codigo={toApiClientError(historialQuery.error).codigo}
            mensaje={toApiClientError(historialQuery.error).mensaje}
            accion={toApiClientError(historialQuery.error).accion}
            onRetry={() => void historialQuery.refetch()}
          />
        ) : (
          <>
            <div className="kpi-grid">
              <Card padding="sm">
                <div className="kpi-label">Mis Tickets</div>
                <div className="kpi-value">{tkRes?.total ?? tickets.length}</div>
                <div className="kpi-sub">
                  {tkGan}G · {tkPer}P · {tkPen} Pend.
                </div>
              </Card>

              <Card padding="sm">
                <div className="kpi-label">Acierto Tickets</div>
                <div
                  className={`kpi-value ${
                    tkAc != null ? (tkAc >= 0.5 ? "text-positive" : "text-negative") : ""
                  }`}
                >
                  {tkAc != null ? `${(tkAc * 100).toFixed(1)}%` : "—"}
                </div>
                <div className="kpi-sub">
                  {tkConMonto > 0
                    ? `Balance: ${(tkRes?.beneficio ?? 0) >= 0 ? "+" : ""}${formatUsd(tkRes?.beneficio ?? 0)}`
                    : "Seguimiento automático"}
                </div>
              </Card>

              <Card padding="sm">
                <div className="kpi-label">Modelo (Liquidados)</div>
                <div className="kpi-value">
                  {ganMod}G / {perMod}P
                </div>
                <div className="kpi-sub">
                  Acierto: {acMod != null ? `${(acMod * 100).toFixed(1)}%` : "—"}
                </div>
              </Card>

              <Card padding="sm">
                <div className="kpi-label">Pendientes Modelo</div>
                <div className="kpi-value">{penMod}</div>
                <div className="kpi-sub">Verificación automática</div>
              </Card>
            </div>

            <div className="mkt-bar" role="tablist" aria-label="Secciones del historial">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "mis_apuestas"}
                className={`mkt-tab ${activeTab === "mis_apuestas" ? "is-active" : ""}`}
                onClick={() => setActiveTab("mis_apuestas")}
              >
                <IconTicket size={16} stroke={1.5} aria-hidden="true" />
                <span>Mis Tickets ({tickets.length})</span>
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "analista"}
                className={`mkt-tab ${activeTab === "analista" ? "is-active" : ""}`}
                onClick={() => setActiveTab("analista")}
              >
                <IconRobot size={16} stroke={1.5} aria-hidden="true" />
                <span>Historial Analista ({agentPicks.length})</span>
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "modelo"}
                className={`mkt-tab ${activeTab === "modelo" ? "is-active" : ""}`}
                onClick={() => setActiveTab("modelo")}
              >
                <IconScale size={16} stroke={1.5} aria-hidden="true" />
                <span>Resultados del Modelo ({modelGroupsVisible.length})</span>
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "mercados"}
                className={`mkt-tab ${activeTab === "mercados" ? "is-active" : ""}`}
                onClick={() => setActiveTab("mercados")}
              >
                <IconChartBar size={16} stroke={1.5} aria-hidden="true" />
                <span>Rendimiento por Mercado</span>
              </button>
            </div>

            {activeTab === "mis_apuestas" ? (
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconTicket size={16} stroke={2} aria-hidden="true" />
                    <span>Mis Tickets y Seguimiento ({filteredTickets.length})</span>
                  </h2>
                  <div className="sub-tab-group">
                    {(
                      [
                        ["TODOS", `Todos (${tickets.length})`],
                        ["PENDIENTE", `Pendientes (${tkPen})`],
                        ["GANADA", `Ganados (${tkGan})`],
                        ["PERDIDA", `Perdidos (${tkPer})`],
                      ] as const
                    ).map(([id, label]) => (
                      <Button
                        key={id}
                        variant={ticketFilter === id ? "primary" : "ghost"}
                        size="sm"
                        onClick={() => setTicketFilter(id)}
                      >
                        {label}
                      </Button>
                    ))}
                  </div>
                </div>

                <div className="card-stack">
                  {filteredTickets.length === 0 ? (
                    <div className="empty-state">
                      <IconTicket size={24} stroke={1.5} aria-hidden="true" />
                      <p>
                        {tickets.length > 0
                          ? "No hay tickets con este filtro."
                          : "Todavía no has guardado ningún ticket. Pulsa + en cualquier partido y guarda desde Mi Boleta."}
                      </p>
                      {ticketFilter !== "TODOS" ? (
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => setTicketFilter("TODOS")}
                        >
                          Ver todos los tickets
                        </Button>
                      ) : null}
                    </div>
                  ) : (
                    filteredTickets.map((tk) => {
                      const patas = tk.piernas_estado?.length ? tk.piernas_estado : tk.patas;
                      const tipo =
                        patas.length === 1 ? "SIMPLE" : `COMBINADA (${patas.length})`;
                      const stk = Number(tk.stake || 0);
                      const nGan = patas.filter((p) => {
                        const st = String(p.estado_liquidacion ?? p.estado ?? "").toUpperCase();
                        return st === "GANADA" || st === "MEDIA_GANADA";
                      }).length;
                      const nPer = patas.filter((p) => {
                        const st = String(p.estado_liquidacion ?? p.estado ?? "").toUpperCase();
                        return st === "PERDIDA" || st === "MEDIA_PERDIDA";
                      }).length;
                      const nPush = patas.filter((p) => {
                        const st = String(p.estado_liquidacion ?? p.estado ?? "").toUpperCase();
                        return st === "PUSH" || st === "ANULADA";
                      }).length;
                      const nPen = Math.max(0, patas.length - nGan - nPer - nPush);
                      const pct = patas.length
                        ? Math.round(((nGan + nPush) / patas.length) * 100)
                        : 0;
                      const progCls =
                        nPer > 0
                          ? "ticket-progress ticket-progress-bad"
                          : nPen === 0 && nGan > 0
                            ? "ticket-progress ticket-progress-ok"
                            : "ticket-progress";
                      const progLbl =
                        nPer > 0
                          ? `${nGan}/${patas.length} acertadas · ${nPer} fallada${nPen ? ` · ${nPen} pend.` : ""}`
                          : nPen === 0
                            ? `${nGan}/${patas.length} acertadas`
                            : `${nGan}/${patas.length} acertadas · ${nPen} pendiente${nPen > 1 ? "s" : ""}`;
                      const datesSet = new Set(patas.map((p) => p.fecha).filter(Boolean));
                      const multiDay = datesSet.size > 1;
                      const tkBadge = getResultBadge(tk.resultado);

                      return (
                        <div key={tk.id} className="ticket-day-card">
                          <div className="featured-row">
                            <div className="filter-bar">
                              <Badge variant="info">
                                {tipo} #{tk.id}
                              </Badge>
                              {tk.notas ? (
                                <strong className="team-name">{tk.notas}</strong>
                              ) : null}
                              <span className="meta-inline team-meta mono">
                                <IconCalendar size={16} stroke={1.5} aria-hidden="true" />
                                <span>
                                  {tk.fecha} · Cuota @{formatOdds(tk.cuota_total)} ·{" "}
                                  {stk > 0 ? `Monto ${formatUsd(stk)}` : "Solo seguimiento"}
                                </span>
                              </span>
                            </div>
                            <div className="meta-inline">
                              <Badge variant={tkBadge.variant}>{tkBadge.label}</Badge>
                              {stk > 0 && tk.beneficio !== 0 ? (
                                <strong
                                  className={`mono ${
                                    tk.beneficio >= 0 ? "text-positive" : "text-negative"
                                  }`}
                                >
                                  {tk.beneficio >= 0 ? "+" : ""}
                                  {formatUsd(tk.beneficio)}
                                </strong>
                              ) : null}
                            </div>
                          </div>

                          {patas.length > 1 ? (
                            <div className="ticket-progress-wrap">
                              <div className="featured-row team-meta">
                                <span>Progreso del ticket</span>
                                <strong className="mono">{progLbl}</strong>
                              </div>
                              <progress
                                className={progCls}
                                value={nPer > 0 ? 100 : pct}
                                max={100}
                                aria-label={`Progreso del ticket ${tk.id}: ${progLbl}`}
                              />
                            </div>
                          ) : null}

                          <div className="slip-list">
                            {patas.map((pt, idx) => {
                              const legBadge = getResultBadge(
                                pt.estado_liquidacion ?? pt.estado ?? "PENDIENTE",
                              );
                              return (
                                <div key={`${tk.id}-leg-${idx}`} className="leg-row">
                                  <div>
                                    {multiDay && pt.fecha ? (
                                      <span className="team-meta mono">
                                        {pt.fecha.slice(5)}{" "}
                                      </span>
                                    ) : null}
                                    <strong>{resolveMatchTitle(pt)}</strong>
                                    {pt.marcador ? (
                                      <span className="team-meta mono"> · {pt.marcador}</span>
                                    ) : null}
                                    {" · "}
                                    <span>
                                      {formatSelectionClean(pt.mercado, pt.seleccion)}
                                    </span>{" "}
                                    <span className="team-meta">
                                      ({formatMarketTag(pt.mercado)})
                                    </span>
                                  </div>
                                  <div className="meta-inline">
                                    <strong className="mono">@{formatOdds(pt.cuota)}</strong>
                                    <Badge variant={legBadge.variant}>{legBadge.label}</Badge>
                                  </div>
                                </div>
                              );
                            })}
                          </div>

                          <div className="ticket-card-footer">
                            <Button
                              variant="ghost"
                              size="sm"
                              aria-label={`Eliminar ticket ${tk.id}`}
                              onClick={() => setPendingDelete(tk)}
                            >
                              <IconTrash size={16} stroke={1.5} aria-hidden="true" />
                              <span>Eliminar</span>
                            </Button>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </Card>
            ) : activeTab === "analista" ? (
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconRobot size={16} stroke={2} aria-hidden="true" />
                    <span>Historial del Analista</span>
                  </h2>
                  <div className="meta-inline">
                    {agentDate !== todayIso ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setAgentDate(todayIso)}
                      >
                        Hoy
                      </Button>
                    ) : null}
                    <input
                      type="date"
                      className="input date-input-compact"
                      value={agentDate}
                      aria-label="Seleccionar fecha del historial analista"
                      onChange={(e) => setAgentDate(e.target.value || todayIso)}
                    />
                  </div>
                </div>

                <div className="card-stack">
                  <div className="kpi-grid">
                    <Card padding="sm">
                      <div className="kpi-label">Analista (Global)</div>
                      <div className="kpi-value">
                        {agentGlobal?.ganadas ?? 0}G / {agentGlobal?.perdidas ?? 0}P
                      </div>
                      <div className="kpi-sub">
                        Acierto:{" "}
                        {agentGlobal?.acierto_pct != null
                          ? `${agentGlobal.acierto_pct}%`
                          : "—"}{" "}
                        · {agentGlobal?.pendientes ?? 0} pend.
                      </div>
                    </Card>

                    <Card padding="sm">
                      <div className="kpi-label">Consenso</div>
                      <div className="kpi-value text-positive">
                        {agentConsensus?.ganadas ?? 0}G / {agentConsensus?.perdidas ?? 0}P
                      </div>
                      <div className="kpi-sub">
                        Acierto:{" "}
                        {agentConsensus?.acierto_pct != null
                          ? `${agentConsensus.acierto_pct}%`
                          : "—"}{" "}
                        · ROI{" "}
                        {agentConsensus?.roi_pct != null ? `${agentConsensus.roi_pct}%` : "—"}
                      </div>
                    </Card>

                    <Card padding="sm">
                      <div className="kpi-label">Beneficio (1u)</div>
                      <div
                        className={`kpi-value ${
                          (agentGlobal?.beneficio_u ?? 0) >= 0
                            ? "text-positive"
                            : "text-negative"
                        }`}
                      >
                        {(agentGlobal?.beneficio_u ?? 0) >= 0 ? "+" : ""}
                        {agentGlobal?.beneficio_u ?? 0}u
                      </div>
                      <div className="kpi-sub">
                        ROI: {agentGlobal?.roi_pct != null ? `${agentGlobal.roi_pct}%` : "—"}
                      </div>
                    </Card>

                    <Card padding="sm">
                      <div className="kpi-label">Motor Matemático</div>
                      <div className="kpi-value">
                        {acMod != null ? `${(acMod * 100).toFixed(1)}%` : "—"}
                      </div>
                      <div className="kpi-sub">
                        {ganMod}G / {perMod}P base
                      </div>
                    </Card>
                  </div>

                  <div className="featured-row">
                    <div className="meta-inline">
                      <IconCalendar size={16} stroke={1.5} aria-hidden="true" />
                      <strong>
                        {agentDate === todayIso ? `Hoy · ${agentDate}` : agentDate}
                      </strong>
                      <span className="team-meta">
                        ({agentPicks.length} {agentPicks.length === 1 ? "pick" : "picks"})
                      </span>
                    </div>
                    <div className="filter-bar">
                      <Badge variant="success">
                        {agentDayStats.ganadas ?? 0} Acertados
                      </Badge>
                      <Badge variant="danger">
                        {agentDayStats.perdidas ?? 0} Fallados
                      </Badge>
                      {(agentDayStats.pendientes ?? 0) > 0 ? (
                        <Badge variant="neutral">
                          <IconClock size={16} stroke={1.5} aria-hidden="true" />
                          <span>{agentDayStats.pendientes} Pend.</span>
                        </Badge>
                      ) : null}
                    </div>
                  </div>

                  {agentDayQuery.isLoading && agentPicks.length === 0 ? (
                    <Skeleton rows={4} label={`Cargando picks del ${agentDate}...`} />
                  ) : agentDayQuery.error ? (
                    <Banner
                      variant="danger"
                      codigo={toApiClientError(agentDayQuery.error).codigo}
                      mensaje={toApiClientError(agentDayQuery.error).mensaje}
                      accion={toApiClientError(agentDayQuery.error).accion}
                      onRetry={() => void agentDayQuery.refetch()}
                    />
                  ) : agentPicks.length === 0 ? (
                    <div className="empty-state">
                      <IconCalendar size={24} stroke={1.5} aria-hidden="true" />
                      <p>
                        No hay picks registrados para{" "}
                        {agentDate === todayIso ? `hoy (${agentDate})` : `el ${agentDate}`}.
                      </p>
                      {nearestAgentDate ? (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => setAgentDate(nearestAgentDate.fecha)}
                        >
                          Ver {nearestAgentDate.fecha} ({nearestAgentDate.total})
                        </Button>
                      ) : null}
                    </div>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Fecha / Partido</th>
                            <th scope="col">Selección</th>
                            <th scope="col" className="col-num">
                              Cuota
                            </th>
                            <th scope="col" className="col-num">
                              Marcador
                            </th>
                            <th scope="col">Resultado</th>
                          </tr>
                        </thead>
                        <tbody>
                          {agentPicks.map((p, idx) => {
                            const badge = getResultBadge(p.resultado);
                            return (
                              <tr key={`${p.id ?? idx}-${p.partido}`}>
                                <td>
                                  <div className="team-cell">
                                    <span className="team-name">{resolveMatchTitle(p)}</span>
                                    <span className="meta-inline team-meta">
                                      <span>{p.fecha} ·</span>
                                      {p.rol === "PICK_ESTRELLA" ? (
                                        <>
                                          <IconStar size={16} stroke={2} aria-hidden="true" />
                                          <span>Estrella</span>
                                        </>
                                      ) : (
                                        <span>Top Pick</span>
                                      )}
                                    </span>
                                  </div>
                                </td>
                                <td>
                                  <div className="team-cell">
                                    <span className="team-name">
                                      {formatSelectionClean(p.mercado, p.seleccion)}
                                    </span>
                                    <span className="team-meta">
                                      {formatMarketTag(p.mercado)}
                                    </span>
                                  </div>
                                </td>
                                <td className="col-num mono">
                                  <strong>@{formatOdds(p.cuota)}</strong>
                                </td>
                                <td className="col-num mono">{p.marcador || "—"}</td>
                                <td>
                                  <Badge variant={badge.variant}>{badge.label}</Badge>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </Card>
            ) : activeTab === "modelo" ? (
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconScale size={16} stroke={2} aria-hidden="true" />
                    <span>
                      Resultados del Modelo ·{" "}
                      {modelDate === "TODAS"
                        ? `Últimos ${modelGroupsVisible.length} partidos`
                        : `${modelDate} (${modelGroupsVisible.length})`}
                    </span>
                  </h2>
                  <div className="sub-tab-group">
                    <Button
                      variant={modelDate === todayIso ? "primary" : "ghost"}
                      size="sm"
                      onClick={() => setModelDate(todayIso)}
                    >
                      Hoy
                    </Button>
                    <Button
                      variant={modelDate === yesterdayIso ? "primary" : "ghost"}
                      size="sm"
                      onClick={() => setModelDate(yesterdayIso)}
                    >
                      Ayer
                    </Button>
                    <input
                      type="date"
                      className="input date-input-compact"
                      value={modelDate === "TODAS" ? todayIso : modelDate}
                      aria-label="Seleccionar fecha de resultados del modelo"
                      onChange={(e) => setModelDate(e.target.value || todayIso)}
                    />
                    <Button
                      variant={modelDate === "TODAS" ? "primary" : "ghost"}
                      size="sm"
                      onClick={() => setModelDate("TODAS")}
                    >
                      Todas
                    </Button>
                  </div>
                </div>

                <div className="card-stack">
                  {modelGroupsVisible.length === 0 ? (
                    <div className="empty-state">
                      <IconScale size={24} stroke={1.5} aria-hidden="true" />
                      <p>No hay resultados del modelo registrados para el {modelDate}.</p>
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => setModelDate("TODAS")}
                      >
                        Ver todas las fechas
                      </Button>
                    </div>
                  ) : (
                    modelGroupsVisible.map((gr) => {
                      const lgMeta = getLeagueMeta(gr.liga);
                      const gC = gr.items.filter((x) => x.resultado === "GANADA").length;
                      const pC = gr.items.filter((x) => x.resultado === "PERDIDA").length;
                      const penC = gr.items.filter(
                        (x) => !x.resultado || x.resultado === "PENDIENTE",
                      ).length;

                      return (
                        <details key={gr.key} className="hist-details">
                          <summary className="hist-summary">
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
                              <strong className="team-name">{resolveMatchTitle(gr)}</strong>
                              <span className="team-meta mono">
                                · {gr.fecha} · Marcador: <strong>{gr.marcador}</strong>
                              </span>
                            </span>
                            <span className="filter-bar">
                              {gC > 0 ? <Badge variant="success">{gC}G</Badge> : null}
                              {pC > 0 ? <Badge variant="danger">{pC}P</Badge> : null}
                              {penC > 0 ? <Badge variant="neutral">{penC} Pend.</Badge> : null}
                            </span>
                          </summary>

                          <div className="hist-details-body">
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
                                    <th scope="col">Estado</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {gr.items.map((x, idx) => {
                                    const mkt = x.mercado_canonico || x.mercado;
                                    const badge = getResultBadge(x.resultado);
                                    return (
                                      <tr key={`${gr.key}-${idx}`}>
                                        <td>{formatMarketTag(mkt)}</td>
                                        <td>
                                          <strong>{formatSelectionClean(mkt, x.seleccion)}</strong>
                                        </td>
                                        <td className="col-num mono">
                                          {formatPct(x.prob_real ?? x.prob_modelo ?? x.prob)}
                                        </td>
                                        <td className="col-num mono">
                                          {formatOdds(x.cuota_tomada ?? x.cuota)}
                                        </td>
                                        <td>
                                          <Badge variant={badge.variant}>{badge.label}</Badge>
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        </details>
                      );
                    })
                  )}
                </div>
              </Card>
            ) : (
              <Card padding="none">
                <div className="card-header">
                  <h2 className="card-title">
                    <IconChartBar size={16} stroke={2} aria-hidden="true" />
                    <span>Rendimiento Histórico por Mercado</span>
                  </h2>
                </div>
                {marketPerformance.length === 0 ? (
                  <div className="empty-state">
                    <IconChartBar size={24} stroke={1.5} aria-hidden="true" />
                    <p>Sin datos históricos agregados por mercado todavía.</p>
                  </div>
                ) : (
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Mercado</th>
                          <th scope="col" className="col-num">
                            Ganadas
                          </th>
                          <th scope="col" className="col-num">
                            Perdidas
                          </th>
                          <th scope="col" className="col-num">
                            Pend.
                          </th>
                          <th scope="col" className="col-num">
                            % Acierto
                          </th>
                          <th scope="col" className="col-num">
                            ROI
                          </th>
                          <th scope="col" className="col-num">
                            Beneficio
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {marketPerformance.map((m) => (
                          <tr key={m.mercado}>
                            <td>
                              <strong>{formatEs(m.mercado)}</strong>
                            </td>
                            <td className="col-num mono text-positive">{m.ganadas ?? 0}</td>
                            <td className="col-num mono text-negative">{m.perdidas ?? 0}</td>
                            <td className="col-num mono team-meta">{m.pendientes ?? 0}</td>
                            <td className="col-num mono">
                              <strong>
                                {m.acierto != null ? `${(m.acierto * 100).toFixed(1)}%` : "—"}
                              </strong>
                            </td>
                            <td
                              className={`col-num mono ${
                                (m.roi ?? 0) >= 0 ? "text-positive" : "text-negative"
                              }`}
                            >
                              {m.roi != null ? `${(m.roi * 100).toFixed(1)}%` : "—"}
                            </td>
                            <td
                              className={`col-num mono ${
                                (m.beneficio_u ?? 0) >= 0 ? "text-positive" : "text-negative"
                              }`}
                            >
                              <strong>
                                {m.beneficio_u != null
                                  ? `${m.beneficio_u >= 0 ? "+" : ""}${m.beneficio_u.toFixed(2)}u`
                                  : "—"}
                              </strong>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            )}
          </>
        )}

        <Modal
          open={pendingDelete !== null}
          title="Eliminar ticket"
          onClose={() => setPendingDelete(null)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setPendingDelete(null)}>
                Cancelar
              </Button>
              <Button
                variant="danger"
                disabled={deleteMutation.isPending}
                onClick={() => {
                  if (pendingDelete) {
                    deleteMutation.mutate(pendingDelete.id);
                  }
                }}
              >
                {deleteMutation.isPending ? "Eliminando..." : "Eliminar"}
              </Button>
            </>
          }
        >
          <p>
            Se eliminará el ticket #{pendingDelete?.id} del {pendingDelete?.fecha}.
          </p>
        </Modal>
      </div>

      <aside className="dashboard-aside" aria-label="Boleta, calendario y destacado">
        <TicketForm
          legs={legs}
          combinedOdds={combinedOdds}
          combinedProb={combinedProb}
          onRemoveLeg={removeLeg}
          onClearLegs={clearLegs}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ["historial-completo"] });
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

export default HistoryPage;
