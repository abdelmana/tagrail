import { useMemo, useState, type ReactNode } from "react";
import { I18nContext, translate, type Locale } from "./index";

function initialLocale(): Locale {
  const saved = localStorage.getItem("tw.locale");
  if (saved === "fr" || saved === "en") return saved;
  return navigator.language.toLowerCase().startsWith("fr") ? "fr" : "en";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(initialLocale);
  const value = useMemo(
    () => ({
      locale,
      setLocale: (l: Locale) => {
        localStorage.setItem("tw.locale", l);
        document.documentElement.lang = l;
        setLocaleState(l);
      },
      t: (key: string, vars?: Record<string, string | number>) => translate(locale, key, vars),
    }),
    [locale],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
