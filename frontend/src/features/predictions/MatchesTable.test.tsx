import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { CentroMatchCard, CentroPronosticosResponse, LeagueMeta } from "../../types/centro";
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

const CARD_TRAP: CentroMatchCard = {
  game_id: "ita_201",
  fecha: "2026-12-26",
  hora: "12:00 PM",
  liga: "eng.1",
  liga_nombre: "Premier League",
  partido: "Torino vs Venezia",
  home: { nombre: "Torino" },
  away: { nombre: "Venezia" },
  resumen_tabla: { p1: 40, px: 30, p2: 30, pred_1x2: "1", cuotas: { "1": 2.1 } },
  pick_duro: {
    disponible: true,
    mercado: "Doble Oportunidad",
    seleccion: "Torino o Empate (1X)",
    probabilidad: 0.74,
    cuota_ejecutable: 1.3,
  },
};

const CENTRO_CONSENSO: CentroPronosticosResponse = {
  fecha: "2026-12-26",
  partidos_cards: [...FIXTURE_CARDS, CARD_TRAP],
  agente_cache: {
    ok: true,
    por_partido: {
      epl_101: {
        game_id: "epl_101",
        partido: "Arsenal vs Chelsea",
        liga: "eng.1",
        evitar: false,
        pick_oficial: {
          game_id: "epl_101",
          partido: "Arsenal vs Chelsea",
          mercado: "Total OVER 2.5",
          seleccion: "Over 2.5 Goles",
          probabilidad: 0.64,
          cuota_ejecutable: 1.85,
        },
        mercados: [],
      },
      ita_201: {
        game_id: "ita_201",
        partido: "Torino vs Venezia",
        liga: "eng.1",
        evitar: true,
        motivo_evitar: "Tendencia alta a empate táctico",
        pick_oficial: null,
        mercados: [],
      },
    },
  },
};

function renderBest(centro: CentroPronosticosResponse | undefined, onToggle = vi.fn()) {
  return render(
    <MatchesTable
      cards={centro?.partidos_cards ?? FIXTURE_CARDS}
      centro={centro}
      marketTab="best"
      onChangeMarketTab={vi.fn()}
      getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
      onOpenMatch={vi.fn()}
      onToggleLeg={onToggle}
      hasLeg={() => false}
      selectedDate="2026-12-26"
    />,
  );
}

describe("<MatchesTable> consenso unificado", () => {
  it("la pestaña Mejor Pick aparece primera y muestra el pick verificado y no el pick crudo del motor", () => {
    renderBest(CENTRO_CONSENSO);
    const tabs = screen.getAllByRole("tab");
    expect(tabs[0]).toHaveTextContent("Mejor Pick");
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(screen.getAllByText("Más de 2.5 Goles").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("1.85")).toBeInTheDocument();
    expect(screen.getByText("Más 2.5")).toBeInTheDocument();
    expect(screen.queryByText("1.75")).not.toBeInTheDocument();
  });

  it("un partido vetado muestra Evitar, sin cuota ni botón de boleta", async () => {
    const user = userEvent.setup();
    const onToggle = vi.fn();
    renderBest(CENTRO_CONSENSO, onToggle);

    expect(screen.getByText("Evitar hoy")).toBeInTheDocument();
    expect(screen.getAllByText("Evitar").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("1.30")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Agregar Torino/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Agregar Más de 2.5 Goles a la boleta/i }));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("sin consenso conserva el pick del motor como respaldo", () => {
    renderBest(undefined);
    expect(screen.getByText("1.75")).toBeInTheDocument();
    expect(screen.queryByText("Evitar hoy")).not.toBeInTheDocument();
  });

  it("en pestañas específicas solo bloquea el mercado descartado y permite apostar en mercados aprobados", async () => {
    const user = userEvent.setup();
    const onToggle = vi.fn();
    const centroGranular: CentroPronosticosResponse = {
      fecha: "2026-12-26",
      partidos_cards: FIXTURE_CARDS,
      agente_cache: {
        ok: true,
        por_partido: {
          epl_101: {
            game_id: "epl_101",
            partido: "Arsenal vs Chelsea",
            liga: "eng.1",
            evitar: false,
            pick_oficial: {
              game_id: "epl_101",
              partido: "Arsenal vs Chelsea",
              mercado: "Total OVER 2.5",
              seleccion: "Over 2.5 Goles",
              probabilidad: 0.64,
              cuota_ejecutable: 1.85,
            },
            mercados: [
              {
                mercado: "1X2",
                seleccion: "Arsenal",
                veredicto_conjunto: "DESCARTADO",
                nota_mercado: "1X2 de alto riesgo en derbi.",
              },
              {
                mercado: "Total OVER 2.5",
                seleccion: "Over 2.5 Goles",
                veredicto_conjunto: "APROBADO",
                nota_mercado: "Ritmo ofensivo alto.",
              },
            ],
          },
        },
      },
    };

    const { rerender } = render(
      <MatchesTable
        cards={FIXTURE_CARDS}
        centro={centroGranular}
        marketTab="1x2"
        onChangeMarketTab={vi.fn()}
        getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
        onOpenMatch={vi.fn()}
        onToggleLeg={onToggle}
        hasLeg={() => false}
        selectedDate="2026-12-26"
      />,
    );

    // En 1X2 (DESCARTADO) no se permite agregar a boleta
    expect(screen.getByText("Evitar")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Agregar Arsenal a la boleta/i })).not.toBeInTheDocument();

    // En Menos/Más de 2.5 (APROBADO) sí se permite agregar normalmente
    rerender(
      <MatchesTable
        cards={FIXTURE_CARDS}
        centro={centroGranular}
        marketTab="ou25"
        onChangeMarketTab={vi.fn()}
        getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
        onOpenMatch={vi.fn()}
        onToggleLeg={onToggle}
        hasLeg={() => false}
        selectedDate="2026-12-26"
      />,
    );
    await user.click(screen.getByRole("button", { name: /Agregar Más de 2.5 Goles a la boleta/i }));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("usa los campos unificados por el backend cuando no hay agente_cache", () => {
    const trapCard: CentroMatchCard = {
      ...CARD_TRAP,
      evitar: true,
      motivo_evitar: "Riesgo alto",
      verificado_consenso: true,
      pick_duro: { disponible: false },
    };
    render(
      <MatchesTable
        cards={[trapCard]}
        marketTab="best"
        onChangeMarketTab={vi.fn()}
        getLeagueMeta={(s) => LEAGUES[s] ?? { slug: s, nombre: s, pais: "Europa", code: "EUR" }}
        onOpenMatch={vi.fn()}
        onToggleLeg={vi.fn()}
        hasLeg={() => false}
        selectedDate="2026-12-26"
      />,
    );
    expect(screen.getByText("Evitar hoy")).toBeInTheDocument();
  });
});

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
