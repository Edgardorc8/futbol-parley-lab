import {
  IconCards,
  IconCheck,
  IconClock,
  IconMessageCircle,
  IconPlus,
  IconRefresh,
  IconRobot,
  IconSearch,
  IconSend,
  IconStar,
  IconTarget,
  IconTicket,
  IconX,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import type { TicketLeg } from "../../types/api";
import type {
  CentroCombinada,
  CentroPickDestacado,
  ChatAskApiResponse,
  ChatMessagesApiResponse,
  ChatQuotaInfo,
  ChatSessionsApiResponse,
  RichChatMessage,
} from "../../types/centro";
import { resolveMatchTitle } from "../../utils/centroHelpers";
import {
  formatEs,
  formatMarketTag,
  formatOdds,
  formatPct,
  formatSelectionClean,
} from "../../utils/format";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { useBetSlip } from "../tickets/BetSlipContext";

export interface FloatingChatDrawerProps {
  onClose: () => void;
  onQuotaUpdate?: (quota: ChatQuotaInfo) => void;
}

function formatQuotaText(q: ChatQuotaInfo | null | undefined): string {
  if (!q) return "";
  if (q.ilimitado) return "∞";
  const total = (q.limite_plan ?? 0) + (q.extra_creditos ?? 0);
  return `${q.restantes ?? 0}/${total}`;
}

function verdictBadge(v: string | undefined): {
  label: string;
  variant: "success" | "danger" | "warning";
} {
  const u = String(v || "").toUpperCase();
  if (u === "APROBADO") return { label: "APROBADO", variant: "success" };
  if (u === "CAMBIAR" || u === "CAMBIAR_PATAS") {
    return { label: u === "CAMBIAR_PATAS" ? "AJUSTAR" : "CAMBIAR", variant: "danger" };
  }
  return { label: "PRECAUCIÓN", variant: "warning" };
}

export function FloatingChatDrawer({ onClose, onQuotaUpdate }: FloatingChatDrawerProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const { selectedDate, selectedLeague, getLeagueMeta, cards } = useWorkspace();
  const { legs, addLeg, replaceLegs, hasLeg } = useBetSlip();

  const [sessionId, setSessionId] = useState<number | null>(null);
  const [messages, setMessages] = useState<RichChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [quota, setQuota] = useState<ChatQuotaInfo | null>(null);
  const feedRef = useRef<HTMLDivElement | null>(null);

  const activeGameId = useMemo(() => {
    const match = location.pathname.match(/^\/partido\/([^/]+)/);
    return match ? decodeURIComponent(match[1] ?? "") : "";
  }, [location.pathname]);

  const activeMatchName = useMemo(() => {
    if (!activeGameId) return "";
    const found = cards.find((c) => String(c.game_id) === activeGameId);
    return found ? resolveMatchTitle(found) : "";
  }, [activeGameId, cards]);

  const sessionsQuery = useQuery<ChatSessionsApiResponse>({
    queryKey: ["chat-sessions"],
    queryFn: ({ signal }) =>
      apiRequest<ChatSessionsApiResponse>("/api/v1/chat/sessions", { signal }),
    staleTime: 60_000,
  });

  useEffect(() => {
    if (sessionsQuery.data?.quota) {
      setQuota(sessionsQuery.data.quota);
      onQuotaUpdate?.(sessionsQuery.data.quota);
    }
    const list = sessionsQuery.data?.sessions ?? [];
    if (sessionId === null && list.length > 0 && messages.length === 0) {
      setSessionId(list[0]?.id ?? null);
    }
  }, [sessionsQuery.data, sessionId, messages.length, onQuotaUpdate]);

  const messagesQuery = useQuery<ChatMessagesApiResponse>({
    queryKey: ["chat-messages", sessionId],
    queryFn: ({ signal }) =>
      apiRequest<ChatMessagesApiResponse>(
        `/api/v1/chat/sessions/${sessionId}/messages`,
        { signal },
      ),
    enabled: sessionId !== null,
    staleTime: 30_000,
  });

  useEffect(() => {
    if (messagesQuery.data?.messages) {
      setMessages(messagesQuery.data.messages);
    }
  }, [messagesQuery.data]);

  useEffect(() => {
    const el = feedRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages.length, sending]);

  const sendMessage = async (textOverride?: string, includeSlip = false) => {
    if (sending) return;
    const msgTxt = (textOverride !== undefined ? textOverride : input).trim();
    const patas = includeSlip
      ? legs.map((l) => ({
          game_id: l.game_id,
          partido: l.partido,
          mercado: l.mercado,
          seleccion: l.seleccion,
          cuota: l.cuota,
        }))
      : [];

    if (!msgTxt && patas.length === 0) return;
    if (textOverride === undefined) setInput("");

    setError(null);
    setSending(true);

    const userContent =
      msgTxt +
      (patas.length > 0
        ? ` [Boleta: ${patas.map((p) => `${p.partido} · ${formatEs(p.seleccion)}`).join(" | ")}]`
        : "");

    setMessages((prev) => [
      ...prev,
      {
        id: Date.now(),
        role: "user",
        contenido: userContent,
      },
    ]);

    try {
      const endpoint =
        patas.length > 0 ? "/api/v1/chat/validar_boleta" : "/api/v1/chat/preguntar";
      const res = await apiRequest<ChatAskApiResponse>(endpoint, {
        method: "POST",
        body: {
          session_id: sessionId,
          fecha: selectedDate,
          liga: selectedLeague,
          partido_actual: activeGameId,
          mensaje: msgTxt,
          boleta_actual: patas,
          modo: "consenso",
        },
      });

      if (res.session_id) setSessionId(res.session_id);
      if (res.quota) {
        setQuota(res.quota);
        onQuotaUpdate?.(res.quota);
      }
      setMessages((prev) => [
        ...prev,
        {
          id: Date.now() + 1,
          role: "assistant",
          contenido: res.respuesta || "Sin respuesta del analista.",
          picks: res.picks ?? [],
          combinada: res.combinada ?? null,
          validacion_boleta: res.validacion_boleta ?? null,
          auditoria_doble_ia: res.auditoria_doble_ia ?? null,
          modelo_usado: res.modelo_ia,
        },
      ]);
      void queryClient.invalidateQueries({ queryKey: ["chat-sessions"] });
    } catch (err) {
      setError(toApiClientError(err));
    } finally {
      setSending(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void sendMessage();
  };

  const handleReplaceLeg = (oldMatch: string, repl: CentroPickDestacado) => {
    const newLeg: TicketLeg = {
      partido: resolveMatchTitle(repl),
      mercado: repl.mercado ?? "",
      seleccion: formatEs(repl.seleccion),
      cuota: Number(repl.cuota_ejecutable ?? 1.0),
      fecha: repl.fecha || selectedDate,
      game_id: repl.game_id,
      prob_real: repl.probabilidad ?? null,
    };
    const normOld = oldMatch.trim().toUpperCase();
    const updated = legs.filter((l) => l.partido.trim().toUpperCase() !== normOld);
    replaceLegs([...updated, newLeg]);
  };

  const handleLoadCombinada = (comb: CentroCombinada) => {
    const newLegs: TicketLeg[] = (comb.piernas ?? []).map((pt) => ({
      partido: resolveMatchTitle(pt),
      mercado: pt.mercado,
      seleccion: formatEs(pt.seleccion),
      cuota: Number(pt.cuota_ejecutable ?? pt.cuota ?? 1.0),
      fecha: pt.fecha || selectedDate,
      game_id: pt.game_id,
      prob_real: pt.probabilidad ?? null,
    }));
    if (newLegs.length > 0) {
      replaceLegs(newLegs);
    }
  };

  const sessions = sessionsQuery.data?.sessions ?? [];
  const quotaText = formatQuotaText(quota);
  const contextLabel = activeMatchName
    ? activeMatchName
    : selectedLeague === "TODAS"
      ? "Tus ligas activas"
      : getLeagueMeta(selectedLeague).nombre;

  return (
    <div className="fchat-panel" role="dialog" aria-label="Chat Analista">
      <div className="fchat-hdr">
        <div className="fchat-hdr-title">
          <IconMessageCircle size={20} stroke={1.5} aria-hidden="true" />
          <div>
            <div className="team-name">Chat Analista</div>
            <div className="team-meta">
              {quotaText ? `${quotaText} · ` : ""}
              {contextLabel}
            </div>
          </div>
        </div>

        <div className="fchat-hdr-actions">
          {sessions.length > 0 ? (
            <select
              className="select fchat-session-select"
              aria-label="Cambiar conversación"
              value={sessionId ?? ""}
              onChange={(e) => {
                const val = Number(e.target.value);
                if (Number.isFinite(val) && val > 0) setSessionId(val);
              }}
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.titulo || `#${s.id}`}
                </option>
              ))}
            </select>
          ) : null}

          <Button
            variant="ghost"
            size="sm"
            aria-label="Nueva conversación"
            onClick={() => {
              setSessionId(null);
              setMessages([]);
              setError(null);
            }}
          >
            <IconPlus size={16} stroke={2} aria-hidden="true" />
          </Button>

          <Button
            variant="ghost"
            size="sm"
            aria-label="Cerrar Chat Analista"
            onClick={onClose}
          >
            <IconX size={16} stroke={2} aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div ref={feedRef} className="fchat-feed">
        {error ? (
          <Banner
            variant="danger"
            codigo={error.codigo}
            mensaje={error.mensaje}
            accion={error.accion}
            onRetry={() => setError(null)}
            retryLabel="Descartar"
          />
        ) : null}

        {messages.length === 0 ? (
          <div className="empty-state">
            <IconMessageCircle size={24} stroke={1.5} aria-hidden="true" />
            <strong className="team-name">Analista Cuantitativo en Vivo</strong>
            <p className="team-meta">
              Valida tu boleta, pide picks seguros o consulta tarjetas, córners y goles con datos
              reales del modelo.
            </p>
          </div>
        ) : (
          messages.map((m) => {
            if (m.role === "user") {
              return (
                <div key={m.id} className="fchat-msg fchat-msg-user">
                  <div className="fchat-msg-text">{m.contenido}</div>
                </div>
              );
            }

            const valBol =
              m.validacion_boleta ??
              (m.combinada?.validacion_boleta ? m.combinada.validacion_boleta : null);
            const combReal =
              m.combinada && (m.combinada.piernas?.length ?? 0) >= 2 ? m.combinada : null;
            const picks = m.picks ?? [];

            return (
              <div key={m.id} className="fchat-msg fchat-msg-bot">
                <div className="featured-row">
                  <span className="meta-inline team-meta">
                    <IconRobot size={16} stroke={1.5} aria-hidden="true" />
                    <strong>Analista</strong>
                  </span>
                  {m.auditoria_doble_ia?.activo ? (
                    <Badge variant="success">Verificado</Badge>
                  ) : null}
                </div>

                <div className="fchat-msg-text">{formatEs(m.contenido)}</div>

                {valBol?.patas && valBol.patas.length > 0 ? (
                  <div className="fchat-val-card">
                    <div className="featured-row">
                      <span className="meta-inline team-name">
                        <IconSearch size={16} stroke={2} aria-hidden="true" />
                        <span>Validación Boleta</span>
                      </span>
                      <Badge variant={verdictBadge(valBol.veredicto).variant}>
                        {verdictBadge(valBol.veredicto).label}
                      </Badge>
                    </div>
                    {valBol.patas.map((pt, idx) => {
                      const pb = verdictBadge(pt.veredicto);
                      return (
                        <div key={`vleg-${m.id}-${idx}`} className="fchat-val-leg">
                          <div className="fchat-val-leg-main">
                            <div>
                              <strong>{pt.partido}</strong> ·{" "}
                              <span className="leg-row-sel">
                                {formatSelectionClean(pt.mercado, pt.seleccion)}
                              </span>
                            </div>
                            {pt.motivo ? (
                              <span className="team-meta">{formatEs(pt.motivo)}</span>
                            ) : null}
                            {pt.reemplazo ? (
                              <div className="filter-bar">
                                <Badge variant="info">
                                  {resolveMatchTitle(pt.reemplazo)} ·{" "}
                                  {formatSelectionClean(
                                    pt.reemplazo.mercado,
                                    pt.reemplazo.seleccion,
                                  )}{" "}
                                  @{formatOdds(pt.reemplazo.cuota_ejecutable)}
                                </Badge>
                                <Button
                                  variant="primary"
                                  size="sm"
                                  onClick={() => {
                                    if (pt.reemplazo) {
                                      handleReplaceLeg(pt.partido, pt.reemplazo);
                                    }
                                  }}
                                >
                                  <IconRefresh size={16} stroke={2} aria-hidden="true" />
                                  <span>Reemplazar</span>
                                </Button>
                              </div>
                            ) : null}
                          </div>
                          <Badge variant={pb.variant}>{pb.label}</Badge>
                        </div>
                      );
                    })}
                  </div>
                ) : null}

                {picks.length > 0 ? (
                  <div className="fchat-val-card">
                    <span className="meta-inline team-name">
                      <IconStar size={16} stroke={2} aria-hidden="true" />
                      <span>Picks Recomendados</span>
                    </span>
                    {picks.map((pk, idx) => {
                      const inSlip = Boolean(
                        pk.partido &&
                          pk.mercado &&
                          pk.seleccion &&
                          hasLeg({
                            partido: resolveMatchTitle(pk),
                            mercado: pk.mercado,
                            seleccion: formatEs(pk.seleccion),
                          }),
                      );
                      return (
                        <div key={`cpick-${m.id}-${idx}`} className="fchat-val-leg">
                          <button
                            type="button"
                            className="team-row-btn fchat-val-leg-main"
                            onClick={() => {
                              if (pk.game_id) {
                                navigate(
                                  `/partido/${encodeURIComponent(pk.game_id)}?fecha=${encodeURIComponent(selectedDate)}`,
                                );
                              }
                            }}
                          >
                            <span>
                              <strong>{resolveMatchTitle(pk)}</strong> ·{" "}
                              <span className="leg-row-sel">
                                {formatSelectionClean(pk.mercado, pk.seleccion)}
                              </span>
                            </span>
                            <span className="team-meta">
                              {formatMarketTag(pk.mercado)} · Prob.{" "}
                              <strong className="mono text-positive">
                                {formatPct(pk.probabilidad)}
                              </strong>
                            </span>
                          </button>

                          <div className="meta-inline">
                            <span className="odds-chip">@{formatOdds(pk.cuota_ejecutable)}</span>
                            <Button
                              variant={inSlip ? "secondary" : "primary"}
                              size="sm"
                              aria-label={`Alternar ${resolveMatchTitle(pk)} en boleta`}
                              onClick={() => {
                                if (pk.mercado && pk.seleccion && pk.cuota_ejecutable) {
                                  addLeg({
                                    partido: resolveMatchTitle(pk),
                                    mercado: pk.mercado,
                                    seleccion: formatEs(pk.seleccion),
                                    cuota: pk.cuota_ejecutable,
                                    fecha: pk.fecha || selectedDate,
                                    game_id: pk.game_id,
                                    prob_real: pk.probabilidad ?? null,
                                  });
                                }
                              }}
                            >
                              {inSlip ? (
                                <IconCheck size={16} stroke={2} aria-hidden="true" />
                              ) : (
                                <IconPlus size={16} stroke={2} aria-hidden="true" />
                              )}
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : null}

                {combReal ? (
                  <div className="fchat-val-card fchat-val-card-ok">
                    <div className="featured-row">
                      <Badge variant="info">
                        <IconTicket size={16} stroke={2} aria-hidden="true" />
                        <span>Combinada ({combReal.piernas?.length ?? 0})</span>
                      </Badge>
                      <span className="odds-chip">@{formatOdds(combReal.cuota_total)}</span>
                    </div>
                    {(combReal.piernas ?? []).map((pt, idx) => (
                      <div key={`ccomb-${m.id}-${idx}`} className="leg-row">
                        <span>
                          <strong>{resolveMatchTitle(pt)}</strong> ·{" "}
                          <span className="leg-row-sel">
                            {formatSelectionClean(pt.mercado, pt.seleccion)}
                          </span>
                        </span>
                        <strong className="mono">
                          @{formatOdds(pt.cuota_ejecutable ?? pt.cuota)}
                        </strong>
                      </div>
                    ))}
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => handleLoadCombinada(combReal)}
                    >
                      + Cargar Combinada a mi Boleta
                    </Button>
                  </div>
                ) : null}
              </div>
            );
          })
        )}

        {sending ? (
          <div className="fchat-msg fchat-msg-bot team-meta" role="status" aria-live="polite">
            <span className="meta-inline">
              <IconClock size={16} stroke={1.5} aria-hidden="true" />
              <span>Consultando estadísticas y validando cuotas del modelo...</span>
            </span>
          </div>
        ) : null}
      </div>

      <div className="fchat-foot">
        <div className="fchat-quick-bar">
          {activeMatchName ? (
            <Button
              variant="primary"
              size="sm"
              disabled={sending}
              onClick={() =>
                void sendMessage(
                  `Analiza ${activeMatchName} en 1X2, goles, córners y tarjetas con las estadísticas reales del modelo.`,
                )
              }
            >
              <IconSearch size={16} stroke={2} aria-hidden="true" />
              <span>Este partido</span>
            </Button>
          ) : null}

          {legs.length > 0 ? (
            <Button
              variant="primary"
              size="sm"
              disabled={sending}
              onClick={() =>
                void sendMessage(
                  "Valida mi boleta actual pata por pata según estadísticas, cuotas reales y el modelo matemático. Aprueba las sólidas y sugiere reemplazo si alguna es débil.",
                  true,
                )
              }
            >
              <IconSearch size={16} stroke={2} aria-hidden="true" />
              <span>Validar Boleta ({legs.length})</span>
            </Button>
          ) : null}

          <Button
            variant="ghost"
            size="sm"
            disabled={sending}
            onClick={() =>
              void sendMessage(
                "Dame el pick más seguro de hoy respaldado por estadísticas y cuotas reales.",
              )
            }
          >
            <IconStar size={16} stroke={1.5} aria-hidden="true" />
            <span>Pick seguro</span>
          </Button>

          <Button
            variant="ghost"
            size="sm"
            disabled={sending}
            onClick={() =>
              void sendMessage(
                "¿Qué partido tiene mejor proyección de tarjetas hoy según árbitro y disciplina de clubes?",
              )
            }
          >
            <IconCards size={16} stroke={1.5} aria-hidden="true" />
            <span>Tarjetas hoy</span>
          </Button>

          <Button
            variant="ghost"
            size="sm"
            disabled={sending}
            onClick={() =>
              void sendMessage(
                "Ármame una combinada segura de 2 patas de partidos distintos con alta probabilidad.",
              )
            }
          >
            <IconTarget size={16} stroke={1.5} aria-hidden="true" />
            <span>Combinada</span>
          </Button>
        </div>

        <form className="fchat-input-row" onSubmit={handleSubmit}>
          <input
            type="text"
            className="input"
            value={input}
            aria-label="Pregunta o valida un pick"
            placeholder="Pregunta o valida un pick..."
            disabled={sending}
            onChange={(e) => setInput(e.target.value)}
          />
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={sending || !input.trim()}
            aria-label="Enviar consulta"
          >
            {sending ? (
              <IconClock size={16} stroke={2} aria-hidden="true" />
            ) : (
              <IconSend size={16} stroke={2} aria-hidden="true" />
            )}
          </Button>
        </form>
      </div>
    </div>
  );
}

export default FloatingChatDrawer;
