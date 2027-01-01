import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Input } from "../../components/ui/Input";
import type { PickItem, PicksPage } from "../../types/api";
import { todayIsoDate } from "../../utils/format";
import { PickTable } from "../predictions/PickTable";
import { useBetSlip } from "../tickets/BetSlipContext";

export function BestPicksPage() {
  const navigate = useNavigate();
  const { addLeg, hasLeg } = useBetSlip();
  const [fecha, setFecha] = useState(todayIsoDate());

  const sp = new URLSearchParams({ limit: "50", solo_recomendados: "true" });
  if (fecha) {
    sp.set("fecha_desde", fecha);
    sp.set("fecha_hasta", fecha);
  }

  // Polling 30s solo con pestaña visible (AGENTS.md §17)
  const picksQuery = useQuery<PicksPage>({
    queryKey: ["best-picks", fecha],
    queryFn: ({ signal }) => apiRequest<PicksPage>(`/api/v1/picks?${sp.toString()}`, { signal }),
    staleTime: 30_000,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const handleToggle = (pick: PickItem) => {
    addLeg({
      partido: pick.partido || pick.game_id,
      mercado: pick.mercado_canonico || pick.mercado,
      seleccion: pick.seleccion,
      cuota: pick.cuota_ejecutable ?? pick.cuota ?? 1.0,
      fecha: pick.fecha,
      game_id: pick.game_id,
      prob_real: pick.prob_real,
    });
  };

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Mejores Picks</h1>
          <p className="page-subtitle">Selecciones recomendadas con valor esperado positivo y seguimiento CLV</p>
        </div>
        <Input
          id="best-picks-fecha"
          label="Fecha"
          type="date"
          value={fecha}
          onChange={(e) => setFecha(e.target.value)}
        />
      </div>

      <PickTable
        picks={picksQuery.data?.items ?? []}
        isLoading={picksQuery.isLoading}
        error={picksQuery.error ? toApiClientError(picksQuery.error) : null}
        onRetry={() => void picksQuery.refetch()}
        onOpenMatch={(gid) => navigate(`/partido/${encodeURIComponent(gid)}`)}
        onTogglePick={handleToggle}
        isPickSelected={(p) =>
          hasLeg({
            partido: p.partido || p.game_id,
            mercado: p.mercado_canonico || p.mercado,
            seleccion: p.seleccion,
          })
        }
        onEmptyAction={() => setFecha("")}
        emptyActionLabel="Ver todos los días"
      />
    </div>
  );
}

export default BestPicksPage;
