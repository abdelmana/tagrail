import {
  Bot, Building2, Gauge, History, Layers3, LineChart, type LucideIcon, Orbit, Settings, ShieldAlert, ShieldCheck, Wand2,
} from "lucide-react";
import type { TKey } from "../../i18n";

export interface NavItem {
  to: string;
  label: TKey;
  icon: LucideIcon;
  permission: string;
  badge?: "pending";
}

export const NAV: { section: TKey; items: NavItem[] }[] = [
  {
    section: "nav.pilot",
    items: [
      { to: "/app", label: "nav.command", icon: Gauge, permission: "reports:read" },
      { to: "/app/inventory", label: "nav.inventory", icon: Layers3, permission: "inventory:read" },
      { to: "/app/remediation", label: "nav.remediation", icon: Wand2, permission: "remediation:read", badge: "pending" },
      { to: "/app/campaigns", label: "nav.campaigns", icon: History, permission: "remediation:read" },
      { to: "/app/aws-errors", label: "nav.awsErrors", icon: ShieldAlert, permission: "remediation:read" },
      { to: "/app/agents", label: "nav.agents", icon: Bot, permission: "agents:read" },
      { to: "/app/agents/room", label: "nav.room", icon: Orbit, permission: "agents:read" },
      { to: "/app/insights", label: "nav.insights", icon: LineChart, permission: "reports:read" },
    ],
  },
  {
    section: "nav.govern",
    items: [
      { to: "/app/taxonomy", label: "nav.taxonomy", icon: ShieldCheck, permission: "taxonomy:read" },
      { to: "/app/accounts", label: "nav.accounts", icon: Building2, permission: "accounts:read" },
    ],
  },
  {
    section: "nav.admin",
    items: [{ to: "/app/settings", label: "nav.settings", icon: Settings, permission: "settings:read" }],
  },
];
