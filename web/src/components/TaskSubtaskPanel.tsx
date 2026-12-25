import { useCallback, useEffect, useMemo, useState } from "react";
import { CheckCircle2, Circle, CircleDot, GitBranch, Plus, XCircle } from "lucide-react";
import { api } from "../api/client";
import type { GraphNode, GraphNodeStatus } from "../types";

interface TaskSubtaskPanelProps {
  taskId: string;
  project?: string | null;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

const NEXT_STATUS: Record<GraphNodeStatus, GraphNodeStatus> = {
  pending: "in_progress",
  in_progress: "done",
  blocked: "in_progress",
  done: "pending",
  cancelled: "pending",
  superseded: "pending",
};

function NodeStatusIcon({ status }: { status: GraphNodeStatus }) {
  if (status === "done") return <CheckCircle2 className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--live)" }} />;
  if (status === "in_progress") return <CircleDot className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--primary)" }} />;
  if (status === "blocked" || status === "cancelled") {
    return <XCircle className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--danger)" }} />;
  }
  return <Circle className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />;
}

export function TaskSubtaskPanel({ taskId, project, onToast }: TaskSubtaskPanelProps) {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [adding, setAdding] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [parentId, setParentId] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);

  const loadSubtasks = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getGraph();
      const matching = (res.nodes || []).filter(
        (n) => n.root_task_id === taskId || n.id === taskId
      );
      setNodes(matching);
    } catch {
      setNodes([]);
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    setAdding(false);
    setNewTitle("");
    setParentId("");
    loadSubtasks();
  }, [taskId, loadSubtasks]);

  const orderedRows = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const children = new Map<string | null, GraphNode[]>();
    for (const n of nodes) {
      const pKey = n.parent_id && byId.has(n.parent_id) ? n.parent_id : null;
      const list = children.get(pKey) || [];
      list.push(n);
      children.set(pKey, list);
    }
    const result: Array<{ node: GraphNode; depth: number }> = [];
    const visited = new Set<string>();
    const walk = (pid: string | null, depth: number) => {
      for (const child of children.get(pid) || []) {
        if (visited.has(child.id)) continue;
        visited.add(child.id);
        result.push({ node: child, depth });
        walk(child.id, depth + 1);
      }
    };
    walk(null, 0);
    for (const n of nodes) {
      if (!visited.has(n.id)) result.push({ node: n, depth: 0 });
    }
    return result;
  }, [nodes]);

  const doneCount = nodes.filter((n) => n.status === "done").length;

  const handleCycleStatus = async (node: GraphNode) => {
    const next = NEXT_STATUS[node.status] || "done";
    try {
      const payload: Parameters<typeof api.updateGraphNode>[1] = {
        status: next,
        actor: "human",
        reason: `Cycled status to ${next} from Task Inspector`,
      };
      if (next === "done" && !node.delegation_mode && !node.assignee) {
        payload.delegation_mode = "human";
      }
      await api.updateGraphNode(node.id, payload);
      await loadSubtasks();
    } catch (err) {
      onToast("error", "Could not update subtask", err instanceof Error ? err.message : String(err));
    }
  };

  const handleAddSubtask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    setSubmitting(true);
    try {
      await api.createGraphNode({
        title: newTitle.trim(),
        project: project || "",
        root_task_id: taskId,
        parent_id: parentId || null,
        actor: "human",
        reason: "Added from Task Inspector",
      });
      setNewTitle("");
      setParentId("");
      setAdding(false);
      onToast("success", "Subtask added to Task Graph");
      await loadSubtasks();
    } catch (err) {
      onToast("error", "Could not add subtask", err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-2.5 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
      <div className="flex items-center justify-between gap-2">
        <div
          className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
          style={{ color: "var(--ink-muted)" }}
        >
          <GitBranch className="h-3.5 w-3.5" style={{ color: "var(--primary)" }} />
          Subtask Hierarchy
          {nodes.length > 0 && (
            <span className="ml-1 font-normal" style={{ color: "var(--ink-secondary)" }}>
              ({doneCount}/{nodes.length} done)
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => setAdding((v) => !v)}
          className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
          style={{ borderColor: "var(--border-default)", color: "var(--ink-secondary)" }}
        >
          <Plus className="h-3 w-3" />
          Add Subtask
        </button>
      </div>

      {adding && (
        <form
          onSubmit={handleAddSubtask}
          className="space-y-2 rounded-xl border p-2.5"
          style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
        >
          <input
            type="text"
            autoFocus
            required
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="Subtask title…"
            className="w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
            style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
          />
          {nodes.length > 0 && (
            <select
              value={parentId}
              onChange={(e) => setParentId(e.target.value)}
              className="w-full rounded-lg border px-2 py-1 text-[11px] focus:outline-none cursor-pointer"
              style={{
                backgroundColor: "var(--bg-input)",
                borderColor: "var(--border-default)",
                color: "var(--ink-primary)",
              }}
            >
              <option value="">Top-level under this task</option>
              {orderedRows.map(({ node, depth }) => (
                <option key={node.id} value={node.id}>
                  {"  ".repeat(depth)}↳ {node.title} ({node.id})
                </option>
              ))}
            </select>
          )}
          <div className="flex justify-end gap-1.5">
            <button
              type="button"
              onClick={() => setAdding(false)}
              className="rounded-md border px-2 py-1 text-[11px] cursor-pointer"
              style={{ borderColor: "var(--border-default)", color: "var(--ink-secondary)" }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || !newTitle.trim()}
              className="rounded-md px-2.5 py-1 text-[11px] font-semibold cursor-pointer disabled:opacity-50"
              style={{ backgroundColor: "var(--primary)", color: "#111214" }}
            >
              {submitting ? "Adding…" : "Add"}
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <div className="h-10 animate-pulse rounded-lg" style={{ backgroundColor: "var(--bg-elevated)" }} />
      ) : orderedRows.length === 0 ? (
        <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
          No subtasks yet in Task Graph for this task.
        </p>
      ) : (
        <div className="space-y-1">
          {orderedRows.map(({ node, depth }) => (
            <div
              key={node.id}
              className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs"
              style={{
                marginLeft: `${Math.min(depth, 4) * 14}px`,
                backgroundColor: "var(--bg-elevated)",
                borderColor: "var(--border-subtle)",
              }}
            >
              <button
                type="button"
                onClick={() => handleCycleStatus(node)}
                title={`Click to advance status (currently ${node.status})`}
                className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer"
              >
                <NodeStatusIcon status={node.status} />
                <span
                  className={`truncate ${node.status === "done" ? "line-through opacity-60" : ""}`}
                >
                  {node.title}
                </span>
              </button>
              <div className="flex shrink-0 items-center gap-1.5 font-mono-tabular text-[10px]">
                {node.delegation_mode && (
                  <span
                    className="rounded px-1 py-0.5"
                    style={{ backgroundColor: "var(--bg-surface)", color: "var(--primary)" }}
                  >
                    {node.delegation_mode === "provider_agent"
                      ? `${node.orchestration_provider || "provider"}/${node.assigned_agent || "agent"}`
                      : node.delegation_mode === "internal_subagent"
                      ? `subagent:${node.assigned_agent || "internal"}`
                      : "human"}
                  </span>
                )}
                <span style={{ color: "var(--ink-muted)" }}>v{node.version}</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
