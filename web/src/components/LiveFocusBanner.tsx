import { Check, Pause, ArrowUpRight } from "lucide-react";
import type { TaskItem } from "../types";
import { formatMinutes, formatStopwatch } from "../lib/format";

interface LiveFocusBannerProps {
  task: TaskItem;
  activeCount?: number;
  nowMs: number;
  busy: boolean;
  onPause: (id: string) => void;
  onPauseAll?: () => void;
  onDone: (id: string) => void;
  onInspect: (id: string) => void;
}

export function LiveFocusBanner({
  task,
  activeCount = 1,
  nowMs,
  busy,
  onPause,
  onPauseAll,
  onDone,
  onInspect,
}: LiveFocusBannerProps) {
  const sessionSec = task.active_since
    ? Math.max(0, Math.floor((nowMs - new Date(task.active_since).getTime()) / 1000))
    : 0;
  const totalElapsedSec = task.actual_minutes * 60 + sessionSec;
  const estimateSec = Math.max(60, task.duration_minutes * 60);
  const progressPct = Math.min(100, Math.round((totalElapsedSec / estimateSec) * 100));
  const overEstimate = totalElapsedSec >= estimateSec;

  return (
    <div
      className="relative overflow-hidden rounded-xl border px-4 py-3"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: overEstimate ? "var(--warn-border)" : "var(--live-border)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      {/* Subtle progress underline */}
      <div
        className="absolute bottom-0 left-0 h-[2.5px] transition-all duration-1000"
        style={{
          width: `${progressPct}%`,
          backgroundColor: overEstimate ? "var(--warn)" : "var(--live)",
        }}
      />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border"
            style={{
              backgroundColor: overEstimate ? "var(--warn-soft)" : "var(--live-soft)",
              borderColor: overEstimate ? "var(--warn-border)" : "var(--live-border)",
            }}
          >
            <span
              className="h-2.5 w-2.5 rounded-full animate-live-dot"
              style={{ backgroundColor: overEstimate ? "var(--warn)" : "var(--live)" }}
            />
          </div>

          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span
                className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
                style={{ color: overEstimate ? "var(--warn)" : "var(--live)" }}
              >
                Active Focus Session
              </span>
              {task.project && (
                <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                  · {task.project}
                </span>
              )}
              <span
                className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                style={{
                  backgroundColor:
                    task.resolved_track === "primary" ? "var(--primary-soft)" : "var(--secondary-soft)",
                  color:
                    task.resolved_track === "primary" ? "var(--primary)" : "var(--secondary)",
                }}
              >
                {task.resolved_track}
              </span>
            </div>
            <button
              onClick={() => onInspect(task.id)}
              className="group mt-0.5 flex items-center gap-1 text-left text-sm font-semibold hover:underline cursor-pointer"
            >
              <span className="truncate">{task.title}</span>
              <ArrowUpRight className="h-3.5 w-3.5 shrink-0 opacity-40 group-hover:opacity-100" />
            </button>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="text-right">
            <div
              className="font-mono-tabular text-lg font-semibold leading-none tracking-tight"
              style={{ color: overEstimate ? "var(--warn)" : "var(--ink-primary)" }}
            >
              {formatStopwatch(totalElapsedSec)}
            </div>
            <div className="mt-1 font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
              of {formatMinutes(task.duration_minutes)} est ({progressPct}%)
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              onClick={() => onPause(task.id)}
              disabled={busy}
              className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                borderColor: "var(--border-default)",
                color: "var(--ink-primary)",
              }}
            >
              <Pause className="h-3.5 w-3.5" />
              Pause
            </button>
            {onPauseAll && activeCount > 1 && (
              <button
                onClick={onPauseAll}
                disabled={busy}
                className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
                style={{
                  borderColor: "var(--warn-border)",
                  color: "var(--warn)",
                }}
              >
                <Pause className="h-3.5 w-3.5" />
                Pause All ({activeCount})
              </button>
            )}
            <button
              onClick={() => onDone(task.id)}
              disabled={busy}
              className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-50 cursor-pointer"
              style={{
                backgroundColor: "var(--live)",
                color: "#09140f",
              }}
            >
              <Check className="h-3.5 w-3.5 stroke-[2.5]" />
              Complete
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
