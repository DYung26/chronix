import {
  Bug,
  CalendarClock,
  Command,
  FolderKanban,
  GitBranch,
  Layers,
  Moon,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  Sun,
  Timer,
  X,
} from "lucide-react";
import type { NavView, StatusResponse, TaskItem } from "../types";
import { formatRelativeSync, formatStopwatch } from "../lib/format";
import { ChronixMark } from "./ChronixMark";

interface SidebarProps {
  view: NavView;
  onSelectView: (v: NavView) => void;
  status: StatusResponse | null;
  activeTask: TaskItem | null;
  nowMs: number;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  syncing: boolean;
  onSync: () => void;
  onNewTask: () => void;
  onOpenPalette: () => void;
  onSelectTask: (id: string) => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

const NAV_ITEMS: Array<{
  id: NavView;
  label: string;
  shortcut: string;
  icon: typeof CalendarClock;
}> = [
  { id: "today", label: "Today", shortcut: "1", icon: Timer },
  { id: "horizon", label: "Horizon", shortcut: "2", icon: CalendarClock },
  { id: "backlog", label: "Backlog", shortcut: "3", icon: Layers },
  { id: "projects", label: "Projects", shortcut: "4", icon: FolderKanban },
  { id: "blocks", label: "Rhythm & Config", shortcut: "5", icon: SlidersHorizontal },
  { id: "graph", label: "Task Graph", shortcut: "6", icon: GitBranch },
  { id: "issues", label: "Issues", shortcut: "7", icon: Bug },
];

export function Sidebar({
  view,
  onSelectView,
  status,
  activeTask,
  nowMs,
  theme,
  onToggleTheme,
  syncing,
  onSync,
  onNewTask,
  onOpenPalette,
  onSelectTask,
  mobileOpen,
  onCloseMobile,
}: SidebarProps) {
  const activeElapsedSec = activeTask
    ? activeTask.actual_minutes * 60 +
      (activeTask.active_since
        ? Math.max(0, Math.floor((nowMs - new Date(activeTask.active_since).getTime()) / 1000))
        : 0)
    : 0;

  const content = (
    <aside
      className="flex h-full w-[248px] shrink-0 flex-col border-r"
      style={{
        backgroundColor: "var(--bg-rail)",
        borderColor: "var(--border-subtle)",
      }}
    >
      {/* Brand header */}
      <div className="flex items-center justify-between px-4 pt-4 pb-3">
        <button
          onClick={() => onSelectView("today")}
          className="group flex items-center gap-2.5 text-left focus:outline-none"
        >
          <ChronixMark className="h-7 w-7 transition-transform duration-300 group-hover:rotate-12" />
          <div className="flex flex-col">
            <div className="flex items-center gap-2">
              <span className="text-[15px] font-semibold tracking-tight">Chronix</span>
              {status?.demo_mode && (
                <span
                  className="rounded px-1.5 py-0.5 font-mono-tabular text-[9px] font-semibold uppercase tracking-wider"
                  style={{
                    backgroundColor: "var(--primary-soft)",
                    color: "var(--primary)",
                    border: "1px solid var(--primary-border)",
                  }}
                >
                  Demo
                </span>
              )}
            </div>
            <span className="font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
              {status?.timezone || "UTC"}
            </span>
          </div>
        </button>

        <button
          onClick={onCloseMobile}
          className="rounded-md p-1.5 lg:hidden"
          style={{ color: "var(--ink-secondary)" }}
          aria-label="Close navigation"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Quick actions: New Task + Command Palette */}
      <div className="flex items-center gap-1.5 px-3 pb-3">
        <button
          onClick={onNewTask}
          className="flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition-all hover:brightness-110 active:scale-[0.99] cursor-pointer"
          style={{
            backgroundColor: "var(--primary)",
            color: "#111214",
          }}
        >
          <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
          <span>New Task</span>
          <kbd className="ml-auto rounded bg-black/15 px-1 py-0.5 font-mono-tabular text-[10px] font-semibold">
            N
          </kbd>
        </button>

        <button
          onClick={onOpenPalette}
          title="Command palette (⌘K)"
          className="flex items-center justify-center gap-1 rounded-lg border px-2.5 py-2 text-xs transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-default)",
            color: "var(--ink-secondary)",
          }}
        >
          <Command className="h-3.5 w-3.5" />
          <span className="font-mono-tabular text-[10px]">K</span>
        </button>
      </div>

      {/* Live session mini-instrument */}
      {activeTask && (
        <div className="px-3 pb-3">
          <button
            onClick={() => onSelectTask(activeTask.id)}
            className="w-full rounded-xl border p-2.5 text-left transition-all hover:brightness-110 cursor-pointer"
            style={{
              backgroundColor: "var(--live-soft)",
              borderColor: "var(--live-border)",
            }}
          >
            <div className="flex items-center justify-between gap-2">
              <span
                className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-wider"
                style={{ color: "var(--live)" }}
              >
                <span
                  className="h-1.5 w-1.5 rounded-full animate-live-dot"
                  style={{ backgroundColor: "var(--live)" }}
                />
                In Session
              </span>
              <span
                className="font-mono-tabular text-xs font-semibold"
                style={{ color: "var(--live)" }}
              >
                {formatStopwatch(activeElapsedSec)}
              </span>
            </div>
            <p className="mt-1 truncate text-xs font-medium" style={{ color: "var(--ink-primary)" }}>
              {activeTask.title}
            </p>
          </button>
        </div>
      )}

      {/* Primary navigation */}
      <nav className="flex-1 space-y-0.5 px-2.5 py-1">
        <div
          className="px-2.5 pb-1.5 pt-1 font-mono-tabular text-[10px] font-medium uppercase tracking-widest"
          style={{ color: "var(--ink-muted)" }}
        >
          Workspace
        </div>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = view === item.id;
          const badge =
            item.id === "backlog"
              ? status?.counts.incomplete_tasks
              : item.id === "projects"
              ? status?.counts.sync_conflicts
                ? `!${status.counts.sync_conflicts}`
                : status?.counts.projects
              : item.id === "blocks" && status?.counts.paused_blocks
              ? `${status.counts.paused_blocks} paused`
              : undefined;

          return (
            <button
              key={item.id}
              onClick={() => {
                onSelectView(item.id);
                onCloseMobile();
              }}
              className="group relative flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors cursor-pointer"
              style={{
                backgroundColor: active ? "var(--bg-elevated)" : "transparent",
                color: active ? "var(--ink-primary)" : "var(--ink-secondary)",
                boxShadow: active ? "inset 0 0 0 1px var(--border-default)" : "none",
              }}
            >
              {active && (
                <span
                  className="absolute left-0 top-1/2 h-4 w-[3px] -translate-y-1/2 rounded-r-full"
                  style={{ backgroundColor: "var(--primary)" }}
                />
              )}
              <Icon
                className="h-4 w-4 shrink-0 transition-colors"
                style={{ color: active ? "var(--primary)" : "var(--ink-muted)" }}
              />
              <span className="truncate">{item.label}</span>
              {badge !== undefined && badge !== 0 && (
                <span
                  className="ml-auto rounded-full px-1.5 py-0.5 font-mono-tabular text-[10px]"
                  style={{
                    backgroundColor:
                      typeof badge === "string" && badge.startsWith("!")
                        ? "var(--danger-soft)"
                        : "var(--bg-hover)",
                    color:
                      typeof badge === "string" && badge.startsWith("!")
                        ? "var(--danger)"
                        : "var(--ink-muted)",
                  }}
                >
                  {badge}
                </span>
              )}
              {(badge === undefined || badge === 0) && (
                <span
                  className="ml-auto font-mono-tabular text-[10px] opacity-0 transition-opacity group-hover:opacity-100"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {item.shortcut}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Bottom telemetry & controls */}
      <div
        className="border-t p-3 space-y-2"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <div className="flex items-center justify-between gap-2 px-1">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{
                  backgroundColor: status?.sync_warning ? "var(--warn)" : "var(--live)",
                }}
              />
              <span className="truncate text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                {formatRelativeSync(status?.last_sync || null)}
              </span>
            </div>
            {status && (
              <p className="mt-0.5 font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                {status.counts.incomplete_tasks} open · {status.counts.completed_tasks} done
              </p>
            )}
          </div>

          <div className="flex items-center gap-1">
            <button
              onClick={onSync}
              disabled={syncing}
              title="Sync all projects (S)"
              className="rounded-md border p-1.5 transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                borderColor: "var(--border-subtle)",
                color: "var(--ink-secondary)",
              }}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
            </button>
            <button
              onClick={onToggleTheme}
              title="Toggle theme (T)"
              className="rounded-md border p-1.5 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{
                borderColor: "var(--border-subtle)",
                color: "var(--ink-secondary)",
              }}
            >
              {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      {/* Desktop rail */}
      <div className="hidden lg:block h-full">{content}</div>

      {/* Mobile overlay drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-black/60 backdrop-blur-xs" onClick={onCloseMobile} />
          <div className="relative z-10 h-full">{content}</div>
        </div>
      )}
    </>
  );
}
