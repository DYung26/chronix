import {
  Bug,
  Download,
  FileText,
  Loader2,
  Quote,
  RefreshCw,
  Search,
  Send,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  IssueAttachment,
  IssueItem,
  IssueQuote,
  IssueStatsResponse,
  IssueStatus,
  IssueUrgency,
  ProjectInfo,
  ToastMessage,
} from "../types";
import { FloatingRichComposer, formatBytes } from "./FloatingRichComposer";
import { RichMarkdown } from "./RichMarkdown";
import { formatRelativeTime, sessionRefKey, SessionRefPill } from "./SessionReferencePicker";

const STATUS_OPTIONS: Array<{ value: IssueStatus; label: string; color: string; bg: string }> = [
  { value: "open", label: "Open", color: "var(--primary)", bg: "var(--primary-soft)" },
  { value: "triaged", label: "Triaged", color: "var(--secondary)", bg: "var(--secondary-soft)" },
  { value: "promoted", label: "Promoted", color: "#818cf8", bg: "rgba(129,140,248,0.14)" },
  { value: "resolved", label: "Resolved", color: "var(--live)", bg: "var(--live-soft)" },
  { value: "wont_fix", label: "Won't Fix", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
  { value: "duplicate", label: "Duplicate", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
];

const URGENCY_OPTIONS: Array<{ value: IssueUrgency; label: string; color: string; bg: string }> = [
  { value: "critical", label: "Critical", color: "var(--danger)", bg: "var(--danger-soft)" },
  { value: "high", label: "High", color: "#f97316", bg: "rgba(249,115,22,0.14)" },
  { value: "medium", label: "Medium", color: "var(--warn)", bg: "var(--warn-soft)" },
  { value: "low", label: "Low", color: "var(--secondary)", bg: "var(--secondary-soft)" },
  { value: "petty", label: "Petty", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
];

function getStatusMeta(status: string) {
  return (
    STATUS_OPTIONS.find((s) => s.value === status) || {
      value: status as IssueStatus,
      label: status,
      color: "var(--ink-secondary)",
      bg: "var(--bg-hover)",
    }
  );
}

function getUrgencyMeta(urgency: string) {
  return (
    URGENCY_OPTIONS.find((u) => u.value === urgency) || {
      value: urgency as IssueUrgency,
      label: urgency,
      color: "var(--ink-secondary)",
      bg: "var(--bg-hover)",
    }
  );
}

interface SelectionPopover {
  text: string;
  issueId: string;
  top: number;
  left: number;
}

interface IssueLedgerViewProps {
  projects: ProjectInfo[];
  refreshKey: number;
  onToast: (kind: ToastMessage["kind"], title: string, detail?: string) => void;
}

export function IssueLedgerView({
  projects,
  refreshKey,
  onToast,
}: IssueLedgerViewProps) {
  const [issues, setIssues] = useState<IssueItem[]>([]);
  const [stats, setStats] = useState<IssueStatsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [urgencyFilter, setUrgencyFilter] = useState<string>("all");
  const [projectFilter, setProjectFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [debouncedQuery, setDebouncedQuery] = useState<string>("");

  const [dispatchingId, setDispatchingId] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [lightboxImage, setLightboxImage] = useState<IssueAttachment | null>(null);

  // Floating composer shared state
  const [composerExpanded, setComposerExpanded] = useState(true);
  const [composerQuotes, setComposerQuotes] = useState<IssueQuote[]>([]);
  const [focusRequestId, setFocusRequestId] = useState(0);

  // Scoped text selection popover state
  const [selectionPopover, setSelectionPopover] = useState<SelectionPopover | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQuery(searchQuery.trim()), 180);
    return () => window.clearTimeout(t);
  }, [searchQuery]);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [listRes, statsRes] = await Promise.all([
        api.listIssues({
          status: statusFilter,
          urgency: urgencyFilter,
          project: projectFilter || undefined,
          q: debouncedQuery || undefined,
          limit: 200,
        }),
        api.getIssueStats(),
      ]);
      setIssues(listRes.issues || []);
      setStats(statsRes);
    } catch (err) {
      onToast(
        "error",
        "Failed to load Issue Ledger",
        err instanceof Error ? err.message : String(err)
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter, urgencyFilter, projectFilter, debouncedQuery, onToast]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshKey]);

  // Scoped inline text selection quote detection
  useEffect(() => {
    const computeSelection = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setSelectionPopover(null);
        return;
      }
      const text = sel.toString().trim();
      if (!text || text.length < 2) {
        setSelectionPopover(null);
        return;
      }

      const range = sel.getRangeAt(0);
      const startNode =
        range.commonAncestorContainer.nodeType === Node.ELEMENT_NODE
          ? (range.commonAncestorContainer as HTMLElement)
          : range.commonAncestorContainer.parentElement;

      const cardEl = startNode?.closest<HTMLElement>("[data-issue-card]");
      if (!cardEl || !containerRef.current?.contains(cardEl)) {
        setSelectionPopover(null);
        return;
      }

      const issueId = cardEl.dataset.issueCard;
      if (!issueId) {
        setSelectionPopover(null);
        return;
      }

      const rect = range.getBoundingClientRect();
      const rootRect = containerRef.current.getBoundingClientRect();
      const clampedLeft = Math.max(
        76,
        Math.min(rootRect.width - 76, rect.left - rootRect.left + rect.width / 2)
      );
      const top = Math.max(8, rect.top - rootRect.top - 40);

      setSelectionPopover({
        text: text.slice(0, 800),
        issueId,
        top,
        left: clampedLeft,
      });
    };

    const handleMouseUp = () => {
      window.setTimeout(computeSelection, 10);
    };
    const handleSelectionChange = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.toString().trim()) {
        setSelectionPopover(null);
      }
    };
    const handleScroll = () => {
      setSelectionPopover(null);
    };

    const scroller = scrollAreaRef.current;
    document.addEventListener("mouseup", handleMouseUp);
    document.addEventListener("selectionchange", handleSelectionChange);
    scroller?.addEventListener("scroll", handleScroll, { passive: true });
    return () => {
      document.removeEventListener("mouseup", handleMouseUp);
      document.removeEventListener("selectionchange", handleSelectionChange);
      scroller?.removeEventListener("scroll", handleScroll);
    };
  }, []);

  const addQuoteToComposer = useCallback((text: string, issueId: string) => {
    const clean = text.trim();
    if (!clean) return;
    setComposerQuotes((prev) => [
      ...prev,
      { text: clean, source_ref: `issue:${issueId}` },
    ]);
    setComposerExpanded(true);
    setFocusRequestId((n) => n + 1);
    setSelectionPopover(null);
    window.getSelection()?.removeAllRanges();
  }, []);

  const handleDispatch = async (issue: IssueItem) => {
    setDispatchingId(issue.id);
    try {
      const res = await api.dispatchIssue(issue.id);
      if (res.ok && res.dispatched) {
        onToast(
          "success",
          `Dispatched ${issue.id} to Supervisor`,
          "Delivered to Maestro Supervisor for immediate triage."
        );
      } else {
        onToast(
          "warning",
          `Could not dispatch ${issue.id}`,
          "Maestro Supervisor may be offline."
        );
      }
    } catch (err) {
      onToast(
        "warning",
        `Dispatch failed for ${issue.id}`,
        err instanceof Error ? err.message : String(err)
      );
    } finally {
      setDispatchingId(null);
    }
  };

  const handleStatusChange = async (issueId: string, nextStatus: IssueStatus) => {
    setUpdatingId(issueId);
    try {
      const res = await api.updateIssue(issueId, {
        status: nextStatus,
        actor: "user",
        reason: `status changed to ${nextStatus} in web UI`,
      });
      setIssues((prev) => prev.map((it) => (it.id === issueId ? res.issue : it)));
      void api.getIssueStats().then(setStats).catch(() => {});
      onToast("info", `Updated ${issueId}`, `Status → ${nextStatus}`);
    } catch (err) {
      onToast(
        "error",
        `Could not update ${issueId}`,
        err instanceof Error ? err.message : String(err)
      );
    } finally {
      setUpdatingId(null);
    }
  };

  const projectNames = useMemo(() => {
    const names = new Set<string>(projects.map((p) => p.name));
    if (stats?.by_project) {
      for (const k of Object.keys(stats.by_project)) {
        if (k && k !== "no_project") names.add(k);
      }
    }
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [projects, stats]);

  const hasFilters =
    statusFilter !== "all" ||
    urgencyFilter !== "all" ||
    Boolean(projectFilter) ||
    Boolean(searchQuery.trim());

  return (
    <div ref={containerRef} className="relative flex h-full min-h-0 flex-col overflow-hidden">
      {/* Floating Inline Text Selection Quote Popover */}
      {selectionPopover && (
        <button
          type="button"
          onMouseDown={(e) => {
            e.preventDefault();
            e.stopPropagation();
            addQuoteToComposer(selectionPopover.text, selectionPopover.issueId);
          }}
          className="animate-modal-in absolute z-50 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold shadow-lg transition-transform hover:scale-105 cursor-pointer"
          style={{
            top: `${selectionPopover.top}px`,
            left: `${selectionPopover.left}px`,
            backgroundColor: "var(--primary)",
            borderColor: "var(--primary-border)",
            color: "#111214",
            boxShadow: "var(--shadow-modal)",
          }}
        >
          <Quote className="h-3 w-3" />
          <span>Quote &amp; Reply</span>
        </button>
      )}

      {/* Scrollable Main Area */}
      <div
        ref={scrollAreaRef}
        className={`flex-1 overflow-y-auto px-4 pt-5 sm:px-6 lg:px-8 ${
          composerExpanded ? "pb-[390px]" : "pb-24"
        }`}
      >
        <div className="mx-auto max-w-4xl space-y-5">
          {/* Header & Stats */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex items-center gap-2.5">
                <span
                  className="flex h-8 w-8 items-center justify-center rounded-xl border"
                  style={{
                    backgroundColor: "var(--primary-soft)",
                    borderColor: "var(--primary-border)",
                    color: "var(--primary)",
                  }}
                >
                  <Bug className="h-4 w-4" />
                </span>
                <h1 className="text-xl font-semibold tracking-tight">Issue Ledger</h1>
              </div>
              <p className="mt-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
                Log friction, bugs, and rich context — queue for periodic triage or dispatch straight to Supervisor.
              </p>
            </div>

            <button
              type="button"
              onClick={() => void loadData()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface)",
                borderColor: "var(--border-default)",
                color: "var(--ink-secondary)",
              }}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
          </div>

          {/* Stats Strip */}
          {stats && (
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
              {[
                { label: "Total", value: stats.total, color: "var(--ink-primary)" },
                { label: "Open", value: stats.by_status.open ?? 0, color: "var(--primary)" },
                { label: "Triaged", value: stats.by_status.triaged ?? 0, color: "var(--secondary)" },
                { label: "Resolved", value: stats.by_status.resolved ?? 0, color: "var(--live)" },
                { label: "Occurrences", value: stats.total_occurrences ?? 0, color: "var(--ink-secondary)" },
              ].map((stat) => (
                <div
                  key={stat.label}
                  className="rounded-xl border px-3 py-2.5"
                  style={{
                    backgroundColor: "var(--bg-surface)",
                    borderColor: "var(--border-subtle)",
                  }}
                >
                  <div
                    className="font-mono-tabular text-[10px] uppercase tracking-wider"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    {stat.label}
                  </div>
                  <div
                    className="mt-0.5 font-mono-tabular text-lg font-semibold"
                    style={{ color: stat.color }}
                  >
                    {stat.value}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Filter Bar */}
          <div
            className="space-y-3 rounded-xl border p-3"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-subtle)",
            }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[200px] flex-1">
                <Search
                  className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
                  style={{ color: "var(--ink-muted)" }}
                />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search issues by title, details, tags, or agent…"
                  className="w-full rounded-lg border py-1.5 pl-8 pr-3 text-xs outline-none transition-colors focus:border-[var(--primary)]"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-default)",
                    color: "var(--ink-primary)",
                  }}
                />
              </div>

              <select
                value={projectFilter}
                onChange={(e) => setProjectFilter(e.target.value)}
                aria-label="Filter by project"
                className="rounded-lg border px-2.5 py-1.5 text-xs outline-none focus:border-[var(--primary)]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-secondary)",
                }}
              >
                <option value="">All projects</option>
                {projectNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>

              {hasFilters && (
                <button
                  type="button"
                  onClick={() => {
                    setStatusFilter("all");
                    setUrgencyFilter("all");
                    setProjectFilter("");
                    setSearchQuery("");
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{
                    borderColor: "var(--border-default)",
                    color: "var(--ink-secondary)",
                  }}
                >
                  <X className="h-3 w-3" />
                  <span>Clear</span>
                </button>
              )}
            </div>

            {/* Status chips */}
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className="mr-1 font-mono-tabular text-[10px] uppercase tracking-wider"
                style={{ color: "var(--ink-muted)" }}
              >
                Status
              </span>
              <button
                type="button"
                onClick={() => setStatusFilter("all")}
                className="rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors cursor-pointer"
                style={{
                  backgroundColor:
                    statusFilter === "all" ? "var(--bg-hover)" : "transparent",
                  borderColor:
                    statusFilter === "all"
                      ? "var(--border-strong)"
                      : "var(--border-subtle)",
                  color:
                    statusFilter === "all"
                      ? "var(--ink-primary)"
                      : "var(--ink-muted)",
                }}
              >
                All
              </button>
              {STATUS_OPTIONS.map((opt) => {
                const active = statusFilter === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setStatusFilter(opt.value)}
                    className="rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors cursor-pointer"
                    style={{
                      backgroundColor: active ? opt.bg : "transparent",
                      borderColor: active ? opt.color : "var(--border-subtle)",
                      color: active ? opt.color : "var(--ink-secondary)",
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            {/* Urgency chips */}
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className="mr-1 font-mono-tabular text-[10px] uppercase tracking-wider"
                style={{ color: "var(--ink-muted)" }}
              >
                Urgency
              </span>
              <button
                type="button"
                onClick={() => setUrgencyFilter("all")}
                className="rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors cursor-pointer"
                style={{
                  backgroundColor:
                    urgencyFilter === "all" ? "var(--bg-hover)" : "transparent",
                  borderColor:
                    urgencyFilter === "all"
                      ? "var(--border-strong)"
                      : "var(--border-subtle)",
                  color:
                    urgencyFilter === "all"
                      ? "var(--ink-primary)"
                      : "var(--ink-muted)",
                }}
              >
                All
              </button>
              {URGENCY_OPTIONS.map((opt) => {
                const active = urgencyFilter === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setUrgencyFilter(opt.value)}
                    className="rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors cursor-pointer"
                    style={{
                      backgroundColor: active ? opt.bg : "transparent",
                      borderColor: active ? opt.color : "var(--border-subtle)",
                      color: active ? opt.color : "var(--ink-secondary)",
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Issue Cards */}
          {loading && issues.length === 0 ? (
            <div
              className="flex items-center justify-center gap-2 py-16 text-xs"
              style={{ color: "var(--ink-muted)" }}
            >
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Loading Issue Ledger…</span>
            </div>
          ) : issues.length === 0 ? (
            <div
              className="rounded-2xl border border-dashed py-14 text-center"
              style={{
                borderColor: "var(--border-default)",
                color: "var(--ink-muted)",
              }}
            >
              <Bug className="mx-auto mb-2 h-6 w-6 opacity-50" />
              <p className="text-sm font-medium" style={{ color: "var(--ink-secondary)" }}>
                {hasFilters ? "No issues match your filters" : "No issues logged yet"}
              </p>
              <p className="mt-1 text-xs">
                Use the floating composer below to capture rich notes, screenshots, or session references.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {issues.map((issue) => {
                const stMeta = getStatusMeta(issue.status);
                const urgMeta = getUrgencyMeta(issue.urgency);
                const attachments = issue.attachments || [];
                const imageAttachments = attachments.filter((a) => a.is_image);
                const fileAttachments = attachments.filter((a) => !a.is_image);
                const relTime = formatRelativeTime(issue.updated_at || issue.created_at);
                const bodyMarkdown = [issue.summary, issue.details]
                  .filter((p) => p && p.trim())
                  .join("\n\n");

                return (
                  <article
                    key={issue.id}
                    data-issue-card={issue.id}
                    className="rounded-2xl border p-4 transition-colors"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      borderColor: "var(--border-subtle)",
                      boxShadow: "var(--shadow-card)",
                    }}
                  >
                    {/* Top metadata row */}
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="rounded px-1.5 py-0.5 font-mono-tabular text-[10.5px] font-semibold"
                        style={{
                          backgroundColor: "var(--bg-hover)",
                          color: "var(--ink-secondary)",
                        }}
                      >
                        {issue.id}
                      </span>

                      <span
                        className="rounded-full px-2 py-0.5 text-[10.5px] font-semibold uppercase tracking-wide"
                        style={{
                          backgroundColor: urgMeta.bg,
                          color: urgMeta.color,
                        }}
                      >
                        {urgMeta.label}
                      </span>

                      <select
                        value={issue.status}
                        disabled={updatingId === issue.id}
                        onChange={(e) =>
                          void handleStatusChange(issue.id, e.target.value as IssueStatus)
                        }
                        aria-label={`Status for ${issue.id}`}
                        className="rounded-full border px-2 py-0.5 text-[10.5px] font-medium outline-none cursor-pointer"
                        style={{
                          backgroundColor: stMeta.bg,
                          borderColor: "transparent",
                          color: stMeta.color,
                        }}
                      >
                        {STATUS_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>

                      <span
                        className="rounded-full border px-2 py-0.5 text-[10.5px]"
                        style={{
                          borderColor: "var(--border-default)",
                          color: "var(--ink-muted)",
                        }}
                      >
                        {issue.category.replace(/_/g, " ")}
                      </span>

                      {issue.project && (
                        <span
                          className="rounded-full border px-2 py-0.5 font-mono-tabular text-[10.5px]"
                          style={{
                            borderColor: "var(--border-subtle)",
                            backgroundColor: "var(--bg-elevated)",
                            color: "var(--ink-secondary)",
                          }}
                        >
                          {issue.project}
                        </span>
                      )}

                      {issue.occurrence_count > 1 && (
                        <span
                          className="rounded-full px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold"
                          style={{
                            backgroundColor: "var(--warn-soft)",
                            color: "var(--warn)",
                          }}
                        >
                          ×{issue.occurrence_count}
                        </span>
                      )}

                      <span
                        className="ml-auto font-mono-tabular text-[10.5px]"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {relTime}
                      </span>
                    </div>

                    {/* Title */}
                    <h2 className="mt-2.5 text-[15px] font-semibold leading-snug tracking-tight">
                      {issue.title}
                    </h2>

                    {/* Rendered Quotes */}
                    {issue.quotes && issue.quotes.length > 0 && (
                      <div className="mt-2.5 space-y-1.5">
                        {issue.quotes.map((q, qIdx) => (
                          <div
                            key={`${issue.id}-q-${qIdx}`}
                            className="rounded-r-lg border-l-2 px-3 py-2 text-xs"
                            style={{
                              backgroundColor: "var(--primary-soft)",
                              borderLeftColor: "var(--primary)",
                            }}
                          >
                            <div className="flex items-start gap-2">
                              <Quote
                                className="mt-0.5 h-3 w-3 shrink-0"
                                style={{ color: "var(--primary)" }}
                              />
                              <div className="min-w-0 flex-1 space-y-1">
                                <p className="italic leading-relaxed">“{q.text}”</p>
                                {(q.source_ref || q.note) && (
                                  <div
                                    className="flex flex-wrap items-center gap-2 text-[11px]"
                                    style={{ color: "var(--ink-secondary)" }}
                                  >
                                    {q.source_ref && (
                                      <span
                                        className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                                        style={{
                                          backgroundColor: "var(--bg-elevated)",
                                          color: "var(--primary)",
                                        }}
                                      >
                                        {q.source_ref}
                                      </span>
                                    )}
                                    {q.note && <span>{q.note}</span>}
                                  </div>
                                )}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Rich Markdown Body */}
                    {bodyMarkdown && (
                      <div className="mt-2.5">
                        <RichMarkdown content={bodyMarkdown} />
                      </div>
                    )}

                    {issue.proposed_fix && (
                      <div
                        className="mt-2.5 rounded-lg border px-3 py-2"
                        style={{
                          backgroundColor: "var(--bg-elevated)",
                          borderColor: "var(--border-subtle)",
                        }}
                      >
                        <div
                          className="mb-1 font-mono-tabular text-[10px] font-semibold uppercase tracking-wider"
                          style={{ color: "var(--secondary)" }}
                        >
                          Proposed Fix
                        </div>
                        <RichMarkdown content={issue.proposed_fix} compact />
                      </div>
                    )}

                    {issue.triage_notes && (
                      <div
                        className="mt-2.5 rounded-lg border px-3 py-2"
                        style={{
                          backgroundColor: "var(--bg-elevated)",
                          borderColor: "var(--border-subtle)",
                        }}
                      >
                        <div
                          className="mb-1 font-mono-tabular text-[10px] font-semibold uppercase tracking-wider"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          Triage Notes
                        </div>
                        <RichMarkdown content={issue.triage_notes} compact />
                      </div>
                    )}

                    {/* Image Attachments */}
                    {imageAttachments.length > 0 && (
                      <div className="mt-3 flex flex-wrap gap-2">
                        {imageAttachments.map((att) => (
                          <button
                            key={att.id}
                            type="button"
                            onClick={() => setLightboxImage(att)}
                            className="group relative overflow-hidden rounded-xl border transition-transform hover:scale-[1.02] cursor-pointer"
                            style={{ borderColor: "var(--border-default)" }}
                            title={`${att.filename} (${formatBytes(att.size_bytes)})`}
                          >
                            <img
                              src={att.url}
                              alt={att.filename}
                              loading="lazy"
                              className="h-24 w-32 object-cover"
                            />
                            <span className="absolute inset-x-0 bottom-0 truncate bg-black/65 px-2 py-0.5 text-left text-[10px] text-white opacity-0 transition-opacity group-hover:opacity-100">
                              {att.filename}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}

                    {/* Non-image File Attachments */}
                    {fileAttachments.length > 0 && (
                      <div className="mt-2.5 flex flex-wrap gap-1.5">
                        {fileAttachments.map((att) => (
                          <a
                            key={att.id}
                            href={att.url}
                            download={att.filename}
                            className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] transition-colors hover:bg-[var(--bg-hover)]"
                            style={{
                              backgroundColor: "var(--bg-elevated)",
                              borderColor: "var(--border-default)",
                              color: "var(--ink-primary)",
                            }}
                          >
                            <FileText
                              className="h-3.5 w-3.5 shrink-0"
                              style={{ color: "var(--ink-secondary)" }}
                            />
                            <span className="max-w-[180px] truncate">{att.filename}</span>
                            <span
                              className="font-mono-tabular text-[10px]"
                              style={{ color: "var(--ink-muted)" }}
                            >
                              {formatBytes(att.size_bytes)}
                            </span>
                            <Download className="h-3 w-3 opacity-60" />
                          </a>
                        ))}
                      </div>
                    )}

                    {/* Session References */}
                    {issue.session_refs && issue.session_refs.length > 0 && (
                      <div className="mt-3 flex flex-wrap items-center gap-1.5">
                        {issue.session_refs.map((ref) => (
                          <SessionRefPill key={sessionRefKey(ref)} sessionRef={ref} />
                        ))}
                      </div>
                    )}

                    {/* Tags & Card Actions */}
                    <div
                      className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-2.5"
                      style={{ borderColor: "var(--border-subtle)" }}
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        {issue.tags?.map((tag) => (
                          <span
                            key={tag}
                            className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                            style={{
                              backgroundColor: "var(--bg-hover)",
                              color: "var(--ink-muted)",
                            }}
                          >
                            #{tag}
                          </span>
                        ))}
                        {issue.source_agent && (
                          <span
                            className="font-mono-tabular text-[10px]"
                            style={{ color: "var(--ink-muted)" }}
                          >
                            via {issue.source_agent}
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => addQuoteToComposer(issue.title, issue.id)}
                          className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                          style={{
                            borderColor: "var(--border-default)",
                            color: "var(--ink-secondary)",
                          }}
                          title="Quote this issue in the composer"
                        >
                          <Quote className="h-3 w-3" />
                          <span>Quote</span>
                        </button>

                        <button
                          type="button"
                          disabled={dispatchingId === issue.id}
                          onClick={() => void handleDispatch(issue)}
                          className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors hover:brightness-110 disabled:opacity-50 cursor-pointer"
                          style={{
                            backgroundColor: "var(--primary-soft)",
                            borderColor: "var(--primary-border)",
                            color: "var(--primary)",
                          }}
                          title="Dispatch this issue immediately to Maestro Supervisor"
                        >
                          {dispatchingId === issue.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Send className="h-3 w-3" />
                          )}
                          <span>Dispatch to Supervisor</span>
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Floating Bottom Rich Composer */}
      <FloatingRichComposer
        projects={projects}
        expanded={composerExpanded}
        onExpandedChange={setComposerExpanded}
        quotes={composerQuotes}
        onQuotesChange={setComposerQuotes}
        focusRequestId={focusRequestId}
        onCreated={() => void loadData()}
        onToast={onToast}
      />

      {/* Image Lightbox Modal */}
      {lightboxImage && (
        <div
          className="fixed inset-0 z-[80] flex items-center justify-center bg-black/80 p-6 backdrop-blur-xs"
          onClick={() => setLightboxImage(null)}
        >
          <div
            className="animate-modal-in relative max-h-full max-w-4xl overflow-hidden rounded-2xl border"
            style={{
              backgroundColor: "var(--bg-elevated)",
              borderColor: "var(--border-strong)",
              boxShadow: "var(--shadow-modal)",
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="flex items-center justify-between gap-3 border-b px-4 py-2.5 text-xs"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <span className="truncate font-medium">{lightboxImage.filename}</span>
              <div className="flex items-center gap-2">
                <a
                  href={lightboxImage.url}
                  download={lightboxImage.filename}
                  className="inline-flex items-center gap-1 rounded-md border px-2 py-1 hover:bg-[var(--bg-hover)]"
                  style={{ borderColor: "var(--border-default)" }}
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Download</span>
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxImage(null)}
                  className="rounded-md p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                  aria-label="Close image preview"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <img
              src={lightboxImage.url}
              alt={lightboxImage.filename}
              className="max-h-[78vh] w-auto max-w-full object-contain"
            />
          </div>
        </div>
      )}
    </div>
  );
}
