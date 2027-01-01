/* Formateo estandarizado AGENTS.md §7 (montos $USD, cuotas 2 decimales, prob %) */

export function formatUsd(amount: number | null | undefined): string {
  const num = typeof amount === "number" && Number.isFinite(amount) ? amount : 0;
  return `$${num.toFixed(2)} USD`;
}

export function formatOdds(odds: number | null | undefined): string {
  if (typeof odds !== "number" || !Number.isFinite(odds) || odds <= 0) {
    return "—";
  }
  return odds.toFixed(2);
}

export function formatPct(prob: number | null | undefined): string {
  if (typeof prob !== "number" || !Number.isFinite(prob)) {
    return "—";
  }
  const pct = prob <= 1.0 && prob >= -1.0 ? prob * 100 : prob;
  return `${pct.toFixed(1)}%`;
}

export function formatSignedPct(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "—";
  }
  const pct = Math.abs(value) <= 2.0 ? value * 100 : value;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(1)}%`;
}

export function todayIsoDate(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}
