import { IconBallFootball } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ApiClientError, toApiClientError } from "../../api/errors";
import { useAuth } from "../../auth/AuthContext";
import { Banner } from "../../components/ui/Banner";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Input";

export function LoginPage() {
  const { login, register } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const expired = searchParams.get("expired") === "1";

  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [nombre, setNombre] = useState("");
  const [referralCode, setReferralCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      if (mode === "login") {
        await login(email.trim(), password);
        navigate("/dashboard", { replace: true });
      } else {
        const res = await register({
          email: email.trim(),
          nombre: nombre.trim(),
          password,
          referral_code: referralCode.trim(),
        });
        setNotice(res.mensaje);
        setMode("login");
        setPassword("");
      }
    } catch (err) {
      setError(toApiClientError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      <Card padding="md" className="auth-card">
        <div className="auth-form">
          <div className="app-brand">
            <span className="app-brand-mark" aria-hidden="true">
              <IconBallFootball size={20} stroke={1.5} aria-hidden="true" />
            </span>
            <div>
              <h1>Fútbol Parley Lab</h1>
              <p className="page-subtitle">Acceso de analítica cuantitativa</p>
            </div>
          </div>

          <div className="filter-bar" role="tablist" aria-label="Modo de acceso">
            <Button
              variant={mode === "login" ? "primary" : "secondary"}
              size="sm"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
            >
              Iniciar sesión
            </Button>
            <Button
              variant={mode === "register" ? "primary" : "secondary"}
              size="sm"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
            >
              Crear cuenta
            </Button>
          </div>

          {expired && !error ? (
            <Banner
              variant="warning"
              codigo="ERR_AUTH_TOKEN_EXPIRED"
              mensaje="La sesión expiró."
              accion="Inicia sesión nuevamente."
            />
          ) : null}

          {notice ? <Banner variant="success" mensaje={notice} /> : null}

          {error ? (
            <Banner
              variant="danger"
              codigo={error.codigo}
              mensaje={error.mensaje}
              accion={error.accion}
            />
          ) : null}

          <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
            {mode === "register" ? (
              <Input
                id="auth-nombre"
                label="Nombre"
                type="text"
                autoComplete="name"
                value={nombre}
                onChange={(e) => setNombre(e.target.value)}
                error={error?.detalles?.nombre ?? null}
                required
              />
            ) : null}

            <Input
              id="auth-email"
              label="Correo electrónico"
              type="email"
              autoComplete="email"
              placeholder="usuario@dominio.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              error={error?.detalles?.email ?? null}
              required
            />

            <Input
              id="auth-password"
              label="Contraseña"
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              error={error?.detalles?.password ?? null}
              required
            />

            {mode === "register" ? (
              <Input
                id="auth-referral"
                label="Código de referido (opcional)"
                type="text"
                value={referralCode}
                onChange={(e) => setReferralCode(e.target.value)}
              />
            ) : null}

            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting
                ? "Verificando..."
                : mode === "login"
                  ? "Entrar al sistema"
                  : "Registrar cuenta"}
            </Button>
          </form>
        </div>
      </Card>
    </div>
  );
}
