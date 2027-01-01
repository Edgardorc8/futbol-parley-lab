import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError } from "../../api/errors";
import type { TicketLeg } from "../../types/api";
import { TicketForm } from "./TicketForm";

const FIXTURE_LEGS: TicketLeg[] = [
  {
    partido: "Arsenal vs Chelsea",
    mercado: "1X2",
    seleccion: "Arsenal",
    cuota: 2.45,
    fecha: "2026-12-26",
    game_id: "eng1_ars_che",
    prob_real: 0.58,
  },
];

describe("<TicketForm>", () => {
  it("muestra estado vacío cuando no hay selecciones", () => {
    render(
      <TicketForm
        legs={[]}
        combinedOdds={1.0}
        combinedProb={0}
        onRemoveLeg={vi.fn()}
        onClearLegs={vi.fn()}
      />,
    );

    expect(screen.getByText(/Agrega selecciones con \+/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Guardar ticket" })).not.toBeInTheDocument();
  });

  it("renderiza patas reales y guarda el ticket mostrando confirmación concreta", async () => {
    const user = userEvent.setup();
    const submitTicket = vi.fn().mockResolvedValue({ ok: true, id: 15 });
    const onClearLegs = vi.fn();
    const onSaved = vi.fn();

    render(
      <TicketForm
        legs={FIXTURE_LEGS}
        combinedOdds={2.45}
        combinedProb={0.58}
        onRemoveLeg={vi.fn()}
        onClearLegs={onClearLegs}
        onSaved={onSaved}
        submitTicket={submitTicket}
      />,
    );

    const stakeInput = screen.getByLabelText("Stake (USD, opcional)");
    await user.clear(stakeInput);
    await user.type(stakeInput, "10");

    await user.click(screen.getByRole("button", { name: "Guardar ticket" }));

    expect(submitTicket).toHaveBeenCalledTimes(1);
    expect(
      await screen.findByText("Ticket guardado · stake $10.00 USD · cuota 2.45"),
    ).toBeInTheDocument();
    expect(onClearLegs).toHaveBeenCalledTimes(1);
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("muestra estado de error con código ERR_* si falla el guardado", async () => {
    const user = userEvent.setup();
    const submitTicket = vi.fn().mockRejectedValue(
      new ApiClientError({
        codigo: "ERR_TICKET_LIMITE",
        mensaje: "Alcanzaste el límite diario de tickets.",
        accion: "Intenta mañana o mejora tu plan.",
        status: 400,
      }),
    );

    render(
      <TicketForm
        legs={FIXTURE_LEGS}
        combinedOdds={2.45}
        combinedProb={0.58}
        onRemoveLeg={vi.fn()}
        onClearLegs={vi.fn()}
        submitTicket={submitTicket}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Guardar ticket" }));

    expect(await screen.findByText("ERR_TICKET_LIMITE")).toBeInTheDocument();
    expect(screen.getByText("Alcanzaste el límite diario de tickets.")).toBeInTheDocument();
  });
});
