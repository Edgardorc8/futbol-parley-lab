import { Button } from "./Button";

export type BannerVariant = "danger" | "success" | "warning" | "info";

export interface BannerProps {
  variant?: BannerVariant;
  codigo?: string | null;
  mensaje: string;
  accion?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
}

export function Banner({
  variant = "danger",
  codigo = null,
  mensaje,
  accion = null,
  onRetry,
  retryLabel = "Reintentar",
}: BannerProps) {
  return (
    <div className={`banner banner-${variant}`} role="status" aria-live="polite">
      <div className="banner-body">
        {codigo ? <span className="banner-code">{codigo}</span> : null}
        <span className="banner-msg">{mensaje}</span>
        {accion ? <span className="banner-action-hint">{accion}</span> : null}
      </div>
      {onRetry ? (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          {retryLabel}
        </Button>
      ) : null}
    </div>
  );
}
