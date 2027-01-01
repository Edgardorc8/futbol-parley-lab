import {
  IconAlertTriangle,
  IconBuildingStadium,
  IconCheck,
  IconPlane,
  IconPlus,
  IconShield,
  IconStar,
  IconTemperature,
} from "@tabler/icons-react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import type {
  CentroMatchCard,
  CentroPickDestacado,
  TeamRecentHistory,
} from "../../types/centro";
import { getResultBadge } from "../../utils/centroHelpers";
import {
  formatEs,
  formatOdds,
  formatPct,
  formatPickLabel,
  formatWeather,
} from "../../utils/format";

export interface MatchHeroProps {
  card: CentroMatchCard;
  historialLocal?: TeamRecentHistory;
  historialVisitante?: TeamRecentHistory;
  pickDuro: CentroPickDestacado | null;
  evitar: boolean;
  motivoEvitar: string;
  isPickInSlip: boolean;
  onTogglePickDuro: () => void;
}

function resolveFormDots(
  history: TeamRecentHistory | undefined,
  fallbackList: { resultado: string }[] | undefined,
): string[] {
  if (history?.todos && history.todos.length > 0) {
    return history.todos.slice(0, 6).map((r) => String(r.resultado || "P").toUpperCase());
  }
  if (fallbackList && fallbackList.length > 0) {
    return [...fallbackList]
      .reverse()
      .slice(0, 6)
      .map((r) => String(r.resultado || "P").toUpperCase());
  }
  return [];
}

function dotClass(res: string): string {
  if (res === "G") return "f-dot f-dot-g";
  if (res === "E") return "f-dot f-dot-e";
  return "f-dot f-dot-p";
}

function dotLetter(res: string): string {
  if (res === "G") return "G";
  if (res === "E") return "E";
  return "P";
}

