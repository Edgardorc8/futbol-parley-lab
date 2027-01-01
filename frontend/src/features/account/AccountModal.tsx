import {
  IconCheck,
  IconCopy,
  IconGift,
  IconRefresh,
  IconSend,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { useAuth } from "../../auth/AuthContext";
import { Badge } from "../../components/ui/Badge";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";
import { Modal } from "../../components/ui/Modal";
import type {
  BillingPlanDetail,
  BillingPlansApiResponse,
  ChatQuotaInfo,
  ReferralsMeResponse,
  UserPaymentRecord,
} from "../../types/centro";
import { formatUsd } from "../../utils/format";
import { useWorkspace } from "../navigation/WorkspaceContext";

export interface AccountModalProps {
  open: boolean;
  onClose: () => void;
}

const DEFAULT_METHODS = ["PAGO_MOVIL", "BINANCE", "ZELLE", "TRANSFERENCIA"];

export function AccountModal({ open, onClose }: AccountModalProps) {
  const { user } = useAuth();
  const { leagues } = useWorkspace();
  const queryClient = useQueryClient();

  const [showRenew, setShowRenew] = useState(false);
  const [copied, setCopied] = useState(false);
  const [planCode, setPlanCode] = useState("");
  const [metodo, setMetodo] = useState("PAGO_MOVIL");
  const [usarRef, setUsarRef] = useState(true);
  const [monto, setMonto] = useState("");
  const [referencia, setReferencia] = useState("");
  const [nota, setNota] = useState("");
  const [confirmBanner, setConfirmBanner] = useState<string | null>(null);

  const referralsQuery = useQuery<ReferralsMeResponse>({
    queryKey: ["referrals-me"],
    queryFn: ({ signal }) =>
      apiRequest<ReferralsMeResponse>("/api/v1/referrals/me", { signal }),
    enabled: open && Boolean(user),
    staleTime: 60_000,
  });

  const quotaQuery = useQuery<ChatQuotaInfo>({
    queryKey: ["chat-quota"],
    queryFn: ({ signal }) => apiRequest<ChatQuotaInfo>("/api/v1/chat/quota", { signal }),
    enabled: open && Boolean(user),
    staleTime: 60_000,
  });

  const plansQuery = useQuery<BillingPlansApiResponse>({
    queryKey: ["billing-plans"],
    queryFn: ({ signal }) =>
      apiRequest<BillingPlansApiResponse>("/api/v1/billing/plans", { signal }),
    enabled: open && Boolean(user),
    staleTime: 300_000,
  });

  const myPaymentsQuery = useQuery<{ payments?: UserPaymentRecord[] }>({
    queryKey: ["my-payments"],
    queryFn: ({ signal }) =>
      apiRequest<{ payments?: UserPaymentRecord[] }>("/api/v1/billing/my_payments", {
        signal,
      }),
    enabled: open && Boolean(user),
    staleTime: 60_000,
  });

  const plans = useMemo<BillingPlanDetail[]>(
    () => plansQuery.data?.plans ?? plansQuery.data?.planes ?? [],
    [plansQuery.data],
  );
  const methods = plansQuery.data?.metodos_pago ?? DEFAULT_METHODS;

  const refDesc = Number(
    referralsQuery.data?.descuento_disponible_pct ?? user?.descuento_referidos_pct ?? 0,
  );
  const refCfg = referralsQuery.data?.config ?? {
    reward_pct: 15,
    welcome_pct: 10,
    max_discount_pct: 60,
  };
  const refCode = referralsQuery.data?.referral_code || user?.referral_code || "";
  const refUrl = refCode
    ? `${window.location.origin}/?ref=${encodeURIComponent(refCode)}`
    : "";

  const selectedPlan = useMemo(() => {
    const target = planCode || user?.subscription.plan_code || plans[0]?.code || "pro";
    return plans.find((p) => p.code === target) ?? plans[0] ?? null;
  }, [planCode, plans, user?.subscription.plan_code]);

  const basePrice = Number(selectedPlan?.precio_mensual_usd ?? 0);
  const discountUsd =
    usarRef && refDesc > 0 ? Number((basePrice * (refDesc / 100)).toFixed(2)) : 0;
  const finalPrice = Number(Math.max(0, basePrice - discountUsd).toFixed(2));

  useEffect(() => {
    if (selectedPlan && !planCode) {
      setPlanCode(selectedPlan.code);
    }
  }, [selectedPlan, planCode]);

  useEffect(() => {
    if (finalPrice > 0) {
      setMonto(finalPrice.toFixed(2));
    }
  }, [finalPrice]);

  const reportMutation = useMutation({
    mutationFn: () =>
      apiRequest<UserPaymentRecord>("/api/v1/billing/report_payment", {
        method: "POST",
        body: {
          plan_code: selectedPlan?.code || planCode || "pro",
          monto_usd: Number(monto),
          metodo,
          referencia: referencia.trim(),
          comprobante_nota: nota.trim(),
          dias_solicitados: 30,
          addons_solicitados: [],
          usar_descuento_referidos: usarRef && refDesc > 0,
        },
      }),
    onSuccess: (rec) => {
      setConfirmBanner(
        `Pago reportado · Plan ${(rec.plan_code || planCode).toUpperCase()} · ${formatUsd(rec.monto_usd ?? Number(monto))} · Ref. ${rec.referencia || referencia.trim()}`,
      );
      setReferencia("");
      setNota("");
      setShowRenew(false);
      void queryClient.invalidateQueries({ queryKey: ["my-payments"] });
      void queryClient.invalidateQueries({ queryKey: ["referrals-me"] });
    },
  });

  if (!user) return null;

  const sub = user.subscription;
  const expiresLabel = sub.expires_at ? sub.expires_at.slice(0, 10) : "Sin vencimiento";
  const q = quotaQuery.data;
  const chatQuotaLabel = !q
    ? `${sub.ai_monthly_limit}/mes`
    : q.ilimitado
      ? "Ilimitado"
      : `${q.restantes ?? 0}/${(q.limite_plan ?? 0) + (q.extra_creditos ?? 0)}`;

  const handleCopyRef = async () => {
    if (!refUrl) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(refUrl);
        setCopied(true);
      }
    } catch {
      setCopied(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!referencia.trim() || Number(monto) <= 0) return;
    setConfirmBanner(null);
    reportMutation.mutate();
  };

  const myPayments = myPaymentsQuery.data?.payments ?? [];

  return (
    <Modal open={open} wide title="Mi Cuenta, Suscripción y Referidos" onClose={onClose}>
      <div className="account-kpi-grid">
        <Card padding="sm">
          <div className="kpi-label">Plan activo</div>
          <div className="kpi-value">{(sub.plan_nombre || sub.plan_code).toUpperCase()}</div>
          <div className="kpi-sub">{leagues.length} ligas activas</div>
        </Card>

        <Card padding="sm">
          <div className="kpi-label">Vence</div>
          <div className="kpi-value mono">{expiresLabel}</div>
          <div className="kpi-sub">{user.email}</div>
        </Card>

        <Card padding="sm">
          <div className="kpi-label">Chat Analista</div>
          <div className="kpi-value mono">{chatQuotaLabel}</div>
          <div className="kpi-sub">Consultas disponibles</div>
        </Card>

        <Card padding="sm">
          <div className="kpi-label">Rebaja Referidos</div>
          <div className="kpi-value mono text-positive">{refDesc.toFixed(0)}%</div>
          <div className="kpi-sub">Tope acumulable {refCfg.max_discount_pct}%</div>
        </Card>
      </div>

      {confirmBanner ? (
        <Banner
          variant="success"
          codigo="PAGO_REPORTADO"
          mensaje={confirmBanner}
          accion="Un administrador validará tu comprobante para activar la suscripción."
        />
      ) : null}

      <div className="ref-box">
        <div className="featured-row">
          <span className="meta-inline team-name">
            <IconGift size={16} stroke={2} aria-hidden="true" />
            <span>Invita y ahorra en tu suscripción</span>
          </span>
          {refCode ? <Badge variant="success">Código: {refCode}</Badge> : null}
        </div>

        <p className="team-meta">
          Cada invitado que apruebe su primer pago te suma{" "}
          <strong className="text-positive">{refCfg.reward_pct}%</strong> de rebaja mensual
          (hasta <strong>{refCfg.max_discount_pct}%</strong>) y recibe{" "}
          <strong>{refCfg.welcome_pct}%</strong> de bienvenida.
        </p>

        {refUrl ? (
          <div className="ref-copy-row">
            <input
              type="text"
              readOnly
              className="input ref-copy-input"
              aria-label="Enlace de referido"
              value={refUrl}
            />
            <Button variant="primary" size="sm" onClick={() => void handleCopyRef()}>
              {copied ? (
                <>
                  <IconCheck size={16} stroke={2} aria-hidden="true" />
                  <span>Copiado</span>
                </>
              ) : (
                <>
                  <IconCopy size={16} stroke={2} aria-hidden="true" />
                  <span>Copiar enlace</span>
                </>
              )}
            </Button>
          </div>
        ) : null}

        <div className="filter-bar team-meta">
          <span>
            Aprobados: <strong className="text-positive">{referralsQuery.data?.aprobados ?? 0}</strong>
          </span>
          <span>
            Pendientes: <strong className="text-accent">{referralsQuery.data?.pendientes ?? 0}</strong>
          </span>
          <span>
            Rebaja disponible: <strong className="text-positive">{refDesc.toFixed(0)}%</strong>
          </span>
        </div>
      </div>

      <Button variant="secondary" onClick={() => setShowRenew((prev) => !prev)}>
        <IconRefresh size={16} stroke={2} aria-hidden="true" />
        <span>{showRenew ? "Ocultar formulario de pago" : "Renovar / Cambiar Plan"}</span>
      </Button>

      {showRenew && plans.length > 0 ? (
        <form className="account-form" onSubmit={handleSubmit}>
          {reportMutation.error ? (
            <Banner
              variant="danger"
              codigo={toApiClientError(reportMutation.error).codigo}
              mensaje={toApiClientError(reportMutation.error).mensaje}
              accion={toApiClientError(reportMutation.error).accion}
            />
          ) : null}

          <div className="two-col-grid">
            <div className="field">
              <label className="field-label" htmlFor="acc-plan">
                Plan
              </label>
              <select
                id="acc-plan"
                className="select"
                value={selectedPlan?.code ?? ""}
                onChange={(e) => setPlanCode(e.target.value)}
              >
                {plans.map((p) => (
                  <option key={p.code} value={p.code}>
                    {p.nombre} · {formatUsd(p.precio_mensual_usd)}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="acc-metodo">
                Método de pago
              </label>
              <select
                id="acc-metodo"
                className="select"
                value={metodo}
                onChange={(e) => setMetodo(e.target.value)}
              >
                {methods.map((m) => (
                  <option key={m} value={m}>
                    {m.replace(/_/g, " ")}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {refDesc > 0 ? (
            <>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={usarRef}
                  onChange={(e) => setUsarRef(e.target.checked)}
                />
                <span>Aplicar mi rebaja de referidos ({refDesc.toFixed(0)}%)</span>
              </label>
              <div className="team-meta mono">
                Precio base: {formatUsd(basePrice)} − Rebaja: -{formatUsd(discountUsd)} ={" "}
                <strong className="text-positive">{formatUsd(finalPrice)}</strong>
              </div>
            </>
          ) : null}

          <div className="two-col-grid">
            <Input
              id="acc-monto"
              label="Monto pagado (USD)"
              type="number"
              min="0.5"
              step="0.01"
              required
              value={monto}
              onChange={(e) => setMonto(e.target.value)}
            />
            <Input
              id="acc-ref"
              label="Referencia / Hash"
              type="text"
              required
              minLength={3}
              placeholder="Ej. 00482910"
              value={referencia}
              onChange={(e) => setReferencia(e.target.value)}
            />
          </div>

          <Input
            id="acc-nota"
            label="Nota / banco origen (opcional)"
            type="text"
            placeholder="Ej. Banco Mercantil / Binance Pay"
            value={nota}
            onChange={(e) => setNota(e.target.value)}
          />

          <Button type="submit" variant="primary" disabled={reportMutation.isPending}>
            <IconSend size={16} stroke={2} aria-hidden="true" />
            <span>
              {reportMutation.isPending
                ? "Enviando comprobante..."
                : "Reportar Pago de Renovación / Cambio"}
            </span>
          </Button>
        </form>
      ) : null}

      {myPayments.length > 0 ? (
        <div className="slip-list">
          <div className="kpi-label">Últimos reportes de pago</div>
          {myPayments.slice(0, 4).map((p) => (
            <div key={p.id} className="leg-row">
              <div>
                <strong>{p.plan_code.toUpperCase()}</strong> ·{" "}
                <span className="mono">{formatUsd(p.monto_usd)}</span> · {p.metodo} · Ref.{" "}
                <span className="mono">{p.referencia}</span>
              </div>
              <Badge
                variant={
                  p.status === "APPROVED"
                    ? "success"
                    : p.status === "REJECTED"
                      ? "danger"
                      : "warning"
                }
              >
                {p.status}
              </Badge>
            </div>
          ))}
        </div>
      ) : null}

      <div className="team-meta">
        Add-ons activos: {sub.addons.length > 0 ? sub.addons.join(", ") : "Ninguno"}
      </div>
    </Modal>
  );
}

export default AccountModal;
