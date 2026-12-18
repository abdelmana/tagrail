import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import type { FilterValue } from "../components/filters/types";

type Spec = { kind: "str"; def?: string } | { kind: "list" } | { kind: "num"; def?: number };

export const str = (def = ""): Spec => ({ kind: "str", def });
export const list = (): Spec => ({ kind: "list" });
export const num = (def = 0): Spec => ({ kind: "num", def });

/** Filters stored in the URL (shareable, survive reloads). Lists are repeated params: ?account_id=a&account_id=b. */
export function useUrlFilters<K extends string>(spec: Record<K, Spec>, opts: { onChange?: () => void; resetOnChange?: string[] } = {}) {
  const [params, setParams] = useSearchParams();
  const { onChange, resetOnChange } = opts;

  const values = useMemo(() => {
    const out = {} as Record<K, FilterValue>;
    for (const k of Object.keys(spec) as K[]) {
      const s = spec[k];
      if (s.kind === "list") out[k] = params.getAll(k).filter(Boolean);
      else if (s.kind === "num") out[k] = params.has(k) ? Number(params.get(k)) : (s.def ?? 0);
      else out[k] = params.get(k) ?? s.def ?? "";
    }
    return out;
  }, [params, spec]);

  const write = useCallback((mut: (n: URLSearchParams) => void) => {
    setParams((p) => {
      const n = new URLSearchParams(p);
      mut(n);
      for (const k of resetOnChange ?? []) n.delete(k);
      return n;
    }, { replace: true });
    onChange?.();
  }, [setParams, onChange, resetOnChange]);

  const put = useCallback((n: URLSearchParams, k: K, v: FilterValue) => {
    n.delete(k);
    const s = spec[k];
    const def = s.kind === "list" ? undefined : s.def;
    if (Array.isArray(v)) v.filter(Boolean).forEach((x) => n.append(k, x));
    else if (v !== null && v !== "" && v !== def) n.set(k, String(v));
  }, [spec]);

  const set = useCallback((k: K, v: FilterValue) => write((n) => put(n, k, v)), [write, put]);
  const setMany = useCallback((vals: Partial<Record<K, FilterValue>>) => write((n) => {
    for (const [k, v] of Object.entries(vals) as [K, FilterValue][]) put(n, k, v);
  }), [write, put]);

  const clear = useCallback((keep: K[] = []) => write((n) => {
    for (const k of Object.keys(spec) as K[]) if (!keep.includes(k)) n.delete(k);
  }), [write, spec]);

  return { values, set, setMany, clear, params };
}
