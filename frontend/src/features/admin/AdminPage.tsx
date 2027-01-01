import {
  IconBan,
  IconBug,
  IconCheck,
  IconClipboardList,
  IconClock,
  IconCoins,
  IconCreditCard,
  IconDeviceFloppy,
  IconGift,
  IconSettings,
  IconShield,
  IconUsersGroup,
  IconX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import { Modal } from "../../components/ui/Modal";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type {
  AdminAuditLogRow,
  AdminErrorsResponse,
  AdminMetricsFull,
  AdminPaymentRecord,
  AdminReferralsResponse,
  AdminUserRow,
  BillingPlanDetail,
  BillingPlansApiResponse,
} from "../../types/centro";
import { formatUsd } from "../../utils/format";
import { useWorkspace } from "../navigation/WorkspaceContext";

type AdminTabId = "pagos" | "usuarios" | "planes" | "auditoria";

interface PlanDraft {
  precio: string;
  aiLimit: string;
  allLeagues: boolean;
  leagues: string[];
}

type UserModalState =
  | { type: "approve"; user: AdminUserRow }
  | { type: "credits"; user: AdminUserRow }
  | { type: "expire"; user: AdminUserRow }
  | { type: "suspend"; user: AdminUserRow }
  | null;

export function AdminPage() {
  const queryClient = useQueryClient();
  const { leagues } = useWorkspace();

  const [activeTab, setActiveTab] = useState<AdminTabId>("pagos");
  const [payStatus, setPayStatus] = useState("PENDING");
  const [userStatus, setUserStatus] = useState("TODOS");
  const [userSearch, setUserSearch] = useState("");
  const [errorFilter, setErrorFilter] = useState("ABIERTO");

  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiClientError | null>(null);

  // Modales accesibles (cero prompt / confirm — AGENTS.md §6)
  const [paymentModal, setPaymentModal] = useState<{
    payment: AdminPaymentRecord;
    aprobar: boolean;
  } | null>(null);
  const [rejectReason, setRejectReason] = useState("Referencia no encontrada");

  const [userModal, setUserModal] = useState<UserModalState>(null);
  const [approvePlan, setApprovePlan] = useState("pro");
  const [approveDays, setApproveDays] = useState("30");
  const [creditsDelta, setCreditsDelta] = useState("20");

  // Formularios editables de Planes y Referidos
  const [refReward, setRefReward] = useState("15");
  const [refWelcome, setRefWelcome] = useState("10");
  const [refMax, setRefMax] = useState("60");
  const [planDrafts, setPlanDrafts] = useState<Record<string, PlanDraft>>({});

  const metricsQuery = useQuery<AdminMetricsFull>({
    queryKey: ["admin-metrics"],
    queryFn: ({ signal }) => apiRequest<AdminMetricsFull>("/api/v1/admin/metrics", { signal }),
    staleTime: 30_000,
  });

  const paymentsQuery = useQuery<{ payments?: AdminPaymentRecord[] }>({
    queryKey: ["admin-payments", payStatus],
    queryFn: ({ signal }) =>
      apiRequest<{ payments?: AdminPaymentRecord[] }>(
        `/api/v1/admin/payments?status=${encodeURIComponent(payStatus)}`,
        { signal },
      ),
    staleTime: 30_000,
  });

  const usersQuery = useQuery<{ users?: AdminUserRow[] }>({
    queryKey: ["admin-users", userStatus, userSearch],
    queryFn: ({ signal }) => {
      const sp = new URLSearchParams();
      if (userStatus && userStatus !== "TODOS") sp.set("status", userStatus);
      if (userSearch.trim()) sp.set("q", userSearch.trim());
      const qs = sp.toString() ? `?${sp.toString()}` : "";
      return apiRequest<{ users?: AdminUserRow[] }>(`/api/v1/admin/users${qs}`, { signal });
    },
    enabled: activeTab === "usuarios",
    staleTime: 30_000,
  });

  const plansQuery = useQuery<BillingPlansApiResponse>({
    queryKey: ["billing-plans"],
    queryFn: ({ signal }) =>
      apiRequest<BillingPlansApiResponse>("/api/v1/billing/plans", { signal }),
    enabled: activeTab === "planes",
    staleTime: 60_000,
  });

  const referralsQuery = useQuery<AdminReferralsResponse>({
    queryKey: ["admin-referrals"],
    queryFn: ({ signal }) =>
      apiRequest<AdminReferralsResponse>("/api/v1/admin/referrals", { signal }),
    enabled: activeTab === "planes",
    staleTime: 60_000,
  });

  const auditQuery = useQuery<{ logs?: AdminAuditLogRow[] }>({
    queryKey: ["admin-audit"],
    queryFn: ({ signal }) =>
      apiRequest<{ logs?: AdminAuditLogRow[] }>("/api/v1/admin/audit?limit=50", { signal }),
    enabled: activeTab === "auditoria",
    staleTime: 30_000,
  });

  const errorsQuery = useQuery<AdminErrorsResponse>({
    queryKey: ["admin-errores", errorFilter],
    queryFn: ({ signal }) => {
      const sp = new URLSearchParams({ limite: "80" });
      if (errorFilter !== "TODOS") sp.set("estado", errorFilter);
      return apiRequest<AdminErrorsResponse>(`/api/v1/admin/errores?${sp.toString()}`, {
        signal,
      });
    },
    enabled: activeTab === "auditoria",
    staleTime: 30_000,
  });

  const plansList = useMemo<BillingPlanDetail[]>(
    () => plansQuery.data?.plans ?? plansQuery.data?.planes ?? [],
    [plansQuery.data],
  );

  useEffect(() => {
    const cfg = referralsQuery.data?.config;
    if (cfg) {
      setRefReward(String(cfg.reward_pct));
      setRefWelcome(String(cfg.welcome_pct));
      setRefMax(String(cfg.max_discount_pct));
    }
  }, [referralsQuery.data]);

  useEffect(() => {
    if (plansList.length === 0) return;
    setPlanDrafts((prev) => {
      const next: Record<string, PlanDraft> = { ...prev };
      for (const p of plansList) {
        if (!next[p.code]) {
          const lgs = p.ligas_permitidas ?? p.features?.ligas_permitidas ?? [];
          const all = Boolean(p.todas_las_ligas) || lgs.includes("ALL");
          next[p.code] = {
            precio: Number(p.precio_mensual_usd).toFixed(2),
            aiLimit: String(p.ai_monthly_limit ?? 15),
            allLeagues: all,
            leagues: all ? leagues.map((x) => x.slug) : lgs,
          };
        }
      }
      return next;
    });
  }, [plansList, leagues]);

  const invalidateAdmin = () => {
    void queryClient.invalidateQueries({ queryKey: ["admin-metrics"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-payments"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-audit"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-referrals"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-errores"] });
  };

  const reviewPaymentMutation = useMutation({
    mutationFn: ({ pid, aprobar, reason }: { pid: number; aprobar: boolean; reason: string }) =>
      apiRequest(`/api/v1/admin/payments/${pid}/review`, {
        method: "POST",
        body: { aprobar, rejection_reason: aprobar ? "" : reason },
      }),
    onSuccess: (_res, vars) => {
      setPaymentModal(null);
      setActionError(null);
      setFeedback(
        vars.aprobar
          ? `Pago #${vars.pid} aprobado y suscripción activada.`
          : `Pago #${vars.pid} rechazado.`,
      );
      invalidateAdmin();
    },
    onError: (err) => setActionError(toApiClientError(err)),
  });

  const userActionMutation = useMutation({
    mutationFn: async (state: NonNullable<UserModalState>) => {
      const uid = state.user.id;
      if (state.type === "approve") {
        return apiRequest(`/api/v1/admin/users/${uid}/approve`, {
          method: "POST",
          body: {
            plan_code: approvePlan.trim().toLowerCase(),
            dias: Math.max(1, Number(approveDays) || 30),
          },
        });
      }
      if (state.type === "credits") {
        return apiRequest(`/api/v1/admin/users/${uid}/credits`, {
          method: "POST",
          body: { delta_creditos: Number(creditsDelta) || 0 },
        });
      }
      if (state.type === "expire") {
        return apiRequest(`/api/v1/admin/users/${uid}/expire`, {
          method: "POST",
          body: {},
        });
      }
      return apiRequest(`/api/v1/admin/users/${uid}/suspend`, {
        method: "POST",
        body: {},
      });
    },
    onSuccess: (_res, state) => {
      setUserModal(null);
      setActionError(null);
      const msgs: Record<NonNullable<UserModalState>["type"], string> = {
        approve: `Suscripción activada · ${state.user.email} · ${approvePlan.toUpperCase()} (+${approveDays}d).`,
        credits: `Créditos actualizados · ${state.user.email} (+${creditsDelta}).`,
        expire: `Cuenta marcada en mora · ${state.user.email}.`,
        suspend: `Cuenta suspendida · ${state.user.email}.`,
      };
      setFeedback(msgs[state.type]);
      invalidateAdmin();
    },
    onError: (err) => setActionError(toApiClientError(err)),
  });

  const saveRefConfigMutation = useMutation({
    mutationFn: () =>
      apiRequest("/api/v1/admin/referrals/config", {
        method: "PATCH",
        body: {
          reward_pct: Number(refReward),
          welcome_pct: Number(refWelcome),
          max_discount_pct: Number(refMax),
        },
      }),
    onSuccess: () => {
      setActionError(null);
      setFeedback("Reglas de rebajas por referidos actualizadas.");
      invalidateAdmin();
    },
    onError: (err) => setActionError(toApiClientError(err)),
  });

  const savePlanMutation = useMutation({
    mutationFn: ({ code, draft }: { code: string; draft: PlanDraft }) =>
      apiRequest(`/api/v1/admin/plans/${encodeURIComponent(code)}`, {
        method: "PATCH",
        body: {
          precio_mensual_usd: Number(draft.precio),
          ai_monthly_limit: Number(draft.aiLimit),
          ligas_permitidas: draft.allLeagues ? ["ALL"] : draft.leagues,
        },
      }),
    onSuccess: (_res, vars) => {
      setActionError(null);
      setFeedback(`Plan ${vars.code.toUpperCase()} guardado en vivo.`);
      void queryClient.invalidateQueries({ queryKey: ["billing-plans"] });
      void queryClient.invalidateQueries({ queryKey: ["config-ligas"] });
      invalidateAdmin();
    },
    onError: (err) => setActionError(toApiClientError(err)),
  });

  const resolveErrorMutation = useMutation({
    mutationFn: (errorId: number) =>
      apiRequest(`/api/v1/admin/errores/${errorId}/resolver`, {
        method: "POST",
        body: { nota: "Resuelto desde Panel Admin V4" },
      }),
    onSuccess: (_res, errorId) => {
      setActionError(null);
      setFeedback(`Error interno #${errorId} marcado como RESUELTO.`);
      void queryClient.invalidateQueries({ queryKey: ["admin-errores"] });
    },
    onError: (err) => setActionError(toApiClientError(err)),
  });

  const metrics = metricsQuery.data;
  const usersStats = metrics?.usuarios ?? {};
  const payments = paymentsQuery.data?.payments ?? [];
  const usersList = usersQuery.data?.users ?? [];
  const auditLogs = auditQuery.data?.logs ?? [];
  const sysErrors = errorsQuery.data?.errores ?? [];
  const openErrorsCount = errorsQuery.data?.abiertos ?? 0;

  const showMetricsSkeleton = useMinimumSkeleton(metricsQuery.isLoading);

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Panel Administrativo</h1>
          <p className="page-subtitle">Suscripciones, pagos, planes, referidos y telemetría</p>
        </div>
        <Badge variant="success">
          <IconShield size={16} stroke={2} aria-hidden="true" />
          <span>En vivo</span>
        </Badge>
      </div>

      {feedback ? (
        <Banner
          variant="success"
          codigo="ADMIN_OK"
          mensaje={feedback}
          onRetry={() => setFeedback(null)}
          retryLabel="Cerrar"
        />
      ) : null}

      {actionError ? (
        <Banner
          variant="danger"
          codigo={actionError.codigo}
          mensaje={actionError.mensaje}
          accion={actionError.accion}
          onRetry={() => setActionError(null)}
          retryLabel="Descartar"
        />
      ) : null}

      {showMetricsSkeleton ? (
        <Card padding="none">
          <Skeleton rows={2} label="Cargando métricas administrativas..." />
        </Card>
      ) : metricsQuery.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(metricsQuery.error).codigo}
          mensaje={toApiClientError(metricsQuery.error).mensaje}
          accion={toApiClientError(metricsQuery.error).accion}
          onRetry={() => void metricsQuery.refetch()}
        />
      ) : (
        <div className="kpi-grid">
          <Card padding="sm">
            <div className="kpi-label">Suscriptores Activos</div>
            <div className="kpi-value text-positive">{usersStats.activos ?? 0}</div>
            <div className="kpi-sub">Por vencer (3d): {usersStats.por_vencer_3d ?? 0}</div>
          </Card>

          <Card padding="sm">
            <div className="kpi-label">En Espera Aprobación</div>
            <div className="kpi-value text-accent">{usersStats.pendientes ?? 0}</div>
            <div className="kpi-sub">Pagos pendientes: {metrics?.pagos_pendientes ?? 0}</div>
          </Card>

          <Card padding="sm">
            <div className="kpi-label">Vencidos / Mora</div>
            <div className="kpi-value text-negative">{usersStats.vencidos ?? 0}</div>
            <div className="kpi-sub">Suspendidos: {usersStats.suspendidos ?? 0}</div>
          </Card>

          <Card padding="sm">
            <div className="kpi-label">Ingresos Mes / Total</div>
            <div className="kpi-value text-positive">
              {formatUsd(metrics?.ingresos_usd_mes ?? 0)}
            </div>
            <div className="kpi-sub">
              Total: {formatUsd(metrics?.ingresos_usd_total ?? 0)} · Consultas mes:{" "}
              {metrics?.consultas_ia_mes ?? 0}
            </div>
          </Card>
        </div>
      )}

      <div className="mkt-bar" role="tablist" aria-label="Secciones administrativas">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "pagos"}
          className={`mkt-tab ${activeTab === "pagos" ? "is-active" : ""}`}
          onClick={() => setActiveTab("pagos")}
        >
          <IconCreditCard size={16} stroke={1.5} aria-hidden="true" />
          <span>Pagos por Revisar ({payments.length})</span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "usuarios"}
          className={`mkt-tab ${activeTab === "usuarios" ? "is-active" : ""}`}
          onClick={() => setActiveTab("usuarios")}
        >
          <IconUsersGroup size={16} stroke={1.5} aria-hidden="true" />
          <span>Suscriptores ({usersList.length})</span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "planes"}
          className={`mkt-tab ${activeTab === "planes" ? "is-active" : ""}`}
          onClick={() => setActiveTab("planes")}
        >
          <IconSettings size={16} stroke={1.5} aria-hidden="true" />
          <span>Planes y Referidos</span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "auditoria"}
          className={`mkt-tab ${activeTab === "auditoria" ? "is-active" : ""}`}
          onClick={() => setActiveTab("auditoria")}
        >
          <IconClipboardList size={16} stroke={1.5} aria-hidden="true" />
          <span>Auditoría y Errores</span>
        </button>
      </div>

      {activeTab === "pagos" ? (
        <Card padding="none">
          <div className="card-header">
            <h2 className="card-title">Pagos por Revisar ({payments.length})</h2>
            <select
              className="select admin-select-compact"
              aria-label="Filtrar estado de pagos"
              value={payStatus}
              onChange={(e) => setPayStatus(e.target.value)}
            >
              <option value="PENDING">Pendientes</option>
              <option value="TODOS">Todos</option>
              <option value="APPROVED">Aprobados</option>
              <option value="REJECTED">Rechazados</option>
            </select>
          </div>

          <div className="card-stack">
            {paymentsQuery.isLoading ? (
              <Skeleton rows={4} label="Cargando pagos..." />
            ) : payments.length === 0 ? (
              <div className="empty-state">
                <p>No hay pagos en este filtro.</p>
              </div>
            ) : (
              payments.map((p) => (
                <div key={p.id} className="admin-card-item">
                  <div className="featured-row">
                    <div>
                      <div className="filter-bar">
                        <strong className="team-name">{p.user_nombre}</strong>
                        <span className="team-meta">({p.user_email})</span>
                        <Badge variant="info">{p.plan_code.toUpperCase()}</Badge>
                        {Number(p.descuento_referidos_usd ?? 0) > 0 ? (
                          <Badge variant="success">
                            <IconGift size={16} stroke={2} aria-hidden="true" />
                            <span>
                              Desc. -{formatUsd(p.descuento_referidos_usd ?? 0)}
                            </span>
                          </Badge>
                        ) : null}
                      </div>
                      <div className="team-meta mono">
                        {formatUsd(p.monto_usd)} · {p.metodo} · Ref: <strong>{p.referencia}</strong>{" "}
                        · {p.dias_solicitados} días
                        {p.comprobante_nota ? ` · "${p.comprobante_nota}"` : ""}
                      </div>
                    </div>

                    <div className="filter-bar">
                      <Badge
                        variant={
                          p.status === "APPROVED"
                            ? "success"
                            : p.status === "REJECTED"
                              ? "danger"
                              : "warning"
                        }
                      >
                        {p.status}
                      </Badge>
                      {p.status === "PENDING" ? (
                        <>
                          <Button
                            variant="primary"
                            size="sm"
                            onClick={() => setPaymentModal({ payment: p, aprobar: true })}
                          >
                            <IconCheck size={16} stroke={2} aria-hidden="true" />
                            <span>Aprobar y Activar</span>
                          </Button>
                          <Button
                            variant="danger"
                            size="sm"
                            onClick={() => {
                              setRejectReason("Referencia no encontrada");
                              setPaymentModal({ payment: p, aprobar: false });
                            }}
                          >
                            <IconX size={16} stroke={2} aria-hidden="true" />
                            <span>Rechazar</span>
                          </Button>
                        </>
                      ) : null}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </Card>
      ) : activeTab === "usuarios" ? (
        <Card padding="none">
          <div className="card-header">
            <h2 className="card-title">Suscriptores ({usersList.length})</h2>
            <div className="admin-toolbar">
              <select
                className="select admin-select-compact"
                aria-label="Filtrar estado de suscriptores"
                value={userStatus}
                onChange={(e) => setUserStatus(e.target.value)}
              >
                <option value="TODOS">Todos</option>
                <option value="PENDING_APPROVAL">Pendientes de aprobación</option>
                <option value="ACTIVE">Activos</option>
                <option value="EXPIRED">Vencidos / Mora</option>
                <option value="SUSPENDED">Suspendidos</option>
              </select>
              <input
                type="search"
                className="input admin-search-compact"
                aria-label="Buscar correo o nombre"
                placeholder="Buscar correo o nombre..."
                value={userSearch}
                onChange={(e) => setUserSearch(e.target.value)}
              />
            </div>
          </div>

          <div className="card-stack">
            {usersQuery.isLoading ? (
              <Skeleton rows={4} label="Cargando suscriptores..." />
            ) : usersList.length === 0 ? (
              <div className="empty-state">
                <p>No se encontraron usuarios con este filtro.</p>
              </div>
            ) : (
              usersList.map((usr) => (
                <div key={usr.id} className="admin-card-item">
                  <div className="featured-row">
                    <div>
                      <div className="filter-bar">
                        <strong className="team-name">{usr.nombre}</strong>
                        <span className="team-meta">({usr.email})</span>
                        <Badge
                          variant={
                            usr.status === "ACTIVE"
                              ? "success"
                              : usr.status === "PENDING_APPROVAL"
                                ? "warning"
                                : "danger"
                          }
                        >
                          {usr.status}
                        </Badge>
                        <Badge variant="neutral">
                          {(usr.plan_code || "basico").toUpperCase()}
                        </Badge>
                      </div>
                      <div className="team-meta mono">
                        Vence: {usr.expires_at ? usr.expires_at.slice(0, 10) : "—"} · Banca:{" "}
                        {formatUsd(usr.bankroll ?? 0)} · Chat: {usr.ai_usado_mes ?? 0}/
                        {usr.ai_monthly_limit ?? 0} (+{usr.extra_ai_credits ?? 0} extra) ·
                        Tickets: {usr.total_tickets ?? 0}
                      </div>
                    </div>

                    {usr.role === "admin" ? (
                      <Badge variant="accent">ADMIN</Badge>
                    ) : (
                      <div className="filter-bar">
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => {
                            setApprovePlan(usr.plan_code || "pro");
                            setApproveDays("30");
                            setUserModal({ type: "approve", user: usr });
                          }}
                        >
                          <IconCheck size={16} stroke={2} aria-hidden="true" />
                          <span>+30d / Activar</span>
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => {
                            setCreditsDelta("20");
                            setUserModal({ type: "credits", user: usr });
                          }}
                        >
                          <IconCoins size={16} stroke={1.5} aria-hidden="true" />
                          <span>+Créditos</span>
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setUserModal({ type: "expire", user: usr })}
                        >
                          <IconClock size={16} stroke={1.5} aria-hidden="true" />
                          <span>Mora</span>
                        </Button>
                        <Button
                          variant="danger"
                          size="sm"
                          onClick={() => setUserModal({ type: "suspend", user: usr })}
                        >
                          <IconBan size={16} stroke={1.5} aria-hidden="true" />
                          <span>Suspender</span>
                        </Button>
                      </div>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </Card>
      ) : activeTab === "planes" ? (
        <div className="dashboard-primary">
          <Card padding="none">
            <div className="card-header">
              <h2 className="card-title">
                <IconGift size={16} stroke={2} aria-hidden="true" />
                <span>Programa de Referidos y Rebajas</span>
              </h2>
              <div className="filter-bar">
                <Badge variant="success">
                  Aprobados: {referralsQuery.data?.total_aprobados ?? 0}
                </Badge>
                <Badge variant="warning">
                  Pendientes: {referralsQuery.data?.total_pendientes ?? 0}
                </Badge>
                <Badge variant="info">
                  Rebajas: {formatUsd(referralsQuery.data?.descuentos_otorgados_usd ?? 0)}
                </Badge>
              </div>
            </div>

            <div className="card-stack">
              <div className="split-3">
                <Input
                  id="adm-ref-reward"
                  label="Rebaja al invitador (%)"
                  type="number"
                  min="0"
                  max="100"
                  value={refReward}
                  onChange={(e) => setRefReward(e.target.value)}
                />
                <Input
                  id="adm-ref-welcome"
                  label="Bienvenida al invitado (%)"
                  type="number"
                  min="0"
                  max="100"
                  value={refWelcome}
                  onChange={(e) => setRefWelcome(e.target.value)}
                />
                <Input
                  id="adm-ref-max"
                  label="Tope acumulable (%)"
                  type="number"
                  min="0"
                  max="100"
                  value={refMax}
                  onChange={(e) => setRefMax(e.target.value)}
                />
              </div>

              <div>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={saveRefConfigMutation.isPending}
                  onClick={() => saveRefConfigMutation.mutate()}
                >
                  <IconDeviceFloppy size={16} stroke={2} aria-hidden="true" />
                  <span>Guardar Reglas de Referidos</span>
                </Button>
              </div>
            </div>
          </Card>

          {plansQuery.isLoading ? (
            <Card padding="none">
              <Skeleton rows={4} label="Cargando planes..." />
            </Card>
          ) : (
            plansList.map((plan) => {
              const draft = planDrafts[plan.code] ?? {
                precio: Number(plan.precio_mensual_usd).toFixed(2),
                aiLimit: String(plan.ai_monthly_limit ?? 15),
                allLeagues: false,
                leagues: [],
              };
              const updateDraft = (patch: Partial<PlanDraft>) => {
                setPlanDrafts((prev) => ({
                  ...prev,
                  [plan.code]: { ...draft, ...patch },
                }));
              };
              const toggleLeague = (slug: string) => {
                const exists = draft.leagues.includes(slug);
                const next = exists
                  ? draft.leagues.filter((x) => x !== slug)
                  : [...draft.leagues, slug];
                updateDraft({ allLeagues: false, leagues: next });
              };

              return (
                <Card key={plan.code} padding="none">
                  <div className="card-header">
                    <div className="filter-bar">
                      <h3 className="card-title">{plan.nombre}</h3>
                      <Badge variant="info">{plan.code.toUpperCase()}</Badge>
                    </div>
                    <div className="admin-toolbar">
                      <label className="meta-inline team-meta">
                        <span>Precio USD</span>
                        <input
                          type="number"
                          min="0"
                          step="1"
                          className="input admin-num-input"
                          value={draft.precio}
                          onChange={(e) => updateDraft({ precio: e.target.value })}
                        />
                      </label>
                      <label className="meta-inline team-meta">
                        <span>Chat/mes</span>
                        <input
                          type="number"
                          min="0"
                          step="5"
                          className="input admin-num-input"
                          value={draft.aiLimit}
                          onChange={(e) => updateDraft({ aiLimit: e.target.value })}
                        />
                      </label>
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={savePlanMutation.isPending}
                        onClick={() => savePlanMutation.mutate({ code: plan.code, draft })}
                      >
                        <IconDeviceFloppy size={16} stroke={2} aria-hidden="true" />
                        <span>Guardar Plan</span>
                      </Button>
                    </div>
                  </div>

                  <div className="card-stack">
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={draft.allLeagues}
                        onChange={(e) => updateDraft({ allLeagues: e.target.checked })}
                      />
                      <strong>Incluir TODAS las ligas activas y futuras</strong>
                    </label>

                    <div className="league-check-grid">
                      {leagues.map((lg) => (
                        <label key={`${plan.code}-${lg.slug}`} className="league-check-pill">
                          <input
                            type="checkbox"
                            checked={draft.allLeagues || draft.leagues.includes(lg.slug)}
                            onChange={() => toggleLeague(lg.slug)}
                          />
                          <span>{lg.nombre}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                </Card>
              );
            })
          )}
        </div>
      ) : (
        <div className="dashboard-primary">
          <Card padding="none">
            <div className="card-header">
              <h2 className="card-title">
                <IconBug size={16} stroke={2} aria-hidden="true" />
                <span>Registro Interno de Errores ({openErrorsCount} abiertos)</span>
              </h2>
              <select
                className="select admin-select-compact"
                aria-label="Filtrar estado de errores internos"
                value={errorFilter}
                onChange={(e) => setErrorFilter(e.target.value)}
              >
                <option value="ABIERTO">Abiertos</option>
                <option value="RESUELTO">Resueltos</option>
                <option value="TODOS">Todos</option>
              </select>
            </div>

            <div className="card-stack">
              {errorsQuery.isLoading ? (
                <Skeleton rows={3} label="Cargando telemetría de errores..." />
              ) : sysErrors.length === 0 ? (
                <div className="empty-state">
                  <p>Sin errores internos registrados en este filtro.</p>
                </div>
              ) : (
                sysErrors.map((errRow) => (
                  <div key={errRow.id} className="admin-card-item">
                    <div className="featured-row">
                      <div className="filter-bar">
                        <Badge variant={errRow.estado === "ABIERTO" ? "danger" : "success"}>
                          {errRow.estado}
                        </Badge>
                        <Badge variant="neutral">{errRow.origen}</Badge>
                        <strong className="mono">{errRow.codigo}</strong>
                        <span className="team-meta mono">×{errRow.ocurrencias}</span>
                      </div>
                      <div className="meta-inline">
                        <span className="team-meta mono">
                          {(errRow.ultima_vez_at || "").replace("T", " ").slice(0, 19)}
                        </span>
                        {errRow.estado === "ABIERTO" ? (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={resolveErrorMutation.isPending}
                            onClick={() => resolveErrorMutation.mutate(errRow.id)}
                          >
                            <IconCheck size={16} stroke={2} aria-hidden="true" />
                            <span>Marcar resuelto</span>
                          </Button>
                        ) : null}
                      </div>
                    </div>
                    <div className="team-meta">
                      {errRow.endpoint_o_vista ? (
                        <strong className="mono">{errRow.endpoint_o_vista} · </strong>
                      ) : null}
                      <span>{errRow.mensaje_tecnico}</span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card padding="none">
            <div className="card-header">
              <h2 className="card-title">
                <IconClipboardList size={16} stroke={2} aria-hidden="true" />
                <span>Auditoría Administrativa ({auditLogs.length})</span>
              </h2>
            </div>

            <div className="card-stack">
              {auditQuery.isLoading ? (
                <Skeleton rows={3} label="Cargando auditoría..." />
              ) : auditLogs.length === 0 ? (
                <div className="empty-state">
                  <p>Sin eventos de auditoría registrados.</p>
                </div>
              ) : (
                <div className="admin-audit-list">
                  {auditLogs.map((a, idx) => (
                    <div key={`${a.id ?? idx}-${a.created_at ?? ""}`} className="admin-audit-row">
                      <span>
                        <strong>{a.accion}</strong> ·{" "}
                        {a.admin_email || String(a.admin_user_id ?? "admin")} →{" "}
                        {a.target_email || String(a.target_user_id ?? "—")}
                      </span>
                      <span className="team-meta mono">
                        {(a.created_at || "").replace("T", " ").slice(0, 19)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>
        </div>
      )}

      <Modal
        open={paymentModal !== null}
        title={paymentModal?.aprobar ? "Aprobar pago y activar plan" : "Rechazar pago"}
        onClose={() => setPaymentModal(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setPaymentModal(null)}>
              Cancelar
            </Button>
            <Button
              variant={paymentModal?.aprobar ? "primary" : "danger"}
              disabled={reviewPaymentMutation.isPending}
              onClick={() => {
                if (paymentModal) {
                  reviewPaymentMutation.mutate({
                    pid: paymentModal.payment.id,
                    aprobar: paymentModal.aprobar,
                    reason: rejectReason.trim() || "Rechazado por administración",
                  });
                }
              }}
            >
              {reviewPaymentMutation.isPending ? "Procesando..." : "Confirmar"}
            </Button>
          </>
        }
      >
        <p>
          Confirmar decisión sobre pago #{paymentModal?.payment.id} de{" "}
          <strong>{paymentModal?.payment.user_email}</strong> (
          {formatUsd(paymentModal?.payment.monto_usd ?? 0)}).
        </p>
        {paymentModal && !paymentModal.aprobar ? (
          <Input
            id="admin-reject-reason"
            label="Motivo del rechazo"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
          />
        ) : null}
      </Modal>

      <Modal
        open={userModal !== null}
        title={
          userModal?.type === "approve"
            ? "Activar o renovar suscripción"
            : userModal?.type === "credits"
              ? "Otorgar créditos de Chat Analista"
              : userModal?.type === "expire"
                ? "Marcar cuenta en mora"
                : "Suspender cuenta"
        }
        onClose={() => setUserModal(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setUserModal(null)}>
              Cancelar
            </Button>
            <Button
              variant={userModal?.type === "suspend" ? "danger" : "primary"}
              disabled={userActionMutation.isPending}
              onClick={() => {
                if (userModal) userActionMutation.mutate(userModal);
              }}
            >
              {userActionMutation.isPending ? "Procesando..." : "Confirmar"}
            </Button>
          </>
        }
      >
        {userModal?.type === "approve" ? (
          <>
            <p>
              Usuario: <strong>{userModal.user.email}</strong>
            </p>
            <div className="two-col-grid">
              <div className="field">
                <label className="field-label" htmlFor="adm-usr-plan">
                  Plan
                </label>
                <select
                  id="adm-usr-plan"
                  className="select"
                  value={approvePlan}
                  onChange={(e) => setApprovePlan(e.target.value)}
                >
                  <option value="basico">Básico</option>
                  <option value="pro">Pro</option>
                  <option value="vip">VIP</option>
                </select>
              </div>
              <Input
                id="adm-usr-days"
                label="Días a sumar"
                type="number"
                min="1"
                value={approveDays}
                onChange={(e) => setApproveDays(e.target.value)}
              />
            </div>
          </>
        ) : userModal?.type === "credits" ? (
          <>
            <p>
              Usuario: <strong>{userModal.user.email}</strong>
            </p>
            <Input
              id="adm-usr-credits"
              label="Créditos adicionales a sumar"
              type="number"
              value={creditsDelta}
              onChange={(e) => setCreditsDelta(e.target.value)}
            />
          </>
        ) : userModal?.type === "expire" ? (
          <p>
            Se marcará a <strong>{userModal.user.email}</strong> como vencida/mora y perderá el
            acceso inmediato.
          </p>
        ) : userModal?.type === "suspend" ? (
          <p>
            Se suspenderá permanentemente a <strong>{userModal.user.email}</strong> y se cerrarán
            sus sesiones activas.
          </p>
        ) : null}
      </Modal>
    </div>
  );
}

export default AdminPage;
