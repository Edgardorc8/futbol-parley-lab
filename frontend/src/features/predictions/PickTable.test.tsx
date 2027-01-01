import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError } from "../../api/errors";
import type { PickItem } from "../../types/api";
import { PickTable } from "./PickTable";

const FIXTURE_PICKS: PickItem[] = [
  {
    id: 101,
    fecha: "2026-12-26",
    game_id: "eng1_ars_che",
    liga: "eng.1",
    partido: "Arsenal vs Chelsea",
    hora: "15:00",
    mercado: "1X2",
    mercado_canonico: "1X2",
    seleccion: "Arsenal",
    linea_canonica: null,
    cuota: 2.15,
    cuota_ejecutable: 2.15,
    prob_real: 0.624,
    prob_mercado_novig: 0.48,
    ev_real: 0.341,
    categoria: "RECOMENDADO",
    es_recomendado: true,
    resultado: "PENDIENTE",
    marcador: "",
    clv_cuota_pct: 0.032,
    clv_estado: "OK",
    bookmaker_cuota: "pinnacle",
    fuente_cuota: "bzzoiro",
    prediccion_at: "2026-12-26T12:00:00+00:00",
  },
];

describe("<PickTable>", () => {
  it("renderiza datos reales de API con cabeceras accesibles y formato numérico", () => {
    render(<PickTable picks={FIXTURE_PICKS} />);

    expect(screen.getByText("Arsenal vs Chelsea")).toBeInTheDocument();
    expect(screen.getByText("Arsenal")).toBeInTheDocument();
    expect(screen.getByText("62.4%")).toBeInTheDocument();
    expect(screen.getByText("2.15")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Cuota" })).toHaveAttribute("scope", "col");
    expect(screen.queryByRole("columnheader", { name: "EV" })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "CLV" })).not.toBeInTheDocument();
  });

  it("muestra estado vacío y ejecuta la acción de recarga", async () => {
    const user = userEvent.setup();
    const onEmptyAction = vi.fn();
    render(
      <PickTable
        picks={[]}
        onEmptyAction={onEmptyAction}
        emptyActionLabel="Ver últimas jornadas"
      />,
    );

    expect(screen.getByText(/No hay pronósticos disponibles/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Ver últimas jornadas" }));
    expect(onEmptyAction).toHaveBeenCalledTimes(1);
  });

  it("muestra estado de error con código ERR_* y botón Reintentar", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    const err = new ApiClientError({
      codigo: "ERR_PICKS_UNAVAILABLE",
      mensaje: "No se pudieron cargar los pronósticos.",
      accion: "Reintenta en unos segundos.",
      status: 503,
    });

    render(<PickTable picks={[]} error={err} onRetry={onRetry} />);

    expect(screen.getByText("ERR_PICKS_UNAVAILABLE")).toBeInTheDocument();
    expect(screen.getByText("No se pudieron cargar los pronósticos.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("dispara apertura de partido y agregado a boleta en clic principal", async () => {
    const user = userEvent.setup();
    const onOpenMatch = vi.fn();
    const onTogglePick = vi.fn();

    render(
      <PickTable
        picks={FIXTURE_PICKS}
        onOpenMatch={onOpenMatch}
        onTogglePick={onTogglePick}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Arsenal vs Chelsea" }));
    expect(onOpenMatch).toHaveBeenCalledWith("eng1_ars_che");

    await user.click(screen.getByRole("button", { name: "Agregar Arsenal a la boleta" }));
    expect(onTogglePick).toHaveBeenCalledWith(FIXTURE_PICKS[0]);
  });
});
