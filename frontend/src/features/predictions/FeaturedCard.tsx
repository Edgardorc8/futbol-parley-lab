import { IconFlag, IconStar, IconTicket } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import type { TicketLeg } from "../../types/api";
import type {
  CentroCombinada,
  CentroMatchCard,
  CentroPronosticosResponse,
} from "../../types/centro";
import { formatEs, formatOdds, formatPct } from "../../utils/format";

export interface FeaturedCardProps {
  centro: CentroPronosticosResponse | undefined;
  cards: CentroMatchCard[];
  selectedDate: string;
  onLoadCombinada: (legs: TicketLeg[]) => void;
}

function resolveMatchTitle(item: {
  home?: { nombre?: string };
  away?: { nombre?: string };
  home_nombre?: string;
  away_nombre?: string;
  partido?: string;
}): string {
  if (item.home?.nombre && item.away?.nombre) {
    return `${item.home.nombre} vs ${item.away.nombre}`;
  }
  if (item.home_nombre && item.away_nombre) {
    return `${item.home_nombre} vs ${item.away_nombre}`;
  }
  return item.partido || "";
}

export function FeaturedCard({
  centro,
  cards,
  selectedDate,
  onLoadCombinada,
}: FeaturedCardProps) {
  const navigate = useNavigate();

  const completed = cards.filter((c) => Boolean(c.completado));
  const pending = cards.filter((c) => !c.completado);
  const myTickets = centro?.mis_tickets_dia ?? [];

  const handleLoadComb = (comb: CentroCombinada) => {
    const piernas = comb.piernas ?? [];
    const legs: TicketLeg[] = piernas.map((pt) => ({
      partido: resolveMatchTitle(pt),
      mercado: pt.mercado,
      seleccion: formatEs(pt.seleccion),
      cuota: Number(pt.cuota_ejecutable ?? pt.cuota ?? 1.0),
      fecha: pt.fecha || selectedDate,
      game_id: pt.game_id,
      prob_real: pt.probabilidad ?? null,
    }));
    if (legs.length > 0) {
      onLoadCombinada(legs);
    }
  };

  if (cards.length > 0 && pending.length === 0) {
    const ganadas = completed.filter((c) => c.pick_liquidado?.resultado === "GANADA").length;
    const perdidas = completed.filter((c) => c.pick_liquidado?.resultado === "PERDIDA").length;
    return (
      <Card padding="none">
        <div className="card-header">
          <h2 className="card-title">
            <IconFlag size={16} stroke={2} aria-hidden="true" />
            <span>Resumen del Día</span>
          </h2>
          <Button variant="ghost" size="sm" onClick={() => navigate("/picks")}>
            Ver detalle
          </Button>
        </div>
        <div className="modal-body">
          <div className="filter-bar">
            <Badge variant="success">{ganadas} Acertados</Badge>
            <Badge variant="danger">{perdidas} Fallados</Badge>
          </div>
          <div className="slip-list">
            {completed.slice(0, 8).map((c) => (
              <button
                key={c.game_id}
                type="button"
                className="slip-item"
                onClick={() =>
                  navigate(`/partido/${encodeURIComponent(c.game_id)}?fecha=${encodeURIComponent(selectedDate)}`)
                }
              >
                <span>{resolveMatchTitle(c)}</span>
                <span className="mono">
                  {c.marcador_home != null ? `${c.marcador_home}-${c.marcador_away}` : "FIN"}
                </span>
              </button>
            ))}
          </div>
        </div>
      </Card>
    );
  }

  const pickDuro = centro?.pick_duro;
  const comb1 = centro?.combinada_1;

  return (
    <Card padding="none">
      <div className="card-header">
        <h2 className="card-title">
          <IconStar size={16} stroke={2} aria-hidden="true" />
          <span>Destacado del Día</span>
        </h2>
        <Button variant="ghost" size="sm" onClick={() => navigate("/picks")}>
          Ver todos
        </Button>
      </div>

      <div className="modal-body">
        {pickDuro?.disponible ? (
          <div className="featured-box featured-box-ok">
            <div className="featured-row">
              <Badge variant="success">PICK DURO</Badge>
              <span className="odds-chip">@{formatOdds(pickDuro.cuota_ejecutable)}</span>
            </div>
            <button
              type="button"
              className="featured-pick-btn"
              onClick={() => {
                if (pickDuro.game_id) {
                  navigate(
                    `/partido/${encodeURIComponent(pickDuro.game_id)}?fecha=${encodeURIComponent(selectedDate)}`,
                  );
                }
              }}
            >
              <span className="featured-match-name">{resolveMatchTitle(pickDuro)}</span>
              <span className="featured-sel-text">
                {formatEs(pickDuro.seleccion)} · {formatPct(pickDuro.probabilidad)}
              </span>
              <span className="team-meta">
                {pickDuro.liga_nombre || ""}
                {pickDuro.hora ? ` · ${pickDuro.hora}` : ""}
              </span>
            </button>
          </div>
        ) : (
          <p className="team-meta">Sin pick destacado para esta fecha.</p>
        )}

        {comb1?.disponible && (comb1.piernas?.length ?? 0) > 0 ? (
          <div className="featured-box">
            <div className="featured-row">
              <Badge variant="info">COMBINADA 1</Badge>
              <span className="mono text-positive">@{formatOdds(comb1.cuota_total)}</span>
            </div>
            {(comb1.piernas ?? []).map((pt, idx) => (
              <div key={idx} className="featured-leg-line">
                • <strong>{resolveMatchTitle(pt)}</strong>: {formatEs(pt.seleccion)}
              </div>
            ))}
            <Button
              variant="primary"
              size="sm"
              onClick={() => handleLoadComb(comb1)}
            >
              + Cargar en Boleta
            </Button>
          </div>
        ) : null}

        {myTickets.length > 0 ? (
          <div className="featured-box">
            <div className="featured-row">
              <span className="card-title">
                <IconTicket size={16} stroke={2} aria-hidden="true" />
                <span>Mi Ticket del Día ({myTickets.length})</span>
              </span>
              <Button variant="ghost" size="sm" onClick={() => navigate("/historial")}>
                Ver
              </Button>
            </div>
            {myTickets.slice(0, 3).map((tk) => (
              <div key={tk.id} className="featured-row">
                <span className="team-meta">
                  {tk.notas || (tk.patas.length === 1 ? "Simple" : `Comb. ${tk.patas.length}`)} · @
                  {formatOdds(tk.cuota_total)}
                </span>
                <Badge variant={tk.resultado === "GANADA" ? "success" : tk.resultado === "PERDIDA" ? "danger" : "warning"}>
                  {tk.resultado}
                </Badge>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </Card>
  );
}
