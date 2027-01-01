import {
  IconBallFootball,
  IconChartLine,
  IconFlag,
  IconHistory,
  IconMessageCircle,
  IconRobot,
  IconShield,
  IconTarget,
  IconX,
} from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { Button } from "../components/ui/Button";
import { Modal } from "../components/ui/Modal";
import { FloatingChatLauncher } from "../features/analyst/FloatingChatLauncher";
import { CountryLeaguesSidebar } from "../features/navigation/CountryLeaguesSidebar";
import { TopBar } from "../features/navigation/TopBar";
import { useWorkspace } from "../features/navigation/WorkspaceContext";
import { useBetSlip } from "../features/tickets/BetSlipContext";
import { TicketForm } from "../features/tickets/TicketForm";

const LEAGUE_AWARE_PATHS = new Set([
  "/dashboard",
  "/picks",
  "/clasificacion",
  "/resultados",
  "/analista",
]);

export function AppShell() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const {
    leagues,
    cards,
    selectedDate,
    selectedLeague,
    setSelectedLeague,
    centro,
  } = useWorkspace();
  const { legs, combinedOdds, combinedProb, removeLeg, clearLegs } = useBetSlip();

  const navigate = useNavigate();
  const location = useLocation();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [slipModalOpen, setSlipModalOpen] = useState(false);

  const isAdmin = user?.role === "admin";
  const mejoresCount = centro?.picks_oficiales?.length ?? cards.length;

  useEffect(() => {
    setDrawerOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawerOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawerOpen]);

  const handleSelectLeague = (slug: string) => {
    setSelectedLeague(slug);
    setDrawerOpen(false);
    if (!LEAGUE_AWARE_PATHS.has(location.pathname)) {
      navigate("/dashboard");
    }
  };

  const renderSidebarNavigation = () => (
    <>
      <CountryLeaguesSidebar
        leagues={leagues}
        cards={cards}
        selectedLeague={selectedLeague}
        onSelectLeague={handleSelectLeague}
      />

      <div className="card">
        <div className="nav-group-label">Navegación</div>
        <nav className="nav-list">
          <NavLink
            to="/dashboard"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Predicciones"
          >
            <span className="nav-link-icon">
              <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Predicciones</span>
          </NavLink>

          <NavLink
            to="/picks"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Mejores Picks"
          >
            <span className="nav-link-icon">
              <IconTarget size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Mejores Picks ({mejoresCount})</span>
          </NavLink>

          <NavLink
            to="/clasificacion"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Clasificación"
          >
            <span className="nav-link-icon">
              <IconChartLine size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Clasificación</span>
          </NavLink>

          <NavLink
            to="/resultados"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Resultados"
          >
            <span className="nav-link-icon">
              <IconFlag size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Resultados</span>
          </NavLink>

          <NavLink
            to="/historial"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Historial y Mis Picks"
          >
            <span className="nav-link-icon">
              <IconHistory size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Historial y Mis Picks</span>
          </NavLink>

          <NavLink
            to="/analista"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Analista de Jornada"
          >
            <span className="nav-link-icon">
              <IconRobot size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Analista de Jornada</span>
          </NavLink>

          <NavLink
            to="/chat-analista"
            className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
            title="Chat Analista"
          >
            <span className="nav-link-icon">
              <IconMessageCircle size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <span className="nav-link-text">Chat Analista</span>
          </NavLink>

          {isAdmin ? (
            <NavLink
              to="/admin"
              className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
              title="Panel Admin"
            >
              <span className="nav-link-icon">
                <IconShield size={20} stroke={1.5} aria-hidden="true" />
              </span>
              <span className="nav-link-text">Panel Admin</span>
            </NavLink>
          ) : null}
        </nav>
      </div>
    </>
  );

  return (
    <div>
      <TopBar
        onOpenDrawer={() => setDrawerOpen(true)}
        onOpenSlip={() => setSlipModalOpen(true)}
        slipCount={legs.length}
      />

      <div className="app-shell">
        <aside className="app-sidebar" aria-label="Ligas y navegación">
          {renderSidebarNavigation()}
        </aside>

        <main className="app-main">
          <Outlet />
        </main>
      </div>

      {/* Drawer deslizable para Tablet y Móvil (≤ 1023px) */}
      {drawerOpen ? (
        <div className="mobile-drawer-backdrop">
          <button
            type="button"
            className="mobile-drawer-dismiss"
            aria-label="Cerrar menú lateral"
            onClick={() => setDrawerOpen(false)}
          />
          <div
            className="mobile-drawer-panel"
            role="dialog"
            aria-modal="true"
            aria-label="Ligas y navegación"
          >
            <div className="mobile-drawer-hdr">
              <strong className="card-title">Ligas y Navegación</strong>
              <Button
                variant="ghost"
                size="sm"
                aria-label="Cerrar menú"
                onClick={() => setDrawerOpen(false)}
              >
                <IconX size={16} stroke={2} aria-hidden="true" />
              </Button>
            </div>
            <div className="mobile-drawer-body">{renderSidebarNavigation()}</div>
          </div>
        </div>
      ) : null}

      {/* Modal rápido de Mi Boleta para pantallas < 1280px */}
      <Modal
        open={slipModalOpen}
        title="Mi Boleta"
        onClose={() => setSlipModalOpen(false)}
      >
        <TicketForm
          legs={legs}
          combinedOdds={combinedOdds}
          combinedProb={combinedProb}
          onRemoveLeg={removeLeg}
          onClearLegs={clearLegs}
          onSaved={() => {
            setSlipModalOpen(false);
            void queryClient.invalidateQueries({ queryKey: ["tickets"] });
            void queryClient.invalidateQueries({ queryKey: ["historial-completo"] });
            void queryClient.invalidateQueries({
              queryKey: ["centro-pronosticos", selectedDate],
            });
          }}
        />
      </Modal>

      {/* Navegación inferior táctil para Tablet y Móvil (≤ 1023px) */}
      <nav className="mobile-bottom-nav" aria-label="Navegación principal móvil">
        <NavLink
          to="/dashboard"
          className={({ isActive }) => `bottom-nav-link ${isActive ? "is-active" : ""}`}
        >
          <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
          <span>Predicc.</span>
        </NavLink>
        <NavLink
          to="/picks"
          className={({ isActive }) => `bottom-nav-link ${isActive ? "is-active" : ""}`}
        >
          <IconTarget size={20} stroke={1.5} aria-hidden="true" />
          <span>Picks</span>
        </NavLink>
        <NavLink
          to="/clasificacion"
          className={({ isActive }) => `bottom-nav-link ${isActive ? "is-active" : ""}`}
        >
          <IconChartLine size={20} stroke={1.5} aria-hidden="true" />
          <span>Clasif.</span>
        </NavLink>
        <NavLink
          to="/resultados"
          className={({ isActive }) => `bottom-nav-link ${isActive ? "is-active" : ""}`}
        >
          <IconFlag size={20} stroke={1.5} aria-hidden="true" />
          <span>Result.</span>
        </NavLink>
        <NavLink
          to="/historial"
          className={({ isActive }) => `bottom-nav-link ${isActive ? "is-active" : ""}`}
        >
          <IconHistory size={20} stroke={1.5} aria-hidden="true" />
          <span>Historial</span>
        </NavLink>
      </nav>

      {user?.acceso_activo !== false ? <FloatingChatLauncher /> : null}
    </div>
  );
}
