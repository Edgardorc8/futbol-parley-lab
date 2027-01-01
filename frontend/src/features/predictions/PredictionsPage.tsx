import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Button } from "../../components/ui/Button";
import { Input } from "../../components/ui/Input";
import type { PickItem, PicksPage } from "../../types/api";
import { todayIsoDate } from "../../utils/format";
import { buildLegKey, useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";
import { PickTable } from "./PickTable";

export function PredictionsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { legs, combinedOdds, combinedProb, addLeg, removeLeg, clearLegs, hasLeg } = useBetSlip();

  const [fecha, setFecha] = useState(todayIsoDate());
  const [liga, setLiga] = useState("");
  const [soloRecomendados, setSoloRecomendados] = useState(false);
  const [cursor, setCursor] = useState<string | null>(null);

  const queryParams = useMemo(() => {
    const sp = new URLSearchParams();
    sp.set("limit", "50");
    if (fecha) {
      sp.set("fecha_desde", fecha);
      sp.set("fecha_hasta", fecha);
    }
    if (liga) sp.set("liga", liga);
    if (soloRecomendados) sp.set("solo_recomendados", "true");
    if (cursor) sp.set("cursor", cursor);
    return sp.toString();
  }, [fecha, liga, soloRecomendados, cursor]);

  const picksQuery = useQuery<PicksPage>({
    queryKey: ["picks", queryParams],
    queryFn: ({ signal }) => apiRequest<PicksPage>(`/api/v1/picks?${queryParams}`, { signal }),
    staleTime: 60_000,
  });

  const handleTogglePick = (pick: PickItem) => {
    const cuota = pick.cuota_ejecutable ?? pick.cuota ?? 1.0;
    addLeg({
      partido: pick.partido || pick.game_id,
      mercado: pick.mercado_canonico || pick.mercado,
      seleccion: pick.seleccion,
      cuota,
      fecha: pick.fecha,
      game_id: pick.game_id,
      prob_real: pick.prob_real,
    });
  };

  const isSelected = (pick: PickItem) =>
    hasLeg({
      partido: pick.partido || pick.game_id,
      mercado: pick.mercado_canonico || pick.mercado,
      seleccion: pick.seleccion,
    });

  const picks = picksQuery.data?.items ?? [];

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">Predicciones de la jornada</h1>
            <p className="page-subtitle">Cuotas ejecutables, probabilidad del modelo y EV</p>
          </div>
          <div className="filter-bar">
            <Input
              id="pred-fecha"
              label="Fecha"
              type="date"
              value={fecha}
              onChange={(e) => {
                setFecha(e.target.value);
                setCursor(null);
              }}
            />
            <Input
              id="pred-liga"
              label="Liga"
              type="text"
              placeholder="Ej. eng.1"
              value={liga}
              onChange={(e) => {
                setLiga(e.target.value);
                setCursor(null);
              }}
            />
          </div>
        </div>

        <div className="filter-bar">
          <button
            type="button"
            className={`pill-filter ${!soloRecomendados ? "is-active" : ""}`}
            onClick={() => {
              setSoloRecomendados(false);
              setCursor(null);
            }}
          >
            Todos
          </button>
          <button
            type="button"
            className={`pill-filter ${soloRecomendados ? "is-active" : ""}`}
            onClick={() => {
              setSoloRecomendados(true);
              setCursor(null);
            }}
          >
            Solo recomendados
          </button>
        </div>

        <PickTable
          picks={picks}
          isLoading={picksQuery.isLoading}
          error={picksQuery.error ? toApiClientError(picksQuery.error) : null}
          onRetry={() => void picksQuery.refetch()}
          onOpenMatch={(gid) => navigate(`/partido/${encodeURIComponent(gid)}`)}
          onTogglePick={handleTogglePick}
          isPickSelected={isSelected}
          onEmptyAction={() => {
            setFecha("");
            setLiga("");
            setSoloRecomendados(false);
            setCursor(null);
          }}
          emptyActionLabel="Ver últimas jornadas"
        />

        {picksQuery.data?.has_more && picksQuery.data.next_cursor ? (
          <div className="filter-bar">
            <Button
              variant="secondary"
              onClick={() => setCursor(picksQuery.data?.next_cursor ?? null)}
            >
              Cargar siguiente página
            </Button>
          </div>
        ) : null}
      </div>

      <aside className="dashboard-aside" aria-label="Boleta activa">
        <TicketForm
          legs={legs}
          combinedOdds={combinedOdds}
          combinedProb={combinedProb}
          onRemoveLeg={(k) => removeLeg(k)}
          onClearLegs={clearLegs}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ["tickets"] });
          }}
        />
      </aside>
    </div>
  );
}

export { buildLegKey };
