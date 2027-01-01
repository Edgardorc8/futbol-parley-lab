import { IconBallFootball, IconCheck, IconPlus } from "@tabler/icons-react";
import type { ApiClientError } from "../../api/errors";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton, useMinimumSkeleton } from "../../components/ui/Skeleton";
import type { PickItem } from "../../types/api";
import { formatOdds, formatPct, formatSignedPct } from "../../utils/format";

export interface PickTableProps {
  picks: PickItem[];
  isLoading?: boolean;
  error?: ApiClientError | null;
  onRetry?: () => void;
  onOpenMatch?: (gameId: string) => void;
  onTogglePick?: (pick: PickItem) => void;
  isPickSelected?: (pick: PickItem) => boolean;
  onEmptyAction?: () => void;
  emptyActionLabel?: string;
}

function resultBadgeVariant(resultado: string): "success" | "danger" | "warning" | "neutral" {
  const up = resultado.toUpperCase();
  if (up === "GANADA") return "success";
  if (up === "PERDIDA") return "danger";
  if (up === "PENDIENTE") return "warning";
  return "neutral";
}

export function PickTable({
  picks,
  isLoading = false,
  error = null,
  onRetry,
  onOpenMatch,
  onTogglePick,
  isPickSelected,
  onEmptyAction,
  emptyActionLabel = "Recargar jornada",
}: PickTableProps) {
  const showSkeleton = useMinimumSkeleton(isLoading, 200);

  if (showSkeleton && picks.length === 0) {
    return (
      <Card padding="none">
        <Skeleton rows={6} label="Cargando pronósticos..." />
      </Card>
    );
  }

  if (error) {
    return (
      <Banner
        variant="danger"
        codigo={error.codigo}
        mensaje={error.mensaje}
        accion={error.accion}
        onRetry={onRetry}
      />
    );
  }

  if (picks.length === 0) {
    return (
      <Card padding="none">
        <div className="empty-state">
          <IconBallFootball size={24} stroke={1.5} aria-hidden="true" />
          <p>No hay pronósticos disponibles para este filtro.</p>
          {onEmptyAction ? (
            <Button variant="secondary" size="sm" onClick={onEmptyAction}>
              {emptyActionLabel}
            </Button>
          ) : null}
        </div>
      </Card>
    );
  }

  return (
    <Card padding="none">
      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Partido</th>
              <th scope="col">Mercado / Selección</th>
              <th scope="col" className="col-num">
                Prob.
              </th>
              <th scope="col" className="col-num">
                Cuota
              </th>
              <th scope="col" className="col-num">
                EV
              </th>
              <th scope="col" className="col-num">
                CLV
              </th>
              <th scope="col">Estado</th>
              {onTogglePick ? <th scope="col">Boleta</th> : null}
            </tr>
          </thead>
          <tbody>
            {picks.map((pick) => {
              const selected = isPickSelected ? isPickSelected(pick) : false;
              const odds = pick.cuota_ejecutable ?? pick.cuota;
              return (
                <tr key={pick.id} className="row-clickable">
                  <td>
                    <div className="team-cell">
                      {onOpenMatch ? (
                        <button
                          type="button"
                          className="team-link"
                          onClick={() => onOpenMatch(pick.game_id)}
                        >
                          {pick.partido || pick.game_id}
                        </button>
                      ) : (
                        <span>{pick.partido || pick.game_id}</span>
                      )}
                      <span className="team-meta">
                        {pick.fecha}
                        {pick.hora ? ` · ${pick.hora}` : ""}
                        {pick.liga ? ` · ${pick.liga}` : ""}
                      </span>
                    </div>
                  </td>
                  <td>
                    <div className="team-cell">
                      <span>{pick.seleccion}</span>
                      <span className="team-meta">{pick.mercado_canonico || pick.mercado}</span>
                    </div>
                  </td>
                  <td className="col-num">{formatPct(pick.prob_real)}</td>
                  <td className="col-num">
                    <span className="odds-chip">{formatOdds(odds)}</span>
                  </td>
                  <td className="col-num">
                    <span
                      className={
                        (pick.ev_real ?? 0) > 0
                          ? "text-positive"
                          : (pick.ev_real ?? 0) < 0
                            ? "text-negative"
                            : "text-muted"
                      }
                    >
                      {formatSignedPct(pick.ev_real)}
                    </span>
                  </td>
                  <td className="col-num">{formatSignedPct(pick.clv_cuota_pct)}</td>
                  <td>
                    <Badge variant={resultBadgeVariant(pick.resultado)}>
                      {pick.resultado}
                    </Badge>
                  </td>
                  {onTogglePick ? (
                    <td>
                      <Button
                        variant={selected ? "primary" : "secondary"}
                        size="sm"
                        aria-label={
                          selected
                            ? `Quitar ${pick.seleccion} de la boleta`
                            : `Agregar ${pick.seleccion} a la boleta`
                        }
                        onClick={() => onTogglePick(pick)}
                      >
                        {selected ? (
                          <IconCheck size={16} stroke={2} aria-hidden="true" />
                        ) : (
                          <IconPlus size={16} stroke={2} aria-hidden="true" />
                        )}
                      </Button>
                    </td>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
