import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LeagueMeta, ResultadosApiResponse } from "../../types/centro";
import { BetSlipProvider } from "../tickets/BetSlipContext";
import { ResultsPage } from "./ResultsPage";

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

const resultsFixture: ResultadosApiResponse = {
  fecha_ref: "2026-12-26",
  liga: "TODAS",
  total: 2,
  resultados: [
    {
      game_id: "g-99",
      fecha: "2026-12-26",
      hora: "11:00",
      liga: "eng.1",
      liga_nombre: "Premier League",
      home: "Arsenal",
      home_logo: "https://example.com/ars.png",
      away: "Chelsea",
      away_logo: "https://example.com/che.png",
      home_score: 2,
      away_score: 0,
      marcador: "2 - 0",
      ganador: "home",
      picks_modelo: { total: 2, ganadas: 2, perdidas: 0 },
    },
    {
      game_id: "g-100",
      fecha: "2026-12-25",
      hora: "14:00",
      liga: "eng.1",
      liga_nombre: "Premier League",
      home: "Liverpool",
      home_logo: "https://example.com/liv.png",
      away: "Everton",
      away_logo: "https://example.com/eve.png",
      home_score: 1,
      away_score: 1,
      marcador: "1 - 1",
      ganador: "draw",
      picks_modelo: { total: 0, ganadas: 0, perdidas: 0 },
    },
  ],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/resultados"]}>
        <BetSlipProvider>
          <Routes>
            <Route path="/resultados" element={<ResultsPage />} />
            <Route path="/partido/:gameId" element={<div>Vista Partido Abierta</div>} />
          </Routes>
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ResultsPage (Parte C)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockResolvedValue(resultsFixture);
  });

  it("agrupa resultados por fecha con escudos, marcador y balance de picks, y abre detalle con ?fecha=", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Arsenal")).toBeInTheDocument();
    });

    expect(apiRequestMock).toHaveBeenCalledWith(
      "/api/v1/resultados?fecha=2026-12-26&dias=5",
      expect.any(Object),
    );
    expect(screen.getByText("2026-12-26")).toBeInTheDocument();
    expect(screen.getByText("2026-12-25")).toBeInTheDocument();
    expect(screen.getByText("2 - 0")).toBeInTheDocument();
    expect(screen.getAllByText("2G").length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole("button", { name: /Arsenal/i }));
    expect(screen.getByText("Vista Partido Abierta")).toBeInTheDocument();
  });
});
