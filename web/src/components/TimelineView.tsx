import { useState } from "react";
import {
  AlertTriangle,
  CalendarCheck2,
  Check,
  Clock,
  Coffee,
  Columns2,
  Moon,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Square,
  Users,
  Zap,
} from "lucide-react";
import type {
  BlockConfigItem,
  BlockSegment,
  RichDaySchedule,
  ScheduledTaskSegment,
  TimelineSegment,
  TodayResponse,
} from "../types";
import {
  formatClockHMS,
  formatDeadlineShort,
  formatEditorialDate,
  formatMinutes,
  formatTimeHM,
} from "../lib/format";
import { LiveFocusBanner } from "./LiveFocusBanner";

interface TimelineViewProps {
  today: TodayResponse | null;
  blocks: BlockConfigItem[];
  loading: boolean;
  syncing: boolean;
  calendarSyncing: boolean;
  busyTaskId: string | null;
  nowMs: number;
  splitMode: boolean;
  onToggleSplit: (split: boolean) => void;
  timeOverride: string;
  onApplyTimeOverride: (val: string) => void;
  onSync: () => void;
  onSyncCalendar: () => void;
  onSelectTask: (id: string) => void;
  onQuickDone: (id: string) => void;
  onQuickResume: (id: string) => void;
  onQuickPause: (id: string) => void;
  onPauseAll: () => void;
  onToggleBlock: (key: string, currentlyPaused: boolean) => void;
  onResumeAllBlocks: () => void;
  onNewTask: () => void;
}

function UtilizationRing({ pct }: { pct: number }) {
  const clamped = Math.max(0, Math.min(100, pct));
  const r = 28;
  const circ = 2 * Math.PI * r;
  const offset = circ - (clamped / 100) * circ;

  return (
    <div className="relative flex h-16 w-16 shrink-0 items-center justify-center">
      <svg className="h-16 w-16 -rotate-90" viewBox="0 0 68 68">
        <circle
          cx="34"
          cy="34"
          r={r}
          fill="none"
          stroke="var(--border-default)"
          strokeWidth="4.5"
        />
        <circle
          cx="34"
          cy="34"
          r={r}
          fill="none"
          stroke={clamped > 90 ? "var(--warn)" : "var(--primary)"}
          strokeWidth="4.5"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={offset}
          className="transition-all duration-700"
        />
      </svg>
      <span className="font-mono-tabular absolute text-xs font-semibold">{clamped}%</span>
    </div>
  );
}

function BlockKindIcon({ kind }: { kind: string }) {
  if (kind === "break") return <Coffee className="h-3.5 w-3.5" />;
  if (kind === "sleep") return <Moon className="h-3.5 w-3.5" />;
  if (kind === "meeting") return <Users className="h-3.5 w-3.5" />;
  return <Clock className="h-3.5 w-3.5" />;
}

function segmentHeightPx(minutes: number, type: TimelineSegment["type"]): number {
  if (type === "empty") return Math.max(36, Math.min(72, Math.round(minutes * 0.75)));
  if (type === "blocked" || type === "paused") {
    return Math.max(46, Math.min(96, Math.round(minutes * 0.95)));
  }
  return Math.max(78, Math.min(176, Math.round(minutes * 1.25)));
}

