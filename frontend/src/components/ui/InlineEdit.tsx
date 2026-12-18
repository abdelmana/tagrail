import { Check, Pencil, X } from "lucide-react";
import { useState, type KeyboardEvent } from "react";
import { cn } from "../../lib/cn";

/** Click-to-edit text. Enter (Ctrl+Enter when multiline) saves, Escape cancels. */
export function InlineEdit({
  value,
  onSave,
  placeholder,
  multiline,
  disabled,
  className,
  inputClassName,
  ariaLabel,
}: {
  value: string;
  onSave: (v: string) => Promise<unknown> | void;
  placeholder?: string;
  multiline?: boolean;
  disabled?: boolean;
  className?: string;
  inputClassName?: string;
  ariaLabel?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);

  const start = () => {
    if (disabled) return;
    setDraft(value);
    setEditing(true);
  };
  const save = async () => {
    if (draft === value) return setEditing(false);
    setBusy(true);
    try {
      await onSave(draft.trim());
      setEditing(false);
    } catch {
      // keep the editor open so the user can fix the value (caller reports the error)
    } finally {
      setBusy(false);
    }
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape") setEditing(false);
    if (e.key === "Enter" && (!multiline || e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void save();
    }
  };

  if (!editing) {
    return (
      <button
        type="button"
        onClick={start}
        disabled={disabled}
        aria-label={ariaLabel}
        className={cn(
          "group inline-flex max-w-full items-start gap-2 rounded-md text-left",
          !disabled && "hover:bg-panel-2 -mx-1.5 px-1.5",
          !value && "text-fg-3 italic",
          className,
        )}
      >
        <span className={cn("min-w-0", multiline ? "whitespace-pre-wrap" : "truncate")}>{value || placeholder}</span>
        {!disabled && <Pencil className="mt-1 h-3.5 w-3.5 shrink-0 text-fg-3 opacity-0 transition group-hover:opacity-100" />}
      </button>
    );
  }
  return (
    <div className={cn("flex items-start gap-1.5", className)}>
      {multiline ? (
        <textarea autoFocus aria-label={ariaLabel} className={cn("field h-auto min-h-[72px] py-2", inputClassName)} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey} />
      ) : (
        <input autoFocus aria-label={ariaLabel} className={cn("field", inputClassName)} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey} />
      )}
      <button type="button" disabled={busy} onClick={() => void save()} className="rounded-md p-2 text-ok hover:bg-ok/10" aria-label="save">
        <Check className="h-4 w-4" />
      </button>
      <button type="button" onClick={() => setEditing(false)} className="rounded-md p-2 text-fg-2 hover:bg-panel-2" aria-label="cancel">
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
