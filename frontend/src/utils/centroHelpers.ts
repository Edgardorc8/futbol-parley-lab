/* Utilidades de dominio para resolver la fuente unificada (motor + consenso), nombres y badges */
import type { BadgeVariant } from "../components/ui/Badge";
import type {
  AgenteMercadoEval,
  CentroCombinada,
  CentroPickDestacado,
  CentroPronosticosResponse,
} from "../types/centro";

const MARKET_KEYS = [
  "1X2",
  "OU25",
  "GOLES",
  "BTTS",
  "DO_SE",
  "HANDICAP",
  "CORNERS",
  "TARJETAS",
] as const;

export function resolveMatchTitle(item: {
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

export interface UnifiedSource {
  pickDuro: CentroPickDestacado | null;
  comb1: CentroCombinada | null;
  comb2: CentroCombinada | null;
  picksOficiales: CentroPickDestacado[];
  porMercado: Record<string, CentroPickDestacado[]>;
}

export function resolveUnifiedSource(
  centro: CentroPronosticosResponse | undefined,
  selectedLeague: string,
): UnifiedSource {
  const motorPorMkt = centro?.por_mercado ?? {};
  const motorOf =
    (centro?.picks_oficiales?.length
      ? centro.picks_oficiales
      : centro?.mejores_candidatas) ?? [];
  const cons = centro?.agente_cache?.ok ? centro.agente_cache : null;

  if (cons) {
    const analizados = new Set<string>();
    for (const ep of Object.values(cons.por_partido ?? {})) {
      if (ep?.partido) analizados.add(ep.partido.trim().toUpperCase());
    }
    const trampas = new Set<string>(
      (cons.alertas_trampa ?? [])
        .map((t) => String(t.partido || "").trim().toUpperCase())
        .filter(Boolean),
    );
    trampas.forEach((pk) => analizados.add(pk));
    for (const p of cons.picks_oficiales ?? cons.selecciones ?? []) {
      if (p?.partido) analizados.add(p.partido.trim().toUpperCase());
    }

    const picksComb: CentroPickDestacado[] = [];
    const seenOf = new Set<string>();
    for (const p of cons.picks_oficiales?.length
      ? cons.picks_oficiales
      : (cons.selecciones ?? [])) {
      const pk = String(p.partido || "").trim().toUpperCase();
      if (!pk || seenOf.has(pk) || trampas.has(pk)) continue;
      if (selectedLeague !== "TODAS" && p.liga !== selectedLeague) continue;
      seenOf.add(pk);
      picksComb.push(p);
    }
    for (const p of motorOf) {
      const pk = String(p.partido || "").trim().toUpperCase();
      if (!pk || seenOf.has(pk) || analizados.has(pk)) continue;
      if (selectedLeague !== "TODAS" && p.liga !== selectedLeague) continue;
      seenOf.add(pk);
      picksComb.push(p);
    }

    const porMercado: Record<string, CentroPickDestacado[]> = {};
    const consPorMkt = cons.por_mercado ?? {};
    for (const k of MARKET_KEYS) {
      const arr: CentroPickDestacado[] = [];
      const seenK = new Set<string>();
      for (const it of consPorMkt[k] ?? []) {
        const pk = String(it.partido || "").trim().toUpperCase();
        if (!pk || seenK.has(pk) || trampas.has(pk)) continue;
        if (selectedLeague !== "TODAS" && it.liga !== selectedLeague) continue;
        seenK.add(pk);
        arr.push(it);
      }
      for (const it of motorPorMkt[k] ?? []) {
        const pk = String(it.partido || "").trim().toUpperCase();
        if (!pk || seenK.has(pk) || analizados.has(pk)) continue;
        if (selectedLeague !== "TODAS" && it.liga !== selectedLeague) continue;
        seenK.add(pk);
        arr.push(it);
      }
      porMercado[k] = arr;
    }

    const peBase =
      selectedLeague === "TODAS" &&
      cons.pick_estrella &&
      !trampas.has(String(cons.pick_estrella.partido || "").trim().toUpperCase())
        ? cons.pick_estrella
        : picksComb[0];
    const pickDuro: CentroPickDestacado | null = peBase
      ? { ...peBase, disponible: true }
      : (centro?.pick_duro_jornada ?? centro?.pick_duro ?? null);

    const buildComb = (
      cb: CentroCombinada | null | undefined,
      isFirst: boolean,
      fallback: CentroCombinada | null | undefined,
    ): CentroCombinada | null => {
      if (selectedLeague === "TODAS" && (cb?.piernas?.length ?? 0) >= 2) {
        return {
          disponible: true,
          cuota_total: cb?.cuota_total,
          probabilidad_conjunta: cb?.probabilidad_conjunta,
          stake_sugerido: fallback?.stake_sugerido ?? cb?.stake_sugerido,
          piernas: cb?.piernas ?? [],
        };
      }
      if (selectedLeague !== "TODAS" && picksComb.length >= 2) {
        const pts = isFirst
          ? picksComb.slice(0, 3)
          : picksComb.length >= 4
            ? picksComb.slice(3, 6)
            : [];
        if (pts.length >= 2) {
          const ct = Number(
            pts
              .reduce((acc, x) => acc * Number(x.cuota_ejecutable || 1), 1)
              .toFixed(2),
          );
          const pc = Number(
            pts
              .reduce((acc, x) => acc * Number(x.probabilidad || 0.5), 1)
              .toFixed(4),
          );
          return {
            disponible: true,
            cuota_total: ct,
            probabilidad_conjunta: pc,
            stake_sugerido: fallback?.stake_sugerido ?? 0,
            piernas: pts.map((p) => ({
              game_id: p.game_id,
              fecha: p.fecha,
              partido: p.partido,
              home_nombre: p.home_nombre ?? p.home?.nombre,
              away_nombre: p.away_nombre ?? p.away?.nombre,
              mercado: p.mercado ?? "",
              seleccion: p.seleccion ?? "",
              cuota_ejecutable: p.cuota_ejecutable,
              probabilidad: p.probabilidad,
            })),
          };
        }
      }
      return fallback ?? null;
    };

    return {
      pickDuro,
      comb1: buildComb(cons.combinada_ia, true, centro?.combinada_1),
      comb2: buildComb(cons.combinada_alt_ia, false, centro?.combinada_2),
      picksOficiales: picksComb,
      porMercado,
    };
  }

  const picksM =
    selectedLeague === "TODAS"
      ? [...motorOf]
      : motorOf.filter((x) => x.liga === selectedLeague);
  const porMercadoM: Record<string, CentroPickDestacado[]> = {};
  for (const k of MARKET_KEYS) {
    const arr = motorPorMkt[k] ?? [];
    porMercadoM[k] =
      selectedLeague === "TODAS"
        ? [...arr]
        : arr.filter((x) => x.liga === selectedLeague);
  }
  const pdM: CentroPickDestacado | null =
    selectedLeague !== "TODAS" && picksM[0]
      ? { ...picksM[0], disponible: true }
      : (centro?.pick_duro_jornada ?? centro?.pick_duro ?? null);

  return {
    pickDuro: pdM,
    comb1: centro?.combinada_1 ?? null,
    comb2: centro?.combinada_2 ?? null,
    picksOficiales: picksM,
    porMercado: porMercadoM,
  };
}

export interface ConsensusMatchInfo {
  analizado: boolean;
  evitar: boolean;
  motivoEvitar: string;
  pickOficial: CentroPickDestacado | null;
  mercados: AgenteMercadoEval[];
}

export function resolveConsensusMatchInfo(
  centro: CentroPronosticosResponse | undefined,
  gameId: string,
  partido: string,
): ConsensusMatchInfo {
  const cons = centro?.agente_cache?.ok ? centro.agente_cache : null;
  if (!cons) {
    return { analizado: false, evitar: false, motivoEvitar: "", pickOficial: null, mercados: [] };
  }
  const norm = partido.trim().toUpperCase();
  const byPart = cons.por_partido ?? {};
  const entry =
    byPart[gameId] ??
    Object.values(byPart).find((e) => String(e?.partido || "").trim().toUpperCase() === norm);
  if (entry) {
    return {
      analizado: true,
      evitar: Boolean(entry.evitar),
      motivoEvitar: entry.motivo_evitar ?? "",
      pickOficial: entry.pick_oficial ?? null,
      mercados: entry.mercados ?? [],
    };
  }
  const trampa = (cons.alertas_trampa ?? []).find(
    (t) => String(t.partido || "").trim().toUpperCase() === norm,
  );
  if (trampa) {
    return {
      analizado: true,
      evitar: true,
      motivoEvitar: trampa.motivo ?? "",
      pickOficial: null,
      mercados: [],
    };
  }
  const pick = (cons.picks_oficiales ?? cons.selecciones ?? []).find(
    (p) => String(p.partido || "").trim().toUpperCase() === norm,
  );
  if (pick) {
    return {
      analizado: true,
      evitar: false,
      motivoEvitar: "",
      pickOficial: pick,
      mercados: [],
    };
  }
  return { analizado: false, evitar: false, motivoEvitar: "", pickOficial: null, mercados: [] };
}

export function getResultBadge(estado: string | null | undefined): {
  label: string;
  variant: BadgeVariant;
} {
  const e = String(estado || "PENDIENTE").toUpperCase();
  if (e === "GANADA" || e === "MEDIA_GANADA") {
    return { label: e === "GANADA" ? "ACERTADO" : "MEDIA GANADA", variant: "success" };
  }
  if (e === "PERDIDA" || e === "MEDIA_PERDIDA") {
    return { label: e === "PERDIDA" ? "FALLADO" : "MEDIA PERDIDA", variant: "danger" };
  }
  if (e === "PUSH") return { label: "DEVOLUCIÓN", variant: "info" };
  if (e === "ANULADA") return { label: "ANULADA", variant: "info" };
  if (e === "REVISION_MANUAL") return { label: "REVISIÓN", variant: "warning" };
  return { label: e, variant: "warning" };
}
