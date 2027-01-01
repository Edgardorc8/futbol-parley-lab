import { useEffect, useState } from "react";

export interface SkeletonProps {
  rows?: number;
  label?: string;
}

/**
 * Garantiza una duración mínima visible de 200ms para evitar flash visual (AGENTS.md §6).
 */
export function useMinimumSkeleton(isLoading: boolean, minMs = 200): boolean {
  const [visible, setVisible] = useState(isLoading);

  useEffect(() => {
    if (isLoading) {
      setVisible(true);
      return;
    }
    const timer = window.setTimeout(() => setVisible(false), minMs);
    return () => window.clearTimeout(timer);
  }, [isLoading, minMs]);

  return isLoading || visible;
}

export function Skeleton({ rows = 5, label = "Cargando datos..." }: SkeletonProps) {
  return (
    <div className="skeleton-stack" role="status" aria-live="polite" aria-label={label}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: Math.max(1, rows) }, (_, index) => (
        <div key={index} className="skeleton-row" aria-hidden="true">
          <div className="skeleton-bar" />
          <div className="skeleton-bar" />
          <div className="skeleton-bar" />
          <div className="skeleton-bar" />
        </div>
      ))}
    </div>
  );
}
