import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useI18n, type TKey } from "../../../../i18n";
import { api, type RoomAgent } from "../../../../lib/api";
import { useAuth } from "../../../../lib/auth-context";
import { cn } from "../../../../lib/cn";
import { fmtCompact, fmtRelative } from "../../../../lib/format";
import { hash01 } from "../../../../lib/roomScene";
import { errMsg } from "../../../../lib/toast-context";

const INK = "#0b1020";

/** "m h * * *" → daily, "m h * * 1-5" → weekdays, anything else shown as is. */
function schedule(cron: string | null): { key: TKey; vars: Record<string, string> } {
  if (!cron) return { key: "room.intro.manual", vars: {} };
  const [m, h, dom, mon, dow] = cron.trim().split(/\s+/);
  const at = /^\d+$/.test(m ?? "") && /^\d+$/.test(h ?? "") ? `${h.padStart(2, "0")}:${m.padStart(2, "0")}` : null;
  if (at && dom === "*" && mon === "*" && dow === "*") return { key: "room.intro.daily", vars: { at } };
  if (at && dom === "*" && mon === "*" && dow === "1-5") return { key: "room.intro.weekdays", vars: { at } };
  return { key: "room.intro.cron", vars: { cron } };
}

/** Manga-style speech balloon, tail pointing left toward the character's mouth. */
function Balloon({ children, tilt, burst, id }: { children: ReactNode; tilt: number; burst?: boolean; id?: string }) {
  return (
    <div id={id} className="relative w-fit max-w-full animate-pop px-5 py-3 font-display text-[15px] font-bold leading-snug"
      style={{ "--tilt": `${tilt}deg`, transform: `rotate(${tilt}deg)`, color: INK, background: burst ? "#fde047" : "#fff",
        border: `3px solid ${INK}`, borderRadius: burst ? "18px 6px 22px 8px" : "46% 54% 50% 50% / 55% 45% 55% 45%",
        boxShadow: `4px 4px 0 ${INK}` } as CSSProperties}>
      <svg className="absolute -left-[17px] bottom-3" width="20" height="18" viewBox="0 0 20 18" aria-hidden>
        <path d="M20,2 L1,12 L20,15" fill={burst ? "#fde047" : "#fff"} stroke={INK} strokeWidth="3" strokeLinejoin="round" />
      </svg>
      {children}
    </div>
  );
}

function Dots() {
  return (
    <div className="flex w-fit gap-1.5 rounded-full border-[3px] bg-white px-4 py-2" style={{ borderColor: INK }} aria-hidden>
      {[0, 1, 2].map((i) => <span key={i} className="h-2 w-2 animate-dots rounded-full" style={{ background: INK, animationDelay: `${i * 0.15}s` }} />)}
    </div>
  );
}

function Chip({ children, primary, danger, onClick, disabled, title, delay }: {
  children: ReactNode; primary?: boolean; danger?: boolean; onClick: () => void; disabled?: boolean; title?: string; delay: number;
}) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-disabled={disabled} title={title}
      className={cn("animate-pop rounded-full border-[3px] px-4 py-2 font-display text-sm font-extrabold transition hover:-translate-y-0.5",
        "focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-50",
        primary ? "bg-accent text-white" : danger ? "bg-bad text-white" : "bg-white")}
      style={{ "--tilt": `${(delay % 3) - 1}deg`, borderColor: INK, color: primary || danger ? "#fff" : INK, boxShadow: `3px 3px 0 ${INK}`,
        animationDelay: `${delay * 60}ms` } as CSSProperties}>
      {children}
    </button>
  );
}

type Step = 0 | 1 | 2 | 3 | 4;
type Ask = null | "autopilot" | "fire" | "launched" | { error: string };

