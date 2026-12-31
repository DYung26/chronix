import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  Circle,
  CircleDot,
  Clock,
  ExternalLink,
  GitBranch,
  History,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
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
  GraphSummary,
  ProjectInfo,
} from "../types";

interface TaskGraphViewProps {
  projects: ProjectInfo[];
  initialRootTaskId?: string;
  refreshKey: number;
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

const STATUS_STYLE: Record<
  GraphNodeStatus,
  { label: string; color: string; bg: string }
> = {
  pending: { label: "Pending", color: "var(--ink-secondary)", bg: "var(--bg-hover)" },
  in_progress: { label: "In Progress", color: "var(--primary)", bg: "var(--primary-soft)" },
  blocked: { label: "Blocked", color: "var(--danger)", bg: "var(--danger-soft)" },
  done: { label: "Done", color: "var(--live)", bg: "var(--live-soft)" },
  cancelled: { label: "Cancelled", color: "var(--ink-muted)", bg: "var(--bg-hover)" },
  superseded: { label: "Superseded", color: "var(--secondary)", bg: "var(--secondary-soft)" },
};

function StatusIcon({ status }: { status: GraphNodeStatus }) {
  const color = STATUS_STYLE[status]?.color || "var(--ink-muted)";
  if (status === "done") return <CheckCircle2 className="h-3.5 w-3.5 shrink-0" style={{ color }} />;
  if (status === "in_progress") return <CircleDot className="h-3.5 w-3.5 shrink-0" style={{ color }} />;
  if (status === "blocked" || status === "cancelled") {
    return <XCircle className="h-3.5 w-3.5 shrink-0" style={{ color }} />;
  }
  return <Circle className="h-3.5 w-3.5 shrink-0" style={{ color }} />;
}

interface TreeRow {
  node: GraphNode;
  depth: number;
}

export function TaskGraphView({ projects, initialRootTaskId = "", refreshKey, onToast }: TaskGraphViewProps) {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [summary, setSummary] = useState<GraphSummary | null>(null);
  const [readyIds, setReadyIds] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);

