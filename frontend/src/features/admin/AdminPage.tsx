import { IconCheck, IconShield, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Modal } from "../../components/ui/Modal";
import { Skeleton } from "../../components/ui/Skeleton";
import type { AdminMetrics } from "../../types/api";
import { formatUsd } from "../../utils/format";

interface PendingPayment {
  id: number;
  user_email: string;
  user_nombre: string;
  plan_code: string;
  monto_usd: number;
  metodo: string;
  referencia: string;
  status: string;
}

export function AdminPage() {
  const queryClient = useQueryClient();
  const [confirmAction, setConfirmAction] = useState<{
    payment: PendingPayment;
    decision: "APPROVE" | "REJECT";
  } | null>(null);

  const metricsQuery = useQuery<AdminMetrics>({
    queryKey: ["admin-metrics"],
    queryFn: ({ signal }) => apiRequest<AdminMetrics>("/api/v1/admin/metrics", { signal }),
    staleTime: 60_000,
  });

  const paymentsQuery = useQuery<{ payments?: PendingPayment[] }>({
    queryKey: ["admin-payments"],
    queryFn: ({ signal }) =>
      apiRequest<{ payments?: PendingPayment[] }>("/api/v1/admin/payments?status=PENDING", {
        signal,
      }),
    staleTime: 30_000,
  });

  const reviewMutation = useMutation({
    mutationFn: ({ pid, decision }: { pid: number; decision: "APPROVE" | "REJECT" }) =>
      apiRequest(`/api/v1/admin/payments/${pid}/review`, {
        method: "POST",
        body: { decision },
      }),
    onSuccess: () => {
      setConfirmAction(null);
      void queryClient.invalidateQueries({ queryKey: ["admin-payments"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-metrics"] });
    },
  });

  const metrics = metricsQuery.data;
  const payments = paymentsQuery.data?.payments ?? [];

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Panel Administrativo</h1>
          <p className="page-subtitle">Suscripciones activas, aprobaciones y cobros</p>
        </div>
        <Badge variant="accent">
          <IconShield size={16} stroke={2} aria-hidden="true" />
          <span>Admin</span>
        </Badge>
      </div>

      {metricsQuery.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(metricsQuery.error).codigo}
          mensaje={toApiClientError(metricsQuery.error).mensaje}
          accion={toApiClientError(metricsQuery.error).accion}
          onRetry={() => void metricsQuery.refetch()}
        />
      ) : metricsQuery.isLoading ? (
        <Card padding="none">
          <Skeleton rows={2} label="Cargando métricas administrativas..." />
        </Card>
      ) : metrics ? (
        <div className="kpi-grid">
          <Card padding="sm">
            <div className="kpi-label">Suscriptores activos</div>
            <div className="kpi-value text-positive">{metrics.activos}</div>
          </Card>
          <Card padding="sm">
            <div className="kpi-label">En espera aprobación</div>
            <div className="kpi-value">{metrics.pendientes}</div>
            <div className="kpi-meta">Pagos pendientes: {metrics.pagos_pendientes}</div>
          </Card>
          <Card padding="sm">
            <div className="kpi-label">Vencidos / suspendidos</div>
            <div className="kpi-value text-negative">
              {metrics.vencidos + metrics.suspendidos}
            </div>
          </Card>
          <Card padding="sm">
            <div className="kpi-label">Ingresos mes</div>
            <div className="kpi-value">{formatUsd(metrics.ingresos_mes_usd)}</div>
            <div className="kpi-meta">Total: {formatUsd(metrics.ingresos_total_usd)}</div>
          </Card>
        </div>
      ) : null}

      <Card padding="none">
        <div className="card-header">
          <h2 className="card-title">Pagos pendientes por revisar ({payments.length})</h2>
        </div>

        {paymentsQuery.isLoading ? (
          <Skeleton rows={4} label="Cargando pagos pendientes..." />
        ) : payments.length === 0 ? (
          <div className="empty-state">
            <p>No hay pagos pendientes de aprobación.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Usuario</th>
                  <th scope="col">Plan</th>
                  <th scope="col">Método / Referencia</th>
                  <th scope="col" className="col-num">
                    Monto
                  </th>
                  <th scope="col">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {payments.map((pay) => (
                  <tr key={pay.id}>
                    <td>
                      <div className="team-cell">
                        <span>{pay.user_nombre}</span>
                        <span className="team-meta">{pay.user_email}</span>
                      </div>
                    </td>
                    <td>{pay.plan_code}</td>
                    <td className="mono">
                      {pay.metodo} · {pay.referencia}
                    </td>
                    <td className="col-num">{formatUsd(pay.monto_usd)}</td>
                    <td>
                      <div className="filter-bar">
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() =>
                            setConfirmAction({ payment: pay, decision: "APPROVE" })
                          }
                        >
                          <IconCheck size={16} stroke={2} aria-hidden="true" />
                          <span>Aprobar</span>
                        </Button>
                        <Button
                          variant="danger"
                          size="sm"
                          onClick={() =>
                            setConfirmAction({ payment: pay, decision: "REJECT" })
                          }
                        >
                          <IconX size={16} stroke={2} aria-hidden="true" />
                          <span>Rechazar</span>
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal
        open={confirmAction !== null}
        title={
          confirmAction?.decision === "APPROVE" ? "Aprobar pago" : "Rechazar pago"
        }
        onClose={() => setConfirmAction(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmAction(null)}>
              Cancelar
            </Button>
            <Button
              variant={confirmAction?.decision === "APPROVE" ? "primary" : "danger"}
              disabled={reviewMutation.isPending}
              onClick={() => {
                if (confirmAction) {
                  reviewMutation.mutate({
                    pid: confirmAction.payment.id,
                    decision: confirmAction.decision,
                  });
                }
              }}
            >
              {reviewMutation.isPending ? "Procesando..." : "Confirmar"}
            </Button>
          </>
        }
      >
        <p>
          Confirmar decisión sobre pago #{confirmAction?.payment.id} de{" "}
          {confirmAction?.payment.user_email} ({formatUsd(confirmAction?.payment.monto_usd)}).
        </p>
      </Modal>
    </div>
  );
}

export default AdminPage;
