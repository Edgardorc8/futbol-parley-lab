/* Proveedor de sesión y guards de ruta sin flash de contenido (AGENTS.md §14) */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import {
  apiRequest,
  refreshAccessToken,
  registerSessionExpiredHandler,
} from "../api/httpClient";
import { Skeleton } from "../components/ui/Skeleton";
import type { TokenSession, UserProfile } from "../types/api";
import { clearSessionToken, setSessionToken } from "./tokenStore";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  user: UserProfile | null;
  status: AuthStatus;
  login: (email: string, password: string) => Promise<UserProfile>;
  register: (payload: {
    email: string;
    nombre: string;
    password: string;
    telefono?: string;
    plan_solicitado?: string;
    referral_code?: string;
  }) => Promise<{ mensaje: string }>;
  localAutologin: () => Promise<UserProfile | null>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const navigate = useNavigate();

  useEffect(() => {
    registerSessionExpiredHandler(() => {
      clearSessionToken();
      setUser(null);
      setStatus("unauthenticated");
      navigate("/login?expired=1", { replace: true });
    });
    return () => registerSessionExpiredHandler(null);
  }, [navigate]);

  useEffect(() => {
    let active = true;
    const bootstrap = async () => {
      const session = await refreshAccessToken();
      if (!active) return;
      if (session?.user) {
        setUser(session.user);
        setStatus("authenticated");
        return;
      }
      // Intento silencioso de auto-login exclusivo en localhost si está habilitado en servidor
      try {
        const local = await apiRequest<TokenSession>("/api/v1/auth/local_autologin", {
          method: "POST",
          skipAuthRefresh: true,
        });
        if (!active) return;
        setSessionToken(local.access_token, local.expires_at);
        setUser(local.user);
        setStatus("authenticated");
      } catch {
        if (!active) return;
        clearSessionToken();
        setUser(null);
        setStatus("unauthenticated");
      }
    };
    void bootstrap();
    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (email: string, password: string): Promise<UserProfile> => {
    const res = await apiRequest<TokenSession>("/api/v1/auth/login", {
      method: "POST",
      body: { email, password },
      skipAuthRefresh: true,
    });
    setSessionToken(res.access_token, res.expires_at);
    setUser(res.user);
    setStatus("authenticated");
    return res.user;
  }, []);

  const register = useCallback(
    async (payload: {
      email: string;
      nombre: string;
      password: string;
      telefono?: string;
      plan_solicitado?: string;
      referral_code?: string;
    }) => {
      return apiRequest<{ user: UserProfile; mensaje: string }>("/api/v1/auth/register", {
        method: "POST",
        body: payload,
        skipAuthRefresh: true,
      });
    },
    [],
  );

  const localAutologin = useCallback(async (): Promise<UserProfile | null> => {
    try {
      const res = await apiRequest<TokenSession>("/api/v1/auth/local_autologin", {
        method: "POST",
        skipAuthRefresh: true,
      });
      setSessionToken(res.access_token, res.expires_at);
      setUser(res.user);
      setStatus("authenticated");
      return res.user;
    } catch {
      return null;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await apiRequest<{ revoked: boolean }>("/api/v1/auth/logout", {
        method: "POST",
        skipAuthRefresh: true,
      });
    } catch {
      // Limpieza local garantizada incluso si la red falló
    } finally {
      clearSessionToken();
      setUser(null);
      setStatus("unauthenticated");
      navigate("/login", { replace: true });
    }
  }, [navigate]);

  const refreshUser = useCallback(async () => {
    const profile = await apiRequest<UserProfile>("/api/v1/auth/me");
    setUser(profile);
    setStatus("authenticated");
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      status,
      login,
      register,
      localAutologin,
      logout,
      refreshUser,
    }),
    [user, status, login, register, localAutologin, logout, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth debe usarse dentro de AuthProvider.");
  }
  return ctx;
}

export function RouteGuard({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return (
      <div className="auth-page">
        <div className="card auth-card">
          <Skeleton rows={4} label="Validando sesión..." />
        </div>
      </div>
    );
  }
  if (status !== "authenticated") {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }
  return <>{children}</>;
}

export function AdminGuard({ children }: { children: ReactNode }) {
  const { user, status } = useAuth();

  if (status === "loading") {
    return <Skeleton rows={4} label="Validando permisos..." />;
  }
  if (!user || user.role !== "admin") {
    return <Navigate to="/dashboard" replace />;
  }
  return <>{children}</>;
}
