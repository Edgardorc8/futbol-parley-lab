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
  id?: string | number;
  nombre: string;
  logo?: string;
  record?: string;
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
  tipo_cuota?: string;
  autorizado_operativamente?: boolean;
  proyeccion_solo_modelo?: boolean;
  nota_disciplina?: string;
  nota_mercado?: string;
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
  es_pick_oficial?: boolean;
  proyeccion_solo_modelo?: boolean;
  razon?: string;
  nota_mercado?: string;
  nota_disciplina?: string;
  resultado?: string;
  evitar?: boolean;
  motivo_evitar?: string;
  confianza?: string;
}

export interface CentroPickLiquidado {
  resultado?: string;
  seleccion?: string;
  mercado?: string;
  marcador?: string;
  probabilidad?: number | null;
  cuota_ejecutable?: number | null;
  razon?: string;
}

export interface StandingMini {
  rank?: number | null;
  pts?: number | null;
}

export interface PerfilPartido {
  goles_esperados_local?: number;
  goles_esperados_visitante?: number;
  goles_esperados_totales?: number;
  lectura_tactica?: string;
  ritmo_clasificacion?: string;
  contexto_fatiga?: string;
}

export interface AnalisisPrevio {
  conclusion?: string;
  claves_partido?: string[];
  local?: { ultimos_5?: { resultado: string }[] };
  visitante?: { ultimos_5?: { resultado: string }[] };
}

export interface H2HMatchRow {
  fecha?: string;
  date?: string;
  partido?: string;
  local?: string;
  visitante?: string;
  marcador?: string;
  home?: string;
  away?: string;
  score?: string;
  home_score?: number | null;
  away_score?: number | null;
}

export interface EnriquecimientoPartido {
  estadio?: string;
  h2h?: H2HMatchRow[];
}

export interface ContextoBzzoiro {
  round_label?: string;
  home_coach?: string;
  away_coach?: string;
  travel_distance_km?: number | null;
  weather?: {
    temperature_c?: number | null;
    description?: string;
  } | null;
  referee?: {
    nombre?: string;
    pais?: string;
    amarillas_pp?: number;
    rojas_pp?: number;
  } | null;
  head_to_head?: {
    home_wins?: number | null;
    draws?: number | null;
    away_wins?: number | null;
    total_matches?: number | null;
    recent_matches?: H2HMatchRow[];
  } | null;
}

export interface ContextoAmpliado {
  corners_local?: number;
  corners_visita?: number;
  corners_total?: number;
  p_corners_o85?: number;
  p_corners_o95?: number;
  p_corners_o105?: number;
  tarjetas_local?: number;
  tarjetas_visita?: number;
  tarjetas_esperadas?: number;
  p_tarjetas_o35?: number;
  p_tarjetas_o45?: number;
  p_tarjetas_o55?: number;
  p_roja_si?: number;
  home_discipline?: { tarjetas_pp?: number | string } | null;
  away_discipline?: { tarjetas_pp?: number | string } | null;
  arbitro?: {
    nombre?: string;
    pais?: string;
    amarillas_pp?: number;
    rojas_pp?: number;
  } | null;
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
  sh?: StandingMini;
  sa?: StandingMini;
  resumen_tabla?: ResumenTablaPartido;
  mercados?: CentroMercadoItem[];
  proyecciones_tarjetas?: CentroMercadoItem[];
  pick_duro?: CentroPickDestacado | null;
  pick_liquidado?: CentroPickLiquidado | null;
  evitar?: boolean;
  motivo_evitar?: string;
  verificado_consenso?: boolean;
  consenso_mercados?: AgenteMercadoEval[];
  perfil?: PerfilPartido;
  analisis_previo?: AnalisisPrevio;
  enriquecimiento?: EnriquecimientoPartido;
  contexto_bzzoiro?: ContextoBzzoiro;
  contexto_ampliado?: ContextoAmpliado;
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
  motivo?: string;
  cuota_total?: number;
  probabilidad_conjunta?: number;
  stake_sugerido?: number;
  monto_sugerido?: number;
  piernas?: CombinadaLeg[];
}

export interface AgenteMercadoEval {
  mercado: string;
  seleccion: string;
  veredicto_conjunto?: string;
  nota_mercado?: string;
}

