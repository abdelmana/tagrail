import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, KeyRound, LogIn, ShieldCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { Logo } from "../components/shell/Logo";
import { Button } from "../components/ui/Button";
import { Field, Input, Segmented } from "../components/ui/Field";
import { useI18n } from "../i18n";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { errMsg } from "../lib/toast-context";

export default function LoginPage() {
  const { t } = useI18n();
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/app";
  const [mode, setMode] = useState<"local" | "ldap">("local");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.auth.providers });
  const info = useQuery({ queryKey: ["public-info"], queryFn: api.publicInfo });

  if (user) return <Navigate to={from} replace />;

  const ldap = providers.data?.providers.find((p) => p.id === "ldap");
  const oidc = providers.data?.providers.find((p) => p.id === "oidc");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password, mode === "ldap");
      navigate(from, { replace: true });
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const sso = async () => {
    setError(null);
    try {
      const { authorization_url, state } = await api.auth.oidcAuthorize();
      sessionStorage.setItem("tw.oidc.state", state);
      sessionStorage.setItem("tw.oidc.from", from);
      window.location.assign(authorization_url);
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <div className="relative grid min-h-screen lg:grid-cols-2">
      <div className="aurora pointer-events-none absolute inset-0" />
      <div className="relative hidden flex-col justify-between overflow-hidden border-r border-line p-12 lg:flex">
        <div className="grid-bg absolute inset-0" />
        <Link to="/" className="relative"><Logo /></Link>
        <div className="relative">
          <Logo withText={false} className="animate-float [&>svg]:h-28 [&>svg]:w-28" />
          <h2 className="mt-10 max-w-md font-display text-3xl font-semibold leading-tight tracking-tight">
            {t("login.sideTitle")}
          </h2>
          <p className="mt-4 max-w-md text-fg-2">{t("login.sideText")}</p>
        </div>
        <div className="relative flex items-center gap-2 text-xs text-fg-3">
          <ShieldCheck className="h-4 w-4 text-ok" /> {t("login.secure")}
        </div>
      </div>

      <div className="relative flex items-center justify-center p-6">
        <div className="w-full max-w-sm animate-fade-up">
          <Link to="/" className="mb-10 inline-flex items-center gap-1.5 text-xs text-fg-3 hover:text-fg">
            <ArrowLeft className="h-3.5 w-3.5" /> {t("login.back")}
          </Link>
          <div className="lg:hidden"><Logo className="mb-8" /></div>
          <h1 className="font-display text-2xl font-semibold tracking-tight">{t("login.title")}</h1>
          <p className="mt-1 text-sm text-fg-3">
            {info.data?.organization_name ? t("login.subtitleOrg", { org: info.data.organization_name }) : t("login.subtitle")}
          </p>

          {oidc && (
            <>
              <Button variant="primary" size="lg" className="mt-8 w-full" icon={<KeyRound className="h-4 w-4" />} onClick={sso}>
                {t("login.sso", { provider: oidc.name })}
              </Button>
              <div className="my-6 flex items-center gap-3 text-2xs uppercase tracking-widest text-fg-3">
                <span className="h-px flex-1 bg-line" /> {t("login.or")} <span className="h-px flex-1 bg-line" />
              </div>
            </>
          )}

          <form onSubmit={submit} className={oidc ? "space-y-4" : "mt-8 space-y-4"}>
            {ldap && (
              <Segmented
                value={mode}
                onChange={setMode}
                options={[{ value: "local", label: t("login.local") }, { value: "ldap", label: "LDAP / AD" }]}
              />
            )}
            <Field label={t("login.username")}>
              <Input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
            </Field>
            <Field label={t("login.password")}>
              <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </Field>
            {error && <div className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad" role="alert">{error}</div>}
            <Button type="submit" variant={oidc ? "secondary" : "primary"} size="lg" className="w-full" loading={busy} icon={<LogIn className="h-4 w-4" />}>
              {t("login.submit")}
            </Button>
          </form>
          {info.data?.app_version && <p className="mt-10 text-center text-2xs text-fg-3">Tagrail v{info.data.app_version}</p>}
        </div>
      </div>
    </div>
  );
}
