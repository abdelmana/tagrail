import { createContext, useContext, useEffect } from "react";
import type { AIJob, AIStatus } from "./api";

export interface AiContextValue {
  status: AIStatus | undefined;
  enabled: boolean;
  /** Screen context shown as chips in the copilot (page, resource, dimension, filters…). */
  screen: Record<string, string>;
  setScreen: (ctx: Record<string, string>) => void;
  copilotOpen: boolean;
  setCopilotOpen: (open: boolean | ((o: boolean) => boolean)) => void;
  /** Opens the copilot and sends a question. */
  ask: (prompt: string) => void;
  pendingPrompt: string | null;
  takePrompt: () => string | null;
  job: AIJob | null;
  trackJob: (job: AIJob) => void;
  jobOpen: boolean;
  setJobOpen: (open: boolean) => void;
}

const noop = () => undefined;

export const AiContext = createContext<AiContextValue>({
  status: undefined, enabled: false, screen: {}, setScreen: noop, copilotOpen: false, setCopilotOpen: noop,
  ask: noop, pendingPrompt: null, takePrompt: () => null, job: null, trackJob: noop, jobOpen: false, setJobOpen: noop,
});

export const useAi = () => useContext(AiContext);

/** Publishes what the user is looking at, so the copilot answers in context. */
export function useAiScreen(ctx: Record<string, string | null | undefined>) {
  const { setScreen } = useAi();
  const key = JSON.stringify(Object.fromEntries(Object.entries(ctx).filter(([, v]) => v)));
  useEffect(() => {
    setScreen(JSON.parse(key) as Record<string, string>);
    return () => setScreen({});
  }, [key, setScreen]);
}
