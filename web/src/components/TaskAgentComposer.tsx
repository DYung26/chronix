import { useCallback, useEffect, useRef, useState } from "react";
import { Bot, RefreshCw, Send, Sparkles } from "lucide-react";
import { api } from "../api/client";

interface TaskAgentComposerProps {
  taskId: string;
  project?: string | null;
  onTaskMutated?: () => void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

interface AgentItem {
  agent_id: string;
  name?: string;
  description?: string;
  default_interface_id?: string;
  supported_interface_ids?: string[];
  enabled?: boolean;
}

interface InterfaceItem {
  interface_id: string;
  name?: string;
  available?: boolean;
}

interface AgentRunItem {
  run_id?: string;
  id?: string;
  agent_id?: string;
  interface_id?: string;
  status?: string;
  objective?: string;
  created_at?: string;
  summary?: string;
}

export function TaskAgentComposer({
  taskId,
  project,
  onTaskMutated,
  onToast,
}: TaskAgentComposerProps) {
  const [available, setAvailable] = useState<boolean | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [interfaces, setInterfaces] = useState<InterfaceItem[]>([]);
  const [runs, setRuns] = useState<AgentRunItem[]>([]);

  const [mode, setMode] = useState<"delegate" | "ask" | "edit">("delegate");
  const [agentId, setAgentId] = useState("");
  const [interfaceId, setInterfaceId] = useState("");
  const [prompt, setPrompt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null);
  const syncedCompletedRunsRef = useRef<Set<string>>(new Set());
  const initialLoadRef = useRef<boolean>(true);

  const loadCapabilities = useCallback(async () => {
    try {
      const res = await api.getAgentCapabilities();
      setAvailable(res.available);
      setMessage(res.message || null);
      const enabledAgents = (res.agents || []).filter((a) => a.enabled !== false);
      setAgents(enabledAgents);
      setInterfaces(res.interfaces || []);
      if (enabledAgents.length > 0) {
        const first = enabledAgents[0];
        const firstSupported =
          first.supported_interface_ids && first.supported_interface_ids.length > 0
            ? first.supported_interface_ids
            : (res.interfaces || []).map((i) => i.interface_id);
        setAgentId((prev) => prev || first.agent_id);
        setInterfaceId((prev) => {
          if (prev && firstSupported.includes(prev)) return prev;
          return first.default_interface_id || firstSupported[0] || "";
        });
      }
    } catch {
      setAvailable(false);
    }
  }, []);

  const loadRuns = useCallback(async () => {
    setLoadingRuns(true);
    try {
      const res = await api.listAgentRuns(taskId, 8);
      const nextRuns = res.runs || [];
      setRuns(nextRuns);

      const completedStatuses = new Set(["completed", "succeeded", "done"]);
      let sawNewlyCompleted = false;
      for (const r of nextRuns) {
        const rid = String(r.run_id || r.id || "");
        const st = String(r.status || "").toLowerCase();
        if (rid && completedStatuses.has(st)) {
          if (!syncedCompletedRunsRef.current.has(rid)) {
            syncedCompletedRunsRef.current.add(rid);
            if (!initialLoadRef.current) {
              sawNewlyCompleted = true;
            }
          }
        }
      }
      initialLoadRef.current = false;

      if (sawNewlyCompleted) {
        try {
          await api.sync(project ? [project] : undefined);
          onTaskMutated?.();
          onToast("info", "Task synced after agent run completed");
        } catch {
          // Best-effort sync; user can still manually sync if auth is needed
        }
      }
    } catch {
      setRuns([]);
    } finally {
      setLoadingRuns(false);
    }
  }, [taskId, project, onTaskMutated, onToast]);

  useEffect(() => {
    loadCapabilities();
  }, [loadCapabilities]);

  useEffect(() => {
    setPrompt("");
    initialLoadRef.current = true;
    syncedCompletedRunsRef.current.clear();
    loadRuns();
  }, [taskId, loadRuns]);

  const selectedAgent = agents.find((a) => a.agent_id === agentId);
  const interfaceOptions =
    selectedAgent?.supported_interface_ids && selectedAgent.supported_interface_ids.length > 0
      ? selectedAgent.supported_interface_ids
      : interfaces.map((i) => i.interface_id);

  const handleAgentChange = (nextId: string) => {
    setAgentId(nextId);
    const nextAgent = agents.find((a) => a.agent_id === nextId);
    const nextSupported =
      nextAgent?.supported_interface_ids && nextAgent.supported_interface_ids.length > 0
        ? nextAgent.supported_interface_ids
        : interfaces.map((i) => i.interface_id);
    if (nextAgent?.default_interface_id) {
      setInterfaceId(nextAgent.default_interface_id);
    } else if (nextSupported.includes(interfaceId)) {
      // Keep current selection when still supported by the newly chosen agent
    } else {
      setInterfaceId(nextSupported[0] || "");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!agentId) return;
    if ((mode === "ask" || mode === "edit") && !prompt.trim()) return;
    setSubmitting(true);
    try {
      const res = await api.delegateOrComposeTask({
        task_id: taskId,
        agent_id: agentId,
        interface_id: interfaceId || undefined,
        mode,
        prompt: prompt.trim() || undefined,
      });
      const runId = res.run?.run_id || res.run?.id || "started";
      onToast(
        "success",
        mode === "delegate"
          ? "Task delegated via Maestro"
          : mode === "edit"
          ? "Edit request sent to agent"
          : "Question sent to agent",
        `${agentId}${interfaceId ? ` (${interfaceId})` : ""} · run ${String(runId).slice(0, 8)}`
      );
      setPrompt("");
      await loadRuns();
    } catch (err) {
      onToast("error", "Maestro dispatch failed", err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-3 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
      <div className="flex items-center justify-between gap-2">
        <div
          className="flex items-center gap-1.5 font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
          style={{ color: "var(--ink-muted)" }}
        >
          <Bot className="h-3.5 w-3.5" style={{ color: "var(--primary)" }} />
          Maestro Agent &amp; Composer
        </div>
        {available && (
          <button
            type="button"
            onClick={loadRuns}
            disabled={loadingRuns}
            className="inline-flex items-center gap-1 text-[10px] hover:underline cursor-pointer disabled:opacity-50"
            style={{ color: "var(--ink-muted)" }}
          >
            <RefreshCw className={`h-2.5 w-2.5 ${loadingRuns ? "animate-spin" : ""}`} />
            Refresh runs
          </button>
        )}
      </div>

      {available === false ? (
        <div
          className="rounded-xl border px-3 py-2.5 text-xs"
          style={{
            backgroundColor: "var(--bg-elevated)",
            borderColor: "var(--border-subtle)",
            color: "var(--ink-muted)",
          }}
        >
          Maestro runtime unavailable ({message || "not detected on this host"}).
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-2.5">
          {/* Mode Tabs */}
          <div
            className="grid grid-cols-3 rounded-lg border p-0.5 text-[11px]"
            style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
          >
            {(
              [
                { id: "delegate", label: "Delegate" },
                { id: "ask", label: "Ask Agent" },
                { id: "edit", label: "Edit Task" },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setMode(tab.id)}
                className="rounded-md py-1 font-medium transition-colors cursor-pointer"
                style={{
                  backgroundColor: mode === tab.id ? "var(--bg-hover)" : "transparent",
                  color: mode === tab.id ? "var(--ink-primary)" : "var(--ink-muted)",
                }}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {/* Agent + Harness/Interface Selectors */}
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] font-medium" style={{ color: "var(--ink-muted)" }}>
                Agent / Orchestrator
              </label>
              <select
                value={agentId}
                onChange={(e) => handleAgentChange(e.target.value)}
                className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs focus:outline-none cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-primary)",
                }}
              >
                {agents.length === 0 ? (
                  <option value="">No registered agents</option>
                ) : (
                  agents.map((a) => (
                    <option key={a.agent_id} value={a.agent_id}>
                      {a.name || a.agent_id}
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label className="block text-[10px] font-medium" style={{ color: "var(--ink-muted)" }}>
                Harness / Interface
              </label>
              <select
                value={interfaceId}
                onChange={(e) => setInterfaceId(e.target.value)}
                className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs focus:outline-none cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-primary)",
                }}
              >
                {interfaceOptions.length === 0 ? (
                  <option value="">Default</option>
                ) : (
                  interfaceOptions.map((iface) => (
                    <option key={iface} value={iface}>
                      {iface}
                    </option>
                  ))
                )}
              </select>
            </div>
          </div>

          {/* Prompt Composer */}
          <textarea
            rows={2}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            required={mode !== "delegate"}
            placeholder={
              mode === "delegate"
                ? "Optional instructions for the orchestrator…"
                : mode === "ask"
                ? "Ask a question about this task or its codebase context…"
                : "Describe how the agent should update this task (duration, scope, deadline)…"
            }
            className="w-full rounded-lg border px-3 py-2 text-xs focus:outline-none"
            style={{
              backgroundColor: "var(--bg-input)",
              borderColor: "var(--border-default)",
            }}
          />

          <button
            type="submit"
            disabled={submitting || !agentId || (mode !== "delegate" && !prompt.trim())}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 cursor-pointer disabled:opacity-50"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            {mode === "delegate" ? <Sparkles className="h-3.5 w-3.5" /> : <Send className="h-3.5 w-3.5" />}
            {submitting
              ? "Dispatching via Maestro…"
              : mode === "delegate"
              ? "Delegate via Maestro"
              : mode === "ask"
              ? "Ask Agent"
              : "Send Task Edit to Agent"}
          </button>
        </form>
      )}

      {/* Recent Runs for this Task */}
      {runs.length > 0 && (
        <div className="space-y-1.5 pt-1">
          <div className="font-mono-tabular text-[10px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
            Recent Agent Runs ({runs.length})
          </div>
          {runs.slice(0, 4).map((r, i) => {
            const rid = String(r.run_id || r.id || i);
            const isExpanded = expandedRunId === rid;
            return (
              <div
                key={rid}
                className="rounded-lg border px-2.5 py-2 text-[11px]"
                style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
              >
                <div className="flex items-center justify-between gap-2 font-mono-tabular">
                  <span className="truncate font-semibold" style={{ color: "var(--primary)" }}>
                    {r.agent_id || "agent"}
                    {r.interface_id ? ` · ${r.interface_id}` : ""}
                  </span>
                  <span
                    className="rounded px-1.5 py-0.5 text-[10px] uppercase"
                    style={{ backgroundColor: "var(--bg-surface)", color: "var(--ink-secondary)" }}
                  >
                    {r.status || "running"}
                  </span>
                </div>
                {r.summary && (
                  <div className="mt-1">
                    <p
                      className={`text-[11px] leading-relaxed ${
                        isExpanded ? "whitespace-pre-wrap break-words" : "line-clamp-2"
                      }`}
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      {r.summary}
                    </p>
                    {r.summary.length > 100 && (
                      <button
                        type="button"
                        onClick={() => setExpandedRunId(isExpanded ? null : rid)}
                        className="mt-1 text-[10px] font-medium hover:underline cursor-pointer"
                        style={{ color: "var(--primary)" }}
                      >
                        {isExpanded ? "Show less" : "Expand response"}
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
