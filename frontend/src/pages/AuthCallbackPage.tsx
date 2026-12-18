import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Logo } from "../components/shell/Logo";
import { Spinner } from "../components/ui/States";
import { useI18n } from "../i18n";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { errMsg } from "../lib/toast-context";

export default function AuthCallbackPage() {
  const { t } = useI18n();
  const [params] = useSearchParams();
  const { acceptTokens } = useAuth();
  const navigate = useNavigate();
  const started = useRef(false);
  const [error, setError] = useState<string | null>(() => {
    const expected = sessionStorage.getItem("tw.oidc.state");
    if (params.get("error")) return params.get("error_description") ?? params.get("error");
    if (!params.get("code") || !expected || expected !== params.get("state")) return t("login.stateMismatch");
    return null;
  });

  useEffect(() => {
    if (error || started.current) return;
    started.current = true;
    const code = params.get("code") as string;
    const state = params.get("state") as string;
    sessionStorage.removeItem("tw.oidc.state");
    api.auth
      .oidcCallback(code, state)
      .then((r) => {
        acceptTokens(r);
        const from = sessionStorage.getItem("tw.oidc.from") ?? "/app";
        sessionStorage.removeItem("tw.oidc.from");
        navigate(from.startsWith("/") ? from : "/app", { replace: true });
      })
      .catch((e) => setError(errMsg(e)));
  }, [error, params, acceptTokens, navigate]);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-6 p-6 text-center">
      <Logo />
      {error ? (
        <>
          <p className="max-w-md text-sm text-bad">{error}</p>
          <Link to="/login" className="text-sm text-accent hover:underline">{t("login.back")}</Link>
        </>
      ) : (
        <div className="flex items-center gap-2 text-sm text-fg-3"><Spinner /> {t("login.signingIn")}</div>
      )}
    </div>
  );
}