function TrackColumn({
  title,
  subtitle,
  accentVar,
  schedule,
  tz,
  nowMs,
  busyTaskId,
  onSelectTask,
  onQuickDone,
  onQuickResume,
  onQuickPause,
  onToggleBlock,
  onNewTask,
}: {
  title: string;
  subtitle: string;
  accentVar: string;
  schedule: RichDaySchedule;
  tz: string;
  nowMs: number;
  busyTaskId: string | null;
  onSelectTask: (id: string) => void;
  onQuickDone: (id: string) => void;
  onQuickResume: (id: string) => void;
  onQuickPause: (id: string) => void;
  onToggleBlock: (key: string, currentlyPaused: boolean) => void;
  onNewTask: () => void;
}) {
  // Merge paused blocks into display timeline chronologically
  const displaySegments: TimelineSegment[] = [...schedule.segments, ...schedule.paused_blocks].sort(
    (a, b) => a.start.localeCompare(b.start)
  );

  return (
    <div
      className="flex min-w-0 flex-1 flex-col rounded-2xl border lg:h-full lg:min-h-0 lg:overflow-hidden"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: "var(--border-subtle)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      {/* Column header */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 border-b px-4 py-3"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <span
            className="h-2.5 w-2.5 shrink-0 rounded-full"
            style={{ backgroundColor: accentVar }}
          />
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold tracking-tight">{title}</h2>
            <p className="truncate text-[11px]" style={{ color: "var(--ink-muted)" }}>
              {subtitle}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0 font-mono-tabular text-[11px]">
          <span
            className="rounded-md px-2 py-0.5 font-medium"
            style={{
              backgroundColor: "var(--bg-elevated)",
              color: "var(--ink-secondary)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            {formatMinutes(schedule.scheduled_minutes)}
          </span>
          <span style={{ color: "var(--ink-muted)" }}>
            {schedule.total_scheduled} {schedule.total_scheduled === 1 ? "slot" : "slots"}
          </span>
        </div>
      </div>

      {/* Timeline body */}
      <div className="flex-1 space-y-2 p-3 lg:min-h-0 lg:overflow-y-auto">
        {displaySegments.length === 0 ? (
          <div
            className="flex flex-col items-center justify-center rounded-xl border border-dashed py-14 text-center"
            style={{ borderColor: "var(--border-default)" }}
          >
            <Clock className="h-6 w-6 opacity-35" />
            <p className="mt-2.5 text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
              No tasks placed on this track today
            </p>
            <p className="mt-1 text-[11px]" style={{ color: "var(--ink-muted)" }}>
              Add a task or adjust track assignment to schedule here.
            </p>
            <button
              onClick={onNewTask}
              className="mt-3 inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{ borderColor: "var(--border-default)" }}
            >
              <Plus className="h-3.5 w-3.5" />
              Add task
            </button>
          </div>
        ) : (
          displaySegments.map((seg, idx) => {
            const startMs = new Date(seg.start).getTime();
            const endMs = new Date(seg.end).getTime();
            const isNowInside = nowMs >= startMs && nowMs <= endMs;
            const minH = segmentHeightPx(seg.duration_minutes, seg.type);

            if (seg.type === "empty") {
              return (
                <div
                  key={`empty-${idx}-${seg.start}`}
                  className="group relative flex items-center gap-3 rounded-xl border border-dashed px-3 transition-colors hover:border-[var(--border-strong)]"
                  style={{
                    minHeight: `${minH}px`,
                    borderColor: "var(--border-subtle)",
                    backgroundColor: "transparent",
                  }}
                >
                  <div className="flex w-[52px] shrink-0 flex-col pl-1 font-mono-tabular text-[11px] leading-tight" style={{ color: "var(--ink-muted)" }}>
                    <span>{formatTimeHM(seg.start, tz)}</span>
                    <span className="opacity-70">{formatTimeHM(seg.end, tz)}</span>
                  </div>
                  <div className="flex flex-1 items-center justify-between gap-2">
                    <span className="text-xs italic" style={{ color: "var(--ink-muted)" }}>
                      Open window · {formatMinutes(seg.duration_minutes)}
                    </span>
                    <button
                      onClick={onNewTask}
                      className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] opacity-0 transition-opacity group-hover:opacity-100 hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      <Plus className="h-3 w-3" />
                      Schedule
                    </button>
                  </div>
                </div>
              );
            }

            if (seg.type === "blocked" || seg.type === "paused") {
              const block = seg as BlockSegment;
              const isPaused = block.type === "paused" || block.paused;
              const bgVar = isPaused
                ? "transparent"
                : block.kind === "break"
                ? "var(--block-break)"
                : block.kind === "meeting"
                ? "var(--block-meeting)"
                : block.kind === "sleep"
                ? "var(--block-sleep)"
                : "var(--bg-elevated)";
              const borderVar = isPaused
                ? "var(--border-default)"
                : block.kind === "break"
                ? "var(--block-break-border)"
                : block.kind === "meeting"
                ? "var(--block-meeting-border)"
                : block.kind === "sleep"
                ? "var(--block-sleep-border)"
                : "var(--border-subtle)";

              return (
                <div
                  key={`block-${idx}-${block.start}-${block.label}`}
                  className={`group relative flex items-center gap-3 rounded-xl border px-3 py-2 ${
                    isPaused ? "border-dashed opacity-70" : "bg-hatch"
                  }`}
                  style={{
                    minHeight: `${minH}px`,
                    backgroundColor: bgVar,
                    borderColor: borderVar,
                  }}
                >
                  <div
                    className={`flex w-[52px] shrink-0 flex-col pl-1 font-mono-tabular text-[11px] leading-tight ${
                      isPaused ? "line-through" : ""
                    }`}
                    style={{ color: "var(--ink-muted)" }}
                  >
                    <span>{formatTimeHM(block.start, tz)}</span>
                    <span className="opacity-70">{formatTimeHM(block.end, tz)}</span>
                  </div>
                  <div className="flex min-w-0 flex-1 items-center gap-2">
                    <span style={{ color: "var(--ink-secondary)" }}>
                      <BlockKindIcon kind={block.kind} />
                    </span>
                    <span
                      className={`truncate text-xs font-medium ${isPaused ? "line-through" : ""}`}
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      {block.label}
                    </span>
                    <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                      {formatMinutes(block.duration_minutes)}
                    </span>
                  </div>
                  {block.label.toLowerCase() !== "off hours" && (
                    <button
                      onClick={() => onToggleBlock(block.block_key, isPaused)}
                      className="rounded-md border px-2 py-0.5 text-[10px] font-medium opacity-0 transition-opacity group-hover:opacity-100 hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{
                        borderColor: "var(--border-default)",
                        color: isPaused ? "var(--live)" : "var(--ink-secondary)",
                        backgroundColor: "var(--bg-surface)",
                      }}
                    >
                      {isPaused ? "Resume" : "Pause"}
                    </button>
                  )}
                </div>
              );
            }

            const taskSeg = seg as ScheduledTaskSegment;
            const task = taskSeg.task;
            const hasHardViolation = taskSeg.violates_deadline_external;
            const hasSoftViolation = taskSeg.violates_deadline_user;
            const isActive = task.is_active;
            const isBusy = busyTaskId === task.id;
            const railColor = isActive
              ? "var(--live)"
              : hasHardViolation
              ? "var(--danger)"
              : hasSoftViolation
              ? "var(--warn)"
              : accentVar;

            return (
              <div
                key={`task-${idx}-${task.id}-${taskSeg.start}`}
                onClick={() => onSelectTask(task.id)}
                className="group relative flex cursor-pointer gap-3 overflow-hidden rounded-xl border px-3.5 py-2.5 transition-all hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
                style={{
                  minHeight: `${minH}px`,
                  backgroundColor: isActive ? "var(--live-soft)" : "var(--bg-elevated)",
                  borderColor: isActive
                    ? "var(--live-border)"
                    : hasHardViolation
                    ? "var(--danger-border)"
                    : isNowInside
                    ? "var(--primary-border)"
                    : "var(--border-subtle)",
                }}
              >
                {/* Left horological accent bar */}
                <div
                  className="absolute bottom-2 left-0 top-2 w-[3px] rounded-r-full"
                  style={{ backgroundColor: railColor }}
                />

                {/* Time column */}
                <div className="flex w-[52px] shrink-0 flex-col justify-between pl-1 font-mono-tabular">
                  <div>
                    <div className="text-xs font-semibold leading-tight" style={{ color: "var(--ink-primary)" }}>
                      {formatTimeHM(taskSeg.start, tz)}
                    </div>
                    <div className="text-[11px] leading-tight" style={{ color: "var(--ink-muted)" }}>
                      {formatTimeHM(taskSeg.end, tz)}
                    </div>
                  </div>
                  <div className="mt-1 text-[10px]" style={{ color: "var(--ink-muted)" }}>
                    {formatMinutes(taskSeg.duration_minutes)}
                  </div>
                </div>

                {/* Main task card body */}
                <div className="flex min-w-0 flex-1 flex-col justify-between">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {isActive && (
                            <span
                              className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 font-mono-tabular text-[9px] font-semibold uppercase tracking-wider"
                              style={{
                                backgroundColor: "var(--live)",
                                color: "#08140f",
                              }}
                            >
                              <span className="h-1.5 w-1.5 rounded-full bg-current animate-live-dot" />
                              Live
                            </span>
                          )}
                          {isNowInside && !isActive && (
                            <span
                              className="rounded-full px-1.5 py-0.5 font-mono-tabular text-[9px] font-semibold uppercase tracking-wider"
                              style={{
                                backgroundColor: "var(--primary-soft)",
                                color: "var(--primary)",
                              }}
                            >
                              Now
                            </span>
                          )}
                          <h3 className="line-clamp-2 text-[13px] font-semibold leading-snug">
                            {task.title}
                          </h3>
                        </div>

                        <div
                          className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {task.project && (
                            <span className="font-medium" style={{ color: "var(--ink-secondary)" }}>
                              {task.project}
                            </span>
                          )}
                          {task.priority !== null && (
                            <span className="font-mono-tabular text-[10px]" style={{ color: "var(--primary)" }}>
                              P{task.priority}
                            </span>
                          )}
                          {task.section && <span>· {task.section}</span>}
                          {taskSeg.is_segment && (
                            <span className="italic">
                              · Part {taskSeg.segment_index}/{taskSeg.total_segments}
                            </span>
                          )}
                          {taskSeg.is_partial && <span className="italic">· continues later</span>}
                        </div>
                      </div>

                      {/* Quick hover controls */}
                      <div
                        className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100"
                        onClick={(e) => e.stopPropagation()}
                      >
                        {isActive ? (
                          <button
                            onClick={() => onQuickPause(task.id)}
                            disabled={isBusy}
                            title="Pause work session"
                            className="rounded-md border p-1.5 transition-colors hover:bg-[var(--bg-surface)] cursor-pointer"
                            style={{ borderColor: "var(--border-default)", color: "var(--warn)" }}
                          >
                            <Pause className="h-3 w-3" />
                          </button>
                        ) : (
                          <button
                            onClick={() => onQuickResume(task.id)}
                            disabled={isBusy}
                            title="Start / resume work session"
                            className="rounded-md border p-1.5 transition-colors hover:bg-[var(--bg-surface)] cursor-pointer"
                            style={{ borderColor: "var(--border-default)", color: "var(--live)" }}
                          >
                            <Play className="h-3 w-3" />
                          </button>
                        )}
                        <button
                          onClick={() => onQuickDone(task.id)}
                          disabled={isBusy}
                          title="Mark complete"
                          className="rounded-md border p-1.5 transition-colors hover:bg-[var(--bg-surface)] cursor-pointer"
                          style={{ borderColor: "var(--border-default)", color: "var(--ink-primary)" }}
                        >
                          <Check className="h-3 w-3" />
                        </button>
                      </div>
                    </div>
                  </div>

                  {/* Footer meta pills */}
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span
                      className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                      style={{
                        backgroundColor: "var(--bg-surface)",
                        color: "var(--ink-muted)",
                        border: "1px solid var(--border-subtle)",
                      }}
                    >
                      {task.execution_mode === "contiguous_preferred" ? "contiguous" : task.execution_mode}
                    </span>
                    <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                      #{task.id}
                    </span>
                    {task.is_paused && (
                      <span
                        className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                        style={{
                          backgroundColor: "var(--warn-soft)",
                          color: "var(--warn)",
                        }}
                      >
                        paused · {formatMinutes(task.actual_minutes)} logged
                      </span>
                    )}
                    {task.effective_deadline && (
                      <span
                        className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                        style={{
                          backgroundColor:
                            hasHardViolation || task.is_overdue
                              ? "var(--danger-soft)"
                              : hasSoftViolation
                              ? "var(--warn-soft)"
                              : "transparent",
                          color:
                            hasHardViolation || task.is_overdue
                              ? "var(--danger)"
                              : hasSoftViolation
                              ? "var(--warn)"
                              : "var(--ink-muted)",
                        }}
                      >
                        {(hasHardViolation || hasSoftViolation || task.is_overdue) && (
                          <AlertTriangle className="h-3 w-3" />
                        )}
                        {formatDeadlineShort(task.effective_deadline, tz)}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

export function TimelineView({
  today,
  blocks,
  loading,
  syncing,
  calendarSyncing,
  busyTaskId,
  nowMs,
  splitMode,
  onToggleSplit,
  timeOverride,
  onApplyTimeOverride,
  onSync,
  onSyncCalendar,
  onSelectTask,
  onQuickDone,
  onQuickResume,
  onQuickPause,
  onPauseAll,
  onToggleBlock,
  onResumeAllBlocks,
  onNewTask,
}: TimelineViewProps) {
  const [draftTime, setDraftTime] = useState(timeOverride);
  const [editingTime, setEditingTime] = useState(false);

  const tz = today?.timezone || "UTC";
  const primary = today?.primary_schedule;
  const secondary = today?.secondary_schedule;
  const editorial = primary ? formatEditorialDate(primary.date, tz) : formatEditorialDate(new Date().toISOString());
  const activeTask = today?.active_tasks[0] || null;
  const allConflicts = [
    ...(primary?.conflicts || []),
    ...(splitMode && secondary ? secondary.conflicts : []),
  ];
  const pausedCount = blocks.filter((b) => b.paused).length;

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-5 px-4 py-5 sm:px-7 sm:py-6 lg:h-full lg:overflow-hidden">
      {/* Masthead */}
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[42px]">
            {editorial.weekday}, {editorial.monthDay}
          </h1>
          <div className="mt-1.5 flex items-center gap-2 font-mono-tabular text-xs" style={{ color: "var(--ink-secondary)" }}>
            <span>{formatClockHMS(new Date(nowMs), tz)}</span>
            <span style={{ color: "var(--ink-muted)" }}>{tz}</span>
          </div>
        </div>

        {/* Instrument Toolbar */}
        <div className="flex flex-wrap items-center gap-2">
          {/* Work window / start-time override control */}
          {editingTime ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                onApplyTimeOverride(draftTime.trim());
                setEditingTime(false);
              }}
              className="flex items-center gap-1.5 rounded-lg border px-2 py-1"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: "var(--primary-border)",
              }}
            >
              <Clock className="h-3.5 w-3.5" style={{ color: "var(--primary)" }} />
              <input
                type="text"
                placeholder="HH:MM"
                value={draftTime}
                onChange={(e) => setDraftTime(e.target.value)}
                autoFocus
                className="w-16 bg-transparent font-mono-tabular text-xs focus:outline-none"
              />
              <button
                type="submit"
                className="rounded px-2 py-0.5 text-[11px] font-medium cursor-pointer"
                style={{ backgroundColor: "var(--primary)", color: "#111214" }}
              >
                Set
              </button>
              <button
                type="button"
                onClick={() => {
                  setDraftTime("");
                  onApplyTimeOverride("");
                  setEditingTime(false);
                }}
                className="rounded px-1.5 py-0.5 text-[11px] hover:bg-[var(--bg-hover)] cursor-pointer"
                style={{ color: "var(--ink-muted)" }}
              >
                Now
              </button>
            </form>
          ) : (
            <button
              onClick={() => {
                setDraftTime(timeOverride);
                setEditingTime(true);
              }}
              className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-mono-tabular text-xs transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: timeOverride ? "var(--primary-border)" : "var(--border-default)",
                color: timeOverride ? "var(--primary)" : "var(--ink-secondary)",
              }}
              title="Click to simulate a different start time (HH:MM)"
            >
              <Clock className="h-3.5 w-3.5" />
              {today ? (
                <span>
                  {formatTimeHM(today.work_start, tz)} – {formatTimeHM(today.work_end, tz)}
                </span>
              ) : (
                <span>Window</span>
              )}
              {timeOverride && (
                <span className="ml-1 rounded px-1 text-[10px]" style={{ backgroundColor: "var(--primary-soft)" }}>
                  override
                </span>
              )}
            </button>
          )}

          {/* Track Mode Segmented Control */}
          <div
            className="flex items-center rounded-lg border p-0.5"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
            }}
          >
            <button
              onClick={() => onToggleSplit(true)}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer"
              style={{
                backgroundColor: splitMode ? "var(--bg-hover)" : "transparent",
                color: splitMode ? "var(--ink-primary)" : "var(--ink-muted)",
              }}
            >
              <Columns2 className="h-3.5 w-3.5" />
              Split
            </button>
            <button
              onClick={() => onToggleSplit(false)}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer"
              style={{
                backgroundColor: !splitMode ? "var(--bg-hover)" : "transparent",
                color: !splitMode ? "var(--ink-primary)" : "var(--ink-muted)",
              }}
            >
              <Square className="h-3 w-3" />
              Primary
            </button>
          </div>

          <button
            onClick={onSyncCalendar}
            disabled={calendarSyncing}
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
              color: "var(--ink-primary)",
            }}
          >
            <CalendarCheck2 className={`h-3.5 w-3.5 ${calendarSyncing ? "animate-pulse" : ""}`} />
            <span className="hidden sm:inline">Push Calendar</span>
          </button>

          <button
            onClick={onSync}
            disabled={syncing}
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
              color: "var(--ink-primary)",
            }}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
            <span className="hidden sm:inline">Sync</span>
          </button>
        </div>
      </header>

      {/* Active Session Focus Banner */}
      {activeTask && (
        <LiveFocusBanner
          task={activeTask}
          activeCount={today?.active_tasks.length || 1}
          nowMs={nowMs}
          busy={busyTaskId === activeTask.id || busyTaskId === "__all__"}
          onPause={onQuickPause}
          onPauseAll={onPauseAll}
          onDone={onQuickDone}
          onInspect={onSelectTask}
        />
      )}

      {/* Sync warning banner (e.g. expired Google OAuth token) */}
      {today?.sync_warning && (
        <div
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs"
          style={{
            backgroundColor: "var(--warn-soft)",
            borderColor: "var(--warn-border)",
          }}
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--warn)" }} />
            <div>
              <div className="font-semibold" style={{ color: "var(--warn)" }}>
                Source sync needs attention
              </div>
              <p className="mt-0.5" style={{ color: "var(--ink-secondary)" }}>
                {today.sync_warning} — Click Retry Sync to sign in with Google directly from the dashboard.
              </p>
            </div>
          </div>
          <button
            onClick={onSync}
            disabled={syncing}
            className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
            style={{ borderColor: "var(--warn-border)", color: "var(--ink-primary)", backgroundColor: "var(--bg-surface)" }}
          >
            Retry Sync
          </button>
        </div>
      )}

      {/* Deadline Conflicts Alert Strip */}
      {allConflicts.length > 0 && (
        <div
          className="flex items-start gap-2.5 rounded-xl border px-4 py-3 text-xs"
          style={{
            backgroundColor: "var(--danger-soft)",
            borderColor: "var(--danger-border)",
          }}
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--danger)" }} />
          <div>
            <div className="font-semibold" style={{ color: "var(--danger)" }}>
              {allConflicts.length} deadline {allConflicts.length === 1 ? "conflict" : "conflicts"} detected today
            </div>
            <ul className="mt-1 space-y-0.5" style={{ color: "var(--ink-secondary)" }}>
              {allConflicts.slice(0, 3).map((c, i) => (
                <li key={i}>· {c}</li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {/* Sync conflicts alert strip */}
      {today && today.sync_conflicts.length > 0 && (
        <div
          className="flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs"
          style={{
            backgroundColor: "var(--warn-soft)",
            borderColor: "var(--warn-border)",
          }}
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" style={{ color: "var(--warn)" }} />
            <span>
              <strong>{today.sync_conflicts.length}</strong> task(s) disagree across sources and are excluded from scheduling.
            </span>
          </div>
        </div>
      )}

      {/* Main Content Grid: Timeline + Right Companion Deck */}
      {loading && !today ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1fr_310px]">
          <div
            className="h-[460px] animate-pulse rounded-2xl border"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          />
          <div
            className="h-[460px] animate-pulse rounded-2xl border"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:min-h-0 lg:flex-1 lg:overflow-hidden xl:grid-cols-[minmax(0,1fr)_316px]">
          {/* Dual or Single Track Timeline */}
          <div className={`grid gap-4 lg:h-full lg:min-h-0 lg:overflow-hidden ${splitMode && secondary ? "grid-cols-1 lg:grid-cols-2" : "grid-cols-1"}`}>
            {primary && (
              <TrackColumn
                title="Primary Track"
                subtitle="Deep focus · uninterrupted attention"
                accentVar="var(--primary)"
                schedule={primary}
                tz={tz}
                nowMs={nowMs}
                busyTaskId={busyTaskId}
                onSelectTask={onSelectTask}
                onQuickDone={onQuickDone}
                onQuickResume={onQuickResume}
                onQuickPause={onQuickPause}
                onToggleBlock={onToggleBlock}
                onNewTask={onNewTask}
              />
            )}
            {splitMode && secondary && (
              <TrackColumn
                title="Secondary Track"
                subtitle="Parallel · flex & quick backgroundable tasks"
                accentVar="var(--secondary)"
                schedule={secondary}
                tz={tz}
                nowMs={nowMs}
                busyTaskId={busyTaskId}
                onSelectTask={onSelectTask}
                onQuickDone={onQuickDone}
                onQuickResume={onQuickResume}
                onQuickPause={onQuickPause}
                onToggleBlock={onToggleBlock}
                onNewTask={onNewTask}
              />
            )}
          </div>

          {/* Right Companion Telemetry Deck */}
          <aside className="flex flex-col gap-4 lg:h-full lg:min-h-0 lg:overflow-y-auto lg:pr-0.5">
            {/* Day Capacity Dial */}
            {primary && (
              <section
                className="rounded-2xl border p-4"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  borderColor: "var(--border-subtle)",
                  boxShadow: "var(--shadow-card)",
                }}
              >
                <div className="flex items-center justify-between">
                  <span
                    className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    Day Telemetry
                  </span>
                  <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    Primary load
                  </span>
                </div>

                <div className="mt-3 flex items-center gap-4">
                  <UtilizationRing pct={primary.utilization_pct} />
                  <div className="grid flex-1 grid-cols-2 gap-2.5">
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Primary
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold" style={{ color: "var(--primary)" }}>
                        {formatMinutes(primary.scheduled_minutes)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Secondary
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold" style={{ color: "var(--secondary)" }}>
                        {formatMinutes(secondary?.scheduled_minutes || 0)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Free Open
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold">
                        {formatMinutes(primary.free_minutes)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Blocked
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold" style={{ color: "var(--ink-secondary)" }}>
                        {formatMinutes(primary.blocked_minutes)}
                      </div>
                    </div>
                  </div>
                </div>
              </section>
            )}

            {/* Quick Session Blocks Toggle */}
            <section
              className="rounded-2xl border p-4"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: "var(--border-subtle)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <div className="flex items-center justify-between gap-2">
                <span
                  className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
                  style={{ color: "var(--ink-muted)" }}
                >
                  Session Time Blocks
                </span>
                {pausedCount > 0 && (
                  <button
                    onClick={onResumeAllBlocks}
                    className="inline-flex items-center gap-1 text-[11px] font-medium hover:underline cursor-pointer"
                    style={{ color: "var(--live)" }}
                  >
                    <RotateCcw className="h-3 w-3" />
                    Resume all
                  </button>
                )}
              </div>

              {blocks.length === 0 ? (
                <p className="mt-3 text-xs" style={{ color: "var(--ink-muted)" }}>
                  No recurring blocks configured.
                </p>
              ) : (
                <div className="mt-3 space-y-1.5">
                  {blocks.map((b) => (
                    <div
                      key={`${b.key}-${b.start_time}`}
                      className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2"
                      style={{
                        backgroundColor: b.paused ? "transparent" : "var(--bg-elevated)",
                        borderColor: "var(--border-subtle)",
                        opacity: b.paused ? 0.7 : 1,
                      }}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span style={{ color: "var(--ink-muted)" }}>
                          <BlockKindIcon kind={b.kind} />
                        </span>
                        <div className="min-w-0">
                          <div className={`truncate text-xs font-medium ${b.paused ? "line-through" : ""}`}>
                            {b.name}
                          </div>
                          <div className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                            {b.start_time} – {b.end_time}
                          </div>
                        </div>
                      </div>
                      <button
                        onClick={() => onToggleBlock(b.key, b.paused)}
                        className="relative h-5 w-9 shrink-0 rounded-full transition-colors cursor-pointer"
                        style={{
                          backgroundColor: b.paused ? "var(--bg-hover)" : "var(--primary)",
                        }}
                        title={b.paused ? "Resume block" : "Pause block for this session"}
                        aria-label={`${b.paused ? "Resume" : "Pause"} ${b.name}`}
                      >
                        <span
                          className="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-xs transition-all"
                          style={{
                            left: b.paused ? "2px" : "18px",
                          }}
                        />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Up Next Unscheduled Queue */}
            <section
              className="rounded-2xl border p-4"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: "var(--border-subtle)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <div className="flex items-center justify-between">
                <span
                  className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
                  style={{ color: "var(--ink-muted)" }}
                >
                  Queued Beyond Today
                </span>
                <Zap className="h-3.5 w-3.5" style={{ color: "var(--ink-muted)" }} />
              </div>

              {!today || today.up_next.length === 0 ? (
                <p className="mt-3 text-xs" style={{ color: "var(--ink-muted)" }}>
                  Everything in the active queue fits in today&apos;s window.
                </p>
              ) : (
                <div className="mt-3 space-y-1.5">
                  {today.up_next.slice(0, 6).map((t) => (
                    <button
                      key={t.id}
                      onClick={() => onSelectTask(t.id)}
                      className="flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{
                        backgroundColor: "var(--bg-elevated)",
                        borderColor: "var(--border-subtle)",
                      }}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          {t.queue_position && (
                            <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                              #{t.queue_position}
                            </span>
                          )}
                          <span className="truncate text-xs font-medium">{t.title}</span>
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[10px]" style={{ color: "var(--ink-muted)" }}>
                          <span>{t.project}</span>
                          {t.effective_deadline && (
                            <span>· {formatDeadlineShort(t.effective_deadline, tz)}</span>
                          )}
                        </div>
                      </div>
                      <span
                        className="shrink-0 rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                        style={{
                          backgroundColor:
                            t.resolved_track === "primary" ? "var(--primary-soft)" : "var(--secondary-soft)",
                          color: t.resolved_track === "primary" ? "var(--primary)" : "var(--secondary)",
                        }}
                      >
                        {formatMinutes(t.remaining_minutes)}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </section>
          </aside>
        </div>
      )}
    </div>
  );
}
