import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { cn } from "../../lib/cn";

const GAP = 6;
const MARGIN = 8;

/** Floating panel anchored to an element: portal, flips above when short of room, closes on outside click / Esc. */
export function Popover({ anchor, open, onClose, children, width = 288, align = "start", className, label }: {
  anchor: RefObject<HTMLElement | null>; open: boolean; onClose: () => void; children: ReactNode;
  width?: number; align?: "start" | "end"; className?: string; label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (!open) return;
    // Positioned through the DOM (no state): it follows scroll and resize without re-rendering the content.
    const place = () => {
      const a = anchor.current?.getBoundingClientRect();
      const el = ref.current;
      if (!a || !el) return;
      const w = Math.min(width, window.innerWidth - 2 * MARGIN);
      let left = align === "end" ? a.right - w : a.left;
      left = Math.max(MARGIN, Math.min(left, window.innerWidth - w - MARGIN));
      const h = el.offsetHeight;
      const below = a.bottom + GAP;
      const top = below + h > window.innerHeight - MARGIN && a.top - GAP - h > MARGIN ? a.top - GAP - h : below;
      el.style.width = `${w}px`;
      el.style.left = `${left}px`;
      el.style.top = `${top}px`;
      el.style.visibility = "visible";
    };
    place();
    const ro = new ResizeObserver(place);
    if (ref.current) ro.observe(ref.current);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, anchor, width, align]);

  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!ref.current?.contains(t) && !anchor.current?.contains(t)) onClose();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
        anchor.current?.focus();
      }
    };
    document.addEventListener("pointerdown", down, true);
    document.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("pointerdown", down, true);
      document.removeEventListener("keydown", key, true);
    };
  }, [open, onClose, anchor]);

  if (!open) return null;
  return createPortal(
    <div ref={ref} role="dialog" aria-label={label} style={{ position: "fixed", visibility: "hidden" }}
      className={cn("z-[60] overflow-hidden rounded-xl border border-line-strong bg-panel shadow-xl ring-1 ring-accent/15 animate-fade-up", className)}>
      {children}
    </div>,
    document.body,
  );
}
