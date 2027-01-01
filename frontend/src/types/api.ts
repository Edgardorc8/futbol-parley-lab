/* Contratos TypeScript estrictos del backend /api/v1/ (AGENTS.md §9, §15, §16) */

export interface ApiErrorDetail {
  codigo: string;
  mensaje: string;
  accion: string | null;
  detalles: Record<string, string> | null;
}

export interface ApiErrorEnvelope {
  ok: false;
  error: ApiErrorDetail;
  request_id: string;
}

export interface UserSubscription {
  plan_code: string;
  plan_nombre: string;
  status: string;
  starts_at: string | null;
  expires_at: string | null;
  extra_ai_credits: number;
  ai_monthly_limit: number;
  max_tickets_diarios: number;
  addons: string[];
}

export interface UserProfile {
  id: number;
  email: string;
  nombre: string;
  telefono: string;
  role: "admin" | "user";
  status: string;
  acceso_activo: boolean;
  referral_code: string;
  descuento_referidos_pct: number;
  bankroll: number;
  ligas_permitidas: string[];
  subscription: UserSubscription;
}

export interface TokenSession {
  access_token: string;
  token_type: string;
  expires_in: number;
  expires_at: number;
  user: UserProfile;
}

export interface PickItem {
  id: number;
  fecha: string;
  game_id: string;
  liga: string | null;
  partido: string | null;
  hora: string | null;
  mercado: string;
  mercado_canonico: string | null;
  seleccion: string;
  linea_canonica: number | null;
  cuota: number | null;
  cuota_ejecutable: number | null;
  prob_real: number | null;
  prob_mercado_novig: number | null;
  ev_real: number | null;
  categoria: string;
  es_recomendado: boolean;
  resultado: string;
  marcador: string;
  clv_cuota_pct: number | null;
  clv_estado: string | null;
  bookmaker_cuota: string | null;
  fuente_cuota: string | null;
  prediccion_at: string | null;
}

export interface PicksPage {
  items: PickItem[];
  next_cursor: string | null;
  has_more: boolean;
  limit: number;
}

export interface TicketLeg {
  partido: string;
  home_nombre?: string;
  away_nombre?: string;
  mercado: string;
  seleccion: string;
  cuota: number;
  fecha?: string;
  game_id?: string;
  prob_real?: number | null;
  estado?: string;
  estado_liquidacion?: string;
  marcador?: string;
}

export interface TicketItem {
  id: number;
  fecha: string;
  stake: number;
  cuota_total: number;
  prob_conjunta: number;
  resultado: string;
  beneficio: number;
  importe_devuelto: number;
  notas: string;
  liquidado_at: string | null;
  idempotency_key: string | null;
  es_activo: boolean;
  patas: TicketLeg[];
  piernas_estado: TicketLeg[] | null;
}

export interface TicketsPage {
  items: TicketItem[];
  next_cursor: string | null;
  has_more: boolean;
  limit: number;
}

export interface OddsSnapshot {
  id: number;
  fecha: string;
  game_id: string;
  mercado: string;
  seleccion: string;
  linea: number | null;
  bookmaker: string | null;
  fuente: string | null;
  cuota: number | null;
  captured_at_utc: string;
  estado_mercado: string | null;
  es_valida_clv: boolean;
}

export interface MatchMarketSelection {
  mercado: string;
  seleccion: string;
  cuota: number | null;
  prob_real: number | null;
  ev_real?: number | null;
  categoria?: string;
  linea?: number | null;
}

export interface MatchCard {
  game_id: string;
  fecha?: string;
  hora?: string;
  liga: string;
  liga_nombre?: string;
  partido: string;
  home: string;
  away: string;
  home_logo?: string;
  away_logo?: string;
  estado?: string;
  marcador?: string;
  marcador_pred?: string;
  goles_esp?: number;
  p_home?: number;
  p_draw?: number;
  p_away?: number;
  pick_duro?: MatchMarketSelection | null;
  selecciones?: MatchMarketSelection[];
}

export interface JornadaResponse {
  fecha: string;
  partidos: MatchCard[];
  mejores_picks?: MatchMarketSelection[];
  total_partidos?: number;
}

export interface ChatSession {
  id: number;
  titulo: string;
  fecha_jornada: string | null;
  updated_at: string;
}

export interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  contenido: string;
  created_at?: string;
}

export interface ChatQuota {
  usados: number;
  limite: number;
  restantes: number;
  ilimitado?: boolean;
}

export interface PlanItem {
  code: string;
  nombre: string;
  precio_mensual_usd: number;
  ai_monthly_limit: number;
  max_tickets_diarios: number;
  activo: boolean;
}

export interface AdminMetrics {
  activos: number;
  pendientes: number;
  vencidos: number;
  suspendidos: number;
  pagos_pendientes: number;
  ingresos_mes_usd: number;
  ingresos_total_usd: number;
}
