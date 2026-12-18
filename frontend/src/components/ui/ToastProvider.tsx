import { CheckCircle2, Info, XCircle } from "lucide-react";
import { useCallback, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { cn } from "../../lib/cn";
import { ToastContext, type ToastAction, type ToastTone } from "../../lib/toast-context";

interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
  action?: ToastAction;
}

let seq = 0;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((message: string, tone: ToastTone = "ok", action?: ToastAction) => {
    const id = ++seq;
    setItems((xs) => [...xs.slice(-3), { id, message, tone, action }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), action ? 10_000 : tone === "bad" ? 7000 : 4000);
  }, []);
  const value = useMemo(() => ({ push }), [push]);
  const icon = { ok: <CheckCircle2 className="h-4 w-4 text-ok" />, bad: <XCircle className="h-4 w-4 text-bad" />, info: <Info className="h-4 w-4 text-info" /> };
  return (
    <ToastContext.Provider value={value}>
      {children}
      {createPortal(
        <div className="pointer-events-none fixed bottom-5 right-5 z-[60] flex w-[min(380px,calc(100vw-2.5rem))] flex-col gap-2">
          {items.map((t) => (
            <div
              key={t.id}
              role="status"
              className={cn(
                "glass pointer-events-auto flex items-start gap-3 rounded-xl px-4 py-3 text-sm shadow-2xl animate-fade-up",
                t.tone === "bad" && "border-bad/40",
              )}
            >
              {icon[t.tone]}
              <span className="flex-1 text-fg-2">{t.message}</span>
              {t.action && (
                <button
                  type="button"
                  className="shrink-0 rounded-md px-2 py-0.5 text-xs font-semibold text-accent hover:bg-accent/10"
                  onClick={() => {
                    t.action?.onClick();
                    setItems((xs) => xs.filter((x) => x.id !== t.id));
                  }}
                >
                  {t.action.label}
                </button>
              )}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </ToastContext.Provider>
  );
}
