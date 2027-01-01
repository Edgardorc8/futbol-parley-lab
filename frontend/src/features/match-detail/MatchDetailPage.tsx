import { IconActivity, IconArrowLeft, IconPlus } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { useOddsStream } from "../../api/useOddsStream";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton } from "../../components/ui/Skeleton";
import type { MatchCard } from "../../types/api";
import { formatOdds, formatPct } from "../../utils/format";
import { useBetSlip } from "../tickets/BetSlipContext";

interface MatchDetailApi {
  partido?: MatchCard;
  resumen?: MatchCard;
}

export function MatchDetailPage() {
  const { gameId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const fechaParam = searchParams.get("fecha") || "";
  const navigate = useNavigate();
  const { addLeg } = useBetSlip();

  const detailQuery = useQuery<MatchDetailApi>({
    queryKey: ["match-detail", gameId, fechaParam],
    queryFn: ({ signal }) => {
      const qs = fechaParam ? `?fecha=${encodeURIComponent(fechaParam)}` : "";
      return apiRequest<MatchDetailApi>(`/api/v1/partido/${encodeURIComponent(gameId)}${qs}`, {
        signal,
      });
    },
    enabled: Boolean(gameId),
    staleTime: 30_000,
  });

  // Stream SSE exclusivo del partido abierto; se cierra automáticamente al salir (§17)
  const stream = useOddsStream(gameId || null);

  const match = detailQuery.data?.partido ?? detailQuery.data?.resumen;

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <Button variant="secondary" size="sm" onClick={() => navigate("/dashboard")}>
          <IconArrowLeft size={16} stroke={2} aria-hidden="true" />
          <span>Volver a predicciones</span>
        </Button>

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

      {stream.retriesExhausted ? (
        <Banner
          variant="warning"
          codigo="ERR_SSE_DESCONECTADO"
          mensaje="Se alcanzó el límite de 5 reintentos para cuotas en vivo."
          accion="Reconecta manualmente para reanudar el stream."
          onRetry={stream.reconnect}
          retryLabel="Reconectar"
        />
      ) : null}

      {detailQuery.isLoading ? (
        <Card padding="none">
          <Skeleton rows={4} label="Cargando detalle del partido..." />
        </Card>
      ) : detailQuery.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(detailQuery.error).codigo}
          mensaje={toApiClientError(detailQuery.error).mensaje}
          accion={toApiClientError(detailQuery.error).accion}
          onRetry={() => void detailQuery.refetch()}
        />
      ) : match ? (
        <Card padding="md">
          <div className="page-header">
            <div>
              <h1 className="page-title">{match.partido}</h1>
              <p className="page-subtitle">
                {match.liga_nombre || match.liga}
                {match.hora ? ` · ${match.hora}` : ""}
              </p>
            </div>
            {match.marcador_pred ? (
              <span className="kpi-value">{match.marcador_pred}</span>
            ) : null}
          </div>
          {typeof match.p_home === "number" ? (
            <div className="kpi-grid">
              <Card padding="sm">
                <div className="kpi-label">Local</div>
                <div className="kpi-value">{formatPct(match.p_home)}</div>
              </Card>
              <Card padding="sm">
                <div className="kpi-label">Empate</div>
                <div className="kpi-value">{formatPct(match.p_draw)}</div>
              </Card>
              <Card padding="sm">
                <div className="kpi-label">Visitante</div>
                <div className="kpi-value">{formatPct(match.p_away)}</div>
              </Card>
              <Card padding="sm">
                <div className="kpi-label">Goles esperados</div>
                <div className="kpi-value">
                  {typeof match.goles_esp === "number" ? match.goles_esp.toFixed(2) : "—"}
                </div>
              </Card>
            </div>
          ) : null}
        </Card>
      ) : null}

      <Card padding="none">
        <div className="card-header">
          <h2 className="card-title">Snapshots de cuotas ({stream.snapshots.length})</h2>
          {stream.updatedAt ? <span className="team-meta mono">{stream.updatedAt}</span> : null}
        </div>
        {stream.snapshots.length === 0 ? (
          <div className="empty-state">
            <p>Sin capturas recientes de cuotas para este partido.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Mercado</th>
                  <th scope="col">Selección</th>
                  <th scope="col">Bookmaker</th>
                  <th scope="col" className="col-num">
                    Cuota
                  </th>
                  <th scope="col">Boleta</th>
                </tr>
              </thead>
              <tbody>
                {stream.snapshots.map((snap) => (
                  <tr key={snap.id}>
                    <td>{snap.mercado}</td>
                    <td>{snap.seleccion}</td>
                    <td>{snap.bookmaker || snap.fuente || "—"}</td>
                    <td className="col-num">
                      <span className="odds-chip">{formatOdds(snap.cuota)}</span>
                    </td>
                    <td>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!snap.cuota}
                        aria-label={`Agregar ${snap.seleccion} a la boleta`}
                        onClick={() =>
                          addLeg({
                            partido: match?.partido || gameId,
                            mercado: snap.mercado,
                            seleccion: snap.seleccion,
                            cuota: snap.cuota ?? 1.0,
                            fecha: snap.fecha,
                            game_id: snap.game_id,
                          })
                        }
                      >
                        <IconPlus size={16} stroke={2} aria-hidden="true" />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
