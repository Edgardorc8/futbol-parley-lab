import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AdminPage } from "./AdminPage";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    leagues: [
      { slug: "eng.1", nombre: "Premier League", pais: "Inglaterra", code: "PL" },
      { slug: "esp.1", nombre: "LaLiga", pais: "España", code: "LL" },
    ],
  }),
}));

function renderAdmin() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AdminPage />
    </QueryClientProvider>,
  );
}

describe("AdminPage (Parte E)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockImplementation((url: string, opts?: { method?: string }) => {
      if (url === "/api/v1/admin/metrics") {
        return Promise.resolve({
          ok: true,
          usuarios: { activos: 14, por_vencer_3d: 2, pendientes: 3, vencidos: 1, suspendidos: 0 },
          pagos_pendientes: 1,
          ingresos_usd_mes: 320,
          ingresos_usd_total: 1450,
          consultas_ia_mes: 88,
        });
      }
      if (url.startsWith("/api/v1/admin/payments?")) {
        return Promise.resolve({
          ok: true,
          payments: [
            {
              id: 77,
              user_nombre: "Luis",
              user_email: "luis@example.com",
              plan_code: "pro",
              monto_usd: 29,
              metodo: "BINANCE",
              referencia: "BN-4402",
              dias_solicitados: 30,
              status: "PENDING",
            },
          ],
        });
      }
      if (url === "/api/v1/admin/payments/77/review" && opts?.method === "POST") {
        return Promise.resolve({ ok: true });
      }
      if (url.startsWith("/api/v1/admin/users")) {
        return Promise.resolve({
          ok: true,
          users: [
            {
              id: 10,
              nombre: "Luis",
              email: "luis@example.com",
              role: "user",
              status: "ACTIVE",
              plan_code: "pro",
              expires_at: "2027-02-01T00:00:00Z",
              bankroll: 100,
              ai_usado_mes: 4,
              ai_monthly_limit: 50,
              extra_ai_credits: 0,
              total_tickets: 5,
            },
          ],
        });
      }
      if (url === "/api/v1/admin/referrals") {
        return Promise.resolve({
          ok: true,
          config: { reward_pct: 15, welcome_pct: 10, max_discount_pct: 60 },
          total_aprobados: 6,
          total_pendientes: 2,
          descuentos_otorgados_usd: 45,
        });
      }
      if (url === "/api/v1/billing/plans") {
        return Promise.resolve({
          plans: [
            {
              code: "pro",
              nombre: "Pro",
              precio_mensual_usd: 29,
              ai_monthly_limit: 50,
              features: { ligas_permitidas: ["eng.1"] },
            },
          ],
        });
      }
      if (url === "/api/v1/admin/audit?limit=50") {
        return Promise.resolve({
          ok: true,
          logs: [
            {
              id: 1,
              accion: "APPROVE_PAYMENT",
              admin_email: "admin@fpl.com",
              target_email: "luis@example.com",
              created_at: "2027-01-01T18:00:00Z",
            },
          ],
        });
      }
      if (url.startsWith("/api/v1/admin/errores")) {
        return Promise.resolve({
          ok: true,
          total: 1,
          abiertos: 1,
          errores: [
            {
              id: 12,
              origen: "frontend",
              codigo: "ERR_CLIENT_TEST",
              endpoint_o_vista: "/dashboard",
              mensaje_tecnico: "Error de prueba capturado",
              ocurrencias: 2,
              ultima_vez_at: "2027-01-01T18:30:00Z",
              estado: "ABIERTO",
            },
          ],
        });
      }
      if (url === "/api/v1/admin/errores/12/resolver" && opts?.method === "POST") {
        return Promise.resolve({ ok: true, id: 12, estado: "RESUELTO" });
      }
      return Promise.resolve({ ok: true });
    });
  });

  it("muestra métricas anidadas reales, aprueba pago con {aprobar: true} y resuelve errores internos en Auditoría", async () => {
    renderAdmin();

    await waitFor(() => {
      expect(screen.getByText("$320.00 USD")).toBeInTheDocument();
    });
    expect(screen.getByText("14")).toBeInTheDocument();

    const tablist = screen.getByRole("tablist", { name: /Secciones administrativas/i });
    expect(within(tablist).getAllByRole("tab")).toHaveLength(4);

    // Aprobar pago pendiente
    fireEvent.click(screen.getByRole("button", { name: /Aprobar y Activar/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirmar" }));

    await waitFor(() => {
      expect(apiRequestMock).toHaveBeenCalledWith(
        "/api/v1/admin/payments/77/review",
        expect.objectContaining({
          method: "POST",
          body: { aprobar: true, rejection_reason: "" },
        }),
      );
    });

    // Cambiar a Auditoría y Errores y resolver error interno #12
    fireEvent.click(within(tablist).getByRole("tab", { name: /Auditoría y Errores/i }));
    await waitFor(() => {
      expect(screen.getByText("ERR_CLIENT_TEST")).toBeInTheDocument();
    });
    expect(screen.getByText("APPROVE_PAYMENT")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Marcar resuelto/i }));
    await waitFor(() => {
      expect(apiRequestMock).toHaveBeenCalledWith(
        "/api/v1/admin/errores/12/resolver",
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
