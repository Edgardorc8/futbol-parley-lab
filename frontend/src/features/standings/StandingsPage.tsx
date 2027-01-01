import { IconChartLine } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Banner } from "../../components/ui/Banner";
import { Card } from "../../components/ui/Card";
import { Skeleton } from "../../components/ui/Skeleton";

interface StandingRow {
  posicion?: number;
  equipo: string;
  logo?: string;
  pj?: number;
  g?: number;
  e?: number;
  p?: number;
  gf?: number;
  gc?: number;
  dg?: number;
  pts?: number;
}

interface StandingsResponse {
  tabla?: StandingRow[];
  clasificacion?: StandingRow[];
}

const LEAGUES = [
  { slug: "eng.1", nombre: "Premier League" },
  { slug: "esp.1", nombre: "LaLiga" },
  { slug: "ita.1", nombre: "Serie A" },
  { slug: "ger.1", nombre: "Bundesliga" },
  { slug: "fra.1", nombre: "Ligue 1" },
  { slug: "por.1", nombre: "Liga Portugal" },
  { slug: "eng.2", nombre: "Championship" },
];

export function StandingsPage() {
  const [slug, setSlug] = useState("eng.1");

  const query = useQuery<StandingsResponse>({
    queryKey: ["standings", slug],
    queryFn: ({ signal }) =>
      apiRequest<StandingsResponse>(`/api/v1/liga/${encodeURIComponent(slug)}/clasificacion`, {
        signal,
      }),
    staleTime: 60_000,
  });

  const rows = query.data?.tabla ?? query.data?.clasificacion ?? [];

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Clasificación</h1>
          <p className="page-subtitle">Tabla general actualizada por competición</p>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="standings-league">
            Competición
          </label>
          <select
            id="standings-league"
            className="select"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
          >
            {LEAGUES.map((lg) => (
              <option key={lg.slug} value={lg.slug}>
                {lg.nombre}
              </option>
            ))}
          </select>
        </div>
      </div>

      {query.isLoading ? (
        <Card padding="none">
          <Skeleton rows={8} label="Cargando clasificación..." />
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
            <IconChartLine size={24} stroke={1.5} aria-hidden="true" />
            <p>No hay tabla disponible para esta competición.</p>
          </div>
        </Card>
      ) : (
        <Card padding="none">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col" className="col-num">
                    #
                  </th>
                  <th scope="col">Equipo</th>
                  <th scope="col" className="col-num">
                    PJ
                  </th>
                  <th scope="col" className="col-num">
                    G
                  </th>
                  <th scope="col" className="col-num">
                    E
                  </th>
                  <th scope="col" className="col-num">
                    P
                  </th>
                  <th scope="col" className="col-num">
                    DG
                  </th>
                  <th scope="col" className="col-num">
                    PTS
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, idx) => (
                  <tr key={`${row.equipo}-${idx}`}>
                    <td className="col-num">{row.posicion ?? idx + 1}</td>
                    <td>
                      <span className="app-topbar-actions">
                        {row.logo ? (
                          <img
                            src={row.logo}
                            alt=""
                            className="logo-img"
                            loading="lazy"
                            decoding="async"
                            width={20}
                            height={20}
                          />
                        ) : null}
                        <span>{row.equipo}</span>
                      </span>
                    </td>
                    <td className="col-num">{row.pj ?? "—"}</td>
                    <td className="col-num">{row.g ?? "—"}</td>
                    <td className="col-num">{row.e ?? "—"}</td>
                    <td className="col-num">{row.p ?? "—"}</td>
                    <td className="col-num">{row.dg ?? "—"}</td>
                    <td className="col-num">{row.pts ?? "—"}</td>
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

export default StandingsPage;
