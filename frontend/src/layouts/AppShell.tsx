import {
  IconBallFootball,
  IconChartLine,
  IconFlag,
  IconHistory,
  IconMessageCircle,
  IconRobot,
  IconShield,
  IconTarget,
} from "@tabler/icons-react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { FloatingChatLauncher } from "../features/analyst/FloatingChatLauncher";
import { CountryLeaguesSidebar } from "../features/navigation/CountryLeaguesSidebar";
import { TopBar } from "../features/navigation/TopBar";
import { useWorkspace } from "../features/navigation/WorkspaceContext";

export function AppShell() {
  const { user } = useAuth();
  const { leagues, cards, selectedLeague, setSelectedLeague, centro } = useWorkspace();
  const navigate = useNavigate();
  const location = useLocation();
  const isAdmin = user?.role === "admin";
  const mejoresCount = centro?.picks_oficiales?.length ?? cards.length;

  const handleSelectLeague = (slug: string) => {
    setSelectedLeague(slug);
    if (location.pathname !== "/dashboard") {
      navigate("/dashboard");
    }
  };

  return (
    <div>
      <TopBar />

      <div className="app-shell">
        <aside className="app-sidebar" aria-label="Ligas y navegación">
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
        </aside>

        <main className="app-main">
          <Outlet />
        </main>
      </div>

      {user?.acceso_activo !== false ? <FloatingChatLauncher /> : null}
    </div>
  );
}
