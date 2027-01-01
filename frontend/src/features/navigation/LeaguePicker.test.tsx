import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { LeagueMeta } from "../../types/centro";
import { LeaguePicker } from "./LeaguePicker";

const LEAGUES: LeagueMeta[] = [
  {
    slug: "eng.1",
    nombre: "Premier League",
    pais: "Inglaterra",
    pais_flag: "https://flagcdn.com/w40/gb-eng.png",
    pais_orden: 1,
    code: "PL",
    logo: "https://example.com/pl.png",
  },
  {
    slug: "esp.1",
    nombre: "LaLiga",
    pais: "España",
    pais_flag: "https://flagcdn.com/w40/es.png",
    pais_orden: 2,
    code: "LL",
    logo: "https://example.com/ll.png",
  },
  {
    slug: "esp.copa",
    nombre: "Copa del Rey",
    pais: "España",
    pais_flag: "https://flagcdn.com/w40/es.png",
    pais_orden: 2,
    tipo: "copa",
    code: "CDR",
    logo: "https://example.com/cdr.png",
  },
];

describe("LeaguePicker (Responsive V4.1)", () => {
  it("abre selector agrupado por país, filtra por búsqueda y selecciona la competición", () => {
    const onSelectLeague = vi.fn();
    render(
      <LeaguePicker
        leagues={LEAGUES}
        selectedLeague="eng.1"
        onSelectLeague={onSelectLeague}
        labelPrefix="Tabla"
      />,
    );

    const trigger = screen.getByRole("button", { name: "Seleccionar competición" });
    expect(trigger).toHaveTextContent("Tabla · Premier League");

    fireEvent.click(trigger);

    const search = screen.getByLabelText("Buscar país o competición");
    fireEvent.change(search, { target: { value: "España" } });

    expect(screen.getByText("LaLiga")).toBeInTheDocument();
    expect(screen.getByText("Copa del Rey")).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Premier League/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("option", { name: /LaLiga/i }));
    expect(onSelectLeague).toHaveBeenCalledWith("esp.1");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
