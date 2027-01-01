import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError } from "../../api/errors";
import type { ChatMessage } from "../../types/api";
import { ChatAnalyst } from "./ChatAnalyst";

const FIXTURE_MESSAGES: ChatMessage[] = [
  { id: 1, role: "user", contenido: "Analiza Premier League hoy" },
  { id: 2, role: "assistant", contenido: "Pick recomendado: Arsenal @2.15 (EV +8.4%)." },
];

describe("<ChatAnalyst>", () => {
  it("renderiza historial real con mensajes de usuario y analista", () => {
    render(<ChatAnalyst initialMessages={FIXTURE_MESSAGES} />);

    expect(screen.getByText("Analiza Premier League hoy")).toBeInTheDocument();
    expect(screen.getByText("Pick recomendado: Arsenal @2.15 (EV +8.4%).")).toBeInTheDocument();
  });

  it("muestra estado vacío cuando no hay mensajes", () => {
    render(<ChatAnalyst initialMessages={[]} />);
    expect(screen.getByText(/Escribe una consulta sobre la jornada/i)).toBeInTheDocument();
  });

  it("muestra estado de error con código ERR_IA_*", () => {
    const err = new ApiClientError({
      codigo: "ERR_IA_QUOTA_EXCEEDED",
      mensaje: "Alcanzaste el límite mensual de consultas.",
      accion: "Amplía tu plan para continuar.",
      status: 429,
    });
    render(<ChatAnalyst initialError={err} />);
    expect(screen.getByText("ERR_IA_QUOTA_EXCEEDED")).toBeInTheDocument();
    expect(screen.getByText("Alcanzaste el límite mensual de consultas.")).toBeInTheDocument();
  });

  it("envía la consulta y muestra la respuesta del analista", async () => {
    const user = userEvent.setup();
    const onSendMessage = vi.fn().mockResolvedValue({
      id: 99,
      role: "assistant",
      contenido: "Combinada validada con probabilidad conjunta 51.2%.",
    });

    render(<ChatAnalyst onSendMessage={onSendMessage} />);

    const input = screen.getByLabelText("Consulta al analista");
    await user.type(input, "Valida esta combinada");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(onSendMessage).toHaveBeenCalledWith("Valida esta combinada");
    expect(await screen.findByText("Combinada validada con probabilidad conjunta 51.2%.")).toBeInTheDocument();
  });
});
