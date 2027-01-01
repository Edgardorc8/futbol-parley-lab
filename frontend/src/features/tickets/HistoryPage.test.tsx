import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  HistorialAgenteFechaResponse,
  HistorialCompletoResponse,
  LeagueMeta,
} from "../../types/centro";
import { todayIsoDate } from "../../utils/format";
import { BetSlipProvider } from "./BetSlipContext";
import { HistoryPage } from "./HistoryPage";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

const plMeta: LeagueMeta = {
  slug: "eng.1",
  nombre: "Premier League",
  pais: "Inglaterra",
  code: "PL",
  logo: "https://example.com/pl.png",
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

const today = todayIsoDate();

const historialFixture: HistorialCompletoResponse = {
  ganadas: 12,
  perdidas: 6,
  pendientes: 4,
  acierto: 0.667,
  tickets_resumen: {
    total: 2,
    ganadas: 1,
    perdidas: 0,
    pendientes: 1,
    tasa_acierto: 1.0,
    con_monto: 1,
    beneficio: 14.5,
    tickets: [
      {
        id: 101,
        fecha: today,
        stake: 10,
        cuota_total: 2.45,
        prob_conjunta: 0.55,
        resultado: "GANADA",
        beneficio: 14.5,
        importe_devuelto: 24.5,
        notas: "Combinada Premier",
        liquidado_at: today,
        idempotency_key: null,
        es_activo: true,
        patas: [
          {
            partido: "Arsenal vs Chelsea",
            mercado: "1X2",
            seleccion: "Arsenal",
            cuota: 1.75,
            estado_liquidacion: "GANADA",
            marcador: "2-0",
          },
          {
            partido: "Fulham vs Brighton",
            mercado: "Total OVER 1.5",
            seleccion: "Over 1.5 Goles",
            cuota: 1.4,
            estado_liquidacion: "GANADA",
            marcador: "1-2",
          },
        ],
        piernas_estado: null,
      },
      {
        id: 102,
        fecha: today,
        stake: 0,
        cuota_total: 1.85,
        prob_conjunta: 0.6,
        resultado: "PENDIENTE",
        beneficio: 0,
        importe_devuelto: 0,
        notas: "",
        liquidado_at: null,
        idempotency_key: null,
        es_activo: true,
        patas: [
          {
            partido: "Liverpool vs Everton",
            mercado: "1X2",
            seleccion: "Liverpool",
            cuota: 1.85,
            estado_liquidacion: "PENDIENTE",
          },
        ],
        piernas_estado: null,
      },
    ],
  },
  agente_resumen: {
    fecha_hoy: today,
    global: { ganadas: 8, perdidas: 3, pendientes: 1, acierto_pct: 72.7, roi_pct: 14.2, beneficio_u: 3.5 },
    consenso: { ganadas: 5, perdidas: 1, pendientes: 0, acierto_pct: 83.3, roi_pct: 22.1, beneficio_u: 2.8 },
    picks_recientes: [],
    fechas_disponibles: [{ fecha: "2026-12-25", total: 4, ganadas: 3, perdidas: 1, pendientes: 0 }],
  },
  picks: [
    {
      id: 1,
      fecha: today,
      liga: "eng.1",
      partido: "Arsenal vs Chelsea",
      mercado: "1X2",
      mercado_canonico: "1X2",
      seleccion: "Arsenal",
      prob_real: 0.62,
      cuota: 1.75,
      marcador: "2 - 0",
      resultado: "GANADA",
    },
  ],
  por_mercado: [
    {
      mercado: "1X2",
      ganadas: 10,
      perdidas: 4,
      pendientes: 1,
      acierto: 0.714,
      roi: 0.125,
      beneficio_u: 1.75,
    },
  ],
};

const agentDayFixture: HistorialAgenteFechaResponse = {
  ok: true,
  fecha: today,
  resumen: { total: 1, ganadas: 1, perdidas: 0, pendientes: 0 },
  picks: [
    {
      id: 50,
      fecha: today,
      partido: "Arsenal vs Chelsea",
      mercado: "1X2",
      seleccion: "Arsenal",
      cuota: 1.75,
      rol: "PICK_ESTRELLA",
      marcador: "2-0",
      resultado: "GANADA",
    },
  ],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BetSlipProvider>
          <HistoryPage />
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("HistoryPage (Parte C)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockImplementation((url: string, opts?: { method?: string }) => {
      if (opts?.method === "DELETE") return Promise.resolve({ ok: true });
      if (url.startsWith("/api/v1/historial/agente")) return Promise.resolve(agentDayFixture);
      return Promise.resolve(historialFixture);
    });
  });

  it("muestra 4 KPIs, 4 pestañas, tickets con progreso y permite navegar por Historial Analista, Modelo y Mercados", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Combinada Premier")).toBeInTheDocument();
    });

    const tablist = screen.getByRole("tablist", { name: /Secciones del historial/i });
    expect(within(tablist).getAllByRole("tab")).toHaveLength(4);

    // Filtrar tickets a Ganados
    fireEvent.click(screen.getByRole("button", { name: /Ganados \(1\)/i }));
    expect(screen.getByText("Combinada Premier")).toBeInTheDocument();
    expect(screen.queryByText("Liverpool vs Everton")).not.toBeInTheDocument();

    // Ir a Historial Analista (prioridad hoy + selector calendario único)
    fireEvent.click(within(tablist).getByRole("tab", { name: /Historial Analista/i }));
    await waitFor(() => {
      expect(screen.getByText("Estrella")).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Seleccionar fecha del historial analista/i)).toHaveValue(today);

    // Ir a Resultados del Modelo y verificar ausencia de EV / CLV
    fireEvent.click(within(tablist).getByRole("tab", { name: /Resultados del Modelo/i }));
    expect(screen.getByText("Arsenal vs Chelsea")).toBeInTheDocument();
    const modelTable = screen.getByRole("table");
    expect(within(modelTable).queryByText("EV")).not.toBeInTheDocument();
    expect(within(modelTable).queryByText("CLV")).not.toBeInTheDocument();

    // Ir a Rendimiento por Mercado
    fireEvent.click(within(tablist).getByRole("tab", { name: /Rendimiento por Mercado/i }));
    expect(screen.getByText("Rendimiento Histórico por Mercado")).toBeInTheDocument();
    expect(screen.getByText("+1.75u")).toBeInTheDocument();
  });

  it("confirma eliminación de ticket mediante Modal accesible", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Eliminar ticket 101" })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Eliminar ticket 101" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Eliminar" }));

    await waitFor(() => {
      expect(apiRequestMock).toHaveBeenCalledWith("/api/v1/tickets/101", { method: "DELETE" });
    });
  });
});
