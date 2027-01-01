import { IconHistory, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import { Modal } from "../../components/ui/Modal";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { TicketItem, TicketsPage } from "../../types/api";
import { formatOdds, formatUsd } from "../../utils/format";

function ticketBadge(resultado: string): "success" | "danger" | "warning" | "neutral" {
  const up = resultado.toUpperCase();
  if (up === "GANADA") return "success";
  if (up === "PERDIDA") return "danger";
  if (up === "PENDIENTE") return "warning";
  return "neutral";
}

export function HistoryPage() {
  const queryClient = useQueryClient();
  const [fecha, setFecha] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<TicketItem | null>(null);

  const sp = new URLSearchParams({ limit: "50" });
  if (fecha) {
    sp.set("fecha_desde", fecha);
    sp.set("fecha_hasta", fecha);
  }
  if (cursor) sp.set("cursor", cursor);

  const ticketsQuery = useQuery<TicketsPage>({
    queryKey: ["tickets", fecha, cursor],
    queryFn: ({ signal }) =>
      apiRequest<TicketsPage>(`/api/v1/tickets?${sp.toString()}`, { signal }),
    staleTime: 60_000,
  });

  const deleteMutation = useMutation({
    mutationFn: (tid: number) =>
      apiRequest(`/api/v1/tickets/${tid}`, { method: "DELETE" }),
    onSuccess: () => {
      setPendingDelete(null);
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
  });

  const items = ticketsQuery.data?.items ?? [];
  const showSkeleton = useMinimumSkeleton(ticketsQuery.isLoading, 200);

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Historial y Tickets</h1>
          <p className="page-subtitle">Seguimiento de boletas simples y combinadas</p>
        </div>
        <Input
          id="hist-fecha"
          label="Filtrar por fecha"
          type="date"
          value={fecha}
          onChange={(e) => {
            setFecha(e.target.value);
            setCursor(null);
          }}
        />
      </div>

      {deleteMutation.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(deleteMutation.error).codigo}
          mensaje={toApiClientError(deleteMutation.error).mensaje}
          accion={toApiClientError(deleteMutation.error).accion}
        />
      ) : null}

      {showSkeleton && items.length === 0 ? (
        <Card padding="none">
          <Skeleton rows={5} label="Cargando historial de tickets..." />
        </Card>
      ) : ticketsQuery.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(ticketsQuery.error).codigo}
          mensaje={toApiClientError(ticketsQuery.error).mensaje}
          accion={toApiClientError(ticketsQuery.error).accion}
          onRetry={() => void ticketsQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <Card padding="none">
          <div className="empty-state">
            <IconHistory size={24} stroke={1.5} aria-hidden="true" />
            <p>Aún no tienes tickets registrados para esta fecha.</p>
            {fecha ? (
              <Button variant="secondary" size="sm" onClick={() => setFecha("")}>
                Ver todo el historial
              </Button>
            ) : null}
          </div>
        </Card>
      ) : (
        <Card padding="none">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Fecha</th>
                  <th scope="col">Selecciones</th>
                  <th scope="col" className="col-num">
                    Stake
                  </th>
                  <th scope="col" className="col-num">
                    Cuota
                  </th>
                  <th scope="col" className="col-num">
                    Beneficio
                  </th>
                  <th scope="col">Estado</th>
                  <th scope="col">Acción</th>
                </tr>
              </thead>
              <tbody>
                {items.map((tk) => (
                  <tr key={tk.id}>
                    <td className="mono">{tk.fecha}</td>
                    <td>
                      <div className="team-cell">
                        <span>
                          {tk.patas.map((p) => p.seleccion).join(" + ") || `Ticket #${tk.id}`}
                        </span>
                        {tk.notas ? <span className="team-meta">{tk.notas}</span> : null}
                      </div>
                    </td>
                    <td className="col-num">{formatUsd(tk.stake)}</td>
                    <td className="col-num">{formatOdds(tk.cuota_total)}</td>
                    <td className="col-num">
                      <span
                        className={
                          tk.beneficio > 0
                            ? "text-positive"
                            : tk.beneficio < 0
                              ? "text-negative"
                              : "text-muted"
                        }
                      >
                        {formatUsd(tk.beneficio)}
                      </span>
                    </td>
                    <td>
                      <Badge variant={ticketBadge(tk.resultado)}>{tk.resultado}</Badge>
                    </td>
                    <td>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={`Eliminar ticket ${tk.id}`}
                        onClick={() => setPendingDelete(tk)}
                      >
                        <IconTrash size={16} stroke={2} aria-hidden="true" />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {ticketsQuery.data?.has_more && ticketsQuery.data.next_cursor ? (
        <div className="filter-bar">
          <Button
            variant="secondary"
            onClick={() => setCursor(ticketsQuery.data?.next_cursor ?? null)}
          >
            Cargar más tickets
          </Button>
        </div>
      ) : null}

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
  );
}

export default HistoryPage;
