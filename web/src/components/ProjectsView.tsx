import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  FolderKanban,
  HardDrive,
  ListTodo,
  RefreshCw,
  TableProperties,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { ProjectInfo, SyncConflict } from "../types";
import { formatMinutes } from "../lib/format";

interface ProjectsViewProps {
  projects: ProjectInfo[];
  conflicts: SyncConflict[];
  onSyncProject: (name: string) => void;
  onSyncAll: () => void;
  onViewProjectTasks: (name: string) => void;
  syncing: boolean;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

export function ProjectsView({
  projects,
  conflicts,
  onSyncProject,
  onSyncAll,
  onViewProjectTasks,
  syncing,
  onToast,
}: ProjectsViewProps) {
  const [tabsModal, setTabsModal] = useState<{
    projectName: string;
    loading: boolean;
    tabs: Array<{
      title: string | null;
      tab_id: string;
      has_task_section: boolean;
      excluded_from_auto_select: boolean;
    }>;
  } | null>(null);

  const inspectTabs = async (projectName: string) => {
    setTabsModal({ projectName, loading: true, tabs: [] });
    try {
      const res = await api.listProjectTabs(projectName);
      setTabsModal({ projectName, loading: false, tabs: res.tabs });
    } catch (err) {
      onToast("error", "Unable to inspect tabs", err instanceof Error ? err.message : String(err));
      setTabsModal(null);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-6 px-4 py-5 sm:px-7 sm:py-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[38px]">
            Projects &amp; Sync
          </h1>
          <p className="mt-1.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            Configured sources ordered by scheduling priority
          </p>
        </div>

        <button
          onClick={onSyncAll}
          disabled={syncing}
          className="flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-default)",
          }}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
          Sync All Projects
        </button>
      </header>

      {/* Cross-Source Sync Conflicts Center */}
      {conflicts.length > 0 && (
        <section
          className="rounded-2xl border p-5"
          style={{
            backgroundColor: "var(--danger-soft)",
            borderColor: "var(--danger-border)",
          }}
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4" style={{ color: "var(--danger)" }} />
            <h2 className="text-sm font-semibold" style={{ color: "var(--danger)" }}>
              Cross-Source Sync Conflicts ({conflicts.length})
            </h2>
          </div>
          <p className="mt-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
            These tasks disagree across Google Docs and local files, so they are excluded from scheduling until reconciled.
          </p>

          <div className="mt-4 space-y-3">
            {conflicts.map((conflict) => (
              <div
                key={conflict.task_id}
                className="rounded-xl border p-4"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  borderColor: "var(--border-default)",
                }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono-tabular text-xs font-semibold" style={{ color: "var(--primary)" }}>
                    Task ID: {conflict.task_id}
                  </span>
                  <div className="flex flex-wrap gap-1">
                    {conflict.diff_fields.map((f) => (
                      <span
                        key={f}
                        className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                        style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                      >
                        diff: {f}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                  {conflict.versions.map((ver, idx) => (
                    <div
                      key={idx}
                      className="rounded-lg border p-3 text-xs"
                      style={{
                        backgroundColor: "var(--bg-elevated)",
                        borderColor: "var(--border-subtle)",
                      }}
                    >
                      <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--secondary)" }}>
                        {ver.source} · {ver.project}
                      </div>
                      <div className="mt-1 font-semibold">{ver.task.title}</div>
                      <div className="mt-1.5 space-y-0.5 font-mono-tabular text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                        <div>Duration: {ver.task.duration}</div>
                        <div>Completed: {String(ver.task.completed)}</div>
                        <div>Mode: {ver.task.execution_mode} · Track: {ver.task.track}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Project Cards Grid */}
      {projects.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-2xl border py-20 text-center"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <FolderKanban className="h-7 w-7 opacity-35" />
          <p className="mt-3 text-sm font-medium">No projects configured</p>
          <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
            Add projects to ~/.config/chronix/config.toml or launch with --demo.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {projects.map((p) => {
            const pct =
              p.counts.total > 0 ? Math.round((p.counts.completed / p.counts.total) * 100) : 0;
            const hasGoogleDoc = p.sources.some((s) => s.type === "google_docs");

            return (
              <div
                key={p.name}
                className="flex flex-col justify-between rounded-2xl border p-5"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  borderColor: "var(--border-subtle)",
                  boxShadow: "var(--shadow-card)",
                }}
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        {p.priority !== null ? (
                          <span
                            className="rounded-md px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold"
                            style={{
                              backgroundColor: "var(--primary-soft)",
                              color: "var(--primary)",
                              border: "1px solid var(--primary-border)",
                            }}
                          >
                            P{p.priority}
                          </span>
                        ) : (
                          <span
                            className="rounded-md px-1.5 py-0.5 font-mono-tabular text-[10px]"
                            style={{ backgroundColor: "var(--bg-hover)", color: "var(--ink-muted)" }}
                          >
                            Unranked
                          </span>
                        )}
                        <span
                          className="inline-flex items-center gap-1 font-mono-tabular text-[10px]"
                          style={{ color: p.synced ? "var(--live)" : "var(--ink-muted)" }}
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          {p.synced ? "Synced" : "Not synced"}
                        </span>
                      </div>
                      <h2 className="mt-2 truncate text-base font-semibold tracking-tight">
                        {p.name}
                      </h2>
                    </div>

                    <button
                      onClick={() => onSyncProject(p.name)}
                      disabled={syncing}
                      title={`Sync ${p.name}`}
                      className="rounded-lg border p-2 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
                      style={{ borderColor: "var(--border-default)", color: "var(--ink-secondary)" }}
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
                    </button>
                  </div>

                  {/* Progress Bar */}
                  <div className="mt-4">
                    <div className="flex items-center justify-between font-mono-tabular text-[11px]">
                      <span style={{ color: "var(--ink-secondary)" }}>
                        {p.counts.completed}/{p.counts.total} complete
                      </span>
                      <span style={{ color: "var(--ink-muted)" }}>{pct}%</span>
                    </div>
                    <div
                      className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full"
                      style={{ backgroundColor: "var(--bg-hover)" }}
                    >
                      <div
                        className="h-full rounded-full transition-all duration-500"
                        style={{ width: `${pct}%`, backgroundColor: "var(--primary)" }}
                      />
                    </div>
                  </div>

                  {/* Telemetry stats */}
                  <div className="mt-4 grid grid-cols-3 gap-2">
                    <div
                      className="rounded-lg border px-2.5 py-2"
                      style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Open
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold">{p.counts.incomplete}</div>
                    </div>
                    <div
                      className="rounded-lg border px-2.5 py-2"
                      style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Remaining
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold">
                        {formatMinutes(p.counts.remaining_minutes)}
                      </div>
                    </div>
                    <div
                      className="rounded-lg border px-2.5 py-2"
                      style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        Overdue
                      </div>
                      <div
                        className="font-mono-tabular text-sm font-semibold"
                        style={{ color: p.counts.overdue > 0 ? "var(--danger)" : "var(--ink-primary)" }}
                      >
                        {p.counts.overdue}
                      </div>
                    </div>
                  </div>

                  {/* Sources list */}
                  <div className="mt-4 space-y-1.5">
                    {p.sources.map((src, idx) => (
                      <div
                        key={idx}
                        className="flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-[11px]"
                        style={{
                          backgroundColor: "var(--bg-input)",
                          borderColor: "var(--border-subtle)",
                        }}
                      >
                        {src.type === "google_docs" ? (
                          <FileText className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--secondary)" }} />
                        ) : (
                          <HardDrive className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--primary)" }} />
                        )}
                        <span className="truncate font-mono-tabular" style={{ color: "var(--ink-secondary)" }}>
                          {src.source_id}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="mt-4 flex flex-col gap-2 border-t pt-3" style={{ borderColor: "var(--border-subtle)" }}>
                  <button
                    onClick={() => onViewProjectTasks(p.name)}
                    className="flex w-full items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold hover:bg-[var(--bg-hover)] cursor-pointer"
                    style={{
                      borderColor: "var(--primary-border)",
                      backgroundColor: "var(--primary-soft)",
                      color: "var(--primary)",
                    }}
                  >
                    <ListTodo className="h-3.5 w-3.5" />
                    View Tasks ({p.counts.incomplete} open)
                  </button>
                  {hasGoogleDoc && (
                    <button
                      onClick={() => inspectTabs(p.name)}
                      className="flex w-full items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{ borderColor: "var(--border-default)", color: "var(--ink-secondary)" }}
                    >
                      <TableProperties className="h-3.5 w-3.5" />
                      Inspect Google Doc Tabs
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Tabs Inspector Modal */}
      {tabsModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="fixed inset-0 bg-black/65 backdrop-blur-xs" onClick={() => setTabsModal(null)} />
          <div
            className="animate-modal-in relative z-10 w-full max-w-md rounded-2xl border p-5"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
              boxShadow: "var(--shadow-modal)",
            }}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Tabs in {tabsModal.projectName}</h2>
              <button onClick={() => setTabsModal(null)} className="rounded p-1 hover:bg-[var(--bg-hover)] cursor-pointer">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mt-4 space-y-2">
              {tabsModal.loading ? (
                <p className="py-6 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                  Fetching document tabs…
                </p>
              ) : tabsModal.tabs.length === 0 ? (
                <p className="py-6 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                  No tabs found.
                </p>
              ) : (
                tabsModal.tabs.map((tab) => (
                  <div
                    key={tab.tab_id}
                    className="flex items-center justify-between rounded-xl border px-3 py-2.5 text-xs"
                    style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                  >
                    <div>
                      <div className="font-medium">{tab.title || "(untitled)"}</div>
                      <div className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        {tab.tab_id}
                      </div>
                    </div>
                    <div className="flex gap-1">
                      {tab.has_task_section ? (
                        <span
                          className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                          style={{ backgroundColor: "var(--live-soft)", color: "var(--live)" }}
                        >
                          TASKS
                        </span>
                      ) : (
                        <span
                          className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                          style={{ backgroundColor: "var(--bg-hover)", color: "var(--ink-muted)" }}
                        >
                          no tasks
                        </span>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
