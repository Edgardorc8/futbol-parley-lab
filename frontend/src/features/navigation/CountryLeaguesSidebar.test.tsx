import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { CentroMatchCard, LeagueMeta } from "../../types/centro";
import { CountryLeaguesSidebar } from "./CountryLeaguesSidebar";

const FIXTURE_LEAGUES: LeagueMeta[] = [
  {
    slug: "eng.1",
    nombre: "Premier League",
    pais: "Inglaterra",
    pais_flag: "https://flagcdn.com/w40/gb-eng.png",
    pais_orden: 1,
    tipo: "liga",
    code: "EPL",
    logo: "https://a.espncdn.com/i/leaguelogos/soccer/500/23.png",
  },
  {
    slug: "eng.fa",
    nombre: "FA Cup",
    pais: "Inglaterra",
    pais_flag: "https://flagcdn.com/w40/gb-eng.png",
    pais_orden: 1,
    tipo: "copa",
    code: "FAC",
  },
  {
    slug: "esp.1",
    nombre: "LaLiga",
    pais: "España",
    pais_flag: "https://flagcdn.com/w40/es.png",
    pais_orden: 2,
    tipo: "liga",
    code: "LAL",
  },
];

const FIXTURE_CARDS: CentroMatchCard[] = [
  {
    game_id: "epl_1",
    liga: "eng.1",
    partido: "Arsenal vs Chelsea",
  },
];

describe("<CountryLeaguesSidebar>", () => {
  it("despliega por defecto solo los países con partidos hoy y mantiene cerrados los demás", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();

    render(
      <CountryLeaguesSidebar
        leagues={FIXTURE_LEAGUES}
        cards={FIXTURE_CARDS}
        selectedLeague="TODAS"
        onSelectLeague={onSelect}
      />,
    );

    // Inglaterra tiene partidos -> abierta por defecto (Premier League y FA Cup visibles)
    expect(screen.getByText("Premier League")).toBeInTheDocument();
    expect(screen.getByText("FA Cup")).toBeInTheDocument();
    expect(screen.getByText("Copa")).toBeInTheDocument();

    // España NO tiene partidos hoy -> cerrada por defecto
    expect(screen.queryByText("LaLiga")).not.toBeInTheDocument();

    // Al hacer clic en España se despliega y permite elegir LaLiga
    await user.click(screen.getByRole("button", { name: /España/i }));
    expect(screen.getByText("LaLiga")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /LaLiga/i }));
    expect(onSelect).toHaveBeenCalledWith("esp.1");
  });
});
