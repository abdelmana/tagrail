import { createContext, useContext } from "react";

export type ToastTone = "ok" | "bad" | "info";
export interface ToastAction {
  label: string;
  onClick: () => void;
}
export interface ToastValue {
  push: (message: string, tone?: ToastTone, action?: ToastAction) => void;
}

export const ToastContext = createContext<ToastValue>({ push: () => undefined });
export const useToast = () => useContext(ToastContext);

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
