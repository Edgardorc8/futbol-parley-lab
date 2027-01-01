import {
  IconBallFootball,
  IconChartLine,
  IconFlag,
  IconHistory,
  IconLogout,
  IconMessageCircle,
  IconShield,
  IconTarget,
} from "@tabler/icons-react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";

export function AppShell() {
  const { user, logout } = useAuth();
  const isAdmin = user?.role === "admin";

  return (
    <div>
      <header className="app-topbar">
        <NavLink to="/dashboard" className="app-brand">
          <span className="app-brand-mark" aria-hidden="true">
            <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
          </span>
          <span>Fútbol Parley Lab</span>
        </NavLink>

        <div className="app-topbar-actions">
          {user ? (
            <>
              <Badge variant={isAdmin ? "accent" : "neutral"}>
                {isAdmin ? "Admin" : user.subscription.plan_nombre}
              </Badge>
              <span className="text-muted">{user.nombre}</span>
              <Button variant="ghost" size="sm" onClick={() => void logout()}>
                <IconLogout size={16} stroke={2} aria-hidden="true" />
                <span>Salir</span>
              </Button>
            </>
          ) : null}
        </div>
      </header>

      <div className="app-shell">
        <aside className="app-sidebar" aria-label="Navegación principal">
          <div>
            <div className="nav-group-label">Operación</div>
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
                <span className="nav-link-text">Mejores Picks</span>
              </NavLink>

              <NavLink
                to="/historial"
                className={({ isActive }) => `nav-link ${isActive ? "is-active" : ""}`}
                title="Historial y Tickets"
              >
                <span className="nav-link-icon">
                  <IconHistory size={20} stroke={1.5} aria-hidden="true" />
                </span>
                <span className="nav-link-text">Historial</span>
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
    </div>
  );
}
