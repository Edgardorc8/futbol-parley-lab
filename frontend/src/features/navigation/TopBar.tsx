import { IconBallFootball, IconLogout } from "@tabler/icons-react";
import { NavLink } from "react-router-dom";
import { useAuth } from "../../auth/AuthContext";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { shiftIsoDate } from "../../utils/format";
import { useWorkspace } from "./WorkspaceContext";

export function TopBar() {
  const { user, logout } = useAuth();
  const { selectedDate, setSelectedDate, searchText, setSearchText } = useWorkspace();
  const isAdmin = user?.role === "admin";

  const yesterday = shiftIsoDate(-1);
  const today = shiftIsoDate(0);
  const tomorrow = shiftIsoDate(1);

  return (
    <header className="app-topbar">
      <NavLink to="/dashboard" className="app-brand">
        <span className="app-brand-mark" aria-hidden="true">
          <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
        </span>
        <span>Fútbol Parley Lab</span>
      </NavLink>

      <div className="topbar-controls">
        <div className="date-pills" role="group" aria-label="Atajos de fecha">
          <button
            type="button"
            className={`date-pill-btn ${selectedDate === yesterday ? "is-active" : ""}`}
            onClick={() => setSelectedDate(yesterday)}
          >
            Ayer
          </button>
          <button
            type="button"
            className={`date-pill-btn ${selectedDate === today ? "is-active" : ""}`}
            onClick={() => setSelectedDate(today)}
          >
            Hoy
          </button>
          <button
            type="button"
            className={`date-pill-btn ${selectedDate === tomorrow ? "is-active" : ""}`}
            onClick={() => setSelectedDate(tomorrow)}
          >
            Mañana
          </button>
        </div>

        <label className="sr-only" htmlFor="topbar-date">
          Fecha de jornada
        </label>
        <input
          id="topbar-date"
          type="date"
          className="input topbar-date-input"
          value={selectedDate}
          onChange={(e) => {
            if (e.target.value) setSelectedDate(e.target.value);
          }}
        />

        <label className="sr-only" htmlFor="topbar-search">
          Buscar equipo o liga
        </label>
        <input
          id="topbar-search"
          type="search"
          className="input topbar-search-input"
          placeholder="Buscar equipo o liga..."
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
        />
      </div>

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
  );
}
