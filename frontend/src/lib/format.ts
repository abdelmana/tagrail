import type { Locale } from "../i18n";

const tags: Record<Locale, string> = { fr: "fr-FR", en: "en-US" };

export function fmtNumber(n: number | null | undefined, locale: Locale, digits = 0): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return new Intl.NumberFormat(tags[locale], { maximumFractionDigits: digits }).format(n);
}

export function fmtPct(n: number | null | undefined, locale: Locale): string {
  return n === null || n === undefined ? "—" : `${fmtNumber(n, locale, 1)} %`;
}

/** Signed value with a fixed number of decimals: "+0,42", "−0,08", "+12". */
export function fmtSigned(n: number, locale: Locale, digits = 0): string {
  const r = Math.round(n * 10 ** digits) / 10 ** digits;
  const abs = new Intl.NumberFormat(tags[locale], { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(Math.abs(r));
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${abs}`;
}

export function fmtCompact(n: number | null | undefined, locale: Locale): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return new Intl.NumberFormat(tags[locale], { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

export function fmtDate(iso: string | null | undefined, locale: Locale, withTime = true): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return new Intl.DateTimeFormat(tags[locale], {
    dateStyle: "medium",
    ...(withTime ? { timeStyle: "short" } : {}),
  }).format(d);
}

export function fmtRelative(iso: string | null | undefined, locale: Locale): string {
  if (!iso) return "—";
  const diff = (new Date(iso).getTime() - Date.now()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(tags[locale], { numeric: "auto" });
  const abs = Math.abs(diff);
  if (abs < 60) return rtf.format(Math.round(diff), "second");
  if (abs < 3600) return rtf.format(Math.round(diff / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), "hour");
  if (abs < 86400 * 30) return rtf.format(Math.round(diff / 86400), "day");
  return fmtDate(iso, locale, false);
}

export function shortArn(arn: string): string {
  const parts = arn.split(":");
  return parts.length >= 6 ? parts.slice(5).join(":") : arn;
}

export function scoreTone(score: number | null | undefined): "ok" | "warn" | "bad" {
  if (score === null || score === undefined) return "warn";
  if (score >= 90) return "ok";
  if (score >= 60) return "warn";
  return "bad";
}
