import { useEffect, useState } from "react";
import { AlertTriangle, CalendarRange, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import type { ScheduleResponse, ScheduledTaskSegment } from "../types";
import { formatMinutes, formatShortDate, formatTimeHM } from "../lib/format";

interface HorizonViewProps {
  refreshKey: number;
  onSelectTask: (id: string) => void;
}

const DAY_PRESETS = [3, 5, 7, 14];

export function HorizonView({ refreshKey, onSelectTask }: HorizonViewProps) {
  const [days, setDays] = useState(5);
  const [data, setData] = useState<ScheduleResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [trackFilter, setTrackFilter] = useState<"both" | "primary" | "secondary">("both");

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getSchedule({ days })
      .then((res) => {
        if (active) setData(res);
      })
      .catch(() => {})
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [days, refreshKey]);

  const tz = data?.timezone || "UTC";

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-5 px-4 py-5 sm:px-7 sm:py-6 lg:h-full lg:overflow-hidden">
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[38px]">
            Multi-Day Horizon
          </h1>
          <p className="mt-1.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            Continuous dual-track projection across upcoming work windows
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            className="flex items-center rounded-lg border p-0.5"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-default)" }}
          >
            {DAY_PRESETS.map((n) => (
              <button
                key={n}
                onClick={() => setDays(n)}
                className="rounded-md px-2.5 py-1 font-mono-tabular text-xs font-medium transition-colors cursor-pointer"
                style={{
                  backgroundColor: days === n ? "var(--bg-hover)" : "transparent",
                  color: days === n ? "var(--ink-primary)" : "var(--ink-muted)",
                }}
              >
                {n}d
              </button>
            ))}
          </div>

          <div
            className="flex items-center rounded-lg border p-0.5"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-default)" }}
          >
            {(["both", "primary", "secondary"] as const).map((mode) => (
              <button
                key={mode}
                onClick={() => setTrackFilter(mode)}
                className="rounded-md px-2.5 py-1 text-xs font-medium capitalize transition-colors cursor-pointer"
                style={{
                  backgroundColor: trackFilter === mode ? "var(--bg-hover)" : "transparent",
                  color: trackFilter === mode ? "var(--ink-primary)" : "var(--ink-muted)",
                }}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>
      </header>

      {loading && !data ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3 xl:grid-cols-5">
          {Array.from({ length: Math.min(days, 5) }).map((_, i) => (
            <div
              key={i}
              className="h-[420px] animate-pulse rounded-2xl border"
              style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            />
          ))}
        </div>
      ) : !data || data.days.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-2xl border py-20 text-center"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <CalendarRange className="h-7 w-7 opacity-40" />
          <p className="mt-3 text-sm font-medium">No upcoming scheduled tasks</p>
          <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
            Sync projects or add tasks to generate a multi-day forecast.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
          {data.days.map((day) => {
            const d = formatShortDate(day.date);
            const pTasks = day.primary.segments.filter(
              (s): s is ScheduledTaskSegment => s.type === "task"
            );
            const sTasks = day.secondary.segments.filter(
              (s): s is ScheduledTaskSegment => s.type === "task"
            );
            const items: ScheduledTaskSegment[] = [
              ...(trackFilter === "secondary" ? [] : pTasks),
              ...(trackFilter === "primary" ? [] : sTasks),
            ].sort((a, b) => a.start.localeCompare(b.start));

            const conflicts = day.primary.conflicts.length + day.secondary.conflicts.length;
            const totalMin =
              (trackFilter === "secondary" ? 0 : day.primary.scheduled_minutes) +
              (trackFilter === "primary" ? 0 : day.secondary.scheduled_minutes);

            return (
              <div
                key={day.date}
                className="flex flex-col rounded-2xl border lg:max-h-[calc(100vh-12rem)] lg:min-h-[340px] lg:overflow-hidden"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  borderColor:
                    day.day_number === 1 ? "var(--primary-border)" : "var(--border-subtle)",
                  boxShadow: "var(--shadow-card)",
                }}
              >
                {/* Day Header */}
                <div
                  className="shrink-0 border-b px-4 py-3"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <div className="flex items-baseline justify-between">
                    <div className="flex items-baseline gap-2">
                      <span className="font-mono-tabular text-xs font-semibold uppercase" style={{ color: day.day_number === 1 ? "var(--primary)" : "var(--ink-muted)" }}>
                        {day.day_number === 1 ? "Today" : d.dow}
                      </span>
                      <span className="text-base font-semibold">
                        {d.month} {d.day}
                      </span>
                    </div>
                    <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                      {formatMinutes(totalMin)}
                    </span>
                  </div>

                  {/* Capacity progress bar */}
                  <div
                    className="mt-2.5 flex h-1.5 w-full overflow-hidden rounded-full"
                    style={{ backgroundColor: "var(--bg-hover)" }}
                  >
                    <div
                      className="h-full transition-all"
                      style={{
                        width: `${Math.min(100, day.primary.utilization_pct)}%`,
                        backgroundColor: "var(--primary)",
                      }}
                    />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                    <span>{day.primary.utilization_pct}% primary load</span>
                    {conflicts > 0 && (
                      <span className="inline-flex items-center gap-1" style={{ color: "var(--danger)" }}>
                        <AlertTriangle className="h-3 w-3" />
                        {conflicts}
                      </span>
                    )}
                  </div>
                </div>

                {/* Day Tasks */}
                <div className="flex-1 space-y-2 p-3 lg:min-h-0 lg:overflow-y-auto">
                  {items.length === 0 ? (
                    <div className="py-10 text-center text-xs italic" style={{ color: "var(--ink-muted)" }}>
                      Clear schedule
                    </div>
                  ) : (
                    items.map((seg, idx) => {
                      const isPrimary = seg.track === "primary";
                      const accent = seg.violates_deadline_external
                        ? "var(--danger)"
                        : isPrimary
                        ? "var(--primary)"
                        : "var(--secondary)";
                      return (
                        <button
                          key={`${seg.task.id}-${idx}-${seg.start}`}
                          onClick={() => onSelectTask(seg.task.id)}
                          className="relative flex w-full flex-col rounded-xl border px-3 py-2 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] cursor-pointer"
                          style={{
                            backgroundColor: "var(--bg-elevated)",
                            borderColor: "var(--border-subtle)",
                          }}
                        >
                          <span
                            className="absolute bottom-2 left-0 top-2 w-[3px] rounded-r-full"
                            style={{ backgroundColor: accent }}
                          />
                          <div className="flex items-center justify-between gap-2 pl-1 font-mono-tabular text-[10px]">
                            <span style={{ color: "var(--ink-secondary)" }}>
                              {formatTimeHM(seg.start, tz)}–{formatTimeHM(seg.end, tz)}
                            </span>
                            <span style={{ color: accent }}>
                              {isPrimary ? "PRI" : "SEC"} · {formatMinutes(seg.duration_minutes)}
                            </span>
                          </div>
                          <div className="mt-1 pl-1 text-xs font-medium leading-snug line-clamp-2">
                            {seg.task.title}
                          </div>
                          <div className="mt-1 flex items-center justify-between gap-1 pl-1 text-[10px]" style={{ color: "var(--ink-muted)" }}>
                            <span className="truncate">{seg.task.project}</span>
                            {seg.is_segment && (
                              <span className="shrink-0 italic">
                                {seg.segment_index}/{seg.total_segments}
                              </span>
                            )}
                          </div>
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {loading && data && (
        <div className="flex items-center justify-center gap-2 text-xs" style={{ color: "var(--ink-muted)" }}>
          <RefreshCw className="h-3.5 w-3.5 animate-spin" />
          Updating forecast…
        </div>
      )}
    </div>
  );
}
