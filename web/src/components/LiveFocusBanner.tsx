import { useState } from "react";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  Pause,
  RotateCcw,
} from "lucide-react";
import type { TaskItem } from "../types";
import { formatMinutes, formatStopwatch } from "../lib/format";

interface LiveFocusBannerProps {
  tasks: TaskItem[];
  nowMs: number;
  busyTaskId: string | null;
  onPause: (id: string, discardSession?: boolean) => void;
  onPauseAll?: (discardSession?: boolean) => void;
  onDone: (id: string) => void;
  onInspect: (id: string) => void;
}

function getTaskTiming(task: TaskItem, nowMs: number) {
  const sessionSec = task.active_since
    ? Math.max(0, Math.floor((nowMs - new Date(task.active_since).getTime()) / 1000))
    : 0;
  const totalElapsedSec = task.actual_minutes * 60 + sessionSec;
  const estimateSec = Math.max(60, task.duration_minutes * 60);
  const progressPct = Math.min(100, Math.round((totalElapsedSec / estimateSec) * 100));
  const overEstimate = totalElapsedSec >= estimateSec;
  return { sessionSec, totalElapsedSec, estimateSec, progressPct, overEstimate };
}

function formatStartedAt(iso: string | null): string {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function LiveFocusBanner({
  tasks,
  nowMs,
  busyTaskId,
  onPause,
  onPauseAll,
  onDone,
  onInspect,
}: LiveFocusBannerProps) {
  const [expanded, setExpanded] = useState(true);

  if (tasks.length === 0) return null;

  const isAllBusy = busyTaskId === "__all__";

  // Single active task view
  if (tasks.length === 1) {
    const task = tasks[0];
    const { totalElapsedSec, progressPct, overEstimate } = getTaskTiming(task, nowMs);
    const busy = busyTaskId === task.id || isAllBusy;

    return (
      <div
        className="relative shrink-0 overflow-hidden rounded-xl border px-4 py-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: overEstimate ? "var(--warn-border)" : "var(--live-border)",
          boxShadow: "var(--shadow-card)",
        }}
      >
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
              <div className="flex flex-wrap items-center gap-2">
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
                {task.active_since && (
                  <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                    since {formatStartedAt(task.active_since)}
                  </span>
                )}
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
                onClick={() => onPause(task.id, false)}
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
              <button
                onClick={() => onPause(task.id, true)}
                disabled={busy}
                title="Stop timer without logging this session"
                className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
                style={{
                  borderColor: overEstimate ? "var(--warn-border)" : "var(--border-default)",
                  color: overEstimate ? "var(--warn)" : "var(--ink-secondary)",
                }}
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Discard
              </button>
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

  // Multiple active tasks panel
  const anyOverEstimate = tasks.some((t) => getTaskTiming(t, nowMs).overEstimate);

  return (
    <div
      className="relative shrink-0 overflow-hidden rounded-xl border"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: anyOverEstimate ? "var(--warn-border)" : "var(--live-border)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      {/* Panel Header */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5"
        style={{
          borderBottom: expanded ? "1px solid var(--border-subtle)" : "none",
        }}
      >
        <button
          onClick={() => setExpanded((prev) => !prev)}
          className="flex items-center gap-2.5 text-left cursor-pointer"
        >
          <span
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border"
            style={{
              backgroundColor: anyOverEstimate ? "var(--warn-soft)" : "var(--live-soft)",
              borderColor: anyOverEstimate ? "var(--warn-border)" : "var(--live-border)",
            }}
          >
            <span
              className="h-2 w-2 rounded-full animate-live-dot"
              style={{ backgroundColor: anyOverEstimate ? "var(--warn)" : "var(--live)" }}
            />
          </span>
          <div>
            <div className="flex items-center gap-2">
              <span
                className="font-mono-tabular text-[11px] font-semibold uppercase tracking-widest"
                style={{ color: anyOverEstimate ? "var(--warn)" : "var(--live)" }}
              >
                {tasks.length} Active Tasks Running
              </span>
              {expanded ? (
                <ChevronUp className="h-3.5 w-3.5" style={{ color: "var(--ink-muted)" }} />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" style={{ color: "var(--ink-muted)" }} />
              )}
            </div>
            {!expanded && (
              <div className="text-xs truncate max-w-md" style={{ color: "var(--ink-secondary)" }}>
                {tasks.map((t) => t.title).join(" · ")}
              </div>
            )}
          </div>
        </button>

        <div className="flex items-center gap-1.5">
          {onPauseAll && anyOverEstimate && (
            <button
              onClick={() => onPauseAll(true)}
              disabled={isAllBusy}
              title="Stop all active timers without logging sessions"
              className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                borderColor: "var(--warn-border)",
                color: "var(--warn)",
              }}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Discard All ({tasks.length})
            </button>
          )}
          {onPauseAll && (
            <button
              onClick={() => onPauseAll(false)}
              disabled={isAllBusy}
              className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                borderColor: "var(--border-default)",
                color: "var(--ink-primary)",
              }}
            >
              <Pause className="h-3.5 w-3.5" />
              Pause All ({tasks.length})
            </button>
          )}
        </div>
      </div>

      {/* Scrollable list of all active tasks */}
      {expanded && (
        <div
          className="max-h-60 divide-y overflow-y-auto"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          {tasks.map((task) => {
            const { totalElapsedSec, overEstimate } = getTaskTiming(task, nowMs);
            const busy = busyTaskId === task.id || isAllBusy;
            return (
              <div
                key={task.id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 transition-colors hover:bg-[var(--bg-hover)]"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      onClick={() => onInspect(task.id)}
                      className="group flex min-w-0 items-center gap-1 text-left text-xs font-semibold hover:underline cursor-pointer"
                    >
                      <span className="truncate">{task.title}</span>
                      <ArrowUpRight className="h-3 w-3 shrink-0 opacity-40 group-hover:opacity-100" />
                    </button>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    {task.project && <span>{task.project}</span>}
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
                    {task.active_since && (
                      <span className="font-mono-tabular text-[10px]">
                        since {formatStartedAt(task.active_since)}
                      </span>
                    )}
                    {overEstimate && (
                      <span
                        className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px] font-medium"
                        style={{
                          backgroundColor: "var(--warn-soft)",
                          color: "var(--warn)",
                        }}
                      >
                        over estimate
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex items-center gap-2.5">
                  <div className="text-right">
                    <div
                      className="font-mono-tabular text-xs font-semibold"
                      style={{ color: overEstimate ? "var(--warn)" : "var(--ink-primary)" }}
                    >
                      {formatStopwatch(totalElapsedSec)}
                    </div>
                    <div className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                      of {formatMinutes(task.duration_minutes)}
                    </div>
                  </div>

                  <div className="flex items-center gap-1">
                    <button
                      onClick={() => onPause(task.id, false)}
                      disabled={busy}
                      title="Pause and log session"
                      className="flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors hover:bg-[var(--bg-elevated)] disabled:opacity-50 cursor-pointer"
                      style={{
                        borderColor: "var(--border-default)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      <Pause className="h-3 w-3" />
                      Pause
                    </button>
                    <button
                      onClick={() => onPause(task.id, true)}
                      disabled={busy}
                      title="Stop timer without logging this session"
                      className="flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors hover:bg-[var(--bg-elevated)] disabled:opacity-50 cursor-pointer"
                      style={{
                        borderColor: overEstimate ? "var(--warn-border)" : "var(--border-default)",
                        color: overEstimate ? "var(--warn)" : "var(--ink-secondary)",
                      }}
                    >
                      <RotateCcw className="h-3 w-3" />
                      Discard
                    </button>
                    <button
                      onClick={() => onDone(task.id)}
                      disabled={busy}
                      title="Mark task done"
                      className="flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-semibold transition-all hover:brightness-110 disabled:opacity-50 cursor-pointer"
                      style={{
                        backgroundColor: "var(--live)",
                        color: "#09140f",
                      }}
                    >
                      <Check className="h-3 w-3 stroke-[2.5]" />
                      Done
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
