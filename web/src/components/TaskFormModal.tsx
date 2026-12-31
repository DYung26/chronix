import { useEffect, useState } from "react";
import { Bot, Plus, Sparkles, X } from "lucide-react";
import { api } from "../api/client";
import type { DelegationMode, ExecutionMode, ExecutionTrack, ProjectInfo } from "../types";
import { AutoResizeTextarea } from "./AutoResizeTextarea";

interface TaskFormModalProps {
  open: boolean;
  projects: ProjectInfo[];
  onClose: () => void;
  onCreated: (taskId: string) => void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
}

const DURATION_PRESETS = ["15m", "30m", "45m", "1h", "90m", "2h", "3h"];

export function TaskFormModal({
  open,
  projects,
  onClose,
  onCreated,
  onToast,
}: TaskFormModalProps) {
  const [title, setTitle] = useState("");
  const [duration, setDuration] = useState("45m");
  const [project, setProject] = useState("");
  const [description, setDescription] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("atomic");
  const [track, setTrack] = useState<ExecutionTrack>("auto");
  const [externalDeadline, setExternalDeadline] = useState("");
  const [userDeadline, setUserDeadline] = useState("");
  const [refVal, setRefVal] = useState("");
  const [depends, setDepends] = useState("");
  const [tab, setTab] = useState("");
  const [delegationMode, setDelegationMode] = useState<"" | DelegationMode>("human");
  const [orchestrationProvider, setOrchestrationProvider] = useState("");
  const [orchestrationId, setOrchestrationId] = useState("");
  const [assignedAgent, setAssignedAgent] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // AI Composer mode state
  const [createMode, setCreateMode] = useState<"manual" | "ai">("manual");
  const [aiPrompt, setAiPrompt] = useState("");
  const [aiAvailable, setAiAvailable] = useState<boolean | null>(null);
  const [aiAgents, setAiAgents] = useState<
    Array<{
      agent_id: string;
      name?: string;
      default_interface_id?: string;
      supported_interface_ids?: string[];
      enabled?: boolean;
    }>
  >([]);
  const [aiInterfaces, setAiInterfaces] = useState<Array<{ interface_id: string }>>([]);
  const [aiAgentId, setAiAgentId] = useState("");
  const [aiInterfaceId, setAiInterfaceId] = useState("");

  useEffect(() => {
    if (!open || createMode !== "ai") return;
    let active = true;
    api
      .getAgentCapabilities()
      .then((res) => {
        if (!active) return;
        setAiAvailable(res.available);
        const enabled = (res.agents || []).filter((a) => a.enabled !== false);
        setAiAgents(enabled);
        setAiInterfaces(res.interfaces || []);
        if (enabled.length > 0) {
          const retained = enabled.find((a) => a.agent_id === aiAgentId) || enabled[0];
          const supported =
            retained.supported_interface_ids && retained.supported_interface_ids.length > 0
              ? retained.supported_interface_ids
              : (res.interfaces || []).map((i) => i.interface_id);
          setAiAgentId(retained.agent_id);
          setAiInterfaceId((prev) => {
            if (prev && supported.includes(prev)) return prev;
            return retained.default_interface_id || supported[0] || "";
          });
        }
      })
      .catch(() => {
        if (active) setAiAvailable(false);
      });
    return () => {
      active = false;
    };
  }, [open, createMode]);

  if (!open) return null;

  const selectedProject = project || projects[0]?.name || "";
  const selectedAiAgent = aiAgents.find((a) => a.agent_id === aiAgentId);
  const aiInterfaceOptions =
    selectedAiAgent?.supported_interface_ids && selectedAiAgent.supported_interface_ids.length > 0
      ? selectedAiAgent.supported_interface_ids
      : aiInterfaces.map((i) => i.interface_id);

  const handleAiAgentChange = (nextId: string) => {
    setAiAgentId(nextId);
    const next = aiAgents.find((a) => a.agent_id === nextId);
    const nextSupported =
      next?.supported_interface_ids && next.supported_interface_ids.length > 0
        ? next.supported_interface_ids
        : aiInterfaces.map((i) => i.interface_id);
    if (next?.default_interface_id) {
      setAiInterfaceId(next.default_interface_id);
    } else if (!nextSupported.includes(aiInterfaceId)) {
      setAiInterfaceId(nextSupported[0] || "");
    }
  };

  const reset = () => {
    setTitle("");
    setDuration("45m");
    setDescription("");
    setMode("atomic");
    setTrack("auto");
    setExternalDeadline("");
    setUserDeadline("");
    setRefVal("");
    setDepends("");
    setTab("");
    setDelegationMode("human");
    setOrchestrationProvider("");
    setOrchestrationId("");
    setAssignedAgent("");
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (createMode === "ai") {
      if (!aiPrompt.trim() || !aiAgentId) {
        onToast("error", "Prompt and Maestro agent are required");
        return;
      }
      setSubmitting(true);
      try {
        const res = await api.createTaskWithAgent({
          prompt: aiPrompt.trim(),
          agent_id: aiAgentId,
          project: selectedProject || undefined,
          interface_id: aiInterfaceId || undefined,
        });
        const runId = res.run?.run_id || res.run?.id || "started";
        onToast(
          "success",
          "AI task creation dispatched via Maestro",
          `${aiAgentId}${aiInterfaceId ? ` (${aiInterfaceId})` : ""} · run ${String(runId).slice(0, 8)}`
        );
        setAiPrompt("");
        onClose();
      } catch (err) {
        onToast("error", "AI task dispatch failed", err instanceof Error ? err.message : String(err));
      } finally {
        setSubmitting(false);
      }
      return;
    }

    if (!title.trim()) {
      onToast("error", "Title is required");
      return;
    }
    setSubmitting(true);
    try {
      const res = await api.createTask({
        title: title.trim(),
        duration: duration.trim(),
        project: selectedProject || undefined,
        tab: tab.trim() || undefined,
        description: description.trim() || undefined,
        external_deadline: externalDeadline || undefined,
        user_deadline: userDeadline || undefined,
        mode,
        track,
        ref: refVal.trim() || undefined,
        depends: depends.trim() || undefined,
        delegation_mode: delegationMode || undefined,
        orchestration_provider:
          delegationMode === "provider_agent" ? orchestrationProvider.trim() || undefined : undefined,
        orchestration_id:
          delegationMode === "provider_agent" ? orchestrationId.trim() || undefined : undefined,
        assigned_agent:
          delegationMode !== "human" ? assignedAgent.trim() || undefined : undefined,
      });
      onToast("success", "Task created", `${res.title} (${res.task_id})`);
      reset();
      onCreated(res.task_id);
      onClose();
    } catch (err) {
      onToast("error", "Unable to create task", err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-black/65 backdrop-blur-xs" onClick={onClose} />
      <form
        onSubmit={handleSubmit}
        className="animate-modal-in relative z-10 flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-default)",
          boxShadow: "var(--shadow-modal)",
        }}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between border-b px-5 py-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div>
            <h2 className="text-sm font-semibold">New Task</h2>
            <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
              {createMode === "ai"
                ? "Describe what you want and let a Maestro agent structure & create the task."
                : "Writes directly to the project source and reflows your schedule."}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Manual vs AI Composer Switcher */}
        <div className="border-b px-5 py-2.5" style={{ borderColor: "var(--border-subtle)" }}>
          <div
            className="grid grid-cols-2 rounded-lg border p-0.5 text-xs"
            style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
          >
            <button
              type="button"
              onClick={() => setCreateMode("manual")}
              className="inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-colors cursor-pointer"
              style={{
                backgroundColor: createMode === "manual" ? "var(--bg-hover)" : "transparent",
                color: createMode === "manual" ? "var(--ink-primary)" : "var(--ink-muted)",
              }}
            >
              <Plus className="h-3.5 w-3.5" />
              Manual Form
            </button>
            <button
              type="button"
              onClick={() => setCreateMode("ai")}
              className="inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-colors cursor-pointer"
              style={{
                backgroundColor: createMode === "ai" ? "var(--bg-hover)" : "transparent",
                color: createMode === "ai" ? "var(--primary)" : "var(--ink-muted)",
              }}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Create with AI (Maestro)
            </button>
          </div>
        </div>

        {/* Fields */}
        {createMode === "ai" ? (
          <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
            {aiAvailable === false ? (
              <div
                className="rounded-xl border px-3.5 py-3 text-xs"
                style={{
                  backgroundColor: "var(--bg-elevated)",
                  borderColor: "var(--border-subtle)",
                  color: "var(--ink-muted)",
                }}
              >
                Maestro runtime is unavailable on this host. Switch to Manual Form to create the task directly.
              </div>
            ) : (
              <>
                <div>
                  <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Target Project
                  </label>
                  <select
                    value={selectedProject}
                    onChange={(e) => setProject(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border px-3 py-2 text-xs focus:outline-none cursor-pointer"
                    style={{
                      backgroundColor: "var(--bg-input)",
                      borderColor: "var(--border-default)",
                      color: "var(--ink-primary)",
                    }}
                  >
                    <option value="no_project">No Project (Unattached)</option>
                    {projects.map((p) => (
                      <option key={p.name} value={p.name}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Agent / Orchestrator
                    </label>
                    <select
                      value={aiAgentId}
                      onChange={(e) => handleAiAgentChange(e.target.value)}
                      className="mt-1.5 w-full rounded-lg border px-2.5 py-2 text-xs focus:outline-none cursor-pointer"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      {aiAgents.map((a) => (
                        <option key={a.agent_id} value={a.agent_id}>
                          {a.name || a.agent_id}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                      Harness / Interface
                    </label>
                    <select
                      value={aiInterfaceId}
                      onChange={(e) => setAiInterfaceId(e.target.value)}
                      className="mt-1.5 w-full rounded-lg border px-2.5 py-2 text-xs focus:outline-none cursor-pointer"
                      style={{
                        backgroundColor: "var(--bg-input)",
                        borderColor: "var(--border-default)",
                        color: "var(--ink-primary)",
                      }}
                    >
                      {aiInterfaceOptions.length === 0 ? (
                        <option value="">Default</option>
                      ) : (
                        aiInterfaceOptions.map((iface) => (
                          <option key={iface} value={iface}>
                            {iface}
                          </option>
                        ))
                      )}
                    </select>
                  </div>
                </div>

                <div>
                  <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                    Describe the task *
                  </label>
                  <AutoResizeTextarea
                    minRows={4}
                    required
                    autoFocus
                    value={aiPrompt}
                    onChange={(e) => setAiPrompt(e.target.value)}
                    placeholder="Describe the goal, constraints, deadline, or sub-steps. The agent will estimate duration, pick a ref, create the Chronix task, and attach Task Graph subtasks if needed…"
                    className="mt-1.5 w-full rounded-lg border px-3 py-2 text-xs leading-relaxed focus:border-[var(--primary)] focus:outline-none"
                    style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                  />
                </div>
              </>
            )}
          </div>
        ) : (
        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Task Title *
            </label>
            <AutoResizeTextarea
              minRows={1}
              preventNewlineOnEnter
              required
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Ship keyboard command palette"
              className="mt-1.5 w-full rounded-lg border px-3 py-2 text-sm leading-snug focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          {/* Duration with quick presets */}
          <div>
            <div className="flex items-center justify-between">
              <label className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Duration Estimate *
              </label>
              <div className="flex flex-wrap gap-1">
                {DURATION_PRESETS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setDuration(p)}
                    className="rounded px-1.5 py-0.5 font-mono-tabular text-[10px] transition-colors cursor-pointer"
                    style={{
                      backgroundColor: duration === p ? "var(--primary-soft)" : "var(--bg-elevated)",
                      color: duration === p ? "var(--primary)" : "var(--ink-muted)",
                      border: `1px solid ${duration === p ? "var(--primary-border)" : "var(--border-subtle)"}`,
                    }}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
            <input
              type="text"
              required
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
              placeholder="e.g. 45m, 1h30m, 2h"
              className="font-mono-tabular mt-1.5 w-full rounded-lg border px-3 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Project
              </label>
              <select
                value={selectedProject}
                onChange={(e) => setProject(e.target.value)}
                className="mt-1.5 w-full rounded-lg border px-2.5 py-2 text-xs focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)", color: "var(--ink-primary)" }}
              >
                <option value="no_project">No Project (Unattached)</option>
                {projects.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.priority !== null ? `P${p.priority} · ` : ""}
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Track
              </label>
              <div className="mt-1.5 grid grid-cols-3 gap-1 rounded-lg border p-0.5" style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}>
                {(["auto", "primary", "secondary"] as const).map((tr) => (
                  <button
                    key={tr}
                    type="button"
                    onClick={() => setTrack(tr)}
                    className="rounded-md py-1.5 text-[11px] font-medium capitalize cursor-pointer"
                    style={{
                      backgroundColor: track === tr ? "var(--bg-hover)" : "transparent",
                      color: track === tr ? "var(--ink-primary)" : "var(--ink-muted)",
                    }}
                  >
                    {tr}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Execution mode */}
          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Execution Mode
            </label>
            <div className="mt-1.5 grid grid-cols-3 gap-1.5">
              {(
                [
                  { v: "atomic", l: "Atomic", d: "Uninterrupted" },
                  { v: "contiguous_preferred", l: "Contiguous", d: "Split if needed" },
                  { v: "flex", l: "Flex", d: "Chunkable" },
                ] as const
              ).map((m) => (
                <button
                  key={m.v}
                  type="button"
                  onClick={() => setMode(m.v)}
                  className="rounded-lg border px-2.5 py-2 text-left cursor-pointer"
                  style={{
                    backgroundColor: mode === m.v ? "var(--primary-soft)" : "var(--bg-input)",
                    borderColor: mode === m.v ? "var(--primary-border)" : "var(--border-default)",
                  }}
                >
                  <div className="text-xs font-semibold" style={{ color: mode === m.v ? "var(--primary)" : "var(--ink-primary)" }}>
                    {m.l}
                  </div>
                  <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>
                    {m.d}
                  </div>
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                External Deadline
              </label>
              <input
                type="datetime-local"
                value={externalDeadline}
                onChange={(e) => setExternalDeadline(e.target.value)}
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                User Target
              </label>
              <input
                type="datetime-local"
                value={userDeadline}
                onChange={(e) => setUserDeadline(e.target.value)}
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-[11px] focus:border-[var(--primary)] focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
          </div>

          <div>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Description
            </label>
            <AutoResizeTextarea
              minRows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Optional notes…"
              className="mt-1.5 w-full rounded-lg border px-3 py-2 text-xs leading-relaxed focus:border-[var(--primary)] focus:outline-none"
              style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
            />
          </div>

          <div className="grid grid-cols-3 gap-2.5">
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Ref
              </label>
              <input
                type="text"
                value={refVal}
                onChange={(e) => setRefVal(e.target.value)}
                placeholder="short-id"
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Depends On
              </label>
              <input
                type="text"
                value={depends}
                onChange={(e) => setDepends(e.target.value)}
                placeholder="ref1, ref2"
                className="font-mono-tabular mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
            <div>
              <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Section / Tab
              </label>
              <input
                type="text"
                value={tab}
                onChange={(e) => setTab(e.target.value)}
                placeholder="default"
                className="mt-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            </div>
          </div>

          {/* Delegation / Orchestration */}
          <div className="space-y-2 rounded-xl border p-3" style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}>
            <label className="block font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
              Actor / Delegation Mode
            </label>
            <div className="grid grid-cols-3 gap-1 rounded-lg border p-0.5" style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}>
              {(
                [
                  { v: "human", l: "Human" },
                  { v: "provider_agent", l: "Provider Agent" },
                  { v: "internal_subagent", l: "Internal Subagent" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.v}
                  type="button"
                  onClick={() => setDelegationMode(opt.v)}
                  className="rounded-md py-1.5 text-[11px] font-medium cursor-pointer"
                  style={{
                    backgroundColor: delegationMode === opt.v ? "var(--bg-hover)" : "transparent",
                    color: delegationMode === opt.v ? "var(--ink-primary)" : "var(--ink-muted)",
                  }}
                >
                  {opt.l}
                </button>
              ))}
            </div>
            {delegationMode === "provider_agent" && (
              <div className="grid grid-cols-3 gap-2 pt-1">
                <input
                  type="text"
                  value={orchestrationProvider}
                  onChange={(e) => setOrchestrationProvider(e.target.value)}
                  placeholder="Provider (e.g. maestro)"
                  className="rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
                <input
                  type="text"
                  value={orchestrationId}
                  onChange={(e) => setOrchestrationId(e.target.value)}
                  placeholder="Orchestration ID *"
                  className="font-mono-tabular rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
                <input
                  type="text"
                  value={assignedAgent}
                  onChange={(e) => setAssignedAgent(e.target.value)}
                  placeholder="Assigned Agent *"
                  className="font-mono-tabular rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                  style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
                />
              </div>
            )}
            {delegationMode === "internal_subagent" && (
              <input
                type="text"
                value={assignedAgent}
                onChange={(e) => setAssignedAgent(e.target.value)}
                placeholder="Subagent ID (e.g. internal:research)"
                className="font-mono-tabular w-full rounded-lg border px-2.5 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
              />
            )}
          </div>
        </div>
        )}

        {/* Footer */}
        <div
          className="flex items-center justify-end gap-2 border-t px-5 py-3.5"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
            style={{ borderColor: "var(--border-default)" }}
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting || (createMode === "ai" && (!aiAgentId || !aiPrompt.trim() || aiAvailable === false))}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-50 cursor-pointer"
            style={{ backgroundColor: "var(--primary)", color: "#111214" }}
          >
            {createMode === "ai" ? <Bot className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5 stroke-[2.5]" />}
            {submitting
              ? createMode === "ai"
                ? "Dispatching…"
                : "Creating…"
              : createMode === "ai"
              ? "Create with AI"
              : "Create Task"}
          </button>
        </div>
      </form>
    </div>
  );
}
