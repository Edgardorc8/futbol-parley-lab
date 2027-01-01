import { Card } from "../../components/ui/Card";
import type { RecentMatchRow, RecentResumen } from "../../types/centro";

export interface RecentMatchesCardProps {
  title: string;
  teamName: string;
  teamLogo?: string;
  items?: RecentMatchRow[];
  resumen?: RecentResumen;
}

function scoreClass(res: string | undefined): string {
  const u = String(res || "").toUpperCase();
  if (u === "G") return "recent-score recent-score-g";
  if (u === "E") return "recent-score recent-score-e";
  return "recent-score recent-score-p";
}

export function RecentMatchesCard({
  title,
  teamName,
  teamLogo,
  items = [],
  resumen,
}: RecentMatchesCardProps) {
  const r: RecentResumen = resumen ?? {
    n: items.length,
    victorias: 0,
    empates: 0,
    derrotas: 0,
    pct_v: 0,
    pct_e: 0,
    pct_d: 0,
  };

  return (
    <Card padding="none">
      <div className="card-header">
        <h3 className="card-title">
          {teamLogo ? (
            <img
              src={teamLogo}
              alt=""
              width={16}
              height={16}
              className="team-crest"
              loading="lazy"
              decoding="async"
            />
          ) : null}
          <span>
            {teamName} · {title}
          </span>
        </h3>
        <span className="team-meta mono">{r.n} partidos</span>
      </div>

      <div className="card-stack">
        {items.length === 0 ? (
          <p className="team-meta">Sin partidos recientes disponibles en esta condición.</p>
        ) : (
          <>
            <div>
              {items.map((x, idx) => {
                const homeLabel =
                  x.home_nombre || (x.cond === "Local" ? teamName : x.rival_nombre || x.rival || "");
                const awayLabel =
                  x.away_nombre || (x.cond === "Visita" ? teamName : x.rival_nombre || x.rival || "");
                return (
                  <div key={`${title}-${idx}`} className="recent-row">
                    <span className="recent-date">{String(x.fecha || "").slice(5)}</span>
                    <span
                      className={`recent-home ${x.cond === "Local" ? "recent-team-bold" : ""}`}
                      title={homeLabel}
                    >
                      {homeLabel}
                    </span>
                    <span className={scoreClass(x.resultado)}>{x.marcador || "—"}</span>
                    <span
                      className={`recent-away ${x.cond === "Visita" ? "recent-team-bold" : ""}`}
                      title={awayLabel}
                    >
                      {awayLabel}
                    </span>
                    <span className="recent-comp">{x.comp || ""}</span>
                  </div>
                );
              })}
            </div>

            <div className="wdl-stats">
              <div className="wdl-stat-box">
                <span className="team-meta">Victoria {r.victorias}</span>
                <span className="wdl-stat-val text-positive">{r.pct_v}%</span>
              </div>
              <div className="wdl-stat-box">
                <span className="team-meta">Empate {r.empates}</span>
                <span className="wdl-stat-val text-accent">{r.pct_e}%</span>
              </div>
              <div className="wdl-stat-box">
                <span className="team-meta">Derrota {r.derrotas}</span>
                <span className="wdl-stat-val text-negative">{r.pct_d}%</span>
              </div>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
