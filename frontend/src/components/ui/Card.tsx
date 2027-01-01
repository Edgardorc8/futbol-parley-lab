import type { ReactNode } from "react";

export type CardPadding = "none" | "sm" | "md";

export interface CardProps {
  padding?: CardPadding;
  interactive?: boolean;
  className?: string;
  children: ReactNode;
}

export function Card({
  padding = "sm",
  interactive = false,
  className = "",
  children,
}: CardProps) {
  const classes = [
    "card",
    padding === "sm" ? "card-pad-sm" : padding === "md" ? "card-pad-md" : "",
    interactive ? "card-interactive" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return <div className={classes}>{children}</div>;
}
