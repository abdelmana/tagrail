import {
  ArrowRight, Bot, Building2, CheckCircle2, Eye, Fingerprint, GitBranch, History, Languages, Lock, Moon, Radar, ScrollText,
  ShieldCheck, Sparkles, Sun, Users, Wand2, Zap,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Logo } from "../components/shell/Logo";
import { Badge, PulseDot } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { ScoreRing } from "../components/ui/Charts";
import { useI18n, type TKey } from "../i18n";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtNumber, fmtPct } from "../lib/format";
import { useTheme } from "../lib/theme";

function Section({ id, eyebrow, title, subtitle, children }: { id?: string; eyebrow: string; title: string; subtitle?: string; children: ReactNode }) {
  return (
    <section id={id} className="relative mx-auto max-w-6xl px-6 py-24">
      <div className="mx-auto max-w-2xl text-center">
        <div className="label text-accent">{eyebrow}</div>
        <h2 className="mt-3 font-display text-3xl font-semibold tracking-tight sm:text-4xl">{title}</h2>
        {subtitle && <p className="mt-4 text-base text-fg-2">{subtitle}</p>}
      </div>
      <div className="mt-14">{children}</div>
    </section>
  );
}

function ConsoleFrame({ badge, children }: { badge: ReactNode; children: ReactNode }) {
  return (
    <div className="ring-gradient relative rounded-3xl bg-panel/80 p-5 shadow-2xl backdrop-blur-xl animate-float">
      <div className="flex items-center justify-between">
        <div className="flex gap-1.5">
          <span className="h-2.5 w-2.5 rounded-full bg-bad/70" />
          <span className="h-2.5 w-2.5 rounded-full bg-warn/70" />
          <span className="h-2.5 w-2.5 rounded-full bg-ok/70" />
        </div>
        {badge}
      </div>
      {children}
    </div>
  );
}

/** Real figures for signed-in users; a figure-free product illustration for visitors. */
function HeroConsole() {
  const { t, locale } = useI18n();
  const { user, can } = useAuth();
  const live = !!user && can("reports:read");
  const ov = useQuery({ queryKey: ["overview"], queryFn: () => api.reports.overview(), enabled: live });
  const regs = useQuery({ queryKey: ["regressions", 7], queryFn: () => api.reports.regressions(7), enabled: live });

  if (live && ov.data) {
    const accounts = ov.data.by_account.slice(0, 3);
    return (
      <ConsoleFrame badge={<Badge tone="accent" dot>{t("landing.live")}</Badge>}>
        <div className="mt-5 grid grid-cols-[auto,1fr] items-center gap-6">
          <ScoreRing value={ov.data.kpis.compliance_rate} size={132} stroke={10} label={t("landing.score")} />
          <div className="space-y-3">
            {accounts.map((a) => (
              <div key={a.account_id}>
                <div className="flex justify-between text-xs"><span className="font-mono text-fg-2">{a.name}</span><span className="text-fg-3">{fmtPct(a.rate, locale)}</span></div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-panel-2">
                  <div className={cn("h-full rounded-full", (a.rate ?? 0) >= 90 ? "bg-ok" : (a.rate ?? 0) >= 60 ? "bg-warn" : "bg-bad")} style={{ width: `${a.rate ?? 0}%` }} />
                </div>
              </div>
            ))}
            <div className="text-2xs text-fg-3">{t("landing.liveResources", { n: fmtNumber(ov.data.kpis.total, locale) })}</div>
          </div>
        </div>
        <div className="mt-5 space-y-2">
          {(regs.data ?? []).slice(0, 3).map((e) => (
            <div key={e.id} className="flex items-center gap-3 rounded-xl border border-line bg-panel-2/60 px-3 py-2.5 text-xs">
              <PulseDot tone="bad" />
              <span className="flex-1 truncate text-fg-2">{e.resource?.name || e.resource?.arn}</span>
              <span className="hidden truncate font-mono text-2xs text-fg-3 sm:inline">{e.actor ?? "—"}</span>
            </div>
          ))}
          {regs.data && regs.data.length === 0 && <div className="rounded-xl border border-line bg-panel-2/60 px-3 py-2.5 text-xs text-fg-3">{t("command.noRegressions")}</div>}
        </div>
      </ConsoleFrame>
    );
  }

  const steps: { icon: ReactNode; title: TKey; text: TKey }[] = [
    { icon: <ShieldCheck />, title: "landing.step1Title", text: "landing.step1Text" },
    { icon: <Radar />, title: "landing.step3Title", text: "landing.step3Text" },
    { icon: <Fingerprint />, title: "landing.f3Title", text: "landing.pipeExplain" },
    { icon: <Wand2 />, title: "landing.step4Title", text: "landing.step4Text" },
  ];
  return (
    <ConsoleFrame badge={<Badge tone="violet"><Bot className="h-3 w-3" /> {t("landing.pipeline")}</Badge>}>
      <ol className="relative mt-5 space-y-3">
        <span className="absolute bottom-6 left-[19px] top-6 w-px bg-gradient-to-b from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]" />
        {steps.map((s, i) => (
          <li key={s.title} className="relative flex items-center gap-4 rounded-xl border border-line bg-panel-2/60 px-3 py-3 animate-fade-up" style={{ animationDelay: `${0.2 + i * 0.2}s` }}>
            <span className="relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-panel text-accent ring-1 ring-accent/40 [&>svg]:h-4 [&>svg]:w-4">{s.icon}</span>
            <div className="min-w-0">
              <div className="text-sm font-medium">{t(s.title)}</div>
              <div className="truncate text-xs text-fg-3">{t(s.text)}</div>
            </div>
          </li>
        ))}
      </ol>
    </ConsoleFrame>
  );
}

