import { useCallback, useEffect, useRef, useState } from "react";
import { streamSSE, type TokenUsage } from "./api";
import { errMsg } from "./toast-context";

export type StreamStatus = "idle" | "streaming" | "done" | "error" | "stopped";

/** Streams a text answer from an /api/ai SSE endpoint (delta → done | error). */
export function useAiStream() {
  const [text, setText] = useState("");
  const [status, setStatus] = useState<StreamStatus>("idle");
  const [error, setError] = useState<{ detail: string; code?: string } | null>(null);
  const [usage, setUsage] = useState<TokenUsage | null>(null);
  const [cached, setCached] = useState(false);
  const [truncated, setTruncated] = useState(false);
  const ctrl = useRef<AbortController | null>(null);

  const start = useCallback(async (path: string, query?: Record<string, string | number | boolean>) => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    setText("");
    setError(null);
    setUsage(null);
    setCached(false);
    setTruncated(false);
    setStatus("streaming");
    let failed = false;
    try {
      await streamSSE("POST", path, (event, data) => {
        const d = data as { text?: string; usage?: TokenUsage; detail?: string; code?: string; cached?: boolean; truncated?: boolean };
        if (event === "delta" && d.text) setText((t) => t + d.text);
        else if (event === "done") {
          setUsage(d.usage ?? null);
          setCached(!!d.cached);
          setTruncated(!!d.truncated);
        } else if (event === "error") {
          failed = true;
          setError({ detail: d.detail ?? "Error", code: d.code });
        }
      }, { query, signal: c.signal });
      if (!c.signal.aborted) setStatus(failed ? "error" : "done");
    } catch (e) {
      if (c.signal.aborted) return;
      setError({ detail: errMsg(e) });
      setStatus("error");
    }
  }, []);

  const stop = useCallback(() => {
    ctrl.current?.abort();
    setStatus("stopped");
  }, []);

  const reset = useCallback(() => {
    ctrl.current?.abort();
    setText("");
    setError(null);
    setUsage(null);
    setStatus("idle");
  }, []);

  useEffect(() => () => ctrl.current?.abort(), []);

  return { text, status, error, usage, cached, truncated, start, stop, reset, setText };
}
