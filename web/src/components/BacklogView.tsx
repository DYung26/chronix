import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  Check,
  Clock,
  GitBranch,
  Layers,
  Pause,
  Play,
  Plus,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type {
  DeadlinePreviewItem,
  ProjectInfo,
  TaskItem,
  TaskSortOption,
  UrgencyTier,
} from "../types";
import { formatDeadlineShort, formatMinutes } from "../lib/format";

interface BacklogViewProps {
  projects: ProjectInfo[];
  initialProject?: string;
  refreshKey: number;
  timezone: string;
  busyTaskId: string | null;
  onSelectTask: (id: string) => void;
  onOpenTaskGraph?: (rootTaskId: string) => void;
  onQuickDone: (id: string) => void;
  onQuickUndone: (id: string) => void;
  onQuickResume: (id: string) => void;
  onQuickPause: (id: string) => void;
  onNewTask: () => void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
  onMutated: () => void;
}

const SORT_OPTIONS: Array<{ value: TaskSortOption; label: string; subtitle: string }> = [
  {
    value: "updated_desc",
    label: "Latest Modified",
    subtitle: "Newest modified tasks at the top",
  },
  {
    value: "created_desc",
    label: "Latest Added",
    subtitle: "Newest added tasks at the top",
  },
  {
    value: "priority",
    label: "Priority",
    subtitle: "Highest priority tasks first",
  },
  {
    value: "due_date",
    label: "Due Date",
    subtitle: "Soonest deadlines first",
  },
  {
    value: "title_asc",
    label: "Title (A → Z)",
    subtitle: "Alphabetical by task title",
  },
];

function parseIsoMs(val?: string | null): number | null {
  if (!val) return null;
  const ms = Date.parse(val);
  return Number.isNaN(ms) ? null : ms;
}

function sortTasks(items: TaskItem[], sortBy: TaskSortOption): TaskItem[] {
  const copy = [...items];
  copy.sort((a, b) => {
    if (sortBy === "updated_desc") {
      const aTs = parseIsoMs(a.updated_at ?? a.created_at ?? a.created);
      const bTs = parseIsoMs(b.updated_at ?? b.created_at ?? b.created);
      if (aTs !== null && bTs !== null && aTs !== bTs) return bTs - aTs;
      if (aTs !== null && bTs === null) return -1;
      if (aTs === null && bTs !== null) return 1;
      const aCr = parseIsoMs(a.created_at ?? a.created);
      const bCr = parseIsoMs(b.created_at ?? b.created);
      if (aCr !== null && bCr !== null && aCr !== bCr) return bCr - aCr;
      return a.title.localeCompare(b.title);
    }
    if (sortBy === "created_desc") {
      const aCr = parseIsoMs(a.created_at ?? a.created);
      const bCr = parseIsoMs(b.created_at ?? b.created);
      if (aCr !== null && bCr !== null && aCr !== bCr) return bCr - aCr;
      if (aCr !== null && bCr === null) return -1;
      if (aCr === null && bCr !== null) return 1;
      const aUp = parseIsoMs(a.updated_at);
      const bUp = parseIsoMs(b.updated_at);
      if (aUp !== null && bUp !== null && aUp !== bUp) return bUp - aUp;
      return a.title.localeCompare(b.title);
    }
    if (sortBy === "priority") {
      const aP = a.priority ?? Number.MAX_SAFE_INTEGER;
      const bP = b.priority ?? Number.MAX_SAFE_INTEGER;
      if (aP !== bP) return aP - bP;
      const aQ = a.queue_position ?? Number.MAX_SAFE_INTEGER;
      const bQ = b.queue_position ?? Number.MAX_SAFE_INTEGER;
      if (aQ !== bQ) return aQ - bQ;
      return a.title.localeCompare(b.title);
    }
    if (sortBy === "due_date") {
      const aDue = parseIsoMs(a.effective_deadline);
      const bDue = parseIsoMs(b.effective_deadline);
      if (aDue !== null && bDue !== null && aDue !== bDue) return aDue - bDue;
      if (aDue !== null && bDue === null) return -1;
      if (aDue === null && bDue !== null) return 1;
      const aP = a.priority ?? Number.MAX_SAFE_INTEGER;
      const bP = b.priority ?? Number.MAX_SAFE_INTEGER;
      if (aP !== bP) return aP - bP;
      return a.title.localeCompare(b.title);
    }
    const cmp = a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
    return cmp !== 0 ? cmp : a.id.localeCompare(b.id);
  });
  return copy;
}

