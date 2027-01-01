import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { CentroMatchCard, LeagueMeta } from "../../types/centro";
import { MatchesTable } from "./MatchesTable";

const LEAGUES: Record<string, LeagueMeta> = {
  "eng.1": {
    slug: "eng.1",
    nombre: "Premier League",
    pais: "Inglaterra",
    code: "EPL",
    logo: "https://a.espncdn.com/i/leaguelogos/soccer/500/23.png",
  },
};

const FIXTURE_CARDS: CentroMatchCard[] = [
  {
    game_id: "epl_101",
    fecha: "2026-12-26",
    hora: "11:00 AM",
    liga: "eng.1",
    liga_nombre: "Premier League",
    partido: "Arsenal vs Chelsea",
    home: { nombre: "Arsenal", logo: "https://a.espncdn.com/i/teamlogos/soccer/500/359.png" },
    away: { nombre: "Chelsea", logo: "https://a.espncdn.com/i/teamlogos/soccer/500/363.png" },
    resumen_tabla: {
      p1: 58,
      px: 23,
      p2: 19,
      pred_1x2: "1",
      p_o25: 62,
      p_u25: 38,
      xg_total: 2.85,
      marcador_pred: "2 - 1",
      cuotas: { "1": 1.75, over25: 1.85 },
    },
    pick_duro: {
      disponible: true,
      mercado: "1X2",
      seleccion: "Arsenal",
      probabilidad: 0.58,
      cuota_ejecutable: 1.75,
    },
  },
];

describe("<MatchesTable>", () => {
  it("renderiza logos, escudos HD y columnas clásicas sin EV ni CLV", () => {
    render(
      <MatchesTable
        cards={FIXTURE_CARDS}
        marketTab="1x2"
        onChangeMarketTab={vi.fn()}
        getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
        onOpenMatch={vi.fn()}
        onToggleLeg={vi.fn()}
        hasLeg={() => false}
        selectedDate="2026-12-26"
      />,
    );

    expect(screen.getByText("Premier League")).toBeInTheDocument();
    expect(screen.getAllByText("Arsenal").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Chelsea")).toBeInTheDocument();
    expect(screen.getByText("2 - 1")).toBeInTheDocument();
    expect(screen.getByText("1.75")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "EV" })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "CLV" })).not.toBeInTheDocument();
  });

  it("permite cambiar pestaña de mercado, abrir partido y agregar a boleta", async () => {
    const user = userEvent.setup();
    const onTab = vi.fn();
    const onOpen = vi.fn();
    const onToggle = vi.fn();

    render(
      <MatchesTable
        cards={FIXTURE_CARDS}
        marketTab="1x2"
        onChangeMarketTab={onTab}
        getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
        onOpenMatch={onOpen}
        onToggleLeg={onToggle}
        hasLeg={() => false}
        selectedDate="2026-12-26"
      />,
    );

    await user.click(screen.getByRole("tab", { name: "Menos/Más de 2.5" }));
    expect(onTab).toHaveBeenCalledWith("ou25");

    await user.click(screen.getByRole("button", { name: /Arsenal.*Chelsea/i }));
    expect(onOpen).toHaveBeenCalledWith("epl_101");

    await user.click(screen.getByRole("button", { name: "Agregar Arsenal a la boleta" }));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });
});
