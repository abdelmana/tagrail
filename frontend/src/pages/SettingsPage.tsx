import { Bell, Building, KeyRound, ScrollText, Settings, Sparkles, Users } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { PageHeader } from "../components/ui/Layout";
import { Tabs } from "../components/ui/Tabs";
import { useI18n } from "../i18n";
import { useAuth } from "../lib/auth-context";
import { AiTab } from "./settings/AiTab";
import { AuditTab } from "./settings/AuditTab";
import { IdentityTab } from "./settings/IdentityTab";
import { NotificationsTab } from "./settings/NotificationsTab";
import { PlatformTab } from "./settings/PlatformTab";
import { UsersTab } from "./settings/UsersTab";

type Tab = "platform" | "ai" | "notifications" | "identity" | "users" | "audit";

export default function SettingsPage() {
  const { t } = useI18n();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "platform";
  const tabs = [
    { value: "platform" as const, label: t("settings.tabPlatform"), icon: <Building className="h-4 w-4" /> },
    { value: "ai" as const, label: t("settings.tabAi"), icon: <Sparkles className="h-4 w-4" /> },
    { value: "notifications" as const, label: t("settings.tabNotifications"), icon: <Bell className="h-4 w-4" /> },
    { value: "identity" as const, label: t("settings.tabIdentity"), icon: <KeyRound className="h-4 w-4" /> },
    ...(can("users:read") ? [{ value: "users" as const, label: t("settings.tabUsers"), icon: <Users className="h-4 w-4" /> }] : []),
    ...(can("audit:read") ? [{ value: "audit" as const, label: t("settings.tabAudit"), icon: <ScrollText className="h-4 w-4" /> }] : []),
  ];
  return (
    <div>
      <PageHeader icon={<Settings />} title={t("settings.title")} subtitle={t("settings.subtitle")} />
      <Tabs value={tab} onChange={(v) => setParams({ tab: v }, { replace: true })} className="mb-6" tabs={tabs} />
      <div className="animate-fade-up">
        {tab === "platform" && <PlatformTab />}
        {tab === "ai" && <AiTab />}
        {tab === "notifications" && <NotificationsTab />}
        {tab === "identity" && <IdentityTab />}
        {tab === "users" && can("users:read") && <UsersTab />}
        {tab === "audit" && can("audit:read") && <AuditTab />}
      </div>
    </div>
  );
}