const TIER_META: Record<UrgencyTier, { label: string; color: string; bg: string }> = {
  hard: { label: "External", color: "var(--danger)", bg: "var(--danger-soft)" },
  soft: { label: "Target", color: "var(--warn)", bg: "var(--warn-soft)" },
  computed: { label: "Computed", color: "var(--secondary)", bg: "var(--secondary-soft)" },
  ageing: { label: "Ageing", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
  completed: { label: "Done", color: "var(--live)", bg: "var(--live-soft)" },
};

export function BacklogView({
  projects,
  initialProject = "",
  refreshKey,
  timezone,
  busyTaskId,
  onSelectTask,
  onOpenTaskGraph,
  onQuickDone,
  onQuickUndone,
  onQuickResume,
  onQuickPause,
  onNewTask,
  onToast,
  onMutated,
}: BacklogViewProps) {
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [status, setStatus] = useState<"incomplete" | "complete" | "all">("incomplete");
  const [project, setProject] = useState<string>(initialProject);
  const [taskCategory, setTaskCategory] = useState<string>("all");

  useEffect(() => {
    setProject(initialProject);
  }, [initialProject]);
  const [track, setTrack] = useState<string>("all");
  const [mode, setMode] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState<TaskSortOption>("updated_desc");
  const [groupBy, setGroupBy] = useState<"queue" | "project">("queue");

  // Deadline backfill modal state
  const [backfillOpen, setBackfillOpen] = useState(false);
  const [backfillLoading, setBackfillLoading] = useState(false);
  const [backfillApplying, setBackfillApplying] = useState(false);
  const [previewItems, setPreviewItems] = useState<DeadlinePreviewItem[]>([]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .listTasks({
        status,
        project: project || undefined,
        task_category: taskCategory,
        track,
        mode,
        q: query.trim() || undefined,
        sort: sortBy,
      })
      .then((res) => {
        if (active) setTasks(res.tasks);
      })
      .catch(() => {})
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [status, project, taskCategory, track, mode, query, sortBy, refreshKey]);

  const activeSortMeta =
    SORT_OPTIONS.find((opt) => opt.value === sortBy) ?? SORT_OPTIONS[0];

  const sortedTasks = useMemo(() => sortTasks(tasks, sortBy), [tasks, sortBy]);

  const grouped = useMemo(() => {
    if (groupBy === "queue") {
      return [{ label: `Backlog · ${activeSortMeta.label}`, items: sortedTasks }];
    }
    const map = new Map<string, TaskItem[]>();
    for (const t of sortedTasks) {
      const k = t.project || "Unassigned";
      const list = map.get(k) || [];
      list.push(t);
      map.set(k, list);
    }
    return Array.from(map.entries()).map(([label, items]) => ({ label, items }));
  }, [sortedTasks, groupBy, activeSortMeta.label]);

  const openBackfillPreview = async () => {
    setBackfillOpen(true);
    setBackfillLoading(true);
    try {
      const res = await api.previewDeadlines(
        project ? "project" : "all",
        project || undefined
      );
      setPreviewItems(res.preview);
    } catch (err) {
      onToast("error", "Preview failed", err instanceof Error ? err.message : String(err));
      setBackfillOpen(false);
    } finally {
      setBackfillLoading(false);
    }
  };

  const applyBackfill = async () => {
    setBackfillApplying(true);
    try {
      const res = await api.applyDeadlines(
        project ? "project" : "all",
        project || undefined
      );
      onToast("success", `Backfilled ${res.updated} computed deadline(s)`);
      setBackfillOpen(false);
      onMutated();
    } catch (err) {
      onToast("error", "Backfill failed", err instanceof Error ? err.message : String(err));
    } finally {
      setBackfillApplying(false);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-5 px-4 py-5 sm:px-7 sm:py-6 lg:h-full lg:overflow-hidden">
      {/* Header */}
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[38px]">
            Backlog &amp; Queue
          </h1>
          <p className="mt-1.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            {activeSortMeta.subtitle}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={openBackfillPreview}
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
            }}
          >
            <Sparkles className="h-3.5 w-3.5" style={{ color: "var(--secondary)" }} />
            Backfill Deadlines
          </button>

          <button
            onClick={onNewTask}
            className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 cursor-pointer"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
            New Task
          </button>
        </div>
      </header>

      {/* Filter Instrument Bar */}
      <div
        className="flex shrink-0 flex-wrap items-center gap-2.5 rounded-2xl border p-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-subtle)",
        }}
      >
        <div
          className="flex min-w-[200px] flex-1 items-center gap-2 rounded-lg border px-3 py-1.5"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
          }}
        >
          <Search className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search title, ID, ref, or description…"
            className="w-full bg-transparent text-xs focus:outline-none"
          />
          {query && (
            <button onClick={() => setQuery("")} className="opacity-60 hover:opacity-100 cursor-pointer">
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        {/* Status toggle */}
        <div
          className="flex items-center rounded-lg border p-0.5"
          style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
        >
          {(["incomplete", "complete", "all"] as const).map((s) => (
            <button
              key={s}
              onClick={() => setStatus(s)}
              className="rounded-md px-2.5 py-1 text-xs font-medium capitalize cursor-pointer"
              style={{
                backgroundColor: status === s ? "var(--bg-hover)" : "transparent",
                color: status === s ? "var(--ink-primary)" : "var(--ink-muted)",
              }}
            >
              {s === "incomplete" ? "Open" : s === "complete" ? "Done" : "All"}
            </button>
          ))}
        </div>

        <select
          value={project}
          onChange={(e) => setProject(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="">All Projects</option>
          <option value="no_project">No Project (Unattached)</option>
          {projects.map((p) => (
            <option key={p.name} value={p.name}>
              {p.priority !== null ? `P${p.priority} · ` : ""}
              {p.name}
            </option>
          ))}
        </select>

        <select
          value={taskCategory}
          onChange={(e) => setTaskCategory(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="all">All Categories</option>
          <option value="directory">Directory</option>
          <option value="non_directory">Non-Directory</option>
          <option value="no_project">No Project</option>
        </select>

        <select
          value={track}
          onChange={(e) => setTrack(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="all">All Tracks</option>
          <option value="primary">Primary Track</option>
          <option value="secondary">Secondary Track</option>
        </select>

        <select
          value={mode}
          onChange={(e) => setMode(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="all">All Modes</option>
          <option value="atomic">Atomic</option>
          <option value="flex">Flex</option>
          <option value="contiguous_preferred">Contiguous</option>
        </select>

        {/* Sort */}
        <div
          className="flex items-center gap-1.5 rounded-lg border px-2 py-1"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <ArrowUpDown className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
          <select
            aria-label="Sort backlog tasks"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as TaskSortOption)}
            className="bg-transparent py-0.5 text-xs focus:outline-none cursor-pointer"
            style={{
              backgroundColor: "var(--bg-input)",
              color: "var(--ink-primary)",
            }}
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                Sort: {opt.label}
              </option>
            ))}
          </select>
        </div>

        {/* Grouping */}
        <div
          className="flex items-center rounded-lg border p-0.5"
          style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
        >
          <button
            onClick={() => setGroupBy("queue")}
            className="rounded-md px-2.5 py-1 text-xs font-medium cursor-pointer"
            style={{
              backgroundColor: groupBy === "queue" ? "var(--bg-hover)" : "transparent",
              color: groupBy === "queue" ? "var(--ink-primary)" : "var(--ink-muted)",
            }}
          >
            Queue
          </button>
          <button
            onClick={() => setGroupBy("project")}
            className="rounded-md px-2.5 py-1 text-xs font-medium cursor-pointer"
            style={{
              backgroundColor: groupBy === "project" ? "var(--bg-hover)" : "transparent",
              color: groupBy === "project" ? "var(--ink-primary)" : "var(--ink-muted)",
            }}
          >
            By Project
          </button>
        </div>
      </div>

      {/* Task Groups */}
      {loading && tasks.length === 0 ? (
        <div
          className="h-64 animate-pulse rounded-2xl border"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        />
      ) : tasks.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-2xl border py-16 text-center"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <Layers className="h-7 w-7 opacity-35" />
          <p className="mt-3 text-sm font-medium">No matching tasks</p>
          <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
            Try adjusting filters or create a new task.
          </p>
        </div>
      ) : (
        <div className="space-y-4 lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:pr-0.5">
          {grouped.map((g) => (
            <section
              key={g.label}
              className="overflow-hidden rounded-2xl border"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: "var(--border-subtle)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <div
                className="flex items-center justify-between border-b px-4 py-2.5"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <span className="font-mono-tabular text-[11px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  {g.label}
                </span>
                <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                  {g.items.length} {g.items.length === 1 ? "task" : "tasks"}
                </span>
              </div>

              <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                {g.items.map((t) => {
                  const tier = TIER_META[t.urgency_tier];
                  const isBusy = busyTaskId === t.id;
                  return (
                    <div
                      key={t.id}
                      onClick={() => onSelectTask(t.id)}
                      className="group flex cursor-pointer items-center gap-3 px-4 py-3 transition-colors hover:bg-[var(--bg-hover)]"
                      style={{ borderColor: "var(--border-subtle)" }}
                    >
                      {/* Complete checkbox */}
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          if (t.completed) onQuickUndone(t.id);
                          else onQuickDone(t.id);
                        }}
                        disabled={isBusy}
                        className="flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-md border transition-colors cursor-pointer"
                        style={{
                          backgroundColor: t.completed ? "var(--live)" : "transparent",
                          borderColor: t.completed ? "var(--live)" : "var(--border-strong)",
                          color: "#09140f",
                        }}
                        title={t.completed ? "Mark incomplete" : "Mark complete"}
                      >
                        {t.completed && <Check className="h-3 w-3 stroke-[3]" />}
                      </button>

                      {/* Queue rank */}
                      <div className="w-8 shrink-0 font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {t.queue_position ? `#${t.queue_position}` : "—"}
                      </div>

                      {/* Title & meta */}
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          {t.is_active && (
                            <span
                              className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 font-mono-tabular text-[9px] font-semibold uppercase"
                              style={{ backgroundColor: "var(--live-soft)", color: "var(--live)" }}
                            >
                              <span className="h-1.5 w-1.5 rounded-full bg-current animate-live-dot" />
                              Active
                            </span>
                          )}
                          <span
                            className={`truncate text-[13px] font-medium ${t.completed ? "line-through opacity-55" : ""}`}
                          >
                            {t.title}
                          </span>
                          {t.ref && (
                            <span
                              className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                              style={{
                                backgroundColor: "var(--bg-elevated)",
                                color: "var(--ink-secondary)",
                                border: "1px solid var(--border-subtle)",
                              }}
                            >
                              @{t.ref}
                            </span>
                          )}
                          {t.subtask_summary && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenTaskGraph?.(t.id);
                              }}
                              title="Open Task Graph for this top-level task"
                              className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono-tabular text-[10px] font-semibold transition-colors hover:brightness-110 cursor-pointer"
                              style={{
                                backgroundColor: "var(--primary-soft)",
                                color: "var(--primary)",
                                border: "1px solid var(--primary-border)",
                              }}
                            >
                              <GitBranch className="h-2.5 w-2.5" />
                              {t.subtask_summary.done}/{t.subtask_summary.total} subtasks
                            </button>
                          )}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                          <span>{t.project || "No Project"}</span>
                          {t.task_category && t.task_category !== "directory" && (
                            <span
                              className="rounded px-1.5 py-0.2 font-mono-tabular text-[9px] uppercase"
                              style={{
                                backgroundColor: "var(--secondary-soft)",
                                color: "var(--secondary)",
                              }}
                            >
                              {t.task_category === "no_project" ? "no project" : "non-dir"}
                            </span>
                          )}
                          {t.priority !== null && (
                            <span className="font-mono-tabular" style={{ color: "var(--primary)" }}>
                              P{t.priority}
                            </span>
                          )}
                          {t.section && <span>· {t.section}</span>}
                          <span className="font-mono-tabular">· {t.id}</span>
                          {t.depends_on.length > 0 && (
                            <span className="font-mono-tabular">
                              · depends: {t.depends_on.join(", ")}
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Right metadata badges */}
                      <div className="hidden items-center gap-2 md:flex">
                        <span
                          className="rounded px-2 py-0.5 font-mono-tabular text-[10px] font-medium"
                          style={{
                            backgroundColor:
                              t.resolved_track === "primary" ? "var(--primary-soft)" : "var(--secondary-soft)",
                            color: t.resolved_track === "primary" ? "var(--primary)" : "var(--secondary)",
                          }}
                        >
                          {t.resolved_track === "primary" ? "PRI" : "SEC"}
                        </span>

                        <span
                          className="rounded px-2 py-0.5 font-mono-tabular text-[10px]"
                          style={{ backgroundColor: tier.bg, color: tier.color }}
                        >
                          {tier.label}
                        </span>

                        <span
                          className="flex w-28 items-center justify-end gap-1 font-mono-tabular text-[11px]"
                          style={{ color: t.is_overdue ? "var(--danger)" : "var(--ink-secondary)" }}
                        >
                          {t.is_overdue && <AlertTriangle className="h-3 w-3 shrink-0" />}
                          {formatDeadlineShort(t.effective_deadline, timezone)}
                        </span>

                        <span className="flex w-16 items-center justify-end gap-1 font-mono-tabular text-xs font-medium">
                          <Clock className="h-3 w-3 opacity-50" />
                          {formatMinutes(t.completed ? t.duration_minutes : t.remaining_minutes)}
                        </span>
                      </div>

                      {/* Quick session action */}
                      {!t.completed && (
                        <div
                          className="flex shrink-0 items-center opacity-0 transition-opacity group-hover:opacity-100"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {t.is_active ? (
                            <button
                              onClick={() => onQuickPause(t.id)}
                              disabled={isBusy}
                              title="Pause session"
                              className="rounded-md border p-1.5 hover:bg-[var(--bg-surface)] cursor-pointer"
                              style={{ borderColor: "var(--border-default)", color: "var(--warn)" }}
                            >
                              <Pause className="h-3 w-3" />
                            </button>
                          ) : (
                            <button
                              onClick={() => onQuickResume(t.id)}
                              disabled={isBusy}
                              title="Start work session"
                              className="rounded-md border p-1.5 hover:bg-[var(--bg-surface)] cursor-pointer"
                              style={{ borderColor: "var(--border-default)", color: "var(--live)" }}
                            >
                              <Play className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}

      {/* Deadline Backfill Modal */}
      {backfillOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="fixed inset-0 bg-black/65 backdrop-blur-xs" onClick={() => setBackfillOpen(false)} />
          <div
            className="animate-modal-in relative z-10 flex max-h-[82vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
              boxShadow: "var(--shadow-modal)",
            }}
          >
            <div className="flex items-center justify-between border-b px-5 py-4" style={{ borderColor: "var(--border-subtle)" }}>
              <div>
                <h2 className="text-sm font-semibold">Backfill Computed Deadlines</h2>
                <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
                  Assigns `deadline_computed` to undated tasks {project ? `in ${project}` : "across all projects"}.
                </p>
              </div>
              <button onClick={() => setBackfillOpen(false)} className="rounded p-1 hover:bg-[var(--bg-hover)] cursor-pointer">
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5">
              {backfillLoading ? (
                <div className="py-10 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                  Computing backlog deadlines…
                </div>
              ) : previewItems.length === 0 ? (
                <div className="py-10 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                  Every eligible task already has a deadline set.
                </div>
              ) : (
                <div className="space-y-2">
                  {previewItems.map((item) => (
                    <div
                      key={item.task_id}
                      className="flex items-center justify-between gap-3 rounded-xl border px-3 py-2.5 text-xs"
                      style={{
                        backgroundColor: "var(--bg-elevated)",
                        borderColor: "var(--border-subtle)",
                      }}
                    >
                      <div className="min-w-0">
                        <div className="truncate font-medium">{item.title}</div>
                        <div className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                          {item.task_id} {item.document_title ? `· ${item.document_title}` : ""}
                        </div>
                      </div>
                      <span className="shrink-0 font-mono-tabular text-[11px]" style={{ color: "var(--secondary)" }}>
                        {formatDeadlineShort(item.computed_deadline, timezone)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t px-5 py-3.5" style={{ borderColor: "var(--border-subtle)" }}>
              <button
                onClick={() => setBackfillOpen(false)}
                className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                style={{ borderColor: "var(--border-default)" }}
              >
                Cancel
              </button>
              <button
                onClick={applyBackfill}
                disabled={backfillLoading || backfillApplying || previewItems.length === 0}
                className="rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-45 cursor-pointer"
                style={{ backgroundColor: "var(--primary)", color: "#111214" }}
              >
                {backfillApplying ? "Applying…" : `Apply to ${previewItems.length} task(s)`}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
