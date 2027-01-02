import { useCallback, useEffect, useState } from "react";
import { Menu } from "lucide-react";
import { ApiError, api } from "./api/client";
import type {
  BlocksResponse,
  NavView,
  ProjectInfo,
  StatusResponse,
  SyncConflict,
  ToastMessage,
  TodayResponse,
} from "./types";
import { Sidebar } from "./components/Sidebar";
import { TimelineView } from "./components/TimelineView";
import { HorizonView } from "./components/HorizonView";
import { BacklogView } from "./components/BacklogView";
import { ProjectsView } from "./components/ProjectsView";
import { BlocksSettingsView } from "./components/BlocksSettingsView";
import { TaskGraphView } from "./components/TaskGraphView";
import { IssueLedgerView } from "./components/IssueLedgerView";
import { TaskInspectorDrawer } from "./components/TaskInspectorDrawer";
import { TaskFormModal } from "./components/TaskFormModal";
import { CommandPalette } from "./components/CommandPalette";
import { GoogleAuthModal } from "./components/GoogleAuthModal";
import { ToastStack } from "./components/ToastStack";
import { ChronixMark } from "./components/ChronixMark";

const VIEW_KEYS: Record<string, NavView> = {
  "1": "today",
  "2": "horizon",
  "3": "backlog",
  "4": "projects",
  "5": "blocks",
  "6": "graph",
  "7": "issues",
};

