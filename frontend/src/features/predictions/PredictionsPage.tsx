import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { MarketTabId } from "../../types/centro";
import { CalendarCard } from "../navigation/CalendarCard";
import { LeaguePicker } from "../navigation/LeaguePicker";
import { useWorkspace } from "../navigation/WorkspaceContext";
import { useBetSlip } from "../tickets/BetSlipContext";
import { TicketForm } from "../tickets/TicketForm";
import { FeaturedCard } from "./FeaturedCard";
import { MatchesTable } from "./MatchesTable";

export function PredictionsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {
    selectedDate,
    setSelectedDate,
    selectedLeague,
    setSelectedLeague,
    searchText,
    leagues,
    getLeagueMeta,
    centro,
    cards,
    calendarDays,
    isLoadingCentro,
    centroError,
    refetchCentro,
  } = useWorkspace();

  const {
    legs,
    combinedOdds,
    combinedProb,
    addLeg,
    replaceLegs,
    removeLeg,
    clearLegs,
    hasLeg,
  } = useBetSlip();

  const [marketTab, setMarketTab] = useState<MarketTabId>("best");

  const filteredCards = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return cards.filter((c) => {
      if (selectedLeague !== "TODAS" && c.liga !== selectedLeague) {
        return false;
      }
      if (!q) return true;
      const haystack = `${c.partido} ${c.home?.nombre || ""} ${c.away?.nombre || ""} ${c.liga_nombre || ""}`.toLowerCase();
      return haystack.includes(q);
    });
  }, [cards, selectedLeague, searchText]);

  const title =
    selectedLeague === "TODAS"
      ? "Todas las Competiciones"
      : getLeagueMeta(selectedLeague).nombre;

  return (
    <div className="dashboard-grid">
      <div className="dashboard-primary">
        <div className="page-header">
          <div>
            <h1 className="page-title">{title}</h1>
            <p className="page-subtitle mono">{selectedDate}</p>
          </div>
          {leagues.length > 0 ? (
            <div className="mobile-only-block">
              <LeaguePicker
                leagues={leagues}
                cards={cards}
                selectedLeague={selectedLeague}
                onSelectLeague={setSelectedLeague}
                allowAll
                fullWidth
              />
            </div>
          ) : null}
        </div>

        <MatchesTable
          cards={filteredCards}
          centro={centro}
          marketTab={marketTab}
          onChangeMarketTab={setMarketTab}
          getLeagueMeta={getLeagueMeta}
          isLoading={isLoadingCentro}
          error={centroError}
          onRetry={refetchCentro}
          onOpenMatch={(gid) =>
            navigate(`/partido/${encodeURIComponent(gid)}?fecha=${encodeURIComponent(selectedDate)}`)
          }
          onToggleLeg={addLeg}
          hasLeg={hasLeg}
          selectedDate={selectedDate}
          emptyMessage={
            searchText.trim()
              ? "No se encontraron partidos que coincidan con tu búsqueda."
              : "No hay partidos programados para esta fecha. Cambia de día en el calendario."
          }
        />
      </div>

      <aside className="dashboard-aside" aria-label="Boleta, calendario y destacado">
        <TicketForm
          legs={legs}
          combinedOdds={combinedOdds}
          combinedProb={combinedProb}
          onRemoveLeg={removeLeg}
          onClearLegs={clearLegs}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ["tickets"] });
            void queryClient.invalidateQueries({ queryKey: ["centro-pronosticos", selectedDate] });
          }}
        />

        <CalendarCard
          selectedDate={selectedDate}
          calendarDays={calendarDays}
          onSelectDate={setSelectedDate}
        />

        <FeaturedCard
          centro={centro}
          cards={filteredCards}
          selectedDate={selectedDate}
          selectedLeague={selectedLeague}
          onLoadCombinada={replaceLegs}
        />
      </aside>
    </div>
  );
}
