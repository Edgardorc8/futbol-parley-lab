import { IconReceipt, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import { Modal } from "../../components/ui/Modal";
import type { TicketLeg } from "../../types/api";
import { formatOdds, formatPct, todayIsoDate } from "../../utils/format";
import { buildLegKey } from "./BetSlipContext";

export interface TicketFormProps {
  legs: TicketLeg[];
  combinedOdds: number;
  combinedProb: number;
  onRemoveLeg: (key: string) => void;
  onClearLegs: () => void;
  onSaved?: () => void;
  submitTicket?: (payload: {
    fecha: string;
    stake: number;
    notas: string;
    idempotency_key: string;
    patas: TicketLeg[];
  }) => Promise<unknown>;
}

export function TicketForm({
  legs,
  combinedOdds,
  combinedProb,
  onRemoveLeg,
  onClearLegs,
  onSaved,
  submitTicket,
}: TicketFormProps) {
  const [stakeText, setStakeText] = useState("10");
  const [notas, setNotas] = useState("");
  const [stakeError, setStakeError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [confirmation, setConfirmation] = useState<string | null>(null);
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setConfirmation(null);
    setStakeError(null);

    if (legs.length === 0) {
      return;
    }

    const parsedStake = stakeText.trim() === "" ? 0 : Number(stakeText);
    if (!Number.isFinite(parsedStake) || parsedStake < 0) {
      setStakeError("Ingresa un monto válido mayor o igual a 0.");
      return;
    }

    const payload = {
      fecha: legs[0]?.fecha || todayIsoDate(),
      stake: Number(parsedStake.toFixed(2)),
      notas: notas.trim(),
      idempotency_key: `tk_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`,
      patas: legs,
    };

    setSubmitting(true);
    try {
      if (submitTicket) {
        await submitTicket(payload);
      } else {
        await apiRequest("/api/v1/tickets", {
          method: "POST",
          body: payload,
        });
      }
      setConfirmation(
        `Ticket guardado · stake $${payload.stake.toFixed(2)} USD · cuota ${formatOdds(combinedOdds)}`,
      );
      setNotas("");
      onClearLegs();
      onSaved?.();
    } catch (err) {
      setError(toApiClientError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card padding="none">
      <div className="card-header">
        <h2 className="card-title">
          <IconReceipt size={16} stroke={2} aria-hidden="true" />
          <span>Boleta ({legs.length})</span>
        </h2>
        {legs.length > 0 ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setConfirmClearOpen(true)}
            aria-label="Vaciar boleta"
          >
            <IconTrash size={16} stroke={2} aria-hidden="true" />
            <span>Limpiar</span>
          </Button>
        ) : null}
      </div>

      <div className="modal-body">
        {confirmation ? <Banner variant="success" mensaje={confirmation} /> : null}

        {error ? (
          <Banner
            variant="danger"
            codigo={error.codigo}
            mensaje={error.mensaje}
            accion={error.accion}
          />
        ) : null}

        {legs.length === 0 ? (
          <div className="empty-state">
            <IconReceipt size={24} stroke={1.5} aria-hidden="true" />
            <p>Agrega selecciones con + para armar tu simple o combinada.</p>
          </div>
        ) : (
          <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
            <div className="slip-list">
              {legs.map((leg) => {
                const key = buildLegKey(leg);
                return (
                  <div key={key} className="slip-item">
                    <div className="team-cell">
                      <span>{leg.seleccion}</span>
                      <span className="team-meta">
                        {leg.partido} · {leg.mercado}
                      </span>
                    </div>
                    <div className="app-topbar-actions">
                      <span className="odds-chip">{formatOdds(leg.cuota)}</span>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => onRemoveLeg(key)}
                        aria-label={`Quitar ${leg.seleccion}`}
                      >
                        <IconTrash size={16} stroke={2} aria-hidden="true" />
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="slip-summary">
              <span className="text-muted">Cuota total</span>
              <span className="mono">{formatOdds(combinedOdds)}</span>
            </div>
            {combinedProb > 0 ? (
              <div className="slip-summary">
                <span className="text-muted">Prob. conjunta</span>
                <span className="mono">{formatPct(combinedProb)}</span>
              </div>
            ) : null}

            <Input
              id="ticket-stake"
              label="Stake (USD, opcional)"
              type="number"
              min="0"
              step="0.5"
              value={stakeText}
              onChange={(e) => setStakeText(e.target.value)}
              error={stakeError}
            />

            <Input
              id="ticket-notas"
              label="Notas (opcional)"
              type="text"
              maxLength={240}
              value={notas}
              onChange={(e) => setNotas(e.target.value)}
            />

            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting ? "Guardando..." : "Guardar ticket"}
            </Button>
          </form>
        )}
      </div>

      <Modal
        open={confirmClearOpen}
        title="Vaciar boleta"
        onClose={() => setConfirmClearOpen(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmClearOpen(false)}>
              Cancelar
            </Button>
            <Button
              variant="danger"
              onClick={() => {
                onClearLegs();
                setConfirmClearOpen(false);
              }}
            >
              Vaciar boleta
            </Button>
          </>
        }
      >
        <p>Se eliminarán las {legs.length} selecciones actuales de la boleta.</p>
      </Modal>
    </Card>
  );
}