export function App() {
  const [view, setView] = useState<NavView>(() => {
    const params = new URLSearchParams(window.location.search);
    const v = params.get("view");
    if (
      v === "today" ||
      v === "horizon" ||
      v === "backlog" ||
      v === "projects" ||
      v === "blocks" ||
      v === "graph" ||
      v === "issues"
    ) {
      return v;
    }
    return "today";
  });
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    const saved = localStorage.getItem("chronix-theme");
    return saved === "light" ? "light" : "dark";
  });
  const [splitMode, setSplitMode] = useState(true);
  const [timeOverride, setTimeOverride] = useState("");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [today, setToday] = useState<TodayResponse | null>(null);
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [defaultProjectDocumentId, setDefaultProjectDocumentId] = useState<string | null>(null);
  const [conflicts, setConflicts] = useState<SyncConflict[]>([]);
  const [blocksData, setBlocksData] = useState<BlocksResponse | null>(null);

  const [loadingToday, setLoadingToday] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [calendarSyncing, setCalendarSyncing] = useState(false);
  const [busyTaskId, setBusyTaskId] = useState<string | null>(null);

  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [backlogProject, setBacklogProject] = useState<string>("");
  const [graphRootTaskId, setGraphRootTaskId] = useState<string>(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get("root") || "";
  });
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalReason, setAuthModalReason] = useState<string | null>(null);
  const [pendingAuthAction, setPendingAuthAction] = useState<
    { type: "sync"; projects?: string[] } | { type: "calendar" } | null
  >(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  // Apply theme attribute & meta theme-color
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("chronix-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", theme === "dark" ? "#0b0c0e" : "#f5f3ee");
    }
  }, [theme]);

  // Reflect active view in URL query param for reload/deep-linking
  useEffect(() => {
    const url = new URL(window.location.href);
    if (view === "today") url.searchParams.delete("view");
    else url.searchParams.set("view", view);
    window.history.replaceState({}, "", url.toString());
  }, [view]);

  // Live 1-second clock tick for chronograph & active stopwatch
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const pushToast = useCallback(
    (
      kind: ToastMessage["kind"],
      title: string,
      detail?: string,
      action?: { label: string; onClick: () => void }
    ) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [
        ...prev.slice(-3),
        { id, kind, title, detail, actionLabel: action?.label, onAction: action?.onClick },
      ]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 5000);
    },
    []
  );

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const loadWorkspace = useCallback(async () => {
    setLoadingToday(true);
    try {
      const [statusRes, todayRes, projRes, blocksRes] = await Promise.all([
        api.getStatus(),
        api.getToday({ time: timeOverride || undefined, split: true }),
        api.listProjects(),
        api.listBlocks(),
      ]);
      setStatus(statusRes);
      setToday(todayRes);
      setProjects(projRes.projects);
      setDefaultProjectDocumentId(projRes.default_project_document_id ?? null);
      setConflicts(projRes.sync_conflicts || []);
      setBlocksData(blocksRes);
    } catch (err) {
      pushToast(
        "error",
        "Failed to load Chronix data",
        err instanceof Error ? err.message : String(err)
      );
    } finally {
      setLoadingToday(false);
    }
  }, [timeOverride, pushToast]);

  useEffect(() => {
    loadWorkspace();
  }, [loadWorkspace, refreshKey]);

  const bumpRefresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  const isAuthError = (err: unknown): boolean => {
    if (err instanceof ApiError) {
      if (err.status === 401 || err.code === "auth_error") return true;
      const msg = err.message.toLowerCase();
      return (
        msg.includes("interactive authorization") ||
        msg.includes("re-authenticate") ||
        msg.includes("invalid_grant") ||
        msg.includes("authentication error")
      );
    }
    return false;
  };

  const handleSync = useCallback(
    async (projectNames?: string[]) => {
      setSyncing(true);
      try {
        const res = await api.sync(projectNames);
        pushToast(
          "success",
          projectNames ? `Synced ${projectNames.join(", ")}` : "Workspace synced",
          `${res.incomplete_tasks} open · ${res.completed_tasks} completed across ${res.synced_projects} project(s)`
        );
        bumpRefresh();
      } catch (err) {
        if (isAuthError(err)) {
          setPendingAuthAction({ type: "sync", projects: projectNames });
          setAuthModalReason(err instanceof Error ? err.message : String(err));
          setAuthModalOpen(true);
        } else {
          pushToast("error", "Sync failed", err instanceof Error ? err.message : String(err));
        }
      } finally {
        setSyncing(false);
      }
    },
    [bumpRefresh, pushToast]
  );

  const handleSyncCalendar = useCallback(async () => {
    setCalendarSyncing(true);
    try {
      const res = await api.syncCalendar({
        time: timeOverride || undefined,
        split: splitMode,
      });
      const p = res.primary;
      pushToast(
        "success",
        "Google Calendar synced",
        `Primary: ${p.created} created, ${p.updated} updated`
      );
    } catch (err) {
      if (isAuthError(err)) {
        setPendingAuthAction({ type: "calendar" });
        setAuthModalReason(err instanceof Error ? err.message : String(err));
        setAuthModalOpen(true);
      } else {
        pushToast(
          "warning",
          "Calendar sync notice",
          err instanceof Error ? err.message : String(err)
        );
      }
    } finally {
      setCalendarSyncing(false);
    }
  }, [timeOverride, splitMode, pushToast]);

  const handleQuickDone = useCallback(
    async (taskId: string) => {
      setBusyTaskId(taskId);
      try {
        await api.markDone(taskId);
        pushToast("success", "Task completed");
        bumpRefresh();
      } catch (err) {
        pushToast("error", "Could not complete task", err instanceof Error ? err.message : String(err));
      } finally {
        setBusyTaskId(null);
      }
    },
    [bumpRefresh, pushToast]
  );

  const handleQuickUndone = useCallback(
    async (taskId: string) => {
      setBusyTaskId(taskId);
      try {
        await api.markUndone(taskId);
        pushToast("info", "Task reopened");
        bumpRefresh();
      } catch (err) {
        pushToast("error", "Could not reopen task", err instanceof Error ? err.message : String(err));
      } finally {
        setBusyTaskId(null);
      }
    },
    [bumpRefresh, pushToast]
  );

  const handleQuickResume = useCallback(
    async (taskId: string) => {
      setBusyTaskId(taskId);
      try {
        await api.resumeTask(taskId);
        pushToast("success", "Focus session started");
        bumpRefresh();
      } catch (err) {
        pushToast("error", "Could not start session", err instanceof Error ? err.message : String(err));
      } finally {
        setBusyTaskId(null);
      }
    },
    [bumpRefresh, pushToast]
  );

  const handleQuickPause = useCallback(
    async (taskId: string, discardSession = false) => {
      setBusyTaskId(taskId);
      try {
        const res = await api.pauseTask(taskId, { discard_session: discardSession });
        if (res.discarded) {
          pushToast("info", "Timer stopped", "Active session discarded without logging.");
        } else if (res.over_estimate) {
          pushToast(
            "warning",
            "Session paused (over estimate)",
            res.warning || (res.session_duration ? `Logged ${res.session_duration}` : undefined),
            {
              label: "Inspect & extend",
              onClick: () => setSelectedTaskId(taskId),
            }
          );
        } else {
          pushToast(
            "info",
            "Session paused",
            res.session_duration ? `Logged ${res.session_duration}` : undefined
          );
        }
        bumpRefresh();
      } catch (err) {
        if (err instanceof ApiError && err.code === "would_exceed_estimate") {
          pushToast(
            "warning",
            "Logged time reached estimate",
            err.message,
            {
              label: "Inspect & extend duration",
              onClick: () => setSelectedTaskId(taskId),
            }
          );
        } else {
          pushToast("error", "Could not pause session", err instanceof Error ? err.message : String(err));
        }
      } finally {
        setBusyTaskId(null);
      }
    },
    [bumpRefresh, pushToast]
  );

  const handlePauseAll = useCallback(async (discardSession = false) => {
    setBusyTaskId("__all__");
    try {
      const res = await api.pauseAllTasks({ discard_session: discardSession });
      if (res.count === 0 && res.failed.length > 0) {
        pushToast(
          "error",
          `Could not stop ${res.failed.length} active task${res.failed.length === 1 ? "" : "s"}`,
          res.failed[0]?.message
        );
      } else if (res.count === 0) {
        pushToast("info", "No active tasks running");
      } else {
        const verb = discardSession ? "Stopped (discarded)" : "Paused";
        pushToast(
          res.failed.length > 0 ? "warning" : "info",
          `${verb} ${res.count} active task${res.count === 1 ? "" : "s"}`,
          res.failed.length > 0 ? `${res.failed.length} failed: ${res.failed[0]?.message || ""}` : undefined
        );
      }
      bumpRefresh();
    } catch (err) {
      pushToast("error", "Could not pause all tasks", err instanceof Error ? err.message : String(err));
    } finally {
      setBusyTaskId(null);
    }
  }, [bumpRefresh, pushToast]);

  const handleToggleBlock = useCallback(
    async (key: string, currentlyPaused: boolean) => {
      try {
        if (currentlyPaused) {
          await api.resumeBlock(key);
          pushToast("success", `Resumed block "${key}"`);
        } else {
          await api.pauseBlock(key);
          pushToast("info", `Paused "${key}" for this session`);
        }
        bumpRefresh();
      } catch (err) {
        pushToast("error", "Block update failed", err instanceof Error ? err.message : String(err));
      }
    },
    [bumpRefresh, pushToast]
  );

  const handleResumeAllBlocks = useCallback(async () => {
    try {
      await api.resumeBlock("all");
      pushToast("success", "Resumed all paused blocks");
      bumpRefresh();
    } catch (err) {
      pushToast("error", "Could not resume blocks", err instanceof Error ? err.message : String(err));
    }
  }, [bumpRefresh, pushToast]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
        return;
      }

      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      if (e.key === "Escape") {
        if (paletteOpen) setPaletteOpen(false);
        else if (newTaskOpen) setNewTaskOpen(false);
        else if (selectedTaskId) setSelectedTaskId(null);
        return;
      }

      if (paletteOpen || newTaskOpen) return;

      const key = e.key.toLowerCase();
      if (VIEW_KEYS[key]) {
        e.preventDefault();
        setView(VIEW_KEYS[key]);
      } else if (key === "n") {
        e.preventDefault();
        setNewTaskOpen(true);
      } else if (key === "t") {
        e.preventDefault();
        setTheme((prev) => (prev === "dark" ? "light" : "dark"));
      } else if (key === "s") {
        e.preventDefault();
        handleSync();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [paletteOpen, newTaskOpen, selectedTaskId, handleSync]);

  const activeTask = status?.active_tasks[0] || today?.active_tasks[0] || null;
  const tz = today?.timezone || status?.timezone || "UTC";

  return (
    <div className="flex h-full w-full overflow-hidden" style={{ backgroundColor: "var(--bg-canvas)" }}>
      <Sidebar
        view={view}
        onSelectView={setView}
        status={status}
        activeTask={activeTask}
        nowMs={nowMs}
        theme={theme}
        onToggleTheme={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
        syncing={syncing}
        onSync={() => handleSync()}
        onNewTask={() => setNewTaskOpen(true)}
        onOpenPalette={() => setPaletteOpen(true)}
        onSelectTask={setSelectedTaskId}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Mobile compact top bar */}
        <div
          className="flex items-center justify-between border-b px-4 py-2.5 lg:hidden"
          style={{ backgroundColor: "var(--bg-rail)", borderColor: "var(--border-subtle)" }}
        >
          <button
            onClick={() => setMobileNavOpen(true)}
            className="rounded-lg p-1.5 hover:bg-[var(--bg-hover)]"
            aria-label="Open navigation"
          >
            <Menu className="h-5 w-5" />
          </button>
          <div className="flex items-center gap-2">
            <ChronixMark className="h-5 w-5" />
            <span className="text-sm font-semibold">Chronix</span>
          </div>
          <button
            onClick={() => setNewTaskOpen(true)}
            className="rounded-lg px-2.5 py-1 text-xs font-semibold"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            + Task
          </button>
        </div>

        {/* Main canvas: fixed-viewport on desktop for views with independent pane scrolling */}
        <main
          className={`flex-1 min-h-0 overflow-y-auto ${
            view !== "projects" ? "lg:overflow-hidden" : ""
          }`}
        >
          {view === "today" && (
            <TimelineView
              today={today}
              blocks={blocksData?.blocks || []}
              loading={loadingToday}
              syncing={syncing}
              calendarSyncing={calendarSyncing}
              busyTaskId={busyTaskId}
              nowMs={nowMs}
              splitMode={splitMode}
              onToggleSplit={setSplitMode}
              timeOverride={timeOverride}
              onApplyTimeOverride={(val) => setTimeOverride(val)}
              onSync={() => handleSync()}
              onSyncCalendar={handleSyncCalendar}
              onSelectTask={setSelectedTaskId}
              onQuickDone={handleQuickDone}
              onQuickResume={handleQuickResume}
              onQuickPause={handleQuickPause}
              onPauseAll={handlePauseAll}
              onToggleBlock={handleToggleBlock}
              onResumeAllBlocks={handleResumeAllBlocks}
              onNewTask={() => setNewTaskOpen(true)}
            />
          )}

          {view === "horizon" && (
            <HorizonView refreshKey={refreshKey} onSelectTask={setSelectedTaskId} />
          )}

          {view === "backlog" && (
            <BacklogView
              projects={projects}
              initialProject={backlogProject}
              refreshKey={refreshKey}
              timezone={tz}
              busyTaskId={busyTaskId}
              onSelectTask={setSelectedTaskId}
              onOpenTaskGraph={(rootTaskId) => {
                setGraphRootTaskId(rootTaskId);
                setView("graph");
              }}
              onQuickDone={handleQuickDone}
              onQuickUndone={handleQuickUndone}
              onQuickResume={handleQuickResume}
              onQuickPause={handleQuickPause}
              onNewTask={() => setNewTaskOpen(true)}
              onToast={pushToast}
              onMutated={bumpRefresh}
            />
          )}

          {view === "projects" && (
            <ProjectsView
              projects={projects}
              conflicts={conflicts}
              defaultProjectDocumentId={defaultProjectDocumentId}
              onSyncProject={(name) => handleSync([name])}
              onSyncAll={() => handleSync()}
              onProjectCreated={bumpRefresh}
              onViewProjectTasks={(name) => {
                setBacklogProject(name);
                setView("backlog");
              }}
              syncing={syncing}
              onToast={pushToast}
            />
          )}

          {view === "blocks" && (
            <BlocksSettingsView
              blocksData={blocksData}
              onToggleBlock={handleToggleBlock}
              onResumeAll={handleResumeAllBlocks}
              onToast={pushToast}
              onConfigReloaded={bumpRefresh}
            />
          )}

          {view === "graph" && (
            <TaskGraphView
              projects={projects}
              initialRootTaskId={graphRootTaskId}
              refreshKey={refreshKey}
              onToast={pushToast}
            />
          )}

          {view === "issues" && (
            <IssueLedgerView
              projects={projects}
              refreshKey={refreshKey}
              onToast={pushToast}
            />
          )}
        </main>
      </div>

      {/* Overlays */}
      <TaskInspectorDrawer
        taskId={selectedTaskId}
        timezone={tz}
        nowMs={nowMs}
        refreshKey={refreshKey}
        onClose={() => setSelectedTaskId(null)}
        onSelectTask={setSelectedTaskId}
        onMutated={bumpRefresh}
        onToast={pushToast}
      />

      <TaskFormModal
        open={newTaskOpen}
        projects={projects}
        onClose={() => setNewTaskOpen(false)}
        onCreated={() => bumpRefresh()}
        onToast={pushToast}
      />

      <CommandPalette
        open={paletteOpen}
        theme={theme}
        splitMode={splitMode}
        onClose={() => setPaletteOpen(false)}
        onNavigate={setView}
        onNewTask={() => setNewTaskOpen(true)}
        onSync={() => handleSync()}
        onSyncCalendar={handleSyncCalendar}
        onToggleTheme={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
        onToggleSplit={() => setSplitMode((v) => !v)}
        onSelectTask={setSelectedTaskId}
      />

      <GoogleAuthModal
        open={authModalOpen}
        reason={authModalReason}
        onClose={() => {
          setAuthModalOpen(false);
          setPendingAuthAction(null);
        }}
        onAuthenticated={() => {
          setAuthModalOpen(false);
          const action = pendingAuthAction;
          setPendingAuthAction(null);
          pushToast("success", "Google account connected", "Retrying your sync now…");
          if (action?.type === "calendar") {
            void handleSyncCalendar();
          } else {
            void handleSync(action?.projects);
          }
        }}
      />

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default App;
