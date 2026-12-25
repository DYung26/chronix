import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Clock,
  GitBranch,
  Pause,
  Play,
  RotateCcw,
  Save,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { ExecutionMode, ExecutionTrack, TaskDetail } from "../types";
import {
  formatDeadlineShort,
  formatMinutes,
  formatStopwatch,
  formatTimeHM,
  toLocalInputValue,
} from "../lib/format";
import { AutoResizeTextarea } from "./AutoResizeTextarea";
import { TaskAgentComposer } from "./TaskAgentComposer";
import { TaskSubtaskPanel } from "./TaskSubtaskPanel";

interface TaskInspectorDrawerProps {
  taskId: string | null;
  timezone: string;
  nowMs: number;
  refreshKey: number;
  onClose: () => void;
  onSelectTask: (id: string) => void;
  onMutated: () => void;
  onToast: (
    kind: "success" | "error" | "info" | "warning",
    title: string,
    detail?: string
  ) => void;
}

const MODES: Array<{ value: ExecutionMode; label: string; hint: string }> = [
  { value: "atomic", label: "Atomic", hint: "Single uninterrupted slot" },
  { value: "contiguous_preferred", label: "Contiguous", hint: "Prefer continuous, split if needed" },
  { value: "flex", label: "Flex", hint: "Chunkable across gaps" },
];

const TRACKS: Array<{ value: ExecutionTrack; label: string }> = [
  { value: "auto", label: "Auto" },
  { value: "primary", label: "Primary" },
  { value: "secondary", label: "Secondary" },
];

