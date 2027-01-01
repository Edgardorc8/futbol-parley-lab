import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AgenteCachePayload,
  CentroPronosticosResponse,
  LeagueMeta,
} from "../../types/centro";
import { BetSlipProvider } from "../tickets/BetSlipContext";
import { AnalystJornadaPage } from "./AnalystJornadaPage";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

const leaguesFixture: LeagueMeta[] = [
  { slug: "eng.1", nombre: "Premier League", pais: "Inglaterra", code: "PL", logo: "https://example.com/pl.png" },
  { slug: "eng.2", nombre: "Championship", pais: "Inglaterra", code: "CHA", logo: "https://example.com/cha.png" },
];

const cachedAgent: AgenteCachePayload = {
  ok: true,
  from_cache: true,
  resumen_jornada: "Jornada con ventaja clara en locales favoritos.",
  pick_estrella: {
    disponible: true,
    game_id: "g-1",
    liga: "eng.1",
    liga_nombre: "Premier League",
    hora: "11:00 AM",
    partido: "Arsenal vs Chelsea",
    mercado: "1X2",
    seleccion: "Arsenal",
    probabilidad: 0.64,
    cuota_ejecutable: 1.75,
    razon: "Dominio local en tiros y xG.",
  },
  combinada_ia: {
    disponible: true,
    titulo: "Combinada Segura",
    cuota_total: 2.38,
    probabilidad_conjunta: 0.51,
    piernas: [
      {
        game_id: "g-1",
        partido: "Arsenal vs Chelsea",
        mercado: "1X2",
        seleccion: "Arsenal",
        cuota_ejecutable: 1.75,
        probabilidad: 0.64,
      },
      {
        game_id: "g-2",
        partido: "Leeds vs Sunderland",
        mercado: "Total OVER 1.5",
        seleccion: "Over 1.5 Goles",
        cuota_ejecutable: 1.36,
        probabilidad: 0.8,
      },
    ],
  },
  picks_oficiales: [
    {
      game_id: "g-1",
      liga: "eng.1",
      liga_nombre: "Premier League",
      partido: "Arsenal vs Chelsea",
      mercado: "1X2",
      seleccion: "Arsenal",
      probabilidad: 0.64,
      cuota_ejecutable: 1.75,
      es_pick_oficial: true,
    },
  ],
  por_partido: {
    "g-1": { game_id: "g-1", partido: "Arsenal vs Chelsea", liga: "eng.1" },
  },
  alertas_trampa: [{ partido: "Everton vs Burnley", motivo: "Alta volatilidad climática." }],
};

const centroFixture: CentroPronosticosResponse = {
  fecha: "2026-12-26",
  partidos_cards: [
    { game_id: "g-1", liga: "eng.1", liga_nombre: "Premier League", partido: "Arsenal vs Chelsea" },
    { game_id: "g-2", liga: "eng.2", liga_nombre: "Championship", partido: "Leeds vs Sunderland" },
  ],
  agente_cache: cachedAgent,
};

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    selectedDate: "2026-12-26",
    setSelectedDate: vi.fn(),
    selectedLeague: "TODAS",
    setSelectedLeague: vi.fn(),
    searchText: "",
    setSearchText: vi.fn(),
    leagues: leaguesFixture,
    getLeagueMeta: (slug: string) =>
      leaguesFixture.find((l) => l.slug === slug) ?? leaguesFixture[0]!,
    centro: centroFixture,
    cards: centroFixture.partidos_cards ?? [],
    calendarDays: {},
    isLoadingCentro: false,
    centroError: null,
    refetchCentro: vi.fn(),
  }),
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BetSlipProvider>
          <AnalystJornadaPage />
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AnalystJornadaPage (Parte D)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
  });

  it("renderiza 7 perfiles, Pick Estrella, Combinada Recomendada, alertas y carga combinada a boleta", () => {
    renderPage();

    const profileGroup = screen.getByRole("group", { name: /Perfil de análisis/i });
    expect(within(profileGroup).getAllByRole("button")).toHaveLength(7);

    expect(screen.getByText("PICK ESTRELLA")).toBeInTheDocument();
    expect(screen.getByText("Combinada Segura")).toBeInTheDocument();
    expect(screen.getByText("Jornada con ventaja clara en locales favoritos.")).toBeInTheDocument();
    expect(screen.getByText(/Partidos a Evitar Hoy \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText("Everton vs Burnley")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /\+ Cargar Combinada en Boleta/i }));
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("inicia trabajo asíncrono sin 504 y muestra progreso en vivo hasta completar", async () => {
    apiRequestMock.mockImplementation((url: string) => {
      if (url === "/api/v1/agente/picks") {
        return Promise.resolve({ ok: true, en_progreso: true, job_id: "ag_job_42" });
      }
      if (url === "/api/v1/agente/progreso") {
        return Promise.resolve({
          activo: true,
          paso: 2,
          etapa: "Analizando partidos y mercados...",
          detalle: "Evaluando cuotas directas",
          pct: 55,
          transcurrido_seg: 9,
          eta_total_seg: 35,
        });
      }
      if (url === "/api/v1/agente/job/ag_job_42") {
        return Promise.resolve({ ok: true, job_id: "ag_job_42", status: "RUNNING" });
      }
      return Promise.resolve({});
    });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /Analizar Jornada/i }));

    await waitFor(() => {
      expect(screen.getByText("Analizando partidos y mercados...")).toBeInTheDocument();
    });
    expect(screen.getByText("55%")).toBeInTheDocument();
    expect(apiRequestMock).toHaveBeenCalledWith(
      "/api/v1/agente/picks",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({ asincrono: true, modo: "consenso" }),
      }),
    );
  });
});