export interface AgentePartidoEntry {
  game_id?: string;
  partido?: string;
  liga?: string;
  evitar?: boolean;
  motivo_evitar?: string;
  pick_oficial?: CentroPickDestacado | null;
  mercados?: AgenteMercadoEval[];
}

export interface AgenteAlertaTrampa {
  partido?: string;
  motivo?: string;
}

export interface AgenteCachePayload {
  ok?: boolean;
  motivo?: string;
  resumen_jornada?: string;
  duracion_seg?: number;
  from_cache?: boolean;
  from_db?: boolean;
  bloque_global?: AgenteCachePayload | null;
  pick_estrella?: CentroPickDestacado | null;
  combinada_ia?: (CentroCombinada & { titulo?: string; razon?: string }) | null;
  combinada_alt_ia?: (CentroCombinada & { titulo?: string; razon?: string }) | null;
  picks_oficiales?: CentroPickDestacado[];
  selecciones?: CentroPickDestacado[];
  por_mercado?: Record<string, CentroPickDestacado[]>;
  por_partido?: Record<string, AgentePartidoEntry>;
  alertas_trampa?: AgenteAlertaTrampa[];
}

export interface CentroPronosticosResponse {
  fecha: string;
  fecha_operativa?: string;
  actualizado?: string;
  partidos_cards?: CentroMatchCard[];
  pick_duro?: CentroPickDestacado | null;
  pick_duro_jornada?: CentroPickDestacado | null;
  combinada_1?: CentroCombinada | null;
  combinada_2?: CentroCombinada | null;
  mis_tickets_dia?: TicketItem[];
  picks_oficiales?: CentroPickDestacado[];
  mejores_candidatas?: CentroPickDestacado[];
  por_mercado?: Record<string, CentroPickDestacado[]>;
  agente_cache?: AgenteCachePayload | null;
}

export interface RecentMatchRow {
  fecha?: string;
  cond?: string;
  home_nombre?: string;
  away_nombre?: string;
  rival_nombre?: string;
  rival?: string;
  marcador?: string;
  resultado?: string;
  comp?: string;
}

export interface RecentResumen {
  n: number;
  victorias: number;
  empates: number;
  derrotas: number;
  pct_v: number;
  pct_e: number;
  pct_d: number;
}

export interface TeamRecentHistory {
  todos?: RecentMatchRow[];
  en_casa?: RecentMatchRow[];
  fuera?: RecentMatchRow[];
  resumen_todos?: RecentResumen;
  resumen_casa?: RecentResumen;
  resumen_fuera?: RecentResumen;
}

export interface LeagueStandingRow {
  team_id?: string;
  pos: number;
  equipo: string;
  logo?: string;
  pts: number;
  pj: number;
  g: number;
  e: number;
  p: number;
  gf: number;
  gc: number;
  dg: number;
}

export interface ConsensoPartidoPayload {
  analizado?: boolean;
  evitar?: boolean;
  motivo_evitar?: string;
  pick_oficial?: CentroPickDestacado | null;
  mercados?: AgenteMercadoEval[];
}

export interface PartidoDetalleResponse {
  partido?: CentroMatchCard;
  consenso_partido?: ConsensoPartidoPayload | null;
  historial_local?: TeamRecentHistory;
  historial_visitante?: TeamRecentHistory;
  clasificacion?: {
    liga_nombre?: string;
    tabla?: LeagueStandingRow[];
  };
}

export interface CalendarDateInfo {
  ganadas: number;
  perdidas: number;
  beneficio_u: number;
}

export interface HistorialResumenResponse {
  por_fecha?: Record<string, CalendarDateInfo>;
}

export interface StandingsApiResponse {
  liga?: string;
  liga_nombre?: string;
  tabla?: LeagueStandingRow[];
  clasificacion?: LeagueStandingRow[];
}

export interface RecentResultItem {
  game_id: string;
  fecha: string;
  hora?: string;
  liga: string;
  liga_nombre?: string;
  home: string;
  home_abbr?: string;
  home_logo?: string;
  away: string;
  away_abbr?: string;
  away_logo?: string;
  home_score?: number;
  away_score?: number;
  marcador: string;
  ganador?: "home" | "away" | "draw" | string;
  picks_modelo?: {
    total: number;
    ganadas: number;
    perdidas: number;
  };
}

