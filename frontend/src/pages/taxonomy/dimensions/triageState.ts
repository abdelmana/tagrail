import { useState } from "react";
import { groupByCase, type CaseGroup, type ObservedItem } from "./observedGroups";

export const ADD = "__add__";
export const IGNORE = "__ignore__";
export const SKIP = "";

export interface Triage {
  groups: CaseGroup[];
  existing: string[];
  descriptions: Record<string, string>;
  actionOf: (value: string) => string;
  setAction: (value: string, action: string) => void;
  setDescription: (value: string, text: string) => void;
  setAll: (action: string) => void;
  reset: () => void;
  adds: string[];
  variants: string[];
  ignored: string[];
  /** Values marked "add" that still lack the mandatory description. */
  missing: string[];
  aliasesOf: (target: string) => string[];
}

/**
 * Discovered value triage. A value enters the referential only with a description:
 * typing a description marks it "add"; case variants then follow their canonical spelling as aliases.
 */
export function useTriage(items: ObservedItem[], existing: string[]): Triage {
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [descriptions, setDescriptions] = useState<Record<string, string>>({});
  const groups = groupByCase(items);
  const canonicalOf = new Map(groups.flatMap((g) => [g.canonical, ...g.variants].map((i) => [i.value, g.canonical.value] as const)));
  const own = (v: string) => (v in choice ? choice[v] : descriptions[v]?.trim() ? ADD : SKIP);
  const actionOf = (v: string) => {
    if (v in choice || descriptions[v]?.trim()) return own(v);
    const c = canonicalOf.get(v);
    return c && c !== v && own(c) === ADD ? c : SKIP;
  };
  const all = items.map((i) => i.value);
  const adds = all.filter((v) => actionOf(v) === ADD);
  const targets = new Set([...adds, ...existing]);
  return {
    groups,
    existing,
    descriptions,
    actionOf,
    setAction: (v, a) => setChoice((c) => ({ ...c, [v]: a })),
    setDescription: (v, text) => {
      setDescriptions((d) => ({ ...d, [v]: text }));
      setChoice((c) => {
        const n = { ...c };
        if (text.trim()) n[v] = ADD;
        else if (n[v] === ADD) delete n[v];
        return n;
      });
    },
    setAll: (a) => setChoice(Object.fromEntries(all.map((v) => [v, a]))),
    reset: () => {
      setChoice({});
      setDescriptions({});
    },
    adds,
    variants: all.filter((v) => targets.has(actionOf(v))),
    ignored: all.filter((v) => actionOf(v) === IGNORE),
    missing: adds.filter((v) => !descriptions[v]?.trim()),
    aliasesOf: (target) => all.filter((v) => actionOf(v) === target),
  };
}
