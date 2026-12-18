export type Tone = "neutral" | "accent" | "ok" | "warn" | "bad" | "info" | "violet";

export function severityTone(s: string): Tone {
  return ({ critical: "bad", high: "warn", medium: "info", low: "neutral" } as Record<string, Tone>)[s] ?? "neutral";
}

export function proposalTone(s: string): Tone {
  return (
    (
      {
        pending: "warn", approved: "info", applied: "ok", rejected: "neutral", failed: "bad",
        rolled_back: "violet", superseded: "neutral",
      } as Record<string, Tone>
    )[s] ?? "neutral"
  );
}

export function sourceTone(s: string): Tone {
  return ({ rule: "neutral", neighbour: "accent", ai: "violet", hybrid: "violet", manual: "info" } as Record<string, Tone>)[s] ?? "neutral";
}

export function eventTone(kind: string): Tone {
  return (
    (
      {
        regression: "bad", fixed: "ok", remediated: "ok", discovered: "info", deleted: "neutral",
        tags_changed: "accent", rolled_back: "violet", rescored: "neutral", waiver_lifted: "violet",
        waived: "violet", excluded: "neutral", reappeared: "info",
      } as Record<string, Tone>
    )[kind] ?? "neutral"
  );
}

export function runTone(status: string): Tone {
  return ({ running: "accent", success: "ok", partial: "warn", failed: "bad" } as Record<string, Tone>)[status] ?? "neutral";
}