export interface ResultadosApiResponse {
  fecha_ref?: string;
  liga?: string;
  total?: number;
  resultados?: RecentResultItem[];
}

export interface AgentePickRow {
  id?: number;
  fecha: string;
  game_id?: string;
  liga?: string;
  partido: string;
  home_nombre?: string;
  away_nombre?: string;
  mercado: string;
  seleccion: string;
  cuota?: number | null;
  probabilidad?: number | null;
  rol?: string;
  consenso_estado?: string;
  marcador?: string;
  resultado?: string;
  beneficio_u?: number;
}

export interface AgenteStatsBlock {
  total?: number;
  ganadas?: number;
  perdidas?: number;
  pendientes?: number;
  acierto_pct?: number | null;
  roi_pct?: number | null;
  beneficio_u?: number;
}

export interface AgenteFechaResumen {
  fecha: string;
  total: number;
  ganadas: number;
  perdidas: number;
  pendientes: number;
}

export interface AgenteResumen {
  fecha_hoy?: string;
  global?: AgenteStatsBlock;
  consenso?: AgenteStatsBlock;
  picks_recientes?: AgentePickRow[];
  fechas_disponibles?: AgenteFechaResumen[];
}

export interface HistorialPickRow {
  id?: number;
  fecha: string;
  game_id?: string;
  liga?: string;
  partido: string;
  home_nombre?: string;
  away_nombre?: string;
  mercado: string;
  mercado_canonico?: string;
  seleccion: string;
  prob_real?: number | null;
  prob_modelo?: number | null;
  prob?: number | null;
  cuota_tomada?: number | null;
  cuota?: number | null;
  marcador?: string;
  resultado?: string;
}

export interface HistorialMercadoPerf {
  mercado: string;
  ganadas?: number;
  perdidas?: number;
  pendientes?: number;
  acierto?: number | null;
  roi?: number | null;
  beneficio_u?: number | null;
}

export interface TicketsResumen {
  total?: number;
  ganadas?: number;
  perdidas?: number;
  pendientes?: number;
  tasa_acierto?: number | null;
  con_monto?: number;
  beneficio?: number;
  tickets?: TicketItem[];
}

export interface HistorialCompletoResponse {
  ganadas?: number;
  perdidas?: number;
  pendientes?: number;
  acierto?: number | null;
  universo_analitico?: {
    ganadas?: number;
    perdidas?: number;
    pendientes?: number;
    acierto?: number | null;
  };
  por_fecha?: Record<string, CalendarDateInfo>;
  por_mercado?: HistorialMercadoPerf[];
  picks?: HistorialPickRow[];
  tickets_resumen?: TicketsResumen;
  agente_resumen?: AgenteResumen | null;
}

export interface HistorialAgenteFechaResponse {
  ok?: boolean;
  fecha: string;
  resumen?: AgenteStatsBlock;
  picks?: AgentePickRow[];
}

export interface AgenteProgresoResponse {
  activo?: boolean;
  paso?: number;
  total_pasos?: number;
  etapa?: string;
  detalle?: string;
  pct?: number;
  transcurrido_seg?: number;
  eta_total_seg?: number;
}

export interface AgenteJobResponse {
  ok?: boolean;
  job_id?: string;
  status?: "RUNNING" | "DONE" | "ERROR" | string;
  result?: AgenteCachePayload | null;
  error?: string | null;
}

export interface AgentePicksStartResponse extends AgenteCachePayload {
  en_progreso?: boolean;
  job_id?: string;
}

export interface ChatQuotaInfo {
  ilimitado?: boolean;
  limite_plan?: number;
  extra_creditos?: number;
  usado_mes?: number;
  restantes?: number;
}

export interface ChatValidationLeg {
  partido: string;
  mercado: string;
  seleccion: string;
  veredicto?: string;
  motivo?: string;
  reemplazo?: CentroPickDestacado | null;
}

export interface ChatValidationSummary {
  veredicto?: string;
  patas?: ChatValidationLeg[];
}

