import { createContext, useContext } from "react";
import { en } from "./en";
import { fr, type Messages } from "./fr";

export type Locale = "fr" | "en";
export const dictionaries: Record<Locale, Messages> = { fr, en };

type Leaves<T, P extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${K}` : Leaves<T[K], `${P}${K}.`>;
}[keyof T & string];

export type TKey = Leaves<Messages>;
export type TFn = (key: TKey, vars?: Record<string, string | number>) => string;

export function translate(locale: Locale, key: string, vars?: Record<string, string | number>): string {
  let node: unknown = dictionaries[locale];
  for (const part of key.split(".")) {
    node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
  }
  let s = typeof node === "string" ? node : key;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, String(v));
  return s;
}

export interface I18nValue {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: TFn;
}

export const I18nContext = createContext<I18nValue>({
  locale: "fr",
  setLocale: () => undefined,
  t: (k, v) => translate("fr", k, v),
});

export const useI18n = () => useContext(I18nContext);
