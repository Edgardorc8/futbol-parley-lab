import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CentroPronosticosResponse, LeagueMeta } from "../../types/centro";
import { BetSlipProvider } from "../tickets/BetSlipContext";
import { BestPicksPage } from "./BestPicksPage";

const mockCentro: CentroPronosticosResponse = {
  fecha: "2026-12-26",
  partidos_cards: [
    {
      game_id: "g-1",
      fecha: "2026-12-26",
      hora: "11:00 AM",
      liga: "premier",
      liga_nombre: "Premier League",
      partido: "Fulham vs Brighton",
      home: { nombre: "Fulham", logo: "https://example.com/ful.png" },
      away: { nombre: "Brighton", logo: "https://example.com/bha.png" },
      completado: false,
    },
    {
      game_id: "g-2",
      fecha: "2026-12-26",
      hora: "01:30 PM",
      liga: "premier",
      liga_nombre: "Premier League",
      partido: "Newcastle vs Man City",
      home: { nombre: "Newcastle", logo: "https://example.com/new.png" },
      away: { nombre: "Man City", logo: "https://example.com/mci.png" },
      completado: false,
    },
  ],
  pick_duro_jornada: {
    disponible: true,
    game_id: "g-1",
    fecha: "2026-12-26",
    liga: "premier",
    liga_nombre: "Premier League",
    hora: "11:00 AM",
    partido: "Fulham vs Brighton",
    mercado: "Doble Oportunidad",
    seleccion: "Brighton o Empate (X2)",
    probabilidad: 0.829,
    cuota_ejecutable: 1.25,
    razon: "Consistencia visitante sólida.",
  },
  combinada_1: {
    disponible: true,
    cuota_total: 2.04,
    probabilidad_conjunta: 0.539,
    stake_sugerido: 2.5,
    piernas: [
      {
        game_id: "g-1",
        partido: "Fulham vs Brighton",
        mercado: "Doble Oportunidad",
        seleccion: "Brighton o Empate (X2)",
        cuota_ejecutable: 1.25,
        probabilidad: 0.829,
      },
      {
        game_id: "g-2",
        partido: "Newcastle vs Man City",
        mercado: "Hándicap Asiático",
        seleccion: "Newcastle +1.5 Goles",
        cuota_ejecutable: 1.63,
        probabilidad: 0.65,
      },
    ],
  },
  combinada_2: {
    disponible: true,
    cuota_total: 2.42,
    probabilidad_conjunta: 0.465,
    stake_sugerido: 1.0,
    piernas: [
      {
        game_id: "g-1",
        partido: "Fulham vs Brighton",
        mercado: "Total OVER 1.5",
        seleccion: "Over 1.5 Goles",
        cuota_ejecutable: 1.35,
        probabilidad: 0.78,
      },
      {
        game_id: "g-2",
        partido: "Newcastle vs Man City",
        mercado: "Total OVER 2.5",
        seleccion: "Over 2.5 Goles",
        cuota_ejecutable: 1.79,
        probabilidad: 0.6,
      },
    ],
  },
  picks_oficiales: [
    {
      game_id: "g-1",
      liga: "premier",
      liga_nombre: "Premier League",
      hora: "11:00 AM",
      partido: "Fulham vs Brighton",
      mercado: "Doble Oportunidad",
      seleccion: "Brighton o Empate (X2)",
      probabilidad: 0.829,
      cuota_ejecutable: 1.25,
    },
    {
      game_id: "g-2",
      liga: "premier",
      liga_nombre: "Premier League",
      hora: "01:30 PM",
      partido: "Newcastle vs Man City",
      mercado: "Hándicap Asiático",
      seleccion: "Newcastle +1.5 Goles",
      probabilidad: 0.782,
      cuota_ejecutable: 1.35,
    },
  ],
  por_mercado: {
    CORNERS: [
      {
        game_id: "g-1",
        liga: "premier",
        liga_nombre: "Premier League",
        hora: "11:00 AM",
        partido: "Fulham vs Brighton",
        mercado: "Córners Total OVER 9.5",
        seleccion: "Over 9.5 Córners",
        probabilidad: 0.66,
        cuota_ejecutable: 1.72,
      },
    ],
    TARJETAS: [
      {
        game_id: "g-2",
        liga: "premier",
        liga_nombre: "Premier League",
        hora: "01:30 PM",
        partido: "Newcastle vs Man City",
        mercado: "Tarjetas OVER 4.5",
        seleccion: "Over 4.5 Tarjetas",
        probabilidad: 0.64,
        proyeccion_solo_modelo: true,
        cuota_ejecutable: null,
      },
    ],
  },
  mis_tickets_dia: [],
};

const mockLeagueMeta: LeagueMeta = {
  slug: "premier",
  nombre: "Premier League",
  pais: "Inglaterra",
  code: "PL",
  logo: "https://example.com/pl.png",
};

const mockWorkspace = {
  selectedDate: "2026-12-26",
  setSelectedDate: vi.fn(),
  selectedLeague: "TODAS",
  setSelectedLeague: vi.fn(),
  searchText: "",
  setSearchText: vi.fn(),
  leagues: [mockLeagueMeta],
  getLeagueMeta: () => mockLeagueMeta,
  centro: mockCentro,
  cards: mockCentro.partidos_cards ?? [],
  calendarDays: {},
  isLoadingCentro: false,
  centroError: null,
  refetchCentro: vi.fn(),
};

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => mockWorkspace,
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BetSlipProvider>
          <BestPicksPage />
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("BestPicksPage (Parte B)", () => {
  it("renderiza las 3 tarjetas, 9 filtros de mercado y oculta columnas EV/CLV", () => {
    renderPage();

    expect(screen.getAllByText("PICK DURO").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("COMBINADA 1").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("COMBINADA 2")).toBeInTheDocument();

    const tablist = screen.getByRole("tablist", { name: /Filtrar picks por mercado/i });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs).toHaveLength(9);

    const table = screen.getByRole("table");
    expect(within(table).queryByText("EV")).not.toBeInTheDocument();
    expect(within(table).queryByText("CLV")).not.toBeInTheDocument();
    expect(within(table).getByText("Prob.")).toBeInTheDocument();
    expect(within(table).getByText("Cuota")).toBeInTheDocument();

    expect(screen.queryByText(/Mi Ticket del Día/i)).not.toBeInTheDocument();
  });

  it("filtra por mercado Tarjetas mostrando Proyección y permite cargar COMBINADA 1 en boleta", () => {
    renderPage();

    fireEvent.click(screen.getByRole("tab", { name: /Tarjetas/i }));
    expect(screen.getByText("Proyección")).toBeInTheDocument();
    expect(screen.getByText("Modelo")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /\+ Cargar COMBINADA 1 en Boleta/i }));
    expect(screen.getByText("2")).toBeInTheDocument();
  });
});
