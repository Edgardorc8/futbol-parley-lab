import { IconFlag } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Banner } from "../../components/ui/Banner";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import { Skeleton } from "../../components/ui/Skeleton";
import { todayIsoDate } from "../../utils/format";

interface ResultRow {
  game_id?: string;
  fecha?: string;
  liga?: string;
  partido?: string;
  home?: string;
  away?: string;
  marcador?: string;
  estado?: string;
}

interface ResultsResponse {
  partidos?: ResultRow[];
  resultados?: ResultRow[];
}

export function ResultsPage() {
  const [fecha, setFecha] = useState(todayIsoDate());

  const query = useQuery<ResultsResponse>({
    queryKey: ["results", fecha],
    queryFn: ({ signal }) =>
      apiRequest<ResultsResponse>(`/api/v1/resultados?fecha=${encodeURIComponent(fecha)}`, {
        signal,
      }),
    staleTime: 60_000,
  });

  const rows = query.data?.partidos ?? query.data?.resultados ?? [];

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Resultados</h1>
          <p className="page-subtitle">Marcadores oficiales liquidados por jornada</p>
        </div>
        <Input
          id="results-fecha"
          label="Fecha"
          type="date"
          value={fecha}
          onChange={(e) => setFecha(e.target.value)}
        />
      </div>

      {query.isLoading ? (
        <Card padding="none">
          <Skeleton rows={6} label="Cargando resultados..." />
        </Card>
      ) : query.error ? (
        <Banner
          variant="danger"
          codigo={toApiClientError(query.error).codigo}
          mensaje={toApiClientError(query.error).mensaje}
          accion={toApiClientError(query.error).accion}
          onRetry={() => void query.refetch()}
        />
      ) : rows.length === 0 ? (
        <Card padding="none">
          <div className="empty-state">
            <IconFlag size={24} stroke={1.5} aria-hidden="true" />
            <p>Sin partidos finalizados para esta fecha.</p>
          </div>
        </Card>
      ) : (
        <Card padding="none">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Fecha</th>
                  <th scope="col">Liga</th>
                  <th scope="col">Partido</th>
                  <th scope="col" className="col-num">
                    Marcador
                  </th>
                  <th scope="col">Estado</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, idx) => (
                  <tr key={r.game_id ?? idx}>
                    <td className="mono">{r.fecha || fecha}</td>
                    <td>{r.liga || "—"}</td>
                    <td>{r.partido || `${r.home ?? ""} vs ${r.away ?? ""}`}</td>
                    <td className="col-num">{r.marcador || "—"}</td>
                    <td>{r.estado || "FINAL"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

export default ResultsPage;
