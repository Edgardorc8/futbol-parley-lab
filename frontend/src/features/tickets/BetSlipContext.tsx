import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import type { TicketLeg } from "../../types/api";

interface BetSlipContextValue {
  legs: TicketLeg[];
  combinedOdds: number;
  combinedProb: number;
  addLeg: (leg: TicketLeg) => void;
  replaceLegs: (newLegs: TicketLeg[]) => void;
  removeLeg: (key: string) => void;
  clearLegs: () => void;
  hasLeg: (leg: Pick<TicketLeg, "partido" | "mercado" | "seleccion">) => boolean;
}

const BetSlipContext = createContext<BetSlipContextValue | null>(null);

export function buildLegKey(leg: Pick<TicketLeg, "partido" | "mercado" | "seleccion">): string {
  return `${leg.partido}|${leg.mercado}|${leg.seleccion}`;
}

export function BetSlipProvider({ children }: { children: ReactNode }) {
  const [legs, setLegs] = useState<TicketLeg[]>([]);

  const addLeg = useCallback((leg: TicketLeg) => {
    const key = buildLegKey(leg);
    setLegs((prev) => {
      const exists = prev.some((item) => buildLegKey(item) === key);
      if (exists) {
        return prev.filter((item) => buildLegKey(item) !== key);
      }
      return [...prev, leg];
    });
  }, []);

  const replaceLegs = useCallback((newLegs: TicketLeg[]) => {
    setLegs(newLegs);
  }, []);

  const removeLeg = useCallback((key: string) => {
    setLegs((prev) => prev.filter((item) => buildLegKey(item) !== key));
  }, []);

  const clearLegs = useCallback(() => {
    setLegs([]);
  }, []);

  const hasLeg = useCallback(
    (leg: Pick<TicketLeg, "partido" | "mercado" | "seleccion">) => {
      const key = buildLegKey(leg);
      return legs.some((item) => buildLegKey(item) === key);
    },
    [legs],
  );

  const combinedOdds = useMemo(() => {
    if (legs.length === 0) return 1.0;
    return Number(
      legs.reduce((acc, item) => acc * (item.cuota > 1 ? item.cuota : 1), 1).toFixed(2),
    );
  }, [legs]);

  const combinedProb = useMemo(() => {
    if (legs.length === 0) return 0;
    const valid = legs.filter((l) => typeof l.prob_real === "number" && l.prob_real > 0);
    if (valid.length === 0) return 0;
    return valid.reduce((acc, item) => acc * (item.prob_real ?? 1), 1);
  }, [legs]);

  const value = useMemo<BetSlipContextValue>(
    () => ({
      legs,
      combinedOdds,
      combinedProb,
      addLeg,
      replaceLegs,
      removeLeg,
      clearLegs,
      hasLeg,
    }),
    [legs, combinedOdds, combinedProb, addLeg, replaceLegs, removeLeg, clearLegs, hasLeg],
  );

  return <BetSlipContext.Provider value={value}>{children}</BetSlipContext.Provider>;
}

export function useBetSlip(): BetSlipContextValue {
  const ctx = useContext(BetSlipContext);
  if (!ctx) {
    throw new Error("useBetSlip debe usarse dentro de BetSlipProvider.");
  }
  return ctx;
}
