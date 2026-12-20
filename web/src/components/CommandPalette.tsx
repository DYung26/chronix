import { useEffect, useMemo, useState } from "react";
import {
  CalendarCheck2,
  CalendarClock,
  Columns2,
  FolderKanban,
  Layers,
  Moon,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Sun,
  Timer,
} from "lucide-react";
import { api } from "../api/client";
import type { NavView, TaskItem } from "../types";
import { formatMinutes } from "../lib/format";

interface CommandPaletteProps {
  open: boolean;
  theme: "dark" | "light";
  splitMode: boolean;
  onClose: () => void;
  onNavigate: (view: NavView) => void;
  onNewTask: () => void;
  onSync: () => void;
  onSyncCalendar: () => void;
  onToggleTheme: () => void;
  onToggleSplit: () => void;
  onSelectTask: (id: string) => void;
}

interface PaletteItem {
  id: string;
  section: "Actions" | "Navigation" | "Tasks";
  label: string;
  meta?: string;
  icon: typeof Search;
  run: () => void;
}

export function CommandPalette({
  open,
  theme,
  splitMode,
  onClose,
  onNavigate,
  onNewTask,
  onSync,
  onSyncCalendar,
  onToggleTheme,
  onToggleSplit,
  onSelectTask,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [selectedIdx, setSelectedIdx] = useState(0);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setSelectedIdx(0);
    api
      .listTasks({ status: "incomplete" })
      .then((res) => setTasks(res.tasks))
      .catch(() => {});
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const base: PaletteItem[] = [
      { id: "act-new", section: "Actions", label: "Create new task", meta: "N", icon: Plus, run: onNewTask },
      { id: "act-sync", section: "Actions", label: "Sync all projects", meta: "S", icon: RefreshCw, run: onSync },
      {
        id: "act-split",
        section: "Actions",
        label: splitMode ? "Switch to Primary-only timeline" : "Switch to Split dual-track timeline",
        icon: Columns2,
        run: onToggleSplit,
      },
      {
        id: "act-theme",
        section: "Actions",
        label: theme === "dark" ? "Switch to Atelier Paper (Light)" : "Switch to Chrono Ink (Dark)",
        meta: "T",
        icon: theme === "dark" ? Sun : Moon,
        run: onToggleTheme,
      },
      {
        id: "act-cal",
        section: "Actions",
        label: "Push today's schedule to Google Calendar",
        icon: CalendarCheck2,
        run: onSyncCalendar,
      },
      { id: "nav-today", section: "Navigation", label: "Go to Today", meta: "1", icon: Timer, run: () => onNavigate("today") },
      { id: "nav-horizon", section: "Navigation", label: "Go to Multi-Day Horizon", meta: "2", icon: CalendarClock, run: () => onNavigate("horizon") },
      { id: "nav-backlog", section: "Navigation", label: "Go to Backlog & Queue", meta: "3", icon: Layers, run: () => onNavigate("backlog") },
      { id: "nav-projects", section: "Navigation", label: "Go to Projects & Sync", meta: "4", icon: FolderKanban, run: () => onNavigate("projects") },
      { id: "nav-blocks", section: "Navigation", label: "Go to Rhythm & Config", meta: "5", icon: SlidersHorizontal, run: () => onNavigate("blocks") },
    ];

    const taskItems: PaletteItem[] = tasks.map((t) => ({
      id: `task-${t.id}`,
      section: "Tasks",
      label: t.title,
      meta: `${t.project || ""} · ${formatMinutes(t.remaining_minutes)} · #${t.id}`,
      icon: Timer,
      run: () => onSelectTask(t.id),
    }));

    const all = [...base, ...taskItems];
    const q = query.trim().toLowerCase();
    if (!q) return all.slice(0, 14);
    return all
      .filter((it) => it.label.toLowerCase().includes(q) || (it.meta || "").toLowerCase().includes(q))
      .slice(0, 16);
  }, [query, tasks, theme, splitMode]);

  useEffect(() => {
    setSelectedIdx(0);
  }, [query]);

  if (!open) return null;

  const execute = (item: PaletteItem) => {
    onClose();
    item.run();
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center px-4 pt-[12vh]">
      <div className="fixed inset-0 bg-black/60 backdrop-blur-xs" onClick={onClose} />
      <div
        className="animate-modal-in relative z-10 w-full max-w-xl overflow-hidden rounded-2xl border"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-default)",
          boxShadow: "var(--shadow-modal)",
        }}
      >
        <div className="flex items-center gap-2.5 border-b px-4 py-3.5" style={{ borderColor: "var(--border-subtle)" }}>
          <Search className="h-4 w-4 shrink-0" style={{ color: "var(--primary)" }} />
          <input
            type="text"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setSelectedIdx((i) => Math.min(items.length - 1, i + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setSelectedIdx((i) => Math.max(0, i - 1));
              } else if (e.key === "Enter" && items[selectedIdx]) {
                e.preventDefault();
                execute(items[selectedIdx]);
              } else if (e.key === "Escape") {
                onClose();
              }
            }}
            placeholder="Jump to view, search tasks, or run a command…"
            className="w-full bg-transparent text-sm focus:outline-none"
          />
          <kbd
            className="rounded border px-1.5 py-0.5 font-mono-tabular text-[10px]"
            style={{ borderColor: "var(--border-default)", color: "var(--ink-muted)" }}
          >
            ESC
          </kbd>
        </div>

        <div className="max-h-[380px] overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="py-10 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
              No matching commands or tasks.
            </div>
          ) : (
            items.map((item, idx) => {
              const Icon = item.icon;
              const active = idx === selectedIdx;
              const prevSection = idx > 0 ? items[idx - 1].section : null;
              return (
                <div key={item.id}>
                  {item.section !== prevSection && (
                    <div
                      className="px-2.5 pb-1 pt-2 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      {item.section}
                    </div>
                  )}
                  <button
                    onMouseEnter={() => setSelectedIdx(idx)}
                    onClick={() => execute(item)}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs transition-colors cursor-pointer"
                    style={{
                      backgroundColor: active ? "var(--bg-hover)" : "transparent",
                      color: active ? "var(--ink-primary)" : "var(--ink-secondary)",
                    }}
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0" style={{ color: active ? "var(--primary)" : "var(--ink-muted)" }} />
                    <span className="truncate font-medium">{item.label}</span>
                    {item.meta && (
                      <span className="ml-auto shrink-0 font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        {item.meta}
                      </span>
                    )}
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
