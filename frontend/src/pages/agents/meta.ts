import { Eye, Users, Zap } from "lucide-react";
import type { AgentMode } from "../../lib/api";

export const MODE_META: Record<AgentMode, { icon: typeof Eye; tone: "info" | "accent" | "violet" }> = {
  observe: { icon: Eye, tone: "info" },
  propose: { icon: Users, tone: "accent" },
  autopilot: { icon: Zap, tone: "violet" },
};

export const RUN_STEPS = ["scan", "analyse", "propose", "apply", "report"] as const;
export type RunStep = (typeof RUN_STEPS)[number];
