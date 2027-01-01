/* Contratos TypeScript para /api/v1/config/ligas y /api/v1/centro_pronosticos */
import type { TicketItem } from "./api";

export type MarketTabId =
  | "1x2"
  | "ou25"
  | "btts"
  | "dc"
  | "dnb"
  | "corners"
  | "tarjetas"
  | "best";

export interface LeagueMeta {
  slug: string;
  nombre: string;
  pais: string;
  pais_code?: string;
  pais_flag?: string;
  pais_orden?: number;
  tipo?: "liga" | "copa" | string;
  code: string;
  logo?: string;
}

export interface ConfigLigasResponse {
  ok: boolean;
  plan_code: string;
  ligas: LeagueMeta[];
}

export interface TeamInfo {
  nombre: string;
  logo?: string;
  pos?: number | null;
  pts?: number | null;
  racha?: string[];
}

export interface TablaCuotasResumen {
  "1"?: number | null;
  X?: number | null;
  "2"?: number | null;
  over25?: number | null;
  under25?: number | null;
  btts_si?: number | null;
  btts_no?: number | null;
  dc_1x?: number | null;
  dc_x2?: number | null;
  dnb_local?: number | null;
  dnb_visita?: number | null;
  corners_o95?: number | null;
  corners_u95?: number | null;
  tarjetas_o45?: number | null;
  tarjetas_u45?: number | null;
}

export interface ResumenTablaPartido {
  p1?: number;
  px?: number;
  p2?: number;
  pred_1x2?: string;
  p_o25?: number;
  p_u25?: number;
  p_btts_si?: number;
  p_btts_no?: number;
  p_1x?: number;
  p_x2?: number;
  p_dnb_h?: number;
  p_corners_o95?: number;
  p_corners_u95?: number;
  p_tarjetas_o45?: number;
  p_tarjetas_u45?: number;
  tarjetas_esperadas?: number;
  corners_total?: number;
  xg_total?: number;
  marcador_pred?: string;
  cuotas?: TablaCuotasResumen;
}

export interface CentroMercadoItem {
  mercado: string;
  seleccion: string;
  cuota_ejecutable?: number | null;
  probabilidad?: number | null;
  es_valor_positivo?: boolean;
}

export interface CentroPickDestacado {
  disponible?: boolean;
  game_id?: string;
  fecha?: string;
  partido?: string;
  home_nombre?: string;
  away_nombre?: string;
  home?: TeamInfo;
  away?: TeamInfo;
  liga?: string;
  liga_nombre?: string;
  hora?: string;
  mercado?: string;
  seleccion?: string;
  probabilidad?: number | null;
  cuota_ejecutable?: number | null;
  es_valor_positivo?: boolean;
}

export interface CentroPickLiquidado {
  resultado?: string;
  seleccion?: string;
  mercado?: string;
}

export interface CentroMatchCard {
  game_id: string;
  fecha?: string;
  hora?: string;
  liga: string;
  liga_nombre?: string;
  partido: string;
  completado?: boolean;
  marcador_home?: number | string | null;
  marcador_away?: number | string | null;
  home?: TeamInfo;
  away?: TeamInfo;
  resumen_tabla?: ResumenTablaPartido;
  mercados?: CentroMercadoItem[];
  pick_duro?: CentroPickDestacado | null;
  pick_liquidado?: CentroPickLiquidado | null;
}

export interface CombinadaLeg {
  game_id?: string;
  fecha?: string;
  partido?: string;
  home_nombre?: string;
  away_nombre?: string;
  mercado: string;
  seleccion: string;
  cuota_ejecutable?: number | null;
  cuota?: number | null;
  probabilidad?: number | null;
}

export interface CentroCombinada {
  disponible?: boolean;
  cuota_total?: number;
  probabilidad_conjunta?: number;
  monto_sugerido?: number;
  piernas?: CombinadaLeg[];
}

export interface CentroPronosticosResponse {
  fecha: string;
  fecha_operativa?: string;
  actualizado?: string;
  partidos_cards?: CentroMatchCard[];
  pick_duro?: CentroPickDestacado | null;
  combinada_1?: CentroCombinada | null;
  combinada_2?: CentroCombinada | null;
  mis_tickets_dia?: TicketItem[];
  picks_oficiales?: CentroPickDestacado[];
}

export interface CalendarDateInfo {
  ganadas: number;
  perdidas: number;
  beneficio_u: number;
}

export interface HistorialResumenResponse {
  por_fecha?: Record<string, CalendarDateInfo>;
}
