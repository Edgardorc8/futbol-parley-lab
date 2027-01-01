import { IconMessageCircle, IconSend } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import type { ChatMessage } from "../../types/api";

export interface ChatAnalystProps {
  initialMessages?: ChatMessage[];
  initialError?: ApiClientError | null;
  onSendMessage?: (text: string) => Promise<ChatMessage>;
}

export function ChatAnalyst({
  initialMessages = [],
  initialError = null,
  onSendMessage,
}: ChatAnalystProps) {
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(initialError);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const prompt = input.trim();
    if (!prompt || sending) return;

    setError(null);
    const userMsg: ChatMessage = {
      id: Date.now(),
      role: "user",
      contenido: prompt,
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setSending(true);

    try {
      let reply: ChatMessage;
      if (onSendMessage) {
        reply = await onSendMessage(prompt);
      } else {
        const res = await apiRequest<{ respuesta?: string; contenido?: string }>(
          "/api/v1/chat/preguntar",
          {
            method: "POST",
            body: { mensaje: prompt },
          },
        );
        reply = {
          id: Date.now() + 1,
          role: "assistant",
          contenido: res.respuesta || res.contenido || "Sin respuesta del analista.",
        };
      }
      setMessages((prev) => [...prev, reply]);
    } catch (err) {
      setError(toApiClientError(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="dashboard-primary">
      <div className="page-header">
        <div>
          <h1 className="page-title">Chat Analista</h1>
          <p className="page-subtitle">
            Consulta pronósticos, cuotas y validación de tickets con datos del modelo
          </p>
        </div>
      </div>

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

      <Card padding="none">
        <div className="card-header">
          <h2 className="card-title">
            <IconMessageCircle size={16} stroke={2} aria-hidden="true" />
            <span>Sesión activa</span>
          </h2>
        </div>

        <div className="chat-messages">
          {messages.length === 0 ? (
            <div className="empty-state">
              <IconMessageCircle size={24} stroke={1.5} aria-hidden="true" />
              <p>Escribe una consulta sobre la jornada o valida una combinada.</p>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`chat-bubble ${
                  msg.role === "user" ? "chat-bubble-user" : "chat-bubble-assistant"
                }`}
              >
                {msg.contenido}
              </div>
            ))
          )}
        </div>

        <form className="chat-form" onSubmit={(e) => void handleSubmit(e)}>
          <div className="dashboard-primary">
            <Input
              id="chat-analyst-input"
              label="Consulta al analista"
              placeholder="Ej. Evalúa los mejores picks de Premier League hoy"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={sending}
            />
          </div>
          <Button type="submit" variant="primary" disabled={sending || !input.trim()}>
            <IconSend size={16} stroke={2} aria-hidden="true" />
            <span>{sending ? "Analizando..." : "Enviar"}</span>
          </Button>
        </form>
      </Card>
    </div>
  );
}

export default ChatAnalyst;
