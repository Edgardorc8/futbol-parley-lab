import type { ReactNode } from "react";

export type BadgeVariant = "neutral" | "accent" | "success" | "danger" | "warning" | "info";

export interface BadgeProps {
  variant?: BadgeVariant;
  children: ReactNode;
}

export function Badge({ variant = "neutral", children }: BadgeProps) {
  return <span className={`badge badge-${variant}`}>{children}</span>;
}
