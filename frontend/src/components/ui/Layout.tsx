import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import { Button, type ButtonProps } from "./Button";
import { Modal } from "./Modal";

export function PageHeader({
  title,
  subtitle,
  icon,
  actions,
  children,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="mb-6 animate-fade-up">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex items-center gap-3">
          {icon && (
            <div className="ring-gradient rounded-xl bg-panel-2/70 p-2.5 text-accent [&>svg]:h-5 [&>svg]:w-5">{icon}</div>
          )}
          <div>
            <h1 className="font-display text-2xl font-semibold tracking-tight">{title}</h1>
            {subtitle && <p className="mt-0.5 text-sm text-fg-3">{subtitle}</p>}
          </div>
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </div>
  );
}

export function Pagination({
  offset,
  limit,
  total,
  onChange,
}: {
  offset: number;
  limit: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  const { t } = useI18n();
  if (total <= limit) return null;
  const from = offset + 1;
  const to = Math.min(total, offset + limit);
  return (
    <div className="flex items-center justify-between border-t border-line px-4 py-2.5 text-xs text-fg-3">
      <span>{t("common.range", { from, to, total })}</span>
      <div className="flex gap-1">
        <Button size="xs" variant="ghost" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))} icon={<ChevronLeft className="h-3.5 w-3.5" />} aria-label={t("common.previous")} />
        <Button size="xs" variant="ghost" disabled={to >= total} onClick={() => onChange(offset + limit)} icon={<ChevronRight className="h-3.5 w-3.5" />} aria-label={t("common.next")} />
      </div>
    </div>
  );
}

export function ConfirmButton({
  onConfirm,
  title,
  message,
  confirmLabel,
  ...button
}: ButtonProps & { onConfirm: () => Promise<unknown> | void; title: ReactNode; message: ReactNode; confirmLabel?: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      await onConfirm();
      setOpen(false);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button {...button} onClick={() => setOpen(true)} />
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={title}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button variant={button.variant === "danger" ? "danger" : "primary"} loading={busy} onClick={run}>
              {confirmLabel ?? t("common.confirm")}
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg-2">{message}</p>
      </Modal>
    </>
  );
}

export function Th({ children, className }: { children?: ReactNode; className?: string }) {
  return <th className={`label whitespace-nowrap px-4 py-2.5 text-left ${className ?? ""}`}>{children}</th>;
}