export function MatchHero({
  card,
  historialLocal,
  historialVisitante,
  pickDuro,
  evitar,
  motivoEvitar,
  isPickInSlip,
  onTogglePickDuro,
}: MatchHeroProps) {
  const rt = card.resumen_tabla ?? {};
  const pf = card.perfil ?? {};
  const ap = card.analisis_previo ?? {};
  const enr = card.enriquecimiento ?? {};
  const bzz = card.contexto_bzzoiro ?? {};
  const sh = card.sh ?? {};
  const sa = card.sa ?? {};

  const dotsH = resolveFormDots(historialLocal, ap.local?.ultimos_5);
  const dotsA = resolveFormDots(historialVisitante, ap.visitante?.ultimos_5);

  const weatherLabel =
    bzz.weather?.temperature_c != null
      ? `${bzz.weather.temperature_c}°C${
          bzz.weather.description ? ` (${formatWeather(bzz.weather.description)})` : ""
        }`
      : "";
  const travelLabel =
    bzz.travel_distance_km != null ? `${Math.round(bzz.travel_distance_km)} km` : "";
  const stadiumLabel = enr.estadio ?? "";

  const scoreText =
    card.completado && card.marcador_home != null
      ? `${card.marcador_home} - ${card.marcador_away}`
      : rt.marcador_pred || "—";

  const renderBottomBar = () => {
    if (card.completado) {
      const pl = card.pick_liquidado ?? (pickDuro?.disponible ? pickDuro : null);
      if (!pl) return null;
      const badge = getResultBadge(pl.resultado);
      const barCls =
        badge.variant === "success"
          ? "hero-pick-bar hero-pick-bar-ok"
          : badge.variant === "danger"
            ? "hero-pick-bar hero-pick-bar-bad"
            : "hero-pick-bar";

      return (
        <div className={barCls}>
          <div className="hero-pick-content">
            <div className="hero-pick-head">
              <Badge variant={badge.variant}>{badge.label}</Badge>
              <strong className="prop-card-title">
                {formatPickLabel(pl.mercado, pl.seleccion)}
              </strong>
              <span className="team-meta mono">
                {pl.probabilidad != null ? `Prob. ${formatPct(pl.probabilidad)} · ` : ""}
                Cuota @{formatOdds(pl.cuota_ejecutable)}
              </span>
            </div>
            {pl.razon ? <p className="prop-card-reason">{formatEs(pl.razon)}</p> : null}
          </div>
        </div>
      );
    }

    if (evitar) {
      return (
        <div className="hero-pick-bar hero-pick-bar-warn">
          <div className="hero-pick-content">
            <div className="hero-pick-head">
              <Badge variant="warning">
                <IconAlertTriangle size={16} stroke={2} aria-hidden="true" />
                <span>PARTIDO A EVITAR HOY</span>
              </Badge>
            </div>
            <p className="prop-card-reason">
              {formatEs(motivoEvitar || "Partido marcado con alto riesgo en el análisis conjunto.")}
            </p>
          </div>
        </div>
      );
    }

    if (pickDuro?.disponible) {
      return (
        <div className="hero-pick-bar hero-pick-bar-ok">
          <div className="hero-pick-content">
            <div className="hero-pick-head">
              <Badge variant="success">
                <IconStar size={16} stroke={2} aria-hidden="true" />
                <span>PICK DURO</span>
              </Badge>
              <strong className="prop-card-title">
                {formatPickLabel(pickDuro.mercado, pickDuro.seleccion)}
              </strong>
              <span className="team-meta mono">
                Prob. <strong className="text-positive">{formatPct(pickDuro.probabilidad)}</strong>{" "}
                · Cuota <strong>@{formatOdds(pickDuro.cuota_ejecutable)}</strong>
              </span>
            </div>
            {pickDuro.razon ? (
              <p className="prop-card-reason">{formatEs(pickDuro.razon)}</p>
            ) : null}
          </div>
          <Button
            variant={isPickInSlip ? "secondary" : "primary"}
            size="sm"
            onClick={onTogglePickDuro}
          >
            {isPickInSlip ? (
              <>
                <IconCheck size={16} stroke={2} aria-hidden="true" />
                <span>En Boleta</span>
              </>
            ) : (
              <>
                <IconPlus size={16} stroke={2} aria-hidden="true" />
                <span>Agregar a Boleta</span>
              </>
            )}
          </Button>
        </div>
      );
    }

    return null;
  };

  return (
    <Card padding="none">
      <div className="match-hero">
        <div className="mh-team">
          <div className="mh-crest">
            {card.home?.logo ? (
              <img
                src={card.home.logo}
                alt={card.home.nombre}
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            ) : (
              <IconShield size={24} stroke={1.5} aria-hidden="true" />
            )}
          </div>
          <h1 className="mh-name">{card.home?.nombre || "Local"}</h1>
          <div className="form-dots" aria-label="Racha reciente local">
            {dotsH.length > 0 ? (
              dotsH.map((d, i) => (
                <span key={`h-${i}`} className={dotClass(d)}>
                  {dotLetter(d)}
                </span>
              ))
            ) : (
              <span className="team-meta">Sin racha</span>
            )}
          </div>
          <div className="mh-rank">
            {sh.rank ? `${sh.rank}° posición · ${sh.pts ?? 0} pts` : (card.home?.record ?? "")}
          </div>
        </div>

        <div className="mh-center">
          <span className="pred-pill mh-pred-dot">{rt.pred_1x2 || "1"}</span>
          <div className="mh-score-box">{scoreText}</div>
          <div className="team-meta">
            {card.completado
              ? "Resultado Final"
              : `Marcador predicho · Goles esp. ${Number(pf.goles_esperados_local ?? 0).toFixed(2)} - ${Number(pf.goles_esperados_visitante ?? 0).toFixed(2)}`}
          </div>
          <div className="filter-bar">
            <Badge variant="neutral">1: {rt.p1 ?? 0}%</Badge>
            <Badge variant="neutral">X: {rt.px ?? 0}%</Badge>
            <Badge variant="neutral">2: {rt.p2 ?? 0}%</Badge>
          </div>
          {stadiumLabel || weatherLabel || travelLabel ? (
            <div className="mh-meta">
              {stadiumLabel ? (
                <span className="meta-inline">
                  <IconBuildingStadium size={16} stroke={1.5} aria-hidden="true" />
                  <span>{stadiumLabel}</span>
                </span>
              ) : null}
              {weatherLabel ? (
                <span className="meta-inline">
                  <IconTemperature size={16} stroke={1.5} aria-hidden="true" />
                  <span>{weatherLabel}</span>
                </span>
              ) : null}
              {travelLabel ? (
                <span className="meta-inline">
                  <IconPlane size={16} stroke={1.5} aria-hidden="true" />
                  <span>{travelLabel}</span>
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="mh-team">
          <div className="mh-crest">
            {card.away?.logo ? (
              <img
                src={card.away.logo}
                alt={card.away.nombre}
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            ) : (
              <IconShield size={24} stroke={1.5} aria-hidden="true" />
            )}
          </div>
          <div className="mh-name">{card.away?.nombre || "Visitante"}</div>
          <div className="form-dots" aria-label="Racha reciente visitante">
            {dotsA.length > 0 ? (
              dotsA.map((d, i) => (
                <span key={`a-${i}`} className={dotClass(d)}>
                  {dotLetter(d)}
                </span>
              ))
            ) : (
              <span className="team-meta">Sin racha</span>
            )}
          </div>
          <div className="mh-rank">
            {sa.rank ? `${sa.rank}° posición · ${sa.pts ?? 0} pts` : (card.away?.record ?? "")}
          </div>
        </div>
      </div>

      {renderBottomBar()}
    </Card>
  );
}
