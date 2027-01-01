import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LeagueMeta, StandingsApiResponse } from "../../types/centro";
import { BetSlipProvider } from "../tickets/BetSlipContext";
import { StandingsPage } from "./StandingsPage";

const apiRequestMock = vi.fn();
const setSelectedLeagueMock = vi.fn();

vi.mock("../../api/httpClient", () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

const leaguesFixture: LeagueMeta[] = [
  {
    slug: "eng.1",
    nombre: "Premier League",
    pais: "Inglaterra",
    code: "PL",
    logo: "https://example.com/pl.png",
  },
  {
    slug: "eng.2",
    nombre: "Championship",
    pais: "Inglaterra",
    code: "CHA",
    logo: "https://example.com/cha.png",
  },
];

vi.mock("../navigation/WorkspaceContext", () => ({
  useWorkspace: () => ({
    selectedDate: "2026-12-26",
    setSelectedDate: vi.fn(),
    selectedLeague: "eng.2",
    setSelectedLeague: setSelectedLeagueMock,
    searchText: "",
    setSearchText: vi.fn(),
    leagues: leaguesFixture,
    getLeagueMeta: (slug: string) =>
      leaguesFixture.find((l) => l.slug === slug) ?? leaguesFixture[0]!,
    centro: undefined,
    cards: [],
    calendarDays: {},
    isLoadingCentro: false,
    centroError: null,
    refetchCentro: vi.fn(),
  }),
}));

const standingsResponse: StandingsApiResponse = {
  liga: "eng.2",
  liga_nombre: "Championship",
  tabla: [
    {
      team_id: "1",
      pos: 1,
      equipo: "Middlesbrough",
      logo: "https://example.com/mid.png",
      pts: 45,
      pj: 22,
      g: 13,
      e: 6,
      p: 3,
      gf: 41,
      gc: 24,
      dg: 17,
    },
    {
      team_id: "2",
      pos: 5,
      equipo: "Southampton",
      logo: "https://example.com/sou.png",
      pts: 39,
      pj: 22,
      g: 11,
      e: 6,
      p: 5,
      gf: 40,
      gc: 27,
      dg: 13,
    },
  ],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BetSlipProvider>
          <StandingsPage />
        </BetSlipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("StandingsPage (Parte C)", () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    setSelectedLeagueMock.mockReset();
    apiRequestMock.mockResolvedValue(standingsResponse);
  });

  it("muestra LeaguePicker escalable con buscador y tabla general completa (#, Equipo, PTS..+/-)", async () => {
    renderPage();

    const trigger = screen.getByRole("button", { name: "Seleccionar competición" });
    expect(trigger).toHaveTextContent("Tabla · Championship");

    await waitFor(() => {
      expect(screen.getByText("Middlesbrough")).toBeInTheDocument();
    });

    expect(apiRequestMock).toHaveBeenCalledWith(
      "/api/v1/liga/eng.2/clasificacion",
      expect.any(Object),
    );
    expect(screen.getByText("Tabla General — Championship")).toBeInTheDocument();
    expect(screen.getByText("2 equipos")).toBeInTheDocument();
    expect(screen.getByText("+17")).toBeInTheDocument();

    const table = screen.getByRole("table");
    expect(within(table).getByText("PTS")).toBeInTheDocument();
    expect(within(table).getByText("GF")).toBeInTheDocument();
    expect(within(table).getByText("GC")).toBeInTheDocument();
    expect(within(table).getByText("+/-")).toBeInTheDocument();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("option", { name: /Premier League/i }));
    expect(setSelectedLeagueMock).toHaveBeenCalledWith("eng.1");
  });
});
