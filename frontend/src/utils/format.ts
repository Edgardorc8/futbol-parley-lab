/* Formateo estandarizado AGENTS.md §7 y traducción limpia al español */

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

export function formatEs(value: string | null | undefined): string {
  return String(value ?? "")
    .replace(/\bTotal\s+OVER\b/gi, "Total Más")
    .replace(/\bTotal\s+UNDER\b/gi, "Total Menos")
    .replace(/\bOver\s+(\d+(?:\.\d+)?)/gi, "Más de $1")
    .replace(/\bUnder\s+(\d+(?:\.\d+)?)/gi, "Menos de $1")
    .replace(/\bOVER\b/g, "MÁS")
    .replace(/\bUNDER\b/g, "MENOS")
    .replace(/\bOver\b/g, "Más")
    .replace(/\bUnder\b/g, "Menos")
    .replace(/\bDraw\b/gi, "Empate")
    .replace(/\bYes\b/gi, "Sí")
    .replace(/\bScheduled\b/gi, "Programado")
    .replace(/\bFull Time\b/gi, "Finalizado")
    .replace(/\bHalftime\b/gi, "Entretiempo");
}

export function formatMarketTag(mercado: string | null | undefined): string {
  const u = String(mercado || "").trim().toUpperCase();
  if (!u) return "";
  if (u === "1X2") return "1X2";
  if (u.startsWith("TOTAL ")) return "Goles";
  if (u.includes("CÓRNERS") || u.includes("CORNERS")) return "Córners";
  if (u.includes("TARJETA") || u.includes("ROJA")) return "Tarjetas";
  if (u.includes("HÁNDICAP") || u.includes("HANDICAP")) return "Hándicap";
  if (u.includes("SIN EMPATE")) return "Sin Empate";
  if (u.includes("DOBLE OPORTUNIDAD")) return "Doble Oportunidad";
  if (u.includes("AMBOS MARCAN")) return "Ambos Anotan";
  return formatEs(mercado);
}

export function formatSelectionClean(
  mercado: string | null | undefined,
  seleccion: string | null | undefined,
): string {
  const s = formatEs(seleccion).trim();
  const u = String(mercado || "").trim().toUpperCase();
  if (!s) return "";
  if (u.includes("SIN EMPATE")) return s.replace(/\s*\(Sin Empate\)\s*$/i, "").trim();
  if (u.includes("AMBOS MARCAN")) return s.replace(/^Ambos\s+Marcan\s*[—–-]\s*/i, "").trim();
  return s;
}

export function formatPickLabel(
  mercado: string | null | undefined,
  seleccion: string | null | undefined,
): string {
  const tag = formatMarketTag(mercado);
  const sel = formatSelectionClean(mercado, seleccion);
  if (!tag) return sel;
  if (!sel) return tag;
  if (tag === "Goles" || tag === "Córners" || tag === "Tarjetas") return sel;
  if (tag === "1X2") return `Ganador · ${sel}`;
  return `${tag} · ${sel}`;
}

const WEATHER_ES: Record<string, string> = {
  clear: "Despejado",
  "mainly clear": "Mayormente despejado",
  "partly cloudy": "Parcialmente nublado",
  cloudy: "Nublado",
  overcast: "Nublado",
  fog: "Niebla",
  mist: "Neblina",
  drizzle: "Llovizna",
  "light drizzle": "Llovizna ligera",
  rain: "Lluvia",
  "light rain": "Lluvia ligera",
  "moderate rain": "Lluvia moderada",
  "heavy rain": "Lluvia fuerte",
  "rain showers": "Chubascos",
  snow: "Nieve",
  "light snow": "Nieve ligera",
  thunderstorm: "Tormenta eléctrica",
};

export function formatWeather(desc: string | null | undefined): string {
  const key = String(desc || "").trim().toLowerCase();
  return WEATHER_ES[key] || desc || "";
}

export function todayIsoDate(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function shiftIsoDate(deltaDays: number): string {
  const d = new Date();
  d.setDate(d.getDate() + deltaDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}
