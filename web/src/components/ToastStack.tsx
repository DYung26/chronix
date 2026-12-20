import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import type { ToastMessage } from "../types";

export function ToastStack({
  toasts,
  onDismiss,
}: {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}) {
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      aria-atomic="false"
      className="pointer-events-none fixed bottom-5 right-5 z-[70] flex w-full max-w-sm flex-col gap-2"
    >
      {toasts.map((t) => {
        const Icon =
          t.kind === "success"
            ? CheckCircle2
            : t.kind === "error"
            ? XCircle
            : t.kind === "warning"
            ? AlertTriangle
            : Info;
        const accent =
          t.kind === "success"
            ? "var(--live)"
            : t.kind === "error"
            ? "var(--danger)"
            : t.kind === "warning"
            ? "var(--warn)"
            : "var(--primary)";

        return (
          <div
            key={t.id}
            className="pointer-events-auto animate-modal-in flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs"
            style={{
              backgroundColor: "var(--bg-elevated)",
              borderColor: "var(--border-default)",
              boxShadow: "var(--shadow-modal)",
            }}
          >
            <Icon className="mt-0.5 h-4 w-4 shrink-0" style={{ color: accent }} />
            <div className="min-w-0 flex-1">
              <div className="font-medium" style={{ color: "var(--ink-primary)" }}>
                {t.title}
              </div>
              {t.detail && (
                <p className="mt-0.5 leading-relaxed" style={{ color: "var(--ink-secondary)" }}>
                  {t.detail}
                </p>
              )}
              {t.actionLabel && t.onAction && (
                <button
                  onClick={() => {
                    t.onAction?.();
                    onDismiss(t.id);
                  }}
                  className="mt-1.5 font-medium underline underline-offset-2 cursor-pointer"
                  style={{ color: accent }}
                >
                  {t.actionLabel}
                </button>
              )}
            </div>
            <button
              onClick={() => onDismiss(t.id)}
              className="rounded p-0.5 opacity-60 hover:opacity-100 cursor-pointer"
              aria-label="Dismiss notification"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
