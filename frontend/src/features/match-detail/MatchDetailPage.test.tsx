import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LeagueMeta, PartidoDetalleResponse } from "../../types/centro";
import { BetSlipProvider } from "../tickets/BetSlipContext";
import { MatchDetailPage } from "./MatchDetailPage";

const apiRequestMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

vi.mock("../../api/useOddsStream", () => ({
  useOddsStream: () => ({
    snapshots: [],
    updatedAt: null,
    state: "open" as const,
    retryCount: 0,
    retriesExhausted: false,
    reconnect: vi.fn(),
  }),
}));

const mockLeagueMeta: LeagueMeta = {
  slug: "liga_portugal",
  nombre: "Liga Portugal",
  pais: "Portugal",
  code: "LP",
  logo: "https://example.com/lp.png",
};

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    selectedDate: "2026-12-26",
    setSelectedDate: vi.fn(),
    selectedLeague: "TODAS",
    setSelectedLeague: vi.fn(),
    searchText: "",
    setSearchText: vi.fn(),
    leagues: [mockLeagueMeta],
    getLeagueMeta: () => mockLeagueMeta,
    centro: undefined,
    cards: [],
    calendarDays: {},
    isLoadingCentro: false,
    centroError: null,
    refetchCentro: vi.fn(),
  }),
}));

const mockDetail: PartidoDetalleResponse = {
  partido: {
    game_id: "m-100",
    fecha: "2026-12-26",
    hora: "11:30 AM",
    liga: "liga_portugal",
    liga_nombre: "Liga Portugal",
    partido: "Santa Clara vs Estrela",
    home: { id: "t1", nombre: "Santa Clara", logo: "https://example.com/sc.png" },
    away: { id: "t2", nombre: "Estrela", logo: "https://example.com/es.png" },
    sh: { rank: 4, pts: 26 },
    sa: { rank: 14, pts: 15 },
    resumen_tabla: {
      p1: 52,
      px: 26,
      p2: 22,
      pred_1x2: "1",
      marcador_pred: "2 - 1",
    },
    perfil: {
      goles_esperados_local: 1.74,
      goles_esperados_visitante: 1.07,
      goles_esperados_totales: 2.81,
      lectura_tactica: "Local dominante en transición.",
      ritmo_clasificacion: "Ritmo alto",
    },
    analisis_previo: {
      conclusion: "Santa Clara domina en casa frente a un Estrela vulnerable.",
      claves_partido: ["Presión alta del local", "Estrela concede fuera de casa"],
    },
    enriquecimiento: {
      estadio: "Estádio de São Miguel",
      h2h: [{ fecha: "2026-04-12", partido: "Santa Clara 2-0 Estrela" }],
    },
    contexto_bzzoiro: {
      round_label: "Jornada 15",
      home_coach: "Vasco Matos",
      away_coach: "José Faria",
      weather: { temperature_c: 18, description: "clear" },
      head_to_head: { home_wins: 4, draws: 2, away_wins: 1, total_matches: 7 },
    },
    contexto_ampliado: {
      corners_local: 5.8,
      corners_visita: 4.1,
      corners_total: 9.9,
      p_corners_o85: 0.68,
      p_corners_o95: 0.54,
      p_corners_o105: 0.41,
      tarjetas_local: 2.2,
      tarjetas_visita: 2.6,
      tarjetas_esperadas: 4.8,
      p_tarjetas_o35: 0.72,
      p_tarjetas_o45: 0.56,
      p_tarjetas_o55: 0.35,
      p_roja_si: 0.14,
    },
    pick_duro: {
      disponible: true,
      mercado: "1X2",
      seleccion: "Santa Clara",
      probabilidad: 0.52,
      cuota_ejecutable: 1.85,
      razon: "Mejor balance de localía.",
    },
    mercados: [
      {
        mercado: "1X2",
        seleccion: "Santa Clara",
        probabilidad: 0.52,
        cuota_ejecutable: 1.85,
        tipo_cuota: "DIRECTA",
        autorizado_operativamente: true,
      },
      {
        mercado: "Total OVER 2.5",
        seleccion: "Over 2.5 Goles",
        probabilidad: 0.58,
        cuota_ejecutable: 1.95,
        tipo_cuota: "DIRECTA",
      },
    ],
    proyecciones_tarjetas: [
      {
        mercado: "Tarjetas OVER 4.5",
        seleccion: "Over 4.5 Tarjetas",
        probabilidad: 0.56,
        proyeccion_solo_modelo: true,
        cuota_ejecutable: null,
      },
    ],
  },
  historial_local: {
    todos: [
      {
        fecha: "2026-12-20",
        cond: "Local",
        home_nombre: "Santa Clara",
        away_nombre: "Boavista",
        marcador: "2-0",
        resultado: "G",
        comp: "LP",
      },
    ],
    en_casa: [],
    resumen_todos: { n: 1, victorias: 1, empates: 0, derrotas: 0, pct_v: 100, pct_e: 0, pct_d: 0 },
  },
  historial_visitante: {
    todos: [
      {
        fecha: "2026-12-19",
        cond: "Visita",
        home_nombre: "Braga",
        away_nombre: "Estrela",
        marcador: "3-1",
        resultado: "P",
        comp: "LP",
      },
    ],
    fuera: [],
    resumen_todos: { n: 1, victorias: 0, empates: 0, derrotas: 1, pct_v: 0, pct_e: 0, pct_d: 100 },
  },
  clasificacion: {
    liga_nombre: "Liga Portugal",
    tabla: [
      {
        team_id: "t1",
        pos: 4,
        equipo: "Santa Clara",
        logo: "https://example.com/sc.png",
        pts: 26,
        pj: 14,
        g: 8,
        e: 2,
        p: 4,
        gf: 20,
        gc: 12,
        dg: 8,
      },
      {
        team_id: "t2",
        pos: 14,
        equipo: "Estrela",
        logo: "https://example.com/es.png",
        pts: 15,
        pj: 14,
        g: 4,
        e: 3,
        p: 7,
        gf: 13,
        gc: 21,
        dg: -8,
      },
    ],
  },
};

