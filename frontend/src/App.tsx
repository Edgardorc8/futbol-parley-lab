import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AdminGuard, AuthProvider, RouteGuard } from "./auth/AuthContext";
import { Skeleton } from "./components/ui/Skeleton";
import { LoginPage } from "./features/auth/LoginPage";
import { WorkspaceProvider } from "./features/navigation/WorkspaceContext";
import { PredictionsPage } from "./features/predictions/PredictionsPage";
import { BetSlipProvider } from "./features/tickets/BetSlipContext";
import { AppShell } from "./layouts/AppShell";

// Code splitting por ruta (AGENTS.md §8: admin, chat analista y vistas secundarias bajo demanda)
const MatchDetailPage = lazy(() =>
  import("./features/match-detail/MatchDetailPage").then((m) => ({
    default: m.MatchDetailPage,
  })),
);
const BestPicksPage = lazy(() => import("./features/best-picks/BestPicksPage"));
const HistoryPage = lazy(() => import("./features/tickets/HistoryPage"));
const StandingsPage = lazy(() => import("./features/standings/StandingsPage"));
const ResultsPage = lazy(() => import("./features/results/ResultsPage"));
const AnalystJornadaPage = lazy(() => import("./features/analyst/AnalystJornadaPage"));
const ChatAnalyst = lazy(() => import("./features/analyst/ChatAnalyst"));
const AdminPage = lazy(() => import("./features/admin/AdminPage"));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function RouteFallback() {
  return <Skeleton rows={5} label="Cargando módulo..." />;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <WorkspaceProvider>
            <BetSlipProvider>
              <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route
                element={
                  <RouteGuard>
                    <AppShell />
                  </RouteGuard>
                }
              >
                <Route path="/dashboard" element={<PredictionsPage />} />
                <Route
                  path="/partido/:gameId"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <MatchDetailPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/picks"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <BestPicksPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/historial"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <HistoryPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/clasificacion"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <StandingsPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/resultados"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <ResultsPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/analista"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <AnalystJornadaPage />
                    </Suspense>
                  }
                />
                <Route
                  path="/chat-analista"
                  element={
                    <Suspense fallback={<RouteFallback />}>
                      <ChatAnalyst />
                    </Suspense>
                  }
                />
                <Route
                  path="/admin/*"
                  element={
                    <AdminGuard>
                      <Suspense fallback={<RouteFallback />}>
                        <AdminPage />
                      </Suspense>
                    </AdminGuard>
                  }
                />
              </Route>
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Routes>
            </BetSlipProvider>
          </WorkspaceProvider>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