export interface RichChatMessage {
  id: number;
  role: "user" | "assistant";
  contenido: string;
  picks?: CentroPickDestacado[];
  combinada?: (CentroCombinada & {
    titulo?: string;
    validacion_boleta?: ChatValidationSummary;
  }) | null;
  validacion_boleta?: ChatValidationSummary | null;
  auditoria_doble_ia?: { activo?: boolean } | null;
  modelo_usado?: string;
  created_at?: string;
}

export interface ChatSessionInfo {
  id: number;
  titulo: string;
  fecha_jornada?: string | null;
  updated_at?: string;
}

export interface ChatSessionsApiResponse {
  ok?: boolean;
  sessions?: ChatSessionInfo[];
  quota?: ChatQuotaInfo;
}

export interface ChatMessagesApiResponse {
  ok?: boolean;
  messages?: RichChatMessage[];
}

export interface ChatAskApiResponse {
  ok?: boolean;
  session_id?: number;
  quota?: ChatQuotaInfo;
  respuesta?: string;
  picks?: CentroPickDestacado[];
  combinada?: (CentroCombinada & {
    titulo?: string;
    validacion_boleta?: ChatValidationSummary;
  }) | null;
  validacion_boleta?: ChatValidationSummary | null;
  auditoria_doble_ia?: { activo?: boolean } | null;
  modelo_ia?: string;
}

export interface ReferralConfig {
  reward_pct: number;
  welcome_pct: number;
  max_discount_pct: number;
}

export interface ReferralsMeResponse {
  ok?: boolean;
  referral_code?: string;
  descuento_disponible_pct?: number;
  aprobados?: number;
  pendientes?: number;
  config?: ReferralConfig;
}

export interface BillingPlanDetail {
  code: string;
  nombre: string;
  precio_mensual_usd: number;
  ai_monthly_limit: number;
  max_tickets_diarios?: number;
  features?: {
    ligas_permitidas?: string[];
  };
  ligas_permitidas?: string[];
  todas_las_ligas?: boolean;
  activo?: boolean;
}

export interface BillingPlansApiResponse {
  plans?: BillingPlanDetail[];
  planes?: BillingPlanDetail[];
  metodos_pago?: string[];
}

export interface UserPaymentRecord {
  id: number;
  plan_code: string;
  monto_usd: number;
  precio_base_usd?: number | null;
  descuento_referidos_usd?: number;
  metodo: string;
  referencia: string;
  comprobante_nota?: string;
  dias_solicitados: number;
  status: string;
  rejection_reason?: string;
  created_at?: string;
}

export interface AdminMetricsFull {
  ok?: boolean;
  usuarios?: {
    activos?: number;
    por_vencer_3d?: number;
    pendientes?: number;
    vencidos?: number;
    suspendidos?: number;
  };
  pagos_pendientes?: number;
  ingresos_usd_mes?: number;
  ingresos_usd_total?: number;
  consultas_ia_mes?: number;
}

export interface AdminPaymentRecord extends UserPaymentRecord {
  user_id?: number;
  user_email: string;
  user_nombre: string;
}

export interface AdminUserRow {
  id: number;
  email: string;
  nombre: string;
  role: string;
  status: string;
  plan_code?: string;
  expires_at?: string | null;
  bankroll?: number;
  ai_usado_mes?: number;
  ai_monthly_limit?: number;
  extra_ai_credits?: number;
  total_tickets?: number;
}

export interface AdminReferralsResponse {
  ok?: boolean;
  config?: ReferralConfig;
  total_aprobados?: number;
  total_pendientes?: number;
  descuentos_otorgados_usd?: number;
}

export interface AdminAuditLogRow {
  id?: number;
  accion: string;
  admin_email?: string;
  admin_user_id?: number;
  target_email?: string;
  target_user_id?: number | null;
  created_at?: string;
}

export interface SystemErrorRow {
  id: number;
  fecha?: string;
  origen: string;
  severidad?: string;
  codigo: string;
  endpoint_o_vista?: string;
  mensaje_tecnico: string;
  ocurrencias: number;
  ultima_vez_at?: string;
  estado: string;
  nota_resolucion?: string | null;
}

export interface AdminErrorsResponse {
  ok?: boolean;
  total?: number;
  abiertos?: number;
  errores?: SystemErrorRow[];
}
