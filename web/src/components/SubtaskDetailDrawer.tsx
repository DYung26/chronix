import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  CheckCircle2,
  Circle,
  CircleDot,
  Clock,
  ExternalLink,
  GitBranch,
  History,
  Pencil,
  User,
  X,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import { AutoResizeTextarea } from "./AutoResizeTextarea";
import type {
  DelegationMode,
  GraphEdge,
  GraphNode,
  GraphNodeStatus,
  GraphRevision,
} from "../types";

interface SubtaskDetailDrawerProps {
  node: GraphNode | null;
  allNodes: GraphNode[];
  edges: GraphEdge[];
  onClose: () => void;
  onSelectNode: (nodeId: string) => void;
  onUpdated: () => Promise<void> | void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

const STATUS_OPTIONS: GraphNodeStatus[] = [
  "pending",
  "in_progress",
  "blocked",
  "done",
  "cancelled",
  "superseded",
];

const STATUS_META: Record<GraphNodeStatus, { label: string; color: string; bg: string }> = {
  pending: { label: "Pending", color: "var(--ink-secondary)", bg: "var(--bg-hover)" },
  in_progress: { label: "In Progress", color: "var(--primary)", bg: "var(--primary-soft)" },
  blocked: { label: "Blocked", color: "var(--danger)", bg: "var(--danger-soft)" },
  done: { label: "Done", color: "var(--live)", bg: "var(--live-soft)" },
  cancelled: { label: "Cancelled", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
  superseded: { label: "Superseded", color: "var(--secondary)", bg: "var(--secondary-soft)" },
};

function StatusIcon({ status }: { status: GraphNodeStatus }) {
  const color = STATUS_META[status]?.color || "var(--ink-muted)";
  if (status === "done") return <CheckCircle2 className="h-4 w-4 shrink-0" style={{ color }} />;
  if (status === "in_progress") return <CircleDot className="h-4 w-4 shrink-0" style={{ color }} />;
  if (status === "blocked" || status === "cancelled") {
    return <XCircle className="h-4 w-4 shrink-0" style={{ color }} />;
  }
  return <Circle className="h-4 w-4 shrink-0" style={{ color }} />;
}

function formatChangeVal(val: unknown): string {
  if (val === null || val === undefined || val === "") return "—";
  if (typeof val === "string") return val.length > 60 ? `${val.slice(0, 57)}…` : val;
  return JSON.stringify(val);
}

export function SubtaskDetailDrawer({
  node,
  allNodes,
  edges,
  onClose,
  onSelectNode,
  onUpdated,
  onToast,
}: SubtaskDetailDrawerProps) {
  const [revisions, setRevisions] = useState<GraphRevision[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);

  // Edit form fields
  const [editTitle, setEditTitle] = useState("");
  const [editStatus, setEditStatus] = useState<GraphNodeStatus>("pending");
  const [editPlan, setEditPlan] = useState("");
  const [editRawPrompt, setEditRawPrompt] = useState("");
  const [editDelegationMode, setEditDelegationMode] = useState<"" | DelegationMode>("");
  const [editProvider, setEditProvider] = useState("");
  const [editOrchId, setEditOrchId] = useState("");
  const [editAssignedAgent, setEditAssignedAgent] = useState("");
  const [editAssignee, setEditAssignee] = useState("");
  const [editPrUrl, setEditPrUrl] = useState("");
  const [editReason, setEditReason] = useState("");

  useEffect(() => {
    if (!node) return;
    setEditTitle(node.title);
    setEditStatus(node.status);
    setEditPlan(node.plan || "");
    setEditRawPrompt(node.raw_prompt || "");
    setEditDelegationMode(node.delegation_mode || "");
    setEditProvider(node.orchestration_provider || "");
    setEditOrchId(node.orchestration_id || "");
    setEditAssignedAgent(node.assigned_agent || "");
    setEditAssignee(node.assignee || "");
    setEditPrUrl(node.pr_url || "");
    setEditReason("");

    let active = true;
    setLoadingHistory(true);
    api
      .getGraphHistory(node.id)
      .then((res) => {
        if (active) setRevisions(res.revisions || []);
      })
      .catch(() => {
        if (active) setRevisions([]);
      })
      .finally(() => {
        if (active) setLoadingHistory(false);
      });
    return () => {
      active = false;
    };
  }, [node?.id, node?.version]);

  useEffect(() => {
    if (!node) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [node, onClose]);

  const nodesById = useMemo(() => new Map(allNodes.map((n) => [n.id, n])), [allNodes]);

  const relatedEdges = useMemo(() => {
    if (!node) return { outgoing: [] as GraphEdge[], incoming: [] as GraphEdge[] };
    return {
      outgoing: edges.filter((e) => e.from_id === node.id),
      incoming: edges.filter((e) => e.to_id === node.id),
    };
  }, [edges, node]);

  if (!node) return null;

  const statusMeta = STATUS_META[node.status] || STATUS_META.pending;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editTitle.trim()) return;
    if (editStatus === "done" && !editDelegationMode) {
      onToast(
        "error",
        "Delegation mode required",
        "Select a delegation mode (human, provider_agent, or internal_subagent) before marking done."
      );
      return;
    }
    setSaving(true);
    try {
      await api.updateGraphNode(node.id, {
        title: editTitle.trim(),
        status: editStatus,
        plan: editPlan,
        raw_prompt: editRawPrompt,
        delegation_mode: editDelegationMode || null,
        orchestration_provider:
          editDelegationMode === "provider_agent" ? editProvider.trim() || null : null,
        orchestration_id:
          editDelegationMode === "provider_agent" ? editOrchId.trim() || null : null,
        assigned_agent:
          editDelegationMode === "provider_agent" || editDelegationMode === "internal_subagent"
            ? editAssignedAgent.trim() || null
            : null,
        assignee: editAssignee.trim() || null,
        pr_url: editPrUrl.trim() || null,
        actor: "human",
        reason: editReason.trim() || "Updated from Subtask Detail Drawer",
      });
      onToast("success", "Subtask updated", `Saved v${node.version + 1}`);
      setEditing(false);
      await onUpdated();
    } catch (err) {
      onToast("error", "Could not update subtask", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const drawerContent = (
    <div
      className="fixed inset-0 z-[60] flex justify-end bg-black/50 backdrop-blur-[1px]"
      onClick={(e) => {
        e.stopPropagation();
        onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-label={`Subtask details: ${node.title}`}
    >
      <div
        className="flex h-full w-full max-w-xl flex-col border-l shadow-2xl"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-default)",
          color: "var(--ink-primary)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="flex items-start justify-between gap-3 border-b px-5 py-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5 font-mono-tabular text-[11px]">
              <span
                className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-semibold"
                style={{ color: statusMeta.color, backgroundColor: statusMeta.bg }}
              >
                <StatusIcon status={node.status} />
                {statusMeta.label}
              </span>
              <span
                className="rounded px-1.5 py-0.5"
                style={{ backgroundColor: "var(--bg-elevated)", color: "var(--ink-secondary)" }}
              >
                {node.id}
              </span>
              <span
                className="rounded px-1.5 py-0.5"
                style={{ backgroundColor: "var(--bg-elevated)", color: "var(--primary)" }}
              >
                v{node.version}
              </span>
              {node.project && (
                <span
                  className="rounded px-1.5 py-0.5"
                  style={{ backgroundColor: "var(--bg-elevated)", color: "var(--ink-muted)" }}
                >
                  {node.project}
                </span>
              )}
            </div>
            <h2 className="text-base font-semibold leading-snug">{node.title}</h2>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setEditing((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{ borderColor: "var(--border-default)", color: "var(--ink-primary)" }}
            >
              <Pencil className="h-3.5 w-3.5" />
              {editing ? "View" : "Edit"}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close subtask detail drawer"
              className="rounded-lg p-1.5 hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{ color: "var(--ink-muted)" }}
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {editing ? (
            <form onSubmit={handleSave} className="space-y-3">
              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Title
                </label>
                <input
                  type="text"
                  required
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Status
                  </label>
                  <select
                    value={editStatus}
                    onChange={(e) => setEditStatus(e.target.value as GraphNodeStatus)}
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  >
                    {STATUS_OPTIONS.map((s) => (
                      <option key={s} value={s}>
                        {STATUS_META[s].label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Delegation Mode
                  </label>
                  <select
                    value={editDelegationMode}
                    onChange={(e) => setEditDelegationMode(e.target.value as "" | DelegationMode)}
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  >
                    <option value="">Unset</option>
                    <option value="human">human</option>
                    <option value="provider_agent">provider_agent</option>
                    <option value="internal_subagent">internal_subagent</option>
                  </select>
                </div>
              </div>

              {editDelegationMode === "provider_agent" && (
                <div className="grid grid-cols-3 gap-2">
                  <input
                    type="text"
                    value={editProvider}
                    onChange={(e) => setEditProvider(e.target.value)}
                    placeholder="Provider (e.g. maestro)"
                    className="font-mono-tabular rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                  <input
                    type="text"
                    value={editOrchId}
                    onChange={(e) => setEditOrchId(e.target.value)}
                    placeholder="Orchestration ID *"
                    className="font-mono-tabular rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                  <input
                    type="text"
                    value={editAssignedAgent}
                    onChange={(e) => setEditAssignedAgent(e.target.value)}
                    placeholder="Assigned Agent *"
                    className="font-mono-tabular rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
              )}

              {editDelegationMode === "internal_subagent" && (
                <input
                  type="text"
                  value={editAssignedAgent}
                  onChange={(e) => setEditAssignedAgent(e.target.value)}
                  placeholder="Subagent ID (e.g. internal:research)"
                  className="font-mono-tabular w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              )}

              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Pull Request URL (unique per feature)
                </label>
                <input
                  type="url"
                  value={editPrUrl}
                  onChange={(e) => setEditPrUrl(e.target.value)}
                  placeholder="https://github.com/OWNER/REPO/pull/123"
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 font-mono-tabular text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Legacy Assignee (optional)
                </label>
                <input
                  type="text"
                  value={editAssignee}
                  onChange={(e) => setEditAssignee(e.target.value)}
                  placeholder="e.g. human, agent:antigravity"
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Plan / Description
                </label>
                <AutoResizeTextarea
                  minRows={4}
                  value={editPlan}
                  onChange={(e) => setEditPlan(e.target.value)}
                  placeholder="Detailed subtask plan or notes…"
                  className="mt-1 w-full rounded-lg border px-3 py-2 text-xs leading-relaxed focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Raw Prompt (optional)
                </label>
                <AutoResizeTextarea
                  minRows={2}
                  value={editRawPrompt}
                  onChange={(e) => setEditRawPrompt(e.target.value)}
                  placeholder="Original prompt context…"
                  className="mt-1 w-full rounded-lg border px-3 py-2 text-xs leading-relaxed focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div>
                <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Revision Reason
                </label>
                <input
                  type="text"
                  value={editReason}
                  onChange={(e) => setEditReason(e.target.value)}
                  placeholder="Why are you updating this subtask?"
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setEditing(false)}
                  className="rounded-lg border px-3 py-1.5 text-xs cursor-pointer"
                  style={{ borderColor: "var(--border-default)", color: "var(--ink-secondary)" }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg px-3.5 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
                  style={{ backgroundColor: "var(--primary)", color: "#111214" }}
                >
                  {saving ? "Saving…" : `Save v${node.version + 1}`}
                </button>
              </div>
            </form>
          ) : (
            <>
              {/* Properties Metadata Grid */}
              <div
                className="grid grid-cols-2 gap-3 rounded-xl border p-3.5 text-xs"
                style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
              >
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Delegation Mode
                  </div>
                  <div className="mt-0.5 font-mono-tabular font-medium">
                    {node.delegation_mode || "—"}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Assigned Agent
                  </div>
                  <div className="mt-0.5 flex items-center gap-1 font-mono-tabular font-medium">
                    <User className="h-3 w-3 shrink-0" style={{ color: "var(--ink-muted)" }} />
                    {node.assigned_agent || node.assignee || "—"}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Orchestration Provider
                  </div>
                  <div className="mt-0.5 font-mono-tabular font-medium">
                    {node.orchestration_provider || "—"}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Orchestration ID
                  </div>
                  <div className="mt-0.5 truncate font-mono-tabular font-medium" title={node.orchestration_id || ""}>
                    {node.orchestration_id || "—"}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Root Task / Parent
                  </div>
                  <div className="mt-0.5 font-mono-tabular font-medium">
                    {node.root_task_id || "—"}
                    {node.parent_id ? ` / ${node.parent_id}` : ""}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Progress / Readiness
                  </div>
                  <div className="mt-0.5 font-mono-tabular font-medium">
                    {node.child_count && node.child_count > 0
                      ? `${node.done_count ?? 0}/${node.total_count ?? 0} (${node.percent_complete ?? 0}%)`
                      : node.is_ready
                      ? "Ready"
                      : node.is_blocked
                      ? "Blocked"
                      : node.status}
                  </div>
                </div>
                {node.pr_url && (
                  <div className="col-span-2">
                    <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                      Pull Request
                    </div>
                    <a
                      href={node.pr_url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-0.5 inline-flex items-center gap-1 break-all font-mono-tabular text-xs underline"
                      style={{ color: "var(--primary)" }}
                    >
                      <ExternalLink className="h-3 w-3 shrink-0" />
                      {node.pr_url}
                    </a>
                  </div>
                )}
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Created
                  </div>
                  <div className="mt-0.5 font-mono-tabular text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                    {new Date(node.created_at).toLocaleString()}
                  </div>
                </div>
                <div>
                  <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                    Updated
                  </div>
                  <div className="mt-0.5 font-mono-tabular text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                    {new Date(node.updated_at).toLocaleString()}
                  </div>
                </div>
              </div>

              {/* Plan / Description */}
              <div className="space-y-1.5">
                <div className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  Plan / Description
                </div>
                <div
                  className="whitespace-pre-wrap rounded-xl border p-3 text-xs leading-relaxed"
                  style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                >
                  {node.plan?.trim() ? (
                    node.plan
                  ) : (
                    <span style={{ color: "var(--ink-muted)" }}>No plan recorded.</span>
                  )}
                </div>
              </div>

              {node.raw_prompt?.trim() && (
                <div className="space-y-1.5">
                  <div className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Raw Prompt
                  </div>
                  <div
                    className="whitespace-pre-wrap rounded-xl border p-3 text-xs leading-relaxed"
                    style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                  >
                    {node.raw_prompt}
                  </div>
                </div>
              )}

              {/* Dependencies & Edges */}
              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                  <GitBranch className="h-3 w-3" />
                  Dependencies &amp; Edges
                </div>
                {relatedEdges.outgoing.length === 0 && relatedEdges.incoming.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                    No dependency edges.
                  </p>
                ) : (
                  <div className="space-y-1">
                    {relatedEdges.outgoing.map((e, i) => {
                      const target = nodesById.get(e.to_id);
                      return (
                        <button
                          key={`out-${i}`}
                          type="button"
                          onClick={() => target && onSelectNode(e.to_id)}
                          className="flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-[11px] hover:bg-[var(--bg-hover)] cursor-pointer"
                          style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                        >
                          <span className="truncate">
                            <span className="font-mono-tabular opacity-70">{e.kind} → </span>
                            {target ? `${target.title} (${target.id})` : e.to_id}
                          </span>
                          {target && (
                            <span className="ml-2 shrink-0 font-mono-tabular text-[10px]" style={{ color: STATUS_META[target.status].color }}>
                              {target.status}
                            </span>
                          )}
                        </button>
                      );
                    })}
                    {relatedEdges.incoming.map((e, i) => {
                      const src = nodesById.get(e.from_id);
                      return (
                        <button
                          key={`in-${i}`}
                          type="button"
                          onClick={() => src && onSelectNode(e.from_id)}
                          className="flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-[11px] hover:bg-[var(--bg-hover)] cursor-pointer"
                          style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                        >
                          <span className="truncate">
                            <span className="font-mono-tabular opacity-70">← {e.kind} by </span>
                            {src ? `${src.title} (${src.id})` : e.from_id}
                          </span>
                          {src && (
                            <span className="ml-2 shrink-0 font-mono-tabular text-[10px]" style={{ color: STATUS_META[src.status].color }}>
                              {src.status}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          )}

          {/* Version History (v1..vN) */}
          <div className="space-y-2 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
            <div className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              <History className="h-3 w-3" />
              Version History (v1..v{node.version})
            </div>
            {loadingHistory ? (
              <div className="h-14 animate-pulse rounded-lg" style={{ backgroundColor: "var(--bg-elevated)" }} />
            ) : revisions.length === 0 ? (
              <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                No revisions recorded.
              </p>
            ) : (
              <div className="space-y-2">
                {[...revisions].reverse().map((rev) => (
                  <div
                    key={rev.id}
                    className="rounded-xl border px-3 py-2 text-[11px]"
                    style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="flex items-center justify-between gap-2 font-mono-tabular">
                      <span className="font-semibold" style={{ color: "var(--primary)" }}>
                        v{rev.version} · {rev.actor}
                      </span>
                      <span className="inline-flex items-center gap-1 text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        <Clock className="h-2.5 w-2.5" />
                        {new Date(rev.changed_at).toLocaleString()}
                      </span>
                    </div>
                    {rev.reason && (
                      <p className="mt-1" style={{ color: "var(--ink-secondary)" }}>
                        {rev.reason}
                      </p>
                    )}
                    {rev.changes && Object.keys(rev.changes).length > 0 && (
                      <div className="mt-1.5 space-y-0.5 font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                        {Object.entries(rev.changes).map(([field, diff]) => {
                          const fromVal = diff && "from" in diff ? diff.from : diff?.old;
                          const toVal = diff && "to" in diff ? diff.to : diff?.new;
                          return (
                            <div key={field} className="truncate">
                              <span style={{ color: "var(--ink-secondary)" }}>{field}:</span>{" "}
                              {formatChangeVal(fromVal)} → {formatChangeVal(toVal)}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  if (typeof document !== "undefined") {
    return createPortal(drawerContent, document.body);
  }
  return drawerContent;
}
