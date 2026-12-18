import { Moon, Orbit } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { cn } from "../../lib/cn";
import { isActive, useRoom, workProgress } from "../../lib/room";

/** Top-bar pill: how many agents work right now, a pop-over listing them and a door to the room (shortcut g a). */
export function AgentDock() {
  const { t } = useI18n();
  const room = useRoom();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  if (!room.data?.agents.length) return null;
  const working = room.data.agents.filter(isActive);
  return (
    <div className="relative" ref={box}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-keyshortcuts="g a"
        title={`${t("dock.open")} (g a)`}
        className={cn("flex h-8 items-center gap-2 rounded-lg border px-2.5 text-xs transition",
          working.length ? "border-accent/30 bg-accent/10 text-accent hover:border-accent/60" : "border-line text-fg-2 hover:border-line-strong hover:text-fg")}>
        {working.length ? (
          <span className="relative flex h-2.5 w-2.5">
            <span className="absolute inline-flex h-full w-full rounded-full bg-accent opacity-60 motion-safe:animate-ping" />
            <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-accent" />
          </span>
        ) : <Moon className="h-3.5 w-3.5" />}
        <span className="hidden md:inline">{working.length ? t("dock.working", { n: working.length }) : t("dock.idle")}</span>
      </button>
      {open && (
        <div className="absolute right-0 top-10 z-40 w-72 rounded-xl border border-line bg-panel p-2 shadow-2xl animate-fade-up">
          <div className="px-2 py-1.5 text-2xs font-semibold uppercase tracking-wide text-fg-3">{t("dock.title")}</div>
          {working.length ? working.map((a) => {
            const p = workProgress(a);
            return (
              <Link key={a.id} to={`/app/agents/room?agent=${a.id}&tab=live`} onClick={() => setOpen(false)}
                className="flex items-center gap-2 rounded-lg px-2 py-2 text-sm hover:bg-panel-2">
                <span className="h-2 w-2 shrink-0 rounded-full bg-accent motion-safe:animate-pulse" />
                <span className="min-w-0 flex-1 truncate">{a.name}</span>
                <span className="text-2xs text-fg-3">{a.activity ? t(`room.activity.${a.activity}` as TKey) : t("room.state.waiting")}</span>
                {p && <span className="font-mono text-2xs text-accent">{Math.floor((100 * p.value) / p.max)}%</span>}
              </Link>
            );
          }) : <p className="px-2 py-3 text-sm text-fg-3">{t("dock.none")}</p>}
          <Link to="/app/agents/room" onClick={() => setOpen(false)}
            className="mt-1 flex items-center justify-center gap-2 rounded-lg border border-line px-2 py-2 text-xs font-medium text-fg-2 hover:border-accent/50 hover:text-fg">
            <Orbit className="h-3.5 w-3.5" /> {t("dock.open")}
          </Link>
        </div>
      )}
    </div>
  );
}
