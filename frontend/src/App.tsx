import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "./components/shell/AppShell";
import { Logo } from "./components/shell/Logo";
import { EmptyState, Spinner } from "./components/ui/States";
import { useI18n } from "./i18n";
import { useAuth } from "./lib/auth-context";
import { ShieldOff } from "lucide-react";

const LandingPage = lazy(() => import("./pages/LandingPage"));
const LoginPage = lazy(() => import("./pages/LoginPage"));
const AuthCallbackPage = lazy(() => import("./pages/AuthCallbackPage"));
const CommandCenterPage = lazy(() => import("./pages/CommandCenterPage"));
const InventoryPage = lazy(() => import("./pages/InventoryPage"));
const TaxonomyPage = lazy(() => import("./pages/TaxonomyPage"));
const RemediationPage = lazy(() => import("./pages/RemediationPage"));
const CampaignsPage = lazy(() => import("./pages/CampaignsPage"));
const AwsErrorsPage = lazy(() => import("./pages/AwsErrorsPage"));
const AgentsPage = lazy(() => import("./pages/AgentsPage"));
const AgentRoomPage = lazy(() => import("./pages/AgentRoomPage"));
const InsightsPage = lazy(() => import("./pages/InsightsPage"));
const AccountsPage = lazy(() => import("./pages/AccountsPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const ValueImportPage = lazy(() => import("./pages/ValueImportPage"));

function Splash() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4">
      <Logo className="animate-float" />
      <Spinner />
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Splash />;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return children;
}

function Guard({ permission, children }: { permission: string; children: ReactNode }) {
  const { can } = useAuth();
  const { t } = useI18n();
  if (!can(permission)) return <EmptyState icon={<ShieldOff />} title={t("common.forbiddenTitle")} description={t("common.forbiddenText")} />;
  return children;
}

export default function App() {
  return (
    <Suspense fallback={<Splash />}>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/auth/callback" element={<AuthCallbackPage />} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<Guard permission="reports:read"><CommandCenterPage /></Guard>} />
          <Route path="inventory" element={<Guard permission="inventory:read"><InventoryPage /></Guard>} />
          <Route path="taxonomy" element={<Guard permission="taxonomy:read"><TaxonomyPage /></Guard>} />
          <Route path="taxonomy/imports/:id" element={<Guard permission="taxonomy:read"><ValueImportPage /></Guard>} />
          <Route path="remediation" element={<Guard permission="remediation:read"><RemediationPage /></Guard>} />
          <Route path="campaigns" element={<Guard permission="remediation:read"><CampaignsPage /></Guard>} />
          <Route path="aws-errors" element={<Guard permission="remediation:read"><AwsErrorsPage /></Guard>} />
          <Route path="agents" element={<Guard permission="agents:read"><AgentsPage /></Guard>} />
          <Route path="agents/room" element={<Guard permission="agents:read"><AgentRoomPage /></Guard>} />
          <Route path="insights" element={<Guard permission="reports:read"><InsightsPage /></Guard>} />
          <Route path="accounts" element={<Guard permission="accounts:read"><AccountsPage /></Guard>} />
          <Route path="settings" element={<Guard permission="settings:read"><SettingsPage /></Guard>} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}