  const [projectFilter, setProjectFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [rootTaskFilter, setRootTaskFilter] = useState<string>(initialRootTaskId);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [readyOnly, setReadyOnly] = useState(false);
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (initialRootTaskId) {
      setRootTaskFilter(initialRootTaskId);
    }
  }, [initialRootTaskId]);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [revisions, setRevisions] = useState<GraphRevision[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [saving, setSaving] = useState(false);
  const loadSeqRef = useRef(0);

  // Edit fields for selected node
  const [editTitle, setEditTitle] = useState("");
  const [editPlan, setEditPlan] = useState("");
  const [editAssignee, setEditAssignee] = useState("");
  const [editDelegationMode, setEditDelegationMode] = useState<"" | DelegationMode>("");
  const [editProvider, setEditProvider] = useState("");
  const [editOrchId, setEditOrchId] = useState("");
  const [editAssignedAgent, setEditAssignedAgent] = useState("");
  const [editReason, setEditReason] = useState("");

  // Create modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newProject, setNewProject] = useState("");
  const [newParentId, setNewParentId] = useState<string>("");
  const [newRootTaskId, setNewRootTaskId] = useState("");
  const [newAssignee, setNewAssignee] = useState("");
  const [newDelegationMode, setNewDelegationMode] = useState<"" | DelegationMode>("");
  const [newProvider, setNewProvider] = useState("");
  const [newOrchId, setNewOrchId] = useState("");
  const [newAssignedAgent, setNewAssignedAgent] = useState("");
  const [newPlan, setNewPlan] = useState("");
  const [creating, setCreating] = useState(false);

  const loadGraph = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    try {
      const [graphRes, readyRes] = await Promise.all([
        api.getGraph({
          project: projectFilter || undefined,
          taskCategory: categoryFilter !== "all" ? categoryFilter : undefined,
        }),
        api.getReadyGraphNodes({
          project: projectFilter || undefined,
          taskCategory: categoryFilter !== "all" ? categoryFilter : undefined,
          rootTaskId: rootTaskFilter || undefined,
        }),
      ]);
      if (seq !== loadSeqRef.current) return;
      setNodes(graphRes.nodes);
      setEdges(graphRes.edges);
      setSummary(graphRes.summary);
      setReadyIds(new Set(readyRes.nodes.map((n) => n.id)));
      setSelectedId((prev) => {
        if (prev && graphRes.nodes.some((n) => n.id === prev)) return prev;
        return graphRes.nodes[0]?.id ?? null;
      });
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      onToast("error", "Failed to load task graph", err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === loadSeqRef.current) setLoading(false);
    }
  }, [projectFilter, categoryFilter, rootTaskFilter, onToast]);

  useEffect(() => {
    loadGraph();
  }, [loadGraph, refreshKey]);

  const nodesById = useMemo(() => {
    const map = new Map<string, GraphNode>();
    for (const n of nodes) map.set(n.id, n);
    return map;
  }, [nodes]);

  const selectedNode = selectedId ? nodesById.get(selectedId) ?? null : null;

  useEffect(() => {
    if (!selectedNode) {
      setRevisions([]);
      return;
    }
    setEditTitle(selectedNode.title);
    setEditPlan(selectedNode.plan || "");
    setEditAssignee(selectedNode.assignee || "");
    setEditDelegationMode(selectedNode.delegation_mode || "");
    setEditProvider(selectedNode.orchestration_provider || "");
    setEditOrchId(selectedNode.orchestration_id || "");
    setEditAssignedAgent(selectedNode.assigned_agent || "");
    setEditReason("");

    let active = true;
    setLoadingHistory(true);
    api
      .getGraphHistory(selectedNode.id)
      .then((res) => {
        if (active) setRevisions(res.revisions);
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
  }, [selectedNode?.id, selectedNode?.version]);

  const treeRows = useMemo<TreeRow[]>(() => {
    const childrenMap = new Map<string | null, GraphNode[]>();
    for (const n of nodes) {
      const pKey = n.parent_id && nodesById.has(n.parent_id) ? n.parent_id : null;
      const list = childrenMap.get(pKey) || [];
      list.push(n);
      childrenMap.set(pKey, list);
    }

    const rootOptionsList = Array.from(
      new Map(
        nodes
          .filter((n) => n.root_task_id)
          .map((n) => {
            const rid = n.root_task_id as string;
            const rootNode = nodes.find((r) => r.root_task_id === rid && !r.parent_id) || n;
            return [rid, { id: rid, title: rootNode.title, updated_at: rootNode.updated_at }];
          })
      ).values()
    ).sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""));

    // Order top-level roots newest-updated first so freshly planned goals appear at the top
    const topRoots = (childrenMap.get(null) || []).slice().sort((a, b) =>
      (b.updated_at || "").localeCompare(a.updated_at || "")
    );
    childrenMap.set(null, topRoots);

    const ordered: TreeRow[] = [];
    const visited = new Set<string>();
    const walk = (parentId: string | null, depth: number) => {
      const children = childrenMap.get(parentId) || [];
      for (const child of children) {
        if (visited.has(child.id)) continue;
        visited.add(child.id);
        ordered.push({ node: child, depth });
        walk(child.id, depth + 1);
      }
    };
    walk(null, 0);
    // Append any nodes in disconnected cycles if present
    for (const n of nodes) {
      if (!visited.has(n.id)) ordered.push({ node: n, depth: 0 });
    }

    const needle = query.trim().toLowerCase();
    void rootOptionsList;
    return ordered.filter(({ node }) => {
      if (rootTaskFilter && node.root_task_id !== rootTaskFilter) return false;
      if (readyOnly && !readyIds.has(node.id)) return false;
      if (statusFilter !== "all" && node.status !== statusFilter) return false;
      if (needle) {
        const hay = `${node.title} ${node.id} ${node.root_task_id || ""} ${node.project} ${node.task_category || ""} ${node.assignee || ""} ${node.plan || ""}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
  }, [nodes, nodesById, rootTaskFilter, readyOnly, readyIds, statusFilter, query]);

  const rootTaskOptions = useMemo(() => {
    const map = new Map<string, { id: string; title: string; updated_at: string }>();
    for (const n of nodes) {
      if (!n.root_task_id) continue;
      const existing = map.get(n.root_task_id);
      if (!existing || !n.parent_id) {
        map.set(n.root_task_id, {
          id: n.root_task_id,
          title: n.title,
          updated_at: n.updated_at || "",
        });
      }
    }
    return Array.from(map.values()).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }, [nodes]);

  const projectOptions = useMemo(() => {
    const set = new Set<string>();
    for (const p of projects) set.add(p.name);
    for (const n of nodes) if (n.project) set.add(n.project);
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [projects, nodes]);

  const selectedEdges = useMemo(() => {
    if (!selectedNode) return { outgoing: [] as GraphEdge[], incoming: [] as GraphEdge[] };
    return {
      outgoing: edges.filter((e) => e.from_id === selectedNode.id),
      incoming: edges.filter((e) => e.to_id === selectedNode.id),
    };
  }, [edges, selectedNode]);

  const handleStatusChange = async (status: GraphNodeStatus) => {
    if (!selectedNode || selectedNode.status === status) return;
    setSaving(true);
    try {
      const payload: Parameters<typeof api.updateGraphNode>[1] = {
        status,
        actor: "human",
        reason: editReason.trim() || `Status changed to ${status} in dashboard`,
      };
      const trimmedTitle = editTitle.trim();
      if (trimmedTitle && trimmedTitle !== selectedNode.title) {
        payload.title = trimmedTitle;
      }
      if (editPlan !== (selectedNode.plan || "")) {
        payload.plan = editPlan;
      }
      const trimmedAssignee = editAssignee.trim() || null;
      if (trimmedAssignee !== (selectedNode.assignee || null)) {
        payload.assignee = trimmedAssignee;
      }
      const nextMode = editDelegationMode || null;
      if (nextMode !== (selectedNode.delegation_mode || null)) {
        payload.delegation_mode = nextMode;
      }
      if (nextMode === "provider_agent") {
        payload.orchestration_provider = editProvider.trim() || null;
        payload.orchestration_id = editOrchId.trim() || null;
        payload.assigned_agent = editAssignedAgent.trim() || null;
      } else if (nextMode === "internal_subagent") {
        payload.assigned_agent = editAssignedAgent.trim() || null;
      }
      await api.updateGraphNode(selectedNode.id, payload);
      onToast("success", "Node status updated", `${trimmedTitle || selectedNode.title} → ${status}`);
      await loadGraph();
    } catch (err) {
      onToast("error", "Update failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleSaveDetails = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedNode) return;
    setSaving(true);
    try {
      await api.updateGraphNode(selectedNode.id, {
        title: editTitle.trim() || selectedNode.title,
        plan: editPlan,
        assignee: editAssignee.trim() || null,
        delegation_mode: editDelegationMode || null,
        orchestration_provider:
          editDelegationMode === "provider_agent" ? editProvider.trim() || null : null,
        orchestration_id:
          editDelegationMode === "provider_agent" ? editOrchId.trim() || null : null,
        assigned_agent:
          editDelegationMode === "provider_agent" || editDelegationMode === "internal_subagent"
            ? editAssignedAgent.trim() || null
            : null,
        actor: "human",
        reason: editReason.trim() || "Updated from dashboard",
      });
      onToast("success", "Node updated", `Saved v${selectedNode.version + 1}`);
      await loadGraph();
    } catch (err) {
      onToast("error", "Save failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const openCreateModal = (parentNode?: GraphNode) => {
    setNewTitle("");
    setNewProject(parentNode?.project || projectFilter || projects[0]?.name || "");
    setNewParentId(parentNode?.id || "");
    setNewRootTaskId(parentNode?.root_task_id || "");
    setNewAssignee("");
    setNewDelegationMode("");
    setNewProvider("");
    setNewOrchId("");
    setNewAssignedAgent("");
    setNewPlan("");
    setCreateOpen(true);
  };

  const handleCreateNode = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    setCreating(true);
    try {
      const res = await api.createGraphNode({
        title: newTitle.trim(),
        project: newProject.trim(),
        parent_id: newParentId.trim() || null,
        root_task_id: newRootTaskId.trim() || null,
        assignee: newAssignee.trim() || null,
        delegation_mode: newDelegationMode || null,
        orchestration_provider:
          newDelegationMode === "provider_agent" ? newProvider.trim() || null : null,
        orchestration_id:
          newDelegationMode === "provider_agent" ? newOrchId.trim() || null : null,
        assigned_agent:
          newDelegationMode === "provider_agent" || newDelegationMode === "internal_subagent"
            ? newAssignedAgent.trim() || null
            : null,
        plan: newPlan.trim(),
        actor: "human",
        reason: "Created from dashboard",
      });
      setCreateOpen(false);
      onToast("success", "Graph node created", res.node.title);
      await loadGraph();
      setSelectedId(res.node.id);
    } catch (err) {
      onToast("error", "Could not create node", err instanceof Error ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-5 px-4 py-5 sm:px-7 sm:py-6 lg:h-full lg:overflow-hidden">
      {/* Header */}
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[38px]">
            Task Graph
          </h1>
          <p className="mt-1.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            Progressive subtask DAG, readiness queue, and versioned scope evolution (v1 → vN)
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a
            href="/api/graph/view"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-default)" }}
          >
            <ExternalLink className="h-3.5 w-3.5" style={{ color: "var(--ink-secondary)" }} />
            Standalone Graph
          </a>
          <button
            onClick={() => loadGraph()}
            disabled={loading}
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] cursor-pointer disabled:opacity-50"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-default)" }}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <button
            onClick={() => openCreateModal()}
            className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 cursor-pointer"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
            New Node
          </button>
        </div>
      </header>

      {/* Summary + Filter Bar */}
      <div
        className="flex shrink-0 flex-wrap items-center gap-2.5 rounded-2xl border p-3"
        style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
      >
        <div
          className="flex min-w-[200px] flex-1 items-center gap-2 rounded-lg border px-3 py-1.5"
          style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
        >
          <Search className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search node title, ID, assignee, or plan…"
            className="w-full bg-transparent text-xs focus:outline-none"
          />
          {query && (
            <button onClick={() => setQuery("")} className="opacity-60 hover:opacity-100 cursor-pointer">
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <select
          value={rootTaskFilter}
          onChange={(e) => setRootTaskFilter(e.target.value)}
          className="max-w-[260px] rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="">All Top-Level Goals ({rootTaskOptions.length})</option>
          {rootTaskOptions.map((r) => (
            <option key={r.id} value={r.id}>
              {r.id} · {r.title.slice(0, 42)}
            </option>
          ))}
        </select>

        <select
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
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
          value={projectFilter}
          onChange={(e) => setProjectFilter(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="">All Projects</option>
          <option value="no_project">No Project (Unattached)</option>
          {projectOptions.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
          style={{
            backgroundColor: "var(--bg-input)",
            borderColor: "var(--border-default)",
            color: "var(--ink-primary)",
          }}
        >
          <option value="all">All Statuses</option>
          {STATUS_OPTIONS.map((s) => (
            <option key={s} value={s}>
              {STATUS_STYLE[s].label}
            </option>
          ))}
        </select>

        <button
          onClick={() => setReadyOnly((v) => !v)}
          className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer"
          style={{
            backgroundColor: readyOnly ? "var(--live-soft)" : "var(--bg-input)",
            borderColor: readyOnly ? "var(--live-border)" : "var(--border-default)",
            color: readyOnly ? "var(--live)" : "var(--ink-secondary)",
          }}
        >
          <Sparkles className="h-3.5 w-3.5" />
          Ready ({readyIds.size})
        </button>

        {summary && (
          <div className="ml-auto flex items-center gap-3 font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
            <span>{summary.total} nodes</span>
            <span style={{ color: "var(--primary)" }}>{summary.in_progress} active</span>
            <span style={{ color: "var(--live)" }}>{summary.done} done ({summary.percent_complete}%)</span>
          </div>
        )}
      </div>

      {/* Main Split: Tree Pane + Inspector/History Pane (independently scrollable) */}
      <div className="grid grid-cols-1 gap-5 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1fr)_420px] lg:overflow-hidden">
        {/* Left: Hierarchy / DAG List */}
        <section
          className="flex flex-col rounded-2xl border lg:h-full lg:min-h-0 lg:overflow-hidden"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex shrink-0 items-center justify-between border-b px-4 py-3"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center gap-2">
              <GitBranch className="h-4 w-4" style={{ color: "var(--primary)" }} />
              <span className="text-xs font-semibold">Subtask Hierarchy</span>
            </div>
            <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
              {treeRows.length} shown
            </span>
          </div>

          <div className="flex-1 space-y-1.5 p-3 lg:min-h-0 lg:overflow-y-auto">
            {loading && nodes.length === 0 ? (
              <div className="space-y-2 py-4">
                {Array.from({ length: 5 }).map((_, i) => (
                  <div
                    key={i}
                    className="h-14 animate-pulse rounded-xl"
                    style={{ backgroundColor: "var(--bg-elevated)" }}
                  />
                ))}
              </div>
            ) : treeRows.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <GitBranch className="h-7 w-7 opacity-30" />
                <p className="mt-3 text-sm font-medium">No graph nodes found</p>
                <p className="mt-1 max-w-xs text-xs" style={{ color: "var(--ink-muted)" }}>
                  Add a subtask node here or via <code className="font-mono-tabular">chronix graph add</code> / MCP <code className="font-mono-tabular">graph_add_node</code>.
                </p>
              </div>
            ) : (
              treeRows.map(({ node, depth }) => {
                const isSelected = node.id === selectedId;
                const isReady = readyIds.has(node.id);
                const st = STATUS_STYLE[node.status];
                return (
                  <button
                    key={node.id}
                    onClick={() => setSelectedId(node.id)}
                    className="flex w-full items-center justify-between gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                    style={{
                      marginLeft: `${Math.min(depth, 5) * 18}px`,
                      width: `calc(100% - ${Math.min(depth, 5) * 18}px)`,
                      backgroundColor: isSelected ? "var(--bg-hover)" : "var(--bg-elevated)",
                      borderColor: isSelected ? "var(--primary-border)" : "var(--border-subtle)",
                    }}
                  >
                    <div className="flex min-w-0 items-start gap-2.5">
                      <div className="mt-0.5">
                        <StatusIcon status={node.status} />
                      </div>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-xs font-semibold">{node.title}</span>
                          <span
                            className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                            style={{ backgroundColor: "var(--bg-surface)", color: "var(--ink-muted)" }}
                          >
                            v{node.version}
                          </span>
                          {isReady && (
                            <span
                              className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold"
                              style={{ backgroundColor: "var(--live-soft)", color: "var(--live)" }}
                            >
                              READY
                            </span>
                          )}
                          {!isReady && (node.blocked_by?.length ?? 0) > 0 && (
                            <span
                              className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold"
                              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                            >
                              BLOCKED ({node.blocked_by?.length})
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-2 font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
                          <span>{node.id}</span>
                          {node.project && <span>· {node.project}</span>}
                          {node.delegation_mode && (
                            <span className="rounded px-1 py-0.5" style={{ backgroundColor: "var(--bg-surface)", color: "var(--primary)" }}>
                              {node.delegation_mode === "provider_agent"
                                ? `${node.orchestration_provider || "provider"}/${node.assigned_agent || "agent"}`
                                : node.delegation_mode === "internal_subagent"
                                ? `subagent:${node.assigned_agent || "internal"}`
                                : "human"}
                            </span>
                          )}
                          {node.assignee && (
                            <span className="inline-flex items-center gap-1" style={{ color: "var(--secondary)" }}>
                              <User className="h-2.5 w-2.5" />
                              {node.assignee}
                            </span>
                          )}
                          {(node.total_count ?? 0) > 1 && (
                            <span>
                              · {node.done_count}/{node.total_count} ({node.percent_complete}%)
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    <span
                      className="shrink-0 rounded-md px-2 py-0.5 text-[10px] font-medium"
                      style={{ backgroundColor: st.bg, color: st.color }}
                    >
                      {st.label}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </section>

        {/* Right: Node Inspector & Evolution History */}
        <aside
          className="flex flex-col rounded-2xl border lg:h-full lg:min-h-0 lg:overflow-hidden"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          {!selectedNode ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <History className="h-7 w-7 opacity-30" />
              <p className="mt-3 text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                Select a node to inspect its plan, edges, and v1 → vN history
              </p>
            </div>
          ) : (
            <>
              <div
                className="flex shrink-0 items-center justify-between gap-2 border-b px-4 py-3"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="rounded px-1.5 py-0.5 font-mono-tabular text-[11px] font-medium"
                    style={{ backgroundColor: "var(--bg-elevated)", color: "var(--primary)" }}
                  >
                    {selectedNode.id}
                  </span>
                  <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    v{selectedNode.version}
                  </span>
                </div>
                <button
                  onClick={() => openCreateModal(selectedNode)}
                  className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{ borderColor: "var(--border-default)" }}
                >
                  <Plus className="h-3 w-3" />
                  Add Subtask
                </button>
              </div>

              <div className="flex-1 space-y-5 p-4 lg:min-h-0 lg:overflow-y-auto">
                {/* Quick Status Bar */}
                <div>
                  <div className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Status
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {STATUS_OPTIONS.map((s) => {
                      const active = selectedNode.status === s;
                      const st = STATUS_STYLE[s];
                      return (
                        <button
                          key={s}
                          disabled={saving}
                          onClick={() => handleStatusChange(s)}
                          className="rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-50"
                          style={{
                            backgroundColor: active ? st.bg : "var(--bg-elevated)",
                            borderColor: active ? st.color : "var(--border-subtle)",
                            color: active ? st.color : "var(--ink-secondary)",
                          }}
                        >
                          {st.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Edit Details Form */}
                <form onSubmit={handleSaveDetails} className="space-y-3">
                  <div>
                    <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                      Title
                    </label>
                    <AutoResizeTextarea
                      minRows={1}
                      preventNewlineOnEnter
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs leading-snug focus:outline-none"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                      }}
                    />
                  </div>

                  <div>
                    <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                      Delegation Mode (required before Done)
                    </label>
                    <select
                      value={editDelegationMode}
                      onChange={(e) => setEditDelegationMode(e.target.value as "" | DelegationMode)}
                      className="mt-1 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      <option value="">Unset (flexible while open)</option>
                      <option value="human">human</option>
                      <option value="provider_agent">provider_agent (external orchestration)</option>
                      <option value="internal_subagent">internal_subagent (same harness)</option>
                    </select>
                  </div>

                  {editDelegationMode === "provider_agent" && (
                    <div className="grid grid-cols-3 gap-2">
                      <input
                        type="text"
                        value={editProvider}
                        onChange={(e) => setEditProvider(e.target.value)}
                        placeholder="Provider *"
                        className="rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                      <input
                        type="text"
                        value={editOrchId}
                        onChange={(e) => setEditOrchId(e.target.value)}
                        placeholder="Orch ID *"
                        className="font-mono-tabular rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
                        style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                      />
                      <input
                        type="text"
                        value={editAssignedAgent}
                        onChange={(e) => setEditAssignedAgent(e.target.value)}
                        placeholder="Agent *"
                        className="font-mono-tabular rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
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
                    <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                      Legacy Assignee (optional)
                    </label>
                    <input
                      type="text"
                      value={editAssignee}
                      onChange={(e) => setEditAssignee(e.target.value)}
                      placeholder="e.g. human, agent:antigravity"
                      className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                      }}
                    />
                  </div>

                  <div>
                    <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                      Plan / Scope Notes
                    </label>
                    <AutoResizeTextarea
                      minRows={3}
                      value={editPlan}
                      onChange={(e) => setEditPlan(e.target.value)}
                      className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs leading-relaxed focus:outline-none"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                      }}
                    />
                  </div>

                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={editReason}
                      onChange={(e) => setEditReason(e.target.value)}
                      placeholder="Revision reason (optional)…"
                      className="flex-1 rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                      }}
                    />
                    <button
                      type="submit"
                      disabled={saving}
                      className="rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 cursor-pointer disabled:opacity-50"
                      style={{ backgroundColor: "var(--primary)", color: "#111214" }}
                    >
                      {saving ? "Saving…" : "Save v" + (selectedNode.version + 1)}
                    </button>
                  </div>
                </form>

                {/* Dependency Edges */}
                {(selectedEdges.outgoing.length > 0 || selectedEdges.incoming.length > 0) && (
                  <div className="space-y-2 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Dependencies &amp; Edges
                    </div>
                    <div className="space-y-1">
                      {selectedEdges.outgoing.map((e, i) => {
                        const target = nodesById.get(e.to_id);
                        return (
                          <button
                            key={`out-${i}`}
                            onClick={() => setSelectedId(e.to_id)}
                            className="flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-[11px] hover:bg-[var(--bg-hover)] cursor-pointer"
                            style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                          >
                            <span className="truncate">
                              <span className="font-mono-tabular opacity-70">{e.kind} → </span>
                              {target?.title || e.to_id}
                            </span>
                          </button>
                        );
                      })}
                      {selectedEdges.incoming.map((e, i) => {
                        const src = nodesById.get(e.from_id);
                        return (
                          <button
                            key={`in-${i}`}
                            onClick={() => setSelectedId(e.from_id)}
                            className="flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-[11px] hover:bg-[var(--bg-hover)] cursor-pointer"
                            style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                          >
                            <span className="truncate">
                              <span className="font-mono-tabular opacity-70">← {e.kind} by </span>
                              {src?.title || e.from_id}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* Evolution History (v1 -> vN) */}
                <div className="space-y-2 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
                  <div className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    <History className="h-3 w-3" />
                    Evolution History ({revisions.length})
                  </div>
                  {loadingHistory ? (
                    <div className="h-16 animate-pulse rounded-lg" style={{ backgroundColor: "var(--bg-elevated)" }} />
                  ) : revisions.length === 0 ? (
                    <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                      No revisions recorded yet.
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
                          {Object.keys(rev.changes || {}).length > 0 && (
                            <div className="mt-1 flex flex-wrap gap-1">
                              {Object.keys(rev.changes).map((field) => (
                                <span
                                  key={field}
                                  className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px]"
                                  style={{ backgroundColor: "var(--bg-surface)", color: "var(--ink-muted)" }}
                                >
                                  {field}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </aside>
      </div>

      {/* Create Node Modal */}
      {createOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ backgroundColor: "rgba(0, 0, 0, 0.65)", backdropFilter: "blur(4px)" }}
          onClick={() => setCreateOpen(false)}
        >
          <div
            className="w-full max-w-md rounded-2xl border p-5 shadow-2xl"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-default)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">
                {newParentId ? `Add Subtask under ${newParentId}` : "New Task Graph Node"}
              </h2>
              <button
                onClick={() => setCreateOpen(false)}
                className="rounded-lg p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={handleCreateNode} className="mt-4 space-y-3">
              <div>
                <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  Title *
                </label>
                <AutoResizeTextarea
                  minRows={1}
                  preventNewlineOnEnter
                  required
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  placeholder="Describe the subtask or milestone…"
                  className="mt-1 w-full rounded-lg border px-3 py-2 text-xs leading-snug focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                    Project
                  </label>
                  <input
                    type="text"
                    value={newProject}
                    onChange={(e) => setNewProject(e.target.value)}
                    placeholder="chronix"
                    className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                    Delegation Mode (optional)
                  </label>
                  <select
                    value={newDelegationMode}
                    onChange={(e) => setNewDelegationMode(e.target.value as "" | DelegationMode)}
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none cursor-pointer"
                    style={{
                      backgroundColor: "var(--bg-input)",
                      borderColor: "var(--border-default)",
                      color: "var(--ink-primary)",
                    }}
                  >
                    <option value="">Unset (decide later)</option>
                    <option value="human">human</option>
                    <option value="provider_agent">provider_agent</option>
                    <option value="internal_subagent">internal_subagent</option>
                  </select>
                </div>
              </div>

              {newDelegationMode === "provider_agent" && (
                <div className="grid grid-cols-3 gap-2">
                  <input
                    type="text"
                    value={newProvider}
                    onChange={(e) => setNewProvider(e.target.value)}
                    placeholder="Provider *"
                    className="rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                  <input
                    type="text"
                    value={newOrchId}
                    onChange={(e) => setNewOrchId(e.target.value)}
                    placeholder="Orch ID *"
                    className="font-mono-tabular rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                  <input
                    type="text"
                    value={newAssignedAgent}
                    onChange={(e) => setNewAssignedAgent(e.target.value)}
                    placeholder="Agent *"
                    className="font-mono-tabular rounded-lg border px-2 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
              )}

              {newDelegationMode === "internal_subagent" && (
                <input
                  type="text"
                  value={newAssignedAgent}
                  onChange={(e) => setNewAssignedAgent(e.target.value)}
                  placeholder="Subagent ID (e.g. internal:research)"
                  className="font-mono-tabular w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              )}

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                    Legacy Assignee
                  </label>
                  <input
                    type="text"
                    value={newAssignee}
                    onChange={(e) => setNewAssignee(e.target.value)}
                    placeholder="(optional)"
                    className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                    Parent Node ID
                  </label>
                  <input
                    type="text"
                    value={newParentId}
                    onChange={(e) => setNewParentId(e.target.value)}
                    placeholder="(optional)"
                    className="mt-1 w-full rounded-lg border px-3 py-1.5 font-mono-tabular text-xs focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
              </div>

              <div>
                <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  Root Chronix Task ID
                </label>
                <input
                  type="text"
                  value={newRootTaskId}
                  onChange={(e) => setNewRootTaskId(e.target.value)}
                  placeholder="(optional)"
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 font-mono-tabular text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div>
                <label className="block text-[11px] font-medium" style={{ color: "var(--ink-muted)" }}>
                  Plan / Acceptance Criteria
                </label>
                <AutoResizeTextarea
                  minRows={3}
                  value={newPlan}
                  onChange={(e) => setNewPlan(e.target.value)}
                  className="mt-1 w-full rounded-lg border px-3 py-1.5 text-xs leading-relaxed focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setCreateOpen(false)}
                  className="rounded-lg border px-3 py-1.5 text-xs font-medium cursor-pointer"
                  style={{ borderColor: "var(--border-default)" }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating || !newTitle.trim()}
                  className="rounded-lg px-3.5 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
                  style={{ backgroundColor: "var(--primary)", color: "#111214" }}
                >
                  {creating ? "Creating…" : "Create Node"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