export default function LandingPage() {
  const { t, locale, setLocale } = useI18n();
  const { user } = useAuth();
  const [theme, toggleTheme] = useTheme();
  const cta = user ? "/app" : "/login";

  const features: { icon: ReactNode; title: TKey; text: TKey }[] = [
    { icon: <ShieldCheck />, title: "landing.f1Title", text: "landing.f1Text" },
    { icon: <Radar />, title: "landing.f2Title", text: "landing.f2Text" },
    { icon: <Fingerprint />, title: "landing.f3Title", text: "landing.f3Text" },
    { icon: <Wand2 />, title: "landing.f4Title", text: "landing.f4Text" },
    { icon: <Bot />, title: "landing.f5Title", text: "landing.f5Text" },
    { icon: <Sparkles />, title: "landing.f6Title", text: "landing.f6Text" },
  ];
  const steps: { title: TKey; text: TKey }[] = [
    { title: "landing.step1Title", text: "landing.step1Text" },
    { title: "landing.step2Title", text: "landing.step2Text" },
    { title: "landing.step3Title", text: "landing.step3Text" },
    { title: "landing.step4Title", text: "landing.step4Text" },
  ];
  const modes: { icon: ReactNode; title: TKey; text: TKey; tone: string }[] = [
    { icon: <Eye />, title: "landing.modeObserve", text: "landing.modeObserveText", tone: "text-info" },
    { icon: <Users />, title: "landing.modePropose", text: "landing.modeProposeText", tone: "text-accent" },
    { icon: <Zap />, title: "landing.modeAutopilot", text: "landing.modeAutopilotText", tone: "text-accent-2" },
  ];
  const security: { icon: ReactNode; text: TKey }[] = [
    { icon: <Lock />, text: "landing.sec1" },
    { icon: <Users />, text: "landing.sec2" },
    { icon: <ScrollText />, text: "landing.sec3" },
    { icon: <History />, text: "landing.sec4" },
    { icon: <GitBranch />, text: "landing.sec5" },
    { icon: <ShieldCheck />, text: "landing.sec6" },
  ];

  return (
    <div className="relative min-h-screen overflow-x-hidden">
      <div className="aurora pointer-events-none absolute inset-0" />
      <div className="grid-bg pointer-events-none absolute inset-x-0 top-0 h-[900px]" />

      <header className="sticky top-0 z-30 border-b border-line bg-bg/60 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-6">
          <Logo />
          <nav className="hidden gap-6 text-sm text-fg-2 md:flex">
            <a href="#features" className="hover:text-fg">{t("landing.navFeatures")}</a>
            <a href="#how" className="hover:text-fg">{t("landing.navHow")}</a>
            <a href="#autonomy" className="hover:text-fg">{t("landing.navAutonomy")}</a>
            <a href="#security" className="hover:text-fg">{t("landing.navSecurity")}</a>
          </nav>
          <div className="ml-auto flex items-center gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => setLocale(locale === "fr" ? "en" : "fr")} icon={<Languages className="h-4 w-4" />}>
              {locale.toUpperCase()}
            </Button>
            <Button size="sm" variant="ghost" onClick={toggleTheme} aria-label={t("shell.theme")} icon={theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />} />
            <Link to={cta}>
              <Button size="sm" variant="primary">{user ? t("landing.openConsole") : t("landing.signIn")}</Button>
            </Link>
          </div>
        </div>
      </header>

      <section className="relative mx-auto grid max-w-6xl items-center gap-14 px-6 pb-20 pt-16 lg:grid-cols-[1.1fr,1fr] lg:pt-24">
        <div className="animate-fade-up">
          <Badge tone="violet" className="mb-6"><Sparkles className="h-3 w-3" /> {t("landing.badge")}</Badge>
          <h1 className="font-display text-4xl font-semibold leading-[1.05] tracking-tight sm:text-6xl">
            {t("landing.heroA")} <span className="text-gradient">{t("landing.heroB")}</span>
          </h1>
          <p className="mt-6 max-w-xl text-lg text-fg-2">{t("landing.heroText")}</p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link to={cta}>
              <Button size="lg" variant="primary" icon={<ArrowRight className="h-4 w-4" />}>{t("landing.ctaPrimary")}</Button>
            </Link>
            <a href="#how">
              <Button size="lg" variant="secondary">{t("landing.ctaSecondary")}</Button>
            </a>
          </div>
          <ul className="mt-8 grid gap-2 text-sm text-fg-2 sm:grid-cols-2">
            {(["landing.check1", "landing.check2", "landing.check3", "landing.check4"] as TKey[]).map((k) => (
              <li key={k} className="flex items-center gap-2"><CheckCircle2 className="h-4 w-4 text-ok" /> {t(k)}</li>
            ))}
          </ul>
        </div>
        <HeroConsole />
      </section>

      <section className="relative border-y border-line bg-panel/30">
        <div className="mx-auto grid max-w-6xl grid-cols-2 gap-6 px-6 py-10 text-center md:grid-cols-4">
          {([
            [<Building2 key="a" />, "landing.stat1"],
            [<ShieldCheck key="b" />, "landing.stat2"],
            [<Sparkles key="c" />, "landing.stat3"],
            [<History key="d" />, "landing.stat4"],
          ] as [ReactNode, TKey][]).map(([icon, k]) => (
            <div key={k} className="flex flex-col items-center gap-2">
              <div className="text-accent [&>svg]:h-6 [&>svg]:w-6">{icon}</div>
              <div className="text-sm text-fg-2">{t(k)}</div>
            </div>
          ))}
        </div>
      </section>

      <Section id="features" eyebrow={t("landing.featuresEyebrow")} title={t("landing.featuresTitle")} subtitle={t("landing.featuresText")}>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {features.map((f) => (
            <div key={f.title} className="glass group rounded-2xl p-6 transition hover:-translate-y-1 hover:border-accent/40 hover:shadow-glow">
              <div className="mb-4 inline-flex rounded-xl bg-gradient-to-br from-accent/20 to-accent-2/20 p-2.5 text-accent [&>svg]:h-5 [&>svg]:w-5">{f.icon}</div>
              <h3 className="font-display text-lg font-semibold">{t(f.title)}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-2">{t(f.text)}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section id="how" eyebrow={t("landing.howEyebrow")} title={t("landing.howTitle")}>
        <ol className="relative grid gap-6 md:grid-cols-4">
          <div className="absolute left-0 right-0 top-6 hidden h-px bg-gradient-to-r from-transparent via-accent/50 to-transparent md:block" />
          {steps.map((s, i) => (
            <li key={s.title} className="relative text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-accent/40 bg-panel font-display text-lg font-semibold text-accent shadow-glow">{i + 1}</div>
              <h3 className="mt-4 font-display font-semibold">{t(s.title)}</h3>
              <p className="mt-2 text-sm text-fg-2">{t(s.text)}</p>
            </li>
          ))}
        </ol>
      </Section>

      <Section id="autonomy" eyebrow={t("landing.autonomyEyebrow")} title={t("landing.autonomyTitle")} subtitle={t("landing.autonomyText")}>
        <div className="grid gap-4 md:grid-cols-3">
          {modes.map((m, i) => (
            <div key={m.title} className={cn("glass rounded-2xl p-6", i === 2 && "ring-gradient")}>
              <div className={cn("mb-3 [&>svg]:h-6 [&>svg]:w-6", m.tone)}>{m.icon}</div>
              <h3 className="font-display text-lg font-semibold">{t(m.title)}</h3>
              <p className="mt-2 text-sm text-fg-2">{t(m.text)}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section id="security" eyebrow={t("landing.securityEyebrow")} title={t("landing.securityTitle")}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {security.map((s) => (
            <div key={s.text} className="flex items-start gap-3 rounded-xl border border-line bg-panel/50 p-4">
              <span className="text-ok [&>svg]:h-5 [&>svg]:w-5">{s.icon}</span>
              <span className="text-sm text-fg-2">{t(s.text)}</span>
            </div>
          ))}
        </div>
      </Section>

      <section className="relative mx-auto max-w-5xl px-6 pb-24">
        <div className="ring-gradient relative overflow-hidden rounded-3xl bg-panel/80 px-8 py-14 text-center">
          <div className="aurora absolute inset-0 opacity-80" />
          <h2 className="relative font-display text-3xl font-semibold tracking-tight sm:text-4xl">{t("landing.finalTitle")}</h2>
          <p className="relative mx-auto mt-4 max-w-xl text-fg-2">{t("landing.finalText")}</p>
          <Link to={cta} className="relative mt-8 inline-block">
            <Button size="lg" variant="primary" icon={<ArrowRight className="h-4 w-4" />}>{t("landing.ctaPrimary")}</Button>
          </Link>
        </div>
      </section>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-8 text-xs text-fg-3">
          <Logo className="opacity-80" />
          <span>{t("landing.footer")}</span>
        </div>
      </footer>
    </div>
  );
}
