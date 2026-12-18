import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { AiContext, type AiContextValue } from "../../lib/ai-context";
import { api, streamSSE, type AIJob } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { errMsg, useToast } from "../../lib/toast-context";
import { JobDock } from "./JobDock";

/** AI layer shared by every screen: status, screen context for the copilot, live analysis job. */
export function AiProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const { user, can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const location = useLocation();
  const status = useQuery({ queryKey: ["ai-status"], queryFn: api.ai.status, enabled: !!user, refetchInterval: 60_000 });
  const active = useQuery({ queryKey: ["ai-job-active"], queryFn: api.ai.activeJob, enabled: can("remediation:read"), staleTime: 30_000 });
  const [extra, setScreen] = useState<Record<string, string>>({});
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [tracked, setTracked] = useState<AIJob | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [jobOpen, setJobOpen] = useState(false);

  const job = tracked ?? (active.data && active.data.id !== dismissed ? active.data : null);
  const runningId = job?.status === "running" ? job.id : null;

  useEffect(() => {
    if (!runningId) return;
    const ctrl = new AbortController();
    let ended = false;
    const finish = (s: AIJob["status"]) => {
      ended = true;
      toast.push(t(`ai.job.toast.${s}` as TKey), s === "success" ? "ok" : s === "failed" ? "bad" : "info");
      qc.invalidateQueries({ queryKey: ["proposals"] });
      qc.invalidateQueries({ queryKey: ["remediation-stats"] });
      qc.invalidateQueries({ queryKey: ["ai-status"] });
      qc.invalidateQueries({ queryKey: ["ai-job-active"] });
    };
    const wait = (ms: number) => new Promise((r) => window.setTimeout(r, ms));
    void (async () => {
      for (let attempt = 1; attempt <= 30 && !ended && !ctrl.signal.aborted; attempt++) {
        try {
          await streamSSE("GET", `/api/ai/jobs/${runningId}/events`, (event, data) => {
            if (event === "progress") setTracked(data as AIJob);
            if (event === "end") finish((data as { status: AIJob["status"] }).status);
          }, { signal: ctrl.signal });
        } catch {
          if (ctrl.signal.aborted) return;
        }
        if (ended || ctrl.signal.aborted) return;
        // The stream dropped (proxy timeout, API restart…): read the real job state, then resume.
        await wait(Math.min(2000 * attempt, 10_000));
        if (ctrl.signal.aborted) return;
        try {
          const j = await api.ai.job(runningId);
          setTracked(j);
          if (j.status !== "running") finish(j.status);
        } catch (e) {
          if (attempt === 30) toast.push(errMsg(e), "bad");
        }
      }
    })();
    return () => ctrl.abort();
  }, [runningId, qc, toast, t]);

  const page = location.pathname.replace(/^\/app\/?/, "").split("/")[0] || "home";
  const screen = useMemo(() => ({ page, ...extra }), [page, extra]);

  const ask = useCallback((prompt: string) => {
    setPendingPrompt(prompt);
    setCopilotOpen(true);
  }, []);
  const takePrompt = useCallback(() => {
    const p = pendingPrompt;
    if (p !== null) setPendingPrompt(null);
    return p;
  }, [pendingPrompt]);
  const trackJob = useCallback((j: AIJob) => {
    setTracked(j);
    setJobOpen(true);
  }, []);

  const value = useMemo<AiContextValue>(() => ({
    status: status.data, enabled: !!status.data?.enabled, screen, setScreen, copilotOpen, setCopilotOpen, ask,
    pendingPrompt, takePrompt, job, trackJob, jobOpen, setJobOpen,
  }), [status.data, screen, copilotOpen, ask, pendingPrompt, takePrompt, job, trackJob, jobOpen]);

  return (
    <AiContext.Provider value={value}>
      {children}
      {job && (
        <JobDock
          job={job}
          open={jobOpen}
          onOpen={setJobOpen}
          onDismiss={() => {
            setDismissed(job.id);
            setTracked(null);
            setJobOpen(false);
          }}
          onCancel={async () => {
            try {
              setTracked(await api.ai.cancelJob(job.id));
            } catch (e) {
              toast.push(errMsg(e), "bad");
            }
          }}
        />
      )}
    </AiContext.Provider>
  );
}
