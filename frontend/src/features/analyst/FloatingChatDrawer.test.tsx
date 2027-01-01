import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LeagueMeta } from "../../types/centro";
import { BetSlipProvider, useBetSlip } from "../tickets/BetSlipContext";
import { FloatingChatDrawer } from "./FloatingChatDrawer";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

const plMeta: LeagueMeta = {
  slug: "eng.1",
  nombre: "Premier League",
  pais: "Inglaterra",
  code: "PL",
};

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    selectedDate: "2026-12-26",
    setSelectedDate: vi.fn(),
    selectedLeague: "TODAS",
    setSelectedLeague: vi.fn(),
    searchText: "",
    setSearchText: vi.fn(),
    leagues: [plMeta],
    getLeagueMeta: () => plMeta,
    centro: undefined,
    cards: [],
    calendarDays: {},
    isLoadingCentro: false,
    centroError: null,
    refetchCentro: vi.fn(),
  }),
}));

function SeedSlip() {
  const { replaceLegs } = useBetSlip();
  useEffect(() => {
    replaceLegs([
      {
        partido: "Fulham vs Brighton",
        mercado: "1X2",
        seleccion: "Fulham",
        cuota: 2.35,
        fecha: "2026-12-26",
        game_id: "g-1",
      },
    ]);
  }, [replaceLegs]);
  return null;
}

function SlipCounter() {
  const { legs } = useBetSlip();
  return <div data-testid="slip-selections">{legs.map((l) => l.seleccion).join(",")}</div>;
}

function renderDrawer(withSeededSlip = false) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BetSlipProvider>
          {withSeededSlip ? <SeedSlip /> : null}
          <SlipCounter />
          <FloatingChatDrawer onClose={onClose} />
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onClose };
}

describe("FloatingChatDrawer (Parte D)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockImplementation((url: string) => {
      if (url === "/api/v1/chat/sessions") {
        return Promise.resolve({
          ok: true,
          sessions: [],
          quota: { ilimitado: false, limite_plan: 30, extra_creditos: 5, restantes: 28 },
        });
      }
      if (url === "/api/v1/chat/validar_boleta") {
        return Promise.resolve({
          ok: true,
          session_id: 7,
          respuesta: "Conviene cambiar la pata de Fulham por Doble Oportunidad X2.",
          validacion_boleta: {
            veredicto: "CAMBIAR_PATAS",
            patas: [
              {
                partido: "Fulham vs Brighton",
                mercado: "1X2",
                seleccion: "Fulham",
                veredicto: "CAMBIAR",
                motivo: "Brighton domina la posesión visitante.",
                reemplazo: {
                  game_id: "g-1",
                  partido: "Fulham vs Brighton",
                  mercado: "Doble Oportunidad",
                  seleccion: "Brighton o Empate (X2)",
                  cuota_ejecutable: 1.32,
                  probabilidad: 0.79,
                },
              },
            ],
          },
        });
      }
      if (url === "/api/v1/chat/preguntar") {
        return Promise.resolve({
          ok: true,
          session_id: 8,
          respuesta: "Arsenal es la opción más sólida hoy.",
          picks: [
            {
              game_id: "g-2",
              partido: "Arsenal vs Chelsea",
              mercado: "1X2",
              seleccion: "Arsenal",
              cuota_ejecutable: 1.75,
              probabilidad: 0.64,
            },
          ],
        });
      }
      return Promise.resolve({ ok: true, messages: [] });
    });
  });

  it("muestra cuota, envía consulta al analista y permite agregar pick recomendado a boleta", async () => {
    renderDrawer(false);

    await waitFor(() => {
      expect(screen.getByText(/28\/35/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Pregunta o valida un pick/i), {
      target: { value: "Dame el mejor pick hoy" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Enviar consulta" }));

    await waitFor(() => {
      expect(screen.getByText("Arsenal es la opción más sólida hoy.")).toBeInTheDocument();
    });
    expect(screen.getByText("Picks Recomendados")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Alternar Arsenal vs Chelsea en boleta/i }));
    expect(screen.getByTestId("slip-selections")).toHaveTextContent("Arsenal");
  });

  it("valida boleta activa con 1 clic y permite aplicar reemplazo sugerido en boleta", async () => {
    renderDrawer(true);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Validar Boleta \(1\)/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Validar Boleta \(1\)/i }));

    await waitFor(() => {
      expect(screen.getByText("Validación Boleta")).toBeInTheDocument();
    });
    expect(screen.getByText("AJUSTAR")).toBeInTheDocument();
    expect(screen.getByText("CAMBIAR")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Reemplazar/i }));
    expect(screen.getByTestId("slip-selections")).toHaveTextContent("Brighton o Empate (X2)");
  });
});
