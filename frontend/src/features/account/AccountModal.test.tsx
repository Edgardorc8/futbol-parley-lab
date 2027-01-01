import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AccountModal } from "./AccountModal";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({
    user: {
      id: 9,
      email: "user@example.com",
      nombre: "Carlos",
      telefono: "",
      role: "user" as const,
      status: "ACTIVE",
      acceso_activo: true,
      referral_code: "FPL-777",
      descuento_referidos_pct: 15,
      bankroll: 100,
      ligas_permitidas: ["eng.1"],
      subscription: {
        plan_code: "pro",
        plan_nombre: "Pro",
        status: "ACTIVE",
        starts_at: "2026-12-01",
        expires_at: "2027-01-31T00:00:00Z",
        extra_ai_credits: 5,
        ai_monthly_limit: 50,
        max_tickets_diarios: 20,
        addons: [],
      },
    },
  }),
}));

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    leagues: [{ slug: "eng.1", nombre: "Premier League", pais: "Inglaterra", code: "PL" }],
  }),
}));

function renderModal() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AccountModal open={true} onClose={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe("AccountModal (Parte E)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockImplementation((url: string, opts?: { method?: string }) => {
      if (url === "/api/v1/referrals/me") {
        return Promise.resolve({
          ok: true,
          referral_code: "FPL-777",
          descuento_disponible_pct: 15,
          aprobados: 1,
          pendientes: 0,
          config: { reward_pct: 15, welcome_pct: 10, max_discount_pct: 60 },
        });
      }
      if (url === "/api/v1/chat/quota") {
        return Promise.resolve({
          ilimitado: false,
          limite_plan: 50,
          extra_creditos: 5,
          restantes: 44,
        });
      }
      if (url === "/api/v1/billing/plans") {
        return Promise.resolve({
          plans: [
            { code: "basico", nombre: "Básico", precio_mensual_usd: 15, ai_monthly_limit: 15 },
            { code: "pro", nombre: "Pro", precio_mensual_usd: 29, ai_monthly_limit: 50 },
          ],
        });
      }
      if (url === "/api/v1/billing/my_payments") {
        return Promise.resolve({ payments: [] });
      }
      if (url === "/api/v1/billing/report_payment" && opts?.method === "POST") {
        return Promise.resolve({
          id: 55,
          plan_code: "pro",
          monto_usd: 24.65,
          metodo: "PAGO_MOVIL",
          referencia: "REF99881",
          dias_solicitados: 30,
          status: "PENDING",
        });
      }
      return Promise.resolve({});
    });
  });

  it("muestra plan, código de referido, calcula rebaja y envía reporte de pago", async () => {
    renderModal();

    await waitFor(() => {
      expect(screen.getByText("Código: FPL-777")).toBeInTheDocument();
      expect(screen.getByText("44/55")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Renovar \/ Cambiar Plan/i }));

    await waitFor(() => {
      expect(screen.getByLabelText(/Monto pagado \(USD\)/i)).toHaveValue(24.65);
    });

    fireEvent.change(screen.getByLabelText(/Referencia \/ Hash/i), {
      target: { value: "REF99881" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Reportar Pago/i }));

    await waitFor(() => {
      expect(apiRequestMock).toHaveBeenCalledWith(
        "/api/v1/billing/report_payment",
        expect.objectContaining({
          method: "POST",
          body: expect.objectContaining({
            plan_code: "pro",
            monto_usd: 24.65,
            referencia: "REF99881",
            usar_descuento_referidos: true,
          }),
        }),
      );
    });
    expect(screen.getByText(/Pago reportado · Plan PRO/i)).toBeInTheDocument();
  });
});
