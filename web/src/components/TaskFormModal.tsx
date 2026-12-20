import { useState } from "react";
import { Plus, X } from "lucide-react";
import { api } from "../api/client";
import type { ExecutionMode, ExecutionTrack, ProjectInfo } from "../types";

interface TaskFormModalProps {
  open: boolean;
  projects: ProjectInfo[];
  onClose: () => void;
  onCreated: (taskId: string) => void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

const DURATION_PRESETS = ["15m", "30m", "45m", "1h", "90m", "2h", "3h"];

export function TaskFormModal({
  open,
  projects,
  onClose,
  onCreated,
  onToast,
}: TaskFormModalProps) {
  const [title, setTitle] = useState("");
  const [duration, setDuration] = useState("45m");
  const [project, setProject] = useState("");
  const [description, setDescription] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("atomic");
  const [track, setTrack] = useState<ExecutionTrack>("auto");
  const [externalDeadline, setExternalDeadline] = useState("");
  const [userDeadline, setUserDeadline] = useState("");
  const [refVal, setRefVal] = useState("");
  const [depends, setDepends] = useState("");
  const [tab, setTab] = useState("");
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const selectedProject = project || projects[0]?.name || "";

  const reset = () => {
    setTitle("");
    setDuration("45m");
    setDescription("");
    setMode("atomic");
    setTrack("auto");
    setExternalDeadline("");
    setUserDeadline("");
    setRefVal("");
    setDepends("");
    setTab("");
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      onToast("error", "Title is required");
      return;
    }
    setSubmitting(true);
    try {
      const res = await api.createTask({
        title: title.trim(),
        duration: duration.trim(),
        project: selectedProject || undefined,
        tab: tab.trim() || undefined,
        description: description.trim() || undefined,
        external_deadline: externalDeadline || undefined,
        user_deadline: userDeadline || undefined,
        mode,
        track,
        ref: refVal.trim() || undefined,
        depends: depends.trim() || undefined,
      });
      onToast("success", "Task created", `${res.title} (${res.task_id})`);
      reset();
      onCreated(res.task_id);
      onClose();
    } catch (err) {
      onToast("error", "Unable to create task", err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-black/65 backdrop-blur-xs" onClick={onClose} />
      <form
        onSubmit={handleSubmit}
        className="animate-modal-in relative z-10 flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-default)",
          boxShadow: "var(--shadow-modal)",
        }}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between border-b px-5 py-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div>
            <h2 className="text-sm font-semibold">New Task</h2>
            <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
              Writes directly to the project source and reflows your schedule.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Fields */}
        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Task Title *
            </label>
            <input
              type="text"
              required
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Ship keyboard command palette"
              className="mt-1.5 w-full rounded-lg border px-3 py-2 text-sm focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          {/* Duration with quick presets */}
          <div>
            <div className="flex items-center justify-between">
              <label className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Duration Estimate *
              </label>
              <div className="flex flex-wrap gap-1">
                {DURATION_PRESETS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setDuration(p)}
                    className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px] transition-colors cursor-pointer"
                    style={{
                      backgroundColor: duration === p ? "var(--primary-soft)" : "var(--bg-elevated)",
                      color: duration === p ? "var(--primary)" : "var(--ink-muted)",
                      border: `1px solid ${duration === p ? "var(--primary-border)" : "var(--border-subtle)"}`,
                    }}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
            <input
              type="text"
              required
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
              placeholder="e.g. 45m, 1h30m, 2h"
              className="font-mono-tabular mt-1.5 w-full rounded-lg border px-3 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Project
              </label>
              <select
                value={selectedProject}
                onChange={(e) => setProject(e.target.value)}
                className="mt-1.5 w-full rounded-lg border px-2.5 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)", color: "var(--ink-primary)" }}
              >
                {projects.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.priority !== null ? `P${p.priority} · ` : ""}
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Track
              </label>
              <div className="mt-1.5 grid grid-cols-3 gap-1 rounded-lg border p-0.5" style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}>
                {(["auto", "primary", "secondary"] as const).map((tr) => (
                  <button
                    key={tr}
                    type="button"
                    onClick={() => setTrack(tr)}
                    className="rounded-md py-1.5 text-[11px] font-medium capitalize cursor-pointer"
                    style={{
                      backgroundColor: track === tr ? "var(--bg-hover)" : "transparent",
                      color: track === tr ? "var(--ink-primary)" : "var(--ink-muted)",
                    }}
                  >
                    {tr}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Execution mode */}
          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Execution Mode
            </label>
            <div className="mt-1.5 grid grid-cols-3 gap-1.5">
              {(
                [
                  { v: "atomic", l: "Atomic", d: "Uninterrupted" },
                  { v: "contiguous_preferred", l: "Contiguous", d: "Split if needed" },
                  { v: "flex", l: "Flex", d: "Chunkable" },
                ] as const
              ).map((m) => (
                <button
                  key={m.v}
                  type="button"
                  onClick={() => setMode(m.v)}
                  className="rounded-lg border px-2.5 py-2 text-left cursor-pointer"
                  style={{
                    backgroundColor: mode === m.v ? "var(--primary-soft)" : "var(--bg-input)",
                    borderColor: mode === m.v ? "var(--primary-border)" : "var(--border-default)",
                  }}
                >
                  <div className="text-xs font-semibold" style={{ color: mode === m.v ? "var(--primary)" : "var(--ink-primary)" }}>
                    {m.l}
                  </div>
                  <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                    {m.d}
                  </div>
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                External Deadline
              </label>
              <input
                type="datetime-local"
                value={externalDeadline}
                onChange={(e) => setExternalDeadline(e.target.value)}
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                User Target
              </label>
              <input
                type="datetime-local"
                value={userDeadline}
                onChange={(e) => setUserDeadline(e.target.value)}
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
          </div>

          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Description
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
              placeholder="Optional notes…"
              className="mt-1.5 w-full rounded-lg border px-3 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          <div className="grid grid-cols-3 gap-2.5">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Ref
              </label>
              <input
                type="text"
                value={refVal}
                onChange={(e) => setRefVal(e.target.value)}
                placeholder="short-id"
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Depends On
              </label>
              <input
                type="text"
                value={depends}
                onChange={(e) => setDepends(e.target.value)}
                placeholder="ref1, ref2"
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Section / Tab
              </label>
              <input
                type="text"
                value={tab}
                onChange={(e) => setTab(e.target.value)}
                placeholder="default"
                className="mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
          </div>
        </div>

        {/* Footer */}
        <div
          className="flex items-center justify-end gap-2 border-t px-5 py-3.5"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
            style={{ borderColor: "var(--border-default)" }}
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-50 cursor-pointer"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
            {submitting ? "Creating…" : "Create Task"}
          </button>
        </div>
      </form>
    </div>
  );
}