function renderMatch(initialEntry: string | { pathname: string; search?: string; state?: unknown }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <BetSlipProvider>
          <Routes>
            <Route path="/partido/:gameId" element={<MatchDetailPage />} />
          </Routes>
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("MatchDetailPage (Parte B)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockResolvedValue(mockDetail);
  });

  it("consulta /api/v1/partido/{id} con ?fecha=, renderiza Hero HD, 8 sub-tabs, H2H, córners/tarjetas y clasificación", async () => {
    renderMatch("/partido/m-100?fecha=2026-12-26");

    await waitFor(() => {
      expect(screen.getByText("2 - 1")).toBeInTheDocument();
    });

    expect(apiRequestMock).toHaveBeenCalledWith(
      "/api/v1/partido/m-100?fecha=2026-12-26",
      expect.any(Object),
    );

    expect(screen.getByText("Estádio de São Miguel")).toBeInTheDocument();
    expect(screen.getByText("4° posición · 26 pts")).toBeInTheDocument();
    expect(screen.getByText("PICK DURO")).toBeInTheDocument();

    const tablist = screen.getByRole("tablist", { name: /Filtrar mercados del partido/i });
    expect(within(tablist).getAllByRole("tab")).toHaveLength(8);

    // Verificar ausencia de columnas EV / CLV
    const tables = screen.getAllByRole("table");
    expect(within(tables[0]!).queryByText("EV")).not.toBeInTheDocument();
    expect(within(tables[0]!).queryByText("CLV")).not.toBeInTheDocument();

    // Cambiar a sub-tab Tarjetas y ver fallback de proyección
    fireEvent.click(within(tablist).getByRole("tab", { name: "Tarjetas" }));
    expect(screen.getByText("Proyección")).toBeInTheDocument();
    expect(screen.getByText("Sin cuota API")).toBeInTheDocument();

    // Secciones de análisis, córners, disciplina y clasificación
    expect(screen.getByText("Cara a Cara y Contexto")).toBeInTheDocument();
    expect(screen.getByText("Introducción y Lectura del Partido")).toBeInTheDocument();
    expect(screen.getByText("Proyección de Córners")).toBeInTheDocument();
    expect(screen.getByText("Disciplina, Tarjetas y Árbitro")).toBeInTheDocument();
    expect(screen.getByText(/Clasificación — Liga Portugal/i)).toBeInTheDocument();
  });

  it("usa consenso_partido del detalle (F5 / enlace directo) sin depender del centro", async () => {
    apiRequestMock.mockResolvedValue({
      ...mockDetail,
      consenso_partido: {
        analizado: true,
        evitar: true,
        motivo_evitar: "Partido trampa con tendencia alta a empate táctico",
        pick_oficial: null,
        mercados: [],
      },
      partido: {
        ...mockDetail.partido,
        evitar: true,
        verificado_consenso: true,
        pick_duro: { disponible: false },
      },
    });
    renderMatch("/partido/m-100?fecha=2026-12-26");

    await waitFor(() => {
      expect(screen.getByText("PARTIDO A EVITAR HOY")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Agregar a Boleta/i })).not.toBeInTheDocument();
    expect(screen.queryByText("PICK DURO")).not.toBeInTheDocument();
  });

  it("muestra el pick oficial del consenso en lugar del pick crudo", async () => {
    apiRequestMock.mockResolvedValue({
      ...mockDetail,
      consenso_partido: {
        analizado: true,
        evitar: false,
        pick_oficial: {
          disponible: true,
          mercado: "Total OVER 2.5",
          seleccion: "Over 2.5 Goles",
          probabilidad: 0.58,
          cuota_ejecutable: 1.95,
          razon: "Ritmo alto de ambos equipos.",
        },
        mercados: [],
      },
    });
    renderMatch("/partido/m-100?fecha=2026-12-26");

    await waitFor(() => {
      expect(screen.getByText("PICK DURO")).toBeInTheDocument();
    });
    expect(screen.getAllByText(/Over 2.5|Más de 2.5/i).length).toBeGreaterThanOrEqual(1);
  });

  it("permite agregar PICK DURO a la boleta desde el Hero", async () => {
    renderMatch("/partido/m-100?fecha=2026-12-26");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Agregar a Boleta/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Agregar a Boleta/i }));
    expect(screen.getAllByText("En Boleta").length).toBeGreaterThanOrEqual(1);
  });

  it("propaga ?perfil= a la API y respeta consensoOverride al abrir desde Analista de Jornada", async () => {
    renderMatch({
      pathname: "/partido/m-100",
      search: "?fecha=2026-12-26&perfil=equilibrado",
      state: {
        consensoOverride: {
          analizado: true,
          evitar: false,
          motivo_evitar: "",
          pick_oficial: {
            disponible: true,
            mercado: "Hándicap -1.5",
            seleccion: "Santa Clara -1.5 Goles",
            probabilidad: 0.7,
            cuota_ejecutable: 1.6,
            razon: "Superioridad clara en xG.",
          },
          mercados: [
            {
              mercado: "Hándicap -1.5",
              seleccion: "Santa Clara -1.5 Goles",
              veredicto_conjunto: "APROBADO",
              es_pick_oficial: true,
              nota_mercado: "Superioridad clara en xG.",
            },
          ],
        },
      },
    });

    await waitFor(() => {
      expect(apiRequestMock).toHaveBeenCalledWith(
        "/api/v1/partido/m-100?fecha=2026-12-26&perfil=equilibrado",
        expect.any(Object),
      );
      expect(screen.getByText(/Santa Clara -1\.5 Goles/i)).toBeInTheDocument();
      expect(screen.getByText(/Superioridad clara en xG\./i)).toBeInTheDocument();
    });
  });
});
