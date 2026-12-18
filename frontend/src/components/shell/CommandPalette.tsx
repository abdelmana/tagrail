import { useQuery } from "@tanstack/react-query";
import { CornerDownLeft, Radar, Search, Sparkles } from "lucide-react";
import { useDeferredValue, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useI18n } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { NAV } from "./nav";

interface Item {
  id: string;
  label: ReactNode;
  hint?: ReactNode;
  icon: ReactNode;
  run: () => void;
}

export function CommandPalette({ open, onClose, onScan, onCopilot }: { open: boolean; onClose: () => void; onScan: () => void; onCopilot: () => void }) {
  if (!open) return null;
  return createPortal(<PaletteBody onClose={onClose} onScan={onScan} onCopilot={onCopilot} />, document.body);
}

function PaletteBody({ onClose, onScan, onCopilot }: { onClose: () => void; onScan: () => void; onCopilot: () => void }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const { ask } = useAi();
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState(0);
  const deferred = useDeferredValue(q.trim());
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const resources = useQuery({
    queryKey: ["palette", deferred],
    queryFn: () => api.inventory.list({ search: deferred, limit: 6, sort: "score" }),
    enabled: deferred.length >= 2 && can("inventory:read"),
  });

  const items = useMemo<Item[]>(() => {
    const go = (to: string) => () => {
      navigate(to);
      onClose();
    };
    const pages: Item[] = NAV.flatMap((s) => s.items)
      .filter((i) => can(i.permission))
      .map((i) => ({ id: i.to, label: t(i.label), icon: <i.icon className="h-4 w-4" />, run: go(i.to) }));
    const actions: Item[] = [];
    if (can("inventory:scan")) actions.push({ id: "scan", label: t("palette.scan"), icon: <Radar className="h-4 w-4" />, run: () => { onScan(); onClose(); } });
    if (can("assistant:use")) actions.push({ id: "copilot", label: t("palette.copilot"), icon: <Sparkles className="h-4 w-4" />, run: () => { onCopilot(); onClose(); } });
    const needle = q.trim().toLowerCase();
    const local = [...actions, ...pages].filter((i) => !needle || String(i.label).toLowerCase().includes(needle));
    if (needle.length >= 3 && can("assistant:use")) {
      local.unshift({ id: "ask", label: t("palette.ask", { q: q.trim() }), icon: <Sparkles className="h-4 w-4 text-accent-2" />, run: () => { ask(q.trim()); onClose(); } });
    }
    const res: Item[] = (resources.data?.items ?? []).map((r) => ({
      id: r.id,
      label: r.name || r.resource_id,
      hint: `${r.resource_type} · ${r.region} · ${r.score}%`,
      icon: <Search className="h-4 w-4" />,
      run: go(`/app/inventory?resource=${r.id}`),
    }));
    return [...local, ...res];
  }, [q, resources.data, can, t, navigate, onClose, onScan, onCopilot, ask]);

  const active = Math.min(cursor, Math.max(0, items.length - 1));

  return (
    <div className="fixed inset-0 z-[55] flex items-start justify-center p-4 pt-[12vh]">
      <div className="fixed inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className="ring-gradient relative w-full max-w-xl overflow-hidden rounded-2xl bg-panel shadow-2xl animate-fade-up">
        <div className="flex items-center gap-3 border-b border-line px-4">
          <Search className="h-4 w-4 text-fg-3" />
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setCursor(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => Math.min(items.length - 1, c + 1)); }
              if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(0, c - 1)); }
              if (e.key === "Enter") items[active]?.run();
            }}
            placeholder={t("palette.placeholder")}
            className="h-14 flex-1 bg-transparent text-base outline-none placeholder:text-fg-3"
          />
          <span className="kbd">Esc</span>
        </div>
        <ul className="max-h-[50vh] overflow-y-auto p-2">
          {items.length === 0 && <li className="px-3 py-6 text-center text-sm text-fg-3">{t("palette.empty")}</li>}
          {items.map((i, idx) => (
            <li key={i.id}>
              <button
                type="button"
                onMouseEnter={() => setCursor(idx)}
                onClick={i.run}
                className={cn("flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm", idx === active ? "bg-accent/10 text-fg" : "text-fg-2")}
              >
                <span className={idx === active ? "text-accent" : "text-fg-3"}>{i.icon}</span>
                <span className="flex-1 truncate">{i.label}</span>
                {i.hint && <span className="truncate text-xs text-fg-3">{i.hint}</span>}
                {idx === active && <CornerDownLeft className="h-3.5 w-3.5 text-fg-3" />}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
