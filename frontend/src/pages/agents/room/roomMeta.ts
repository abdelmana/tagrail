import { AlertTriangle, Brain, FileText, Moon, Power, Radar, Wand2, type LucideIcon } from "lucide-react";
import type { AgentEngine, RoomActivity, RoomState } from "../../../lib/api";

export const ENGINE_COLOR: Record<AgentEngine, string> = { rules: "--info", neighbour: "--accent", full: "--accent-2" };

export const STATE_META: Record<RoomState, { icon: LucideIcon; text: string; ring: string }> = {
  working: { icon: Brain, text: "text-accent", ring: "border-accent/50" },
  waiting: { icon: Radar, text: "text-info", ring: "border-info/40" },
  error: { icon: AlertTriangle, text: "text-bad", ring: "border-bad/50" },
  sleeping: { icon: Moon, text: "text-fg-2", ring: "border-line" },
  disabled: { icon: Power, text: "text-fg-3", ring: "border-line" },
};

export const ACTIVITY_ICON: Record<RoomActivity, LucideIcon> = { scanning: Radar, thinking: Brain, applying: Wand2, reporting: FileText };