/** Close-up: the woken agent introduces itself in comic balloons and offers answers (run, desk, back to sleep…). */
export function ComicStage({ agent, reduced, onClose, onSleep, onDesk }: {
  agent: RoomAgent; reduced: boolean; onClose: () => void; onSleep: () => void; onDesk: () => void;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const ref = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState<Step>(reduced ? 4 : 0);
  const [ask, setAsk] = useState<Ask>(null);
  const [more, setMore] = useState(false);
  const tilt = (i: number) => (hash01(`${agent.id}${i}`) - 0.5) * 4;

  useEffect(() => {
    if (reduced) return;
    const ids = [500, 1300, 2100, 2500].map((ms, i) => window.setTimeout(() => setStep((i + 1) as Step), ms));
    return () => ids.forEach(window.clearTimeout);
  }, [reduced]);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (step < 4 && e.key !== "Tab") setStep(4);
      if (e.key === "Tab" && ref.current) {
        const items = [...ref.current.querySelectorAll<HTMLElement>("button:not([disabled])")];
        if (!items.length) return;
        const [first, last] = [items[0], items[items.length - 1]];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus?.(); };
  }, [onClose, step]);
  useEffect(() => { if (step === 4) ref.current?.querySelector<HTMLElement>("button")?.focus(); }, [step, ask, more]);

  const done = () => { qc.invalidateQueries({ queryKey: ["agents-room"] }); qc.invalidateQueries({ queryKey: ["agents"] }); };
  const fail = (e: unknown) => setAsk({ error: errMsg(e) });
  const run = useMutation({ mutationFn: () => api.agents.run(agent.id), onError: fail,
    onSuccess: () => { done(); setAsk("launched"); window.setTimeout(onClose, 1400); } });
  const fire = useMutation({ mutationFn: () => api.agents.fire(agent.id), onError: fail, onSuccess: () => { done(); onClose(); } });
  const rehire = useMutation({ mutationFn: () => api.agents.rehire(agent.id), onError: fail, onSuccess: () => { done(); onClose(); } });

  const s = agent.state;
  const busy = s === "working" || s === "waiting";
  const fired = !agent.enabled;
  const tags = agent.target_keys;
  const who = tags.length
    ? t("room.intro.tags", { tags: t(tags.length === 1 ? "room.intro.tagsList" : "room.intro.tagsListMany", { list: tags.join(", ") }) })
    : t("room.intro.tagsAll");
  const mode = agent.mode === "autopilot" ? t("room.intro.modeAutopilot", { pct: Math.round(agent.min_confidence * 100) })
    : agent.mode === "propose" ? t("room.intro.modePropose") : t("room.intro.modeObserve");
  const engine = t(agent.engine === "full" ? "room.intro.engineFull" : agent.engine === "neighbour" ? "room.intro.engineNeighbour" : "room.intro.engineRules");
  const sch = schedule(agent.schedule_cron);
  const role = `${who} ${agent.accounts ? t("room.intro.accounts", { n: agent.accounts }) : t("room.intro.accountsAll")}, ${mode}, ${engine}`
    + (agent.skills ? ` ${t("room.intro.skills", { n: agent.skills })}` : "") + `. ${t(sch.key, sch.vars)}`;
  const lastMsg = agent.steps_tail[agent.steps_tail.length - 1]?.message ?? "";
  const greeting = fired ? t("room.stage.helloFired") : s === "error" ? t("room.stage.helloError", { msg: lastMsg.slice(0, 60) })
    : busy ? t("room.stage.helloBusy", { name: agent.name }) : t("room.stage.helloWoken", { name: agent.name });
  const canRun = can("agents:run") && !(agent.mode === "autopilot" && !can("remediation:apply"));
  const launch = () => (agent.mode === "autopilot" ? setAsk("autopilot") : run.mutate());
  const tokens7d = agent.usage_7d.reduce((n, d) => n + d.input + d.output, 0);
  const last = agent.history[0];
  const notes = [
    t(`room.engine.${agent.engine}` as TKey), t(`room.mode.${agent.mode}` as TKey),
    agent.accounts ? t("room.stage.noteAccounts", { n: agent.accounts }) : t("room.cv.all"),
    `${t("room.cv.tokens7d")} : ${fmtCompact(tokens7d, locale)}`, last ? t("room.stage.noteLast", { when: fmtRelative(last.started_at, locale) }) : null,
  ].filter(Boolean) as string[];

  let chips: ReactNode;
  if (ask === "autopilot" || ask === "fire") {
    chips = (
      <>
        {ask === "fire" ? (
          <Chip danger delay={0} onClick={() => fire.mutate()} disabled={fire.isPending}>{t("room.confirm.fireYes")}</Chip>
        ) : (
          <Chip primary delay={0} onClick={() => run.mutate()} disabled={run.isPending}>{t("room.confirm.autopilotYes")}</Chip>
        )}
        <Chip delay={1} onClick={() => setAsk(null)}>{t(ask === "fire" ? "room.confirm.fireNo" : "room.confirm.autopilotNo")}</Chip>
      </>
    );
  } else if (ask !== "launched") {
    const desk = <Chip delay={1} onClick={onDesk}>{t("room.stage.desk")}</Chip>;
    chips = fired ? (
      <>{can("agents:write") && <Chip primary delay={0} onClick={() => rehire.mutate()} disabled={rehire.isPending}>{t("room.stage.rehire")}</Chip>}{desk}</>
    ) : busy ? (
      <><Chip primary delay={0} onClick={onClose}>{t("room.stage.carryOn")}</Chip>{desk}</>
    ) : (
      <>
        <Chip primary delay={0} onClick={launch} disabled={!canRun || run.isPending} title={canRun ? undefined : t("room.applyRequired")}>
          {t(s === "error" ? "room.stage.relaunch" : "room.stage.launch")}
        </Chip>
        {desk}
        <Chip delay={2} onClick={onSleep}>{t("room.stage.sleep")}</Chip>
      </>
    );
  }

  return (
    <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={`stage-${agent.id}`} className="pointer-events-none absolute inset-0">
      <div className="pointer-events-auto absolute left-[43%] top-[8%] flex w-[52%] flex-col items-start gap-3" aria-live="polite">
        {step >= 1 ? <Balloon id={`stage-${agent.id}`} tilt={tilt(1)} burst={s === "sleeping" || s === "error"}>{greeting}</Balloon> : <Dots />}
        {step >= 2 && <Balloon tilt={tilt(2)}>{fired ? t("room.intro.fired") : role}</Balloon>}
        {step === 2 && <Dots />}
        {step >= 3 && !ask && <Balloon tilt={tilt(3)}>{t(busy ? "room.stage.askBusy" : fired ? "room.stage.askFired" : "room.stage.ask")}</Balloon>}
        {ask === "autopilot" && <Balloon tilt={tilt(4)} burst>{t("room.stage.confirmRun", { n: agent.accounts || t("room.cv.all") })}</Balloon>}
        {ask === "fire" && <Balloon tilt={tilt(4)} burst>{t("room.confirm.fireTitle")} {t("room.confirm.fireBody")}</Balloon>}
        {ask === "launched" && <Balloon tilt={tilt(5)} burst>{t("room.stage.launched")}</Balloon>}
        {ask && typeof ask === "object" && <Balloon tilt={tilt(6)} burst>{t("room.stage.oops", { msg: ask.error.slice(0, 120) })}</Balloon>}
        {step >= 4 && (
          <div className="mt-1 flex flex-wrap items-center gap-2.5 pl-6">
            {chips}
            {!ask && !busy && can("agents:write") && (more ? (
              <>
                <Chip delay={3} onClick={() => navigate("/app/agents")}>{t("room.action.configure")}</Chip>
                {!fired && <Chip danger delay={4} onClick={() => setAsk("fire")}>{t("room.action.fire")}</Chip>}
              </>
            ) : (
              <button type="button" onClick={() => setMore(true)} className="font-display text-xs font-bold text-fg-2 underline hover:text-fg">
                {t("room.stage.more")}
              </button>
            ))}
          </div>
        )}
      </div>
      {step >= 2 && (
        <div className="absolute left-[9%] top-[91%] flex w-[34%] flex-wrap gap-2">
          {notes.map((n, i) => (
            <span key={n} className="animate-pop rounded-sm px-2 py-1 font-display text-[11px] font-bold shadow"
              style={{ "--tilt": `${tilt(10 + i) * 1.5}deg`, background: ["#fef08a", "#bae6fd", "#bbf7d0", "#fbcfe8", "#ddd6fe"][i % 5], color: INK,
                animationDelay: `${i * 70}ms` } as CSSProperties}>{n}</span>
          ))}
        </div>
      )}
    </div>
  );
}
