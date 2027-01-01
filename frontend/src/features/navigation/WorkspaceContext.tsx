import { useQuery } from "@tanstack/react-query";
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { apiRequest } from "../../api/httpClient";
import { useAuth } from "../../auth/AuthContext";
import type {
  CalendarDateInfo,
  CentroMatchCard,
  CentroPronosticosResponse,
  ConfigLigasResponse,
  HistorialResumenResponse,
  LeagueMeta,
} from "../../types/centro";
import { todayIsoDate } from "../../utils/format";

interface WorkspaceContextValue {
  selectedDate: string;
  setSelectedDate: (iso: string) => void;
  selectedLeague: string;
  setSelectedLeague: (slug: string) => void;
  searchText: string;
  setSearchText: (text: string) => void;
  leagues: LeagueMeta[];
  getLeagueMeta: (slug: string) => LeagueMeta;
  centro: CentroPronosticosResponse | undefined;
  cards: CentroMatchCard[];
  calendarDays: Record<string, CalendarDateInfo>;
  isLoadingCentro: boolean;
  centroError: ApiClientError | null;
  refetchCentro: () => void;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const enabled = status === "authenticated";

  const [selectedDate, setSelectedDate] = useState<string>(() => todayIsoDate());
  const [selectedLeague, setSelectedLeague] = useState<string>("TODAS");
  const [searchText, setSearchText] = useState<string>("");

  const ligasQuery = useQuery<ConfigLigasResponse>({
    queryKey: ["config-ligas"],
    queryFn: ({ signal }) => apiRequest<ConfigLigasResponse>("/api/v1/config/ligas", { signal }),
    enabled,
    staleTime: 300_000,
  });

  const centroQuery = useQuery<CentroPronosticosResponse>({
    queryKey: ["centro-pronosticos", selectedDate],
    queryFn: ({ signal }) =>
      apiRequest<CentroPronosticosResponse>(
        `/api/v1/centro_pronosticos?fecha=${encodeURIComponent(selectedDate)}`,
        { signal },
      ),
    enabled,
    staleTime: 60_000,
  });

  const historialQuery = useQuery<HistorialResumenResponse>({
    queryKey: ["historial-calendario"],
    queryFn: ({ signal }) =>
      apiRequest<HistorialResumenResponse>("/api/v1/historial", { signal }),
    enabled,
    staleTime: 60_000,
  });

  const leagues = useMemo(() => ligasQuery.data?.ligas ?? [], [ligasQuery.data]);
  const leaguesMap = useMemo(() => {
    const map = new Map<string, LeagueMeta>();
    for (const lg of leagues) {
      map.set(lg.slug, lg);
    }
    return map;
  }, [leagues]);

  const getLeagueMeta = useCallback(
    (slug: string): LeagueMeta =>
      leaguesMap.get(slug) ?? {
        slug,
        nombre: slug || "Competición",
        pais: "Internacional",
        code: (slug || "EUR").slice(0, 3).toUpperCase(),
      },
    [leaguesMap],
  );

  const refetchCentro = useCallback(() => {
    void centroQuery.refetch();
  }, [centroQuery]);

  const value = useMemo<WorkspaceContextValue>(
    () => ({
      selectedDate,
      setSelectedDate,
      selectedLeague,
      setSelectedLeague,
      searchText,
      setSearchText,
      leagues,
      getLeagueMeta,
      centro: centroQuery.data,
      cards: centroQuery.data?.partidos_cards ?? [],
      calendarDays: historialQuery.data?.por_fecha ?? {},
      isLoadingCentro: centroQuery.isLoading,
      centroError: centroQuery.error ? toApiClientError(centroQuery.error) : null,
      refetchCentro,
    }),
    [
      selectedDate,
      selectedLeague,
      searchText,
      leagues,
      getLeagueMeta,
      centroQuery.data,
      centroQuery.isLoading,
      centroQuery.error,
      historialQuery.data,
      refetchCentro,
    ],
  );

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace(): WorkspaceContextValue {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error("useWorkspace debe usarse dentro de WorkspaceProvider.");
  }
  return ctx;
}