export function TaskInspectorDrawer({
  taskId,
  timezone,
  nowMs,
  refreshKey,
  onClose,
  onSelectTask,
  onMutated,
  onToast,
}: TaskInspectorDrawerProps) {
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // Editable form state
  const [title, setTitle] = useState("");
  const [duration, setDuration] = useState("");
  const [description, setDescription] = useState("");
  const [externalDeadline, setExternalDeadline] = useState("");
  const [userDeadline, setUserDeadline] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("atomic");
  const [track, setTrack] = useState<ExecutionTrack>("auto");
  const [refVal, setRefVal] = useState("");
  const [depends, setDepends] = useState("");

  // Track loaded task ID, dirty state, and explicit post-save resets so background
  // refreshes (e.g. subtask edits) never clobber unsaved parent form fields, while
  // successful saves always sync to the backend's canonical values.
  const loadedTaskIdRef = useRef<string | null>(null);
  const dirtyRef = useRef(false);
  const forceResetFormRef = useRef(false);

  const dirty =
    task !== null &&
    (title !== task.title ||
      duration !== task.duration ||
      description !== (task.description || "") ||
      externalDeadline !== toLocalInputValue(task.deadline_external) ||
      userDeadline !== toLocalInputValue(task.deadline_user) ||
      mode !== task.execution_mode ||
      track !== task.track ||
      refVal !== (task.ref || "") ||
      depends !== task.depends_on.join(", "));
  dirtyRef.current = dirty;

  useEffect(() => {
    if (!taskId) {
      loadedTaskIdRef.current = null;
      forceResetFormRef.current = false;
      setTask(null);
      return;
    }
    let active = true;
    const switchingTask = loadedTaskIdRef.current !== taskId;
    if (switchingTask) {
      forceResetFormRef.current = false;
      setTask((prev) => (prev && prev.id === taskId ? prev : null));
      setConfirmDelete(false);
    }
    setLoading(true);
    api
      .getTask(taskId)
      .then((res) => {
        if (!active) return;
        const t = res.task;
        const shouldResetForm =
          loadedTaskIdRef.current !== taskId || forceResetFormRef.current || !dirtyRef.current;
        forceResetFormRef.current = false;
        loadedTaskIdRef.current = taskId;
        setTask(t);
        if (shouldResetForm) {
          setTitle(t.title);
          setDuration(t.duration);
          setDescription(t.description || "");
          setExternalDeadline(toLocalInputValue(t.deadline_external));
          setUserDeadline(toLocalInputValue(t.deadline_user));
          setMode(t.execution_mode);
          setTrack(t.track);
          setRefVal(t.ref || "");
          setDepends(t.depends_on.join(", "));
        }
      })
      .catch((err) => {
        if (!active) return;
        onToast("error", "Unable to load task", err instanceof Error ? err.message : String(err));
        onClose();
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [taskId, refreshKey]);

  if (!taskId) return null;

  const handleSave = async () => {
    if (!task) return;
    setSaving(true);
    try {
      const payload: Record<string, string> = {};
      if (title.trim() !== task.title) payload.title = title.trim();
      if (duration.trim() !== task.duration) payload.duration = duration.trim();
      if (description !== (task.description || "")) {
        payload.description = description.trim() === "" ? "-" : description;
      }
      const toOffsetISO = (localVal: string): string => {
        const d = new Date(localVal);
        return Number.isNaN(d.getTime()) ? localVal : d.toISOString();
      };
      if (externalDeadline !== toLocalInputValue(task.deadline_external)) {
        payload.external_deadline = externalDeadline ? toOffsetISO(externalDeadline) : "-";
      }
      if (userDeadline !== toLocalInputValue(task.deadline_user)) {
        payload.user_deadline = userDeadline ? toOffsetISO(userDeadline) : "-";
      }
      if (mode !== task.execution_mode) payload.mode = mode;
      if (track !== task.track) payload.track = track;
      if (refVal.trim() !== (task.ref || "")) payload.ref = refVal.trim() || "-";
      if (depends.trim() !== task.depends_on.join(", ")) {
        payload.depends = depends.trim() || "-";
      }

      if (Object.keys(payload).length === 0) return;

      await api.updateTask(task.id, payload);
      forceResetFormRef.current = true;
      onToast("success", "Task updated");
      onMutated();
    } catch (err) {
      onToast("error", "Update failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleAction = async (fn: () => Promise<unknown>, successMsg: string) => {
    setSaving(true);
    try {
      await fn();
      onToast("success", successMsg);
      onMutated();
    } catch (err) {
      onToast("error", "Action failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!task) return;
    setSaving(true);
    try {
      await api.deleteTask(task.id);
      onToast("info", "Task deleted", task.title);
      onClose();
      onMutated();
    } catch (err) {
      onToast("error", "Delete failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const liveSec =
    task && task.is_active && task.active_since
      ? task.actual_minutes * 60 +
        Math.max(0, Math.floor((nowMs - new Date(task.active_since).getTime()) / 1000))
      : task
      ? task.actual_minutes * 60
      : 0;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-black/50 backdrop-blur-[1px]" onClick={onClose} />
      <aside
        className="animate-drawer-in relative z-10 flex h-full w-full max-w-[490px] flex-col border-l"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-default)",
          boxShadow: "var(--shadow-drawer)",
        }}
      >
        {/* Top bar */}
        <div
          className="flex items-center justify-between gap-2 border-b px-5 py-3.5"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <span
              className="rounded px-1.5 py-0.5 font-mono-tabular text-[11px] font-medium"
              style={{
                backgroundColor: "var(--bg-elevated)",
                color: "var(--primary)",
                border: "1px solid var(--border-subtle)",
              }}
            >
              {taskId}
            </span>
            {task?.project && (
              <span className="truncate text-xs" style={{ color: "var(--ink-secondary)" }}>
                {task.project}
                {task.section ? ` · ${task.section}` : ""}
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
            aria-label="Close inspector"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
          {loading && (!task || task.id !== taskId) ? (
            <div className="space-y-3 py-6">
              <div className="h-7 w-3/4 animate-pulse rounded-lg" style={{ backgroundColor: "var(--bg-elevated)" }} />
              <div className="h-24 animate-pulse rounded-xl" style={{ backgroundColor: "var(--bg-elevated)" }} />
              <div className="h-40 animate-pulse rounded-xl" style={{ backgroundColor: "var(--bg-elevated)" }} />
            </div>
          ) : (
            task && (
              <>
                {/* Lifecycle & Session Controls */}
                <div
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-3"
                  style={{
                    backgroundColor: task.is_active ? "var(--live-soft)" : "var(--bg-elevated)",
                    borderColor: task.is_active ? "var(--live-border)" : "var(--border-subtle)",
                  }}
                >
                  <div className="flex items-center gap-2">
                    {task.is_active ? (
                      <>
                        <span className="h-2 w-2 rounded-full animate-live-dot" style={{ backgroundColor: "var(--live)" }} />
                        <span className="font-mono-tabular text-xs font-semibold" style={{ color: "var(--live)" }}>
                          {formatStopwatch(liveSec)}
                        </span>
                        <span className="text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                          active
                        </span>
                      </>
                    ) : task.completed ? (
                      <span className="font-mono-tabular text-xs font-semibold" style={{ color: "var(--live)" }}>
                        Completed
                      </span>
                    ) : (
                      <span className="font-mono-tabular text-xs" style={{ color: "var(--ink-secondary)" }}>
                        {task.queue_position
                          ? `Queue #${task.queue_position} of ${task.queue_length}`
                          : "Unscheduled"}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5">
                    {!task.completed && (
                      <>
                        {task.is_active ? (
                          <button
                            onClick={() => handleAction(() => api.pauseTask(task.id), "Session paused")}
                            disabled={saving}
                            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                            style={{ borderColor: "var(--border-default)" }}
                          >
                            <Pause className="h-3 w-3" />
                            Pause
                          </button>
                        ) : (
                          <button
                            onClick={() => handleAction(() => api.resumeTask(task.id), "Session started")}
                            disabled={saving}
                            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                            style={{ borderColor: "var(--live-border)", color: "var(--live)" }}
                          >
                            <Play className="h-3 w-3" />
                            {task.is_paused ? "Resume" : "Start"}
                          </button>
                        )}
                        <button
                          onClick={() => handleAction(() => api.markDone(task.id), "Marked complete")}
                          disabled={saving}
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold hover:brightness-110 cursor-pointer"
                          style={{ backgroundColor: "var(--live)", color: "#09140f" }}
                        >
                          <Check className="h-3 w-3 stroke-[2.5]" />
                          Done
                        </button>
                      </>
                    )}
                    {task.completed && (
                      <button
                        onClick={() => handleAction(() => api.markUndone(task.id), "Reopened task")}
                        disabled={saving}
                        className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                        style={{ borderColor: "var(--border-default)" }}
                      >
                        <RotateCcw className="h-3 w-3" />
                        Reopen
                      </button>
                    )}
                  </div>
                </div>

                {/* Today's scheduled placement */}
                {task.scheduled_today.length > 0 && (
                  <div className="space-y-1.5">
                    <span className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Scheduled Today
                    </span>
                    <div className="space-y-1.5">
                      {task.scheduled_today.map((slot, i) => (
                        <div
                          key={i}
                          className="flex items-center justify-between rounded-lg border px-3 py-2 font-mono-tabular text-xs"
                          style={{
                            backgroundColor: "var(--bg-elevated)",
                            borderColor: slot.violates_deadline_external
                              ? "var(--danger-border)"
                              : "var(--border-subtle)",
                          }}
                        >
                          <div className="flex items-center gap-2">
                            <Clock className="h-3.5 w-3.5" style={{ color: slot.track === "primary" ? "var(--primary)" : "var(--secondary)" }} />
                            <span>
                              {formatTimeHM(slot.start, timezone)} – {formatTimeHM(slot.end, timezone)}
                            </span>
                            {slot.is_segment && (
                              <span style={{ color: "var(--ink-muted)" }}>
                                (part {slot.segment_index}/{slot.total_segments})
                              </span>
                            )}
                          </div>
                          <span
                            className="rounded px-1.5 py-0.5 text-[10px] uppercase"
                            style={{
                              backgroundColor: slot.track === "primary" ? "var(--primary-soft)" : "var(--secondary-soft)",
                              color: slot.track === "primary" ? "var(--primary)" : "var(--secondary)",
                            }}
                          >
                            {slot.track}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Editable Fields */}
                <div className="space-y-3.5">
                  <div>
                    <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Title
                    </label>
                    <AutoResizeTextarea
                      minRows={1}
                      preventNewlineOnEnter
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      className="mt-1.5 w-full rounded-lg border px-3 py-2 text-sm font-medium leading-snug focus:border-[var(--primary)] focus:outline-none"
                      style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                    />
                  </div>

                  <div>
                    <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Description
                    </label>
                    <AutoResizeTextarea
                      minRows={3}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Add context, notes, or acceptance criteria…"
                      className="mt-1.5 w-full rounded-lg border px-3 py-2 text-xs leading-relaxed focus:border-[var(--primary)] focus:outline-none"
                      style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                        Estimate
                      </label>
                      <input
                        type="text"
                        value={duration}
                        onChange={(e) => setDuration(e.target.value)}
                        placeholder="e.g. 1h30m, 45m"
                        className="font-mono-tabular mt-1.5 w-full rounded-lg border px-3 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                    </div>
                    <div>
                      <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                        Track ({task.resolved_track})
                      </label>
                      <div className="mt-1.5 grid grid-cols-3 gap-1 rounded-lg border p-0.5" style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}>
                        {TRACKS.map((tr) => (
                          <button
                            key={tr.value}
                            type="button"
                            onClick={() => setTrack(tr.value)}
                            className="rounded-md py-1.5 text-[11px] font-medium transition-colors cursor-pointer"
                            style={{
                              backgroundColor: track === tr.value ? "var(--bg-hover)" : "transparent",
                              color: track === tr.value ? "var(--ink-primary)" : "var(--ink-muted)",
                            }}
                          >
                            {tr.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div>
                    <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Execution Mode
                    </label>
                    <div className="mt-1.5 grid grid-cols-3 gap-1.5">
                      {MODES.map((m) => (
                        <button
                          key={m.value}
                          type="button"
                          onClick={() => setMode(m.value)}
                          className="rounded-lg border px-2.5 py-2 text-left transition-colors cursor-pointer"
                          style={{
                            backgroundColor: mode === m.value ? "var(--primary-soft)" : "var(--bg-input)",
                            borderColor: mode === m.value ? "var(--primary-border)" : "var(--border-default)",
                          }}
                        >
                          <div className="text-xs font-semibold" style={{ color: mode === m.value ? "var(--primary)" : "var(--ink-primary)" }}>
                            {m.label}
                          </div>
                          <div className="mt-0.5 text-[10px] leading-tight" style={{ color: "var(--ink-muted)" }}>
                            {m.hint}
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <div className="flex items-center justify-between">
                        <label className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                          External Deadline
                        </label>
                        {externalDeadline && (
                          <button
                            type="button"
                            onClick={() => setExternalDeadline("")}
                            className="text-[10px] hover:underline cursor-pointer"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            Clear
                          </button>
                        )}
                      </div>
                      <input
                        type="datetime-local"
                        value={externalDeadline}
                        onChange={(e) => setExternalDeadline(e.target.value)}
                        className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                    </div>
                    <div>
                      <div className="flex items-center justify-between">
                        <label className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                          User Target
                        </label>
                        {userDeadline && (
                          <button
                            type="button"
                            onClick={() => setUserDeadline("")}
                            className="text-[10px] hover:underline cursor-pointer"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            Clear
                          </button>
                        )}
                      </div>
                      <input
                        type="datetime-local"
                        value={userDeadline}
                        onChange={(e) => setUserDeadline(e.target.value)}
                        className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                    </div>
                  </div>

                  {task.deadline_computed && (
                    <div className="flex items-center justify-between rounded-lg border px-3 py-2 text-[11px]" style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}>
                      <span style={{ color: "var(--ink-muted)" }}>Computed Backlog Deadline</span>
                      <span className="font-mono-tabular" style={{ color: "var(--secondary)" }}>
                        {formatDeadlineShort(task.deadline_computed, timezone)}
                      </span>
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                        Ref Token
                      </label>
                      <input
                        type="text"
                        value={refVal}
                        onChange={(e) => setRefVal(e.target.value)}
                        placeholder="e.g. api-schema"
                        className="font-mono-tabular mt-1.5 w-full rounded-lg border px-3 py-1.5 text-xs focus:border-[var(--primary)] focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                    </div>
                    <div>
                      <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                        Depends On (refs)
                      </label>
                      <input
                        type="text"
                        value={depends}
                        onChange={(e) => setDepends(e.target.value)}
                        placeholder="comma-separated"
                        className="font-mono-tabular mt-1.5 w-full rounded-lg border px-3 py-1.5 text-xs focus:border-[var(--primary)] focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                    </div>
                  </div>
                </div>

                {/* Task Graph Subtask Hierarchy */}
                <TaskSubtaskPanel
                  taskId={task.id}
                  project={task.project}
                  onMutated={onMutated}
                  onToast={onToast}
                />

                {/* Maestro Agent Delegation & Inline Task Composer */}
                <TaskAgentComposer
                  taskId={task.id}
                  project={task.project}
                  onTaskMutated={onMutated}
                  onToast={onToast}
                />

                {/* Dependency Links */}
                {(task.upstream.length > 0 || task.downstream.length > 0) && (
                  <div className="space-y-2 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      <GitBranch className="h-3.5 w-3.5" />
                      Dependencies
                    </div>
                    {task.upstream.map((u) => (
                      <div
                        key={u.ref}
                        className="flex items-center justify-between rounded-lg border px-3 py-2 text-xs"
                        style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="min-w-0">
                          <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                            Blocked by @{u.ref}
                          </span>
                          <div className="truncate font-medium">{u.task ? u.task.title : "Unresolved ref"}</div>
                        </div>
                        {u.task && (
                          <button
                            onClick={() => onSelectTask(u.task!.id)}
                            className="rounded p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                          >
                            <ArrowRight className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    ))}
                    {task.downstream.map((d) => (
                      <div
                        key={d.id}
                        className="flex items-center justify-between rounded-lg border px-3 py-2 text-xs"
                        style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="min-w-0">
                          <span className="font-mono-tabular text-[10px]" style={{ color: "var(--secondary)" }}>
                            Unlocks
                          </span>
                          <div className="truncate font-medium">{d.title}</div>
                        </div>
                        <button
                          onClick={() => onSelectTask(d.id)}
                          className="rounded p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                        >
                          <ArrowRight className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {/* Logged Work Sessions */}
                {task.sessions.length > 0 && (
                  <div className="space-y-2 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="flex items-center justify-between font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      <span>Logged Sessions ({task.sessions.length})</span>
                      <span>Total: {formatMinutes(task.actual_minutes)}</span>
                    </div>
                    <div className="space-y-1">
                      {task.sessions.map((s, idx) => (
                        <div
                          key={idx}
                          className="flex items-center justify-between rounded-lg border px-3 py-1.5 font-mono-tabular text-[11px]"
                          style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                        >
                          <span style={{ color: "var(--ink-secondary)" }}>
                            {formatTimeHM(s.start, timezone)} – {formatTimeHM(s.end, timezone)}
                          </span>
                          <span style={{ color: "var(--live)" }}>{formatMinutes(s.minutes)}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Danger zone */}
                <div className="border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
                  {!confirmDelete ? (
                    <button
                      onClick={() => setConfirmDelete(true)}
                      className="inline-flex items-center gap-1.5 text-xs font-medium opacity-75 transition-opacity hover:opacity-100 cursor-pointer"
                      style={{ color: "var(--danger)" }}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete task permanently…
                    </button>
                  ) : (
                    <div
                      className="flex items-center justify-between gap-2 rounded-xl border p-3 text-xs"
                      style={{ backgroundColor: "var(--danger-soft)", borderColor: "var(--danger-border)" }}
                    >
                      <div className="flex items-center gap-2" style={{ color: "var(--danger)" }}>
                        <AlertTriangle className="h-4 w-4 shrink-0" />
                        <span>Delete from source?</span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() => setConfirmDelete(false)}
                          className="rounded-md border px-2 py-1 text-[11px] cursor-pointer"
                          style={{ borderColor: "var(--border-default)", backgroundColor: "var(--bg-surface)" }}
                        >
                          Cancel
                        </button>
                        <button
                          onClick={handleDelete}
                          disabled={saving}
                          className="rounded-md px-2.5 py-1 text-[11px] font-semibold text-white cursor-pointer"
                          style={{ backgroundColor: "var(--danger)" }}
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )
          )}
        </div>

        {/* Sticky Footer Save Bar */}
        <div
          className="flex items-center justify-between border-t px-5 py-3.5"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
            {dirty ? "Unsaved changes" : "Synced with source"}
          </span>
          <div className="flex items-center gap-2">
            <button
              onClick={onClose}
              className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{ borderColor: "var(--border-default)" }}
            >
              Close
            </button>
            <button
              onClick={handleSave}
              disabled={!dirty || saving}
              className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-40 cursor-pointer"
              style={{ backgroundColor: "var(--primary)", color: "#111214" }}
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "Saving…" : "Save Changes"}
            </button>
          </div>
        </div>
      </aside>
    </div>
  );
}
