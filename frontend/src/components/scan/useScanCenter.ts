import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";

export const SCAN_PARAM = "scanCenter";

/** Scan Center open state lives in the URL (?scanCenter=<scanId|new>) so it can be deep-linked and closed with Back. */
export function useScanCenter() {
  const [params, setParams] = useSearchParams();
  const current = params.get(SCAN_PARAM);
  const open = useCallback(
    (id: string) => setParams((p) => { const n = new URLSearchParams(p); n.set(SCAN_PARAM, id); return n; }),
    [setParams],
  );
  const close = useCallback(
    () => setParams((p) => { const n = new URLSearchParams(p); n.delete(SCAN_PARAM); return n; }),
    [setParams],
  );
  return { current, open, close };
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
}
