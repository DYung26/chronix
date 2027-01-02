import type {
  BlocksResponse,
  ConfigResponse,
  CreatedProjectInfo,
  CreateIssuePayload,
  DeadlinePreviewItem,
  DelegationMode,
  GraphNode,
  GraphNodeStatus,
  GraphResponse,
  GraphRevision,
  IssueAttachment,
  IssueDispatchInfo,
  IssueItem,
  IssueSessionRef,
  IssueStatsResponse,
  OrchestrationProvider,
  ProjectInfo,
  ScheduleResponse,
  SessionCatalogResponse,
  StatusResponse,
  SyncConflict,
  TaskDetail,
  TaskItem,
  TodayResponse,
  UpdateIssuePayload,
} from "../types";

export class ApiError extends Error {
  status: number;
  code: string;
  payload: Record<string, unknown>;

  constructor(status: number, code: string, message: string, payload: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers ?? {}),
    },
  });

  const data = await res.json().catch(() => ({ ok: false, error: "parse_error", message: res.statusText }));

  if (!res.ok || data.ok === false) {
    throw new ApiError(
      res.status,
      String(data.error || "request_failed"),
      String(data.message || data.error || res.statusText),
      data
    );
  }
  return data as T;
}

export const api = {
  getStatus: () => request<StatusResponse>("/api/v1/status"),

  sync: (projects?: string[]) =>
    request<{
      ok: boolean;
      synced_projects: number;
      total_tasks: number;
      incomplete_tasks: number;
      completed_tasks: number;
      failures: Array<{ project_name: string; reason: string }>;
      last_sync: string;
    }>("/api/v1/sync", {
      method: "POST",
      body: JSON.stringify(projects && projects.length > 0 ? { projects } : {}),
    }),

  getToday: (opts?: { time?: string | null; split?: boolean }) => {
    const params = new URLSearchParams();
    if (opts?.time) params.set("time", opts.time);
    if (opts?.split !== undefined) params.set("split", String(opts.split));
    const q = params.toString();
    return request<TodayResponse>(`/api/v1/today${q ? `?${q}` : ""}`);
  },

  getSchedule: (opts?: { days?: number; fromDay?: number; count?: number }) => {
    const params = new URLSearchParams();
    if (opts?.days) params.set("days", String(opts.days));
    if (opts?.fromDay) params.set("from_day", String(opts.fromDay));
    if (opts?.count) params.set("count", String(opts.count));
    const q = params.toString();
    return request<ScheduleResponse>(`/api/v1/schedule${q ? `?${q}` : ""}`);
  },

  listTasks: (opts?: {
    project?: string;
    task_category?: string;
    status?: string;
    track?: string;
    mode?: string;
    q?: string;
    sort?: string;
  }) => {
    const params = new URLSearchParams();
    if (opts?.project) params.set("project", opts.project);
    if (opts?.task_category && opts.task_category !== "all") params.set("task_category", opts.task_category);
    if (opts?.status) params.set("status", opts.status);
    if (opts?.track && opts.track !== "all") params.set("track", opts.track);
    if (opts?.mode && opts.mode !== "all") params.set("mode", opts.mode);
    if (opts?.q) params.set("q", opts.q);
    if (opts?.sort) params.set("sort", opts.sort);
    const q = params.toString();
    return request<{
      ok: boolean;
      total: number;
      queue_length: number;
      tasks: TaskItem[];
      sync_conflicts: SyncConflict[];
    }>(`/api/v1/tasks${q ? `?${q}` : ""}`);
  },

  getTask: (taskId: string) =>
    request<{ ok: boolean; task: TaskDetail }>(`/api/v1/tasks/${encodeURIComponent(taskId)}`),

  createTask: (payload: {
    title: string;
    duration: string;
    project?: string;
    tab?: string;
    description?: string;
    external_deadline?: string;
    user_deadline?: string;
    mode?: string;
    track?: string;
    ref?: string;
    depends?: string;
    delegation_mode?: DelegationMode;
    orchestration_provider?: string;
    orchestration_id?: string;
    assigned_agent?: string;
    pr_url?: string;
  }) =>
    request<{ ok: boolean; task_id: string; title: string; project_name: string }>("/api/v1/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateTask: (
    taskId: string,
    payload: {
      title?: string;
      duration?: string;
      description?: string;
      external_deadline?: string;
      user_deadline?: string;
      mode?: string;
      track?: string;
      ref?: string;
      depends?: string;
      delegation_mode?: DelegationMode | "-";
      orchestration_provider?: string;
      orchestration_id?: string;
      assigned_agent?: string;
      pr_url?: string;
    }
  ) =>
    request<{ ok: boolean; task_id: string }>(`/api/v1/tasks/${encodeURIComponent(taskId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteTask: (taskId: string) =>
    request<{ ok: boolean; task_id: string }>(`/api/v1/tasks/${encodeURIComponent(taskId)}`, {
      method: "DELETE",
    }),

  markDone: (taskId: string) =>
    request<{ ok: boolean; task_id: string; warning?: string }>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/done`,
      { method: "POST", body: "{}" }
    ),

  markUndone: (taskId: string) =>
    request<{ ok: boolean; task_id: string }>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/undone`,
      { method: "POST", body: "{}" }
    ),

  resumeTask: (taskId: string) =>
    request<{ ok: boolean; task_id: string }>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/resume`,
      { method: "POST", body: "{}" }
    ),

  pauseTask: (taskId: string, opts?: { discard_session?: boolean }) =>
    request<{
      ok: boolean;
      task_id: string;
      session_duration?: string;
      discarded?: boolean;
      over_estimate?: boolean;
      logged_duration?: string;
      estimated_duration?: string;
      warning?: string;
    }>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/pause`,
      { method: "POST", body: JSON.stringify(opts || {}) }
    ),

  pauseAllTasks: (opts?: { discard_session?: boolean }) =>
    request<{
      ok: boolean;
      count: number;
      paused: string[];
      failed: Array<{ task_id: string; message: string }>;
      discarded?: boolean;
    }>("/api/v1/tasks/pause-all", { method: "POST", body: JSON.stringify(opts || {}) }),

  listProjects: () =>
    request<{
      ok: boolean;
      projects: ProjectInfo[];
      sync_conflicts: SyncConflict[];
      default_project_document_id?: string | null;
    }>("/api/v1/projects"),

  createProject: (payload: {
    name: string;
    mode?: "tab" | "new_doc";
    new_doc?: boolean;
    document_id?: string;
    priority?: number;
  }) =>
    request<{ ok: boolean; project: CreatedProjectInfo }>("/api/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listProjectTabs: (projectName: string) =>
    request<{
      ok: boolean;
      tabs: Array<{
        title: string | null;
        tab_id: string;
        has_task_section: boolean;
        excluded_from_auto_select: boolean;
      }>;
    }>(`/api/v1/projects/${encodeURIComponent(projectName)}/tabs`),

  listBlocks: () => request<BlocksResponse>("/api/v1/blocks"),

  pauseBlock: (target: string) =>
    request<{ ok: boolean; paused: string }>("/api/v1/blocks/pause", {
      method: "POST",
      body: JSON.stringify({ target }),
    }),

  resumeBlock: (target: string) =>
    request<{ ok: boolean }>("/api/v1/blocks/resume", {
      method: "POST",
      body: JSON.stringify({ target }),
    }),

  previewDeadlines: (scope: "all" | "project" | "task" = "all", target?: string) => {
    const params = new URLSearchParams({ scope });
    if (target) params.set("target", target);
    return request<{ ok: boolean; preview: DeadlinePreviewItem[] }>(
      `/api/v1/deadlines/preview?${params.toString()}`
    );
  },

  applyDeadlines: (scope: "all" | "project" | "task" = "all", target?: string) =>
    request<{ ok: boolean; updated: number; message?: string }>("/api/v1/deadlines/apply", {
      method: "POST",
      body: JSON.stringify({ scope, target }),
    }),

  syncCalendar: (opts?: { time?: string | null; force?: boolean; split?: boolean }) =>
    request<{
      ok: boolean;
      primary: { created: number; updated: number; deleted: number; conflicts: number };
      secondary: { created: number; updated: number; deleted: number; conflicts: number } | null;
    }>("/api/v1/calendar/sync", {
      method: "POST",
      body: JSON.stringify({
        time: opts?.time || null,
        force: Boolean(opts?.force),
        split: opts?.split ?? true,
      }),
    }),

  getConfig: () => request<ConfigResponse>("/api/v1/config"),

  reloadConfig: () =>
    request<{ ok: boolean; path: string }>("/api/v1/config/reload", {
      method: "POST",
      body: "{}",
    }),

  getGoogleAuthStatus: () =>
    request<{
      ok: boolean;
      authenticated: boolean;
      needs_reauth: boolean;
      credentials_configured: boolean;
      message?: string;
    }>("/api/v1/auth/google/status"),

  startGoogleAuth: () =>
    request<{
      ok: boolean;
      auth_url: string;
      state: string;
      redirect_uri: string;
    }>("/api/v1/auth/google/start", {
      method: "POST",
      body: "{}",
    }),

  completeGoogleAuth: (state: string, callbackUrl: string) =>
    request<{ ok: boolean; authenticated: boolean }>("/api/v1/auth/google/complete", {
      method: "POST",
      body: JSON.stringify({ state, callback_url: callbackUrl }),
    }),

  getGraph: (opts?: { project?: string; rootId?: string; taskCategory?: string }) => {
    const params = new URLSearchParams();
    if (opts?.project) params.set("project", opts.project);
    if (opts?.rootId) params.set("root_id", opts.rootId);
    if (opts?.taskCategory && opts.taskCategory !== "all") params.set("task_category", opts.taskCategory);
    const q = params.toString();
    return request<GraphResponse>(`/api/graph${q ? `?${q}` : ""}`);
  },

  getReadyGraphNodes: (opts?: string | { project?: string; taskCategory?: string; rootTaskId?: string }) => {
    const params = new URLSearchParams();
    if (typeof opts === "string") {
      if (opts) params.set("project", opts);
    } else if (opts) {
      if (opts.project) params.set("project", opts.project);
      if (opts.taskCategory && opts.taskCategory !== "all") params.set("task_category", opts.taskCategory);
      if (opts.rootTaskId) params.set("root_task_id", opts.rootTaskId);
    }
    const q = params.toString();
    return request<{ ok: boolean; count: number; nodes: GraphNode[] }>(
      `/api/graph/ready${q ? `?${q}` : ""}`
    );
  },

  getGraphHistory: (nodeId: string) =>
    request<{ ok: boolean; node: GraphNode; revisions: GraphRevision[] }>(
      `/api/graph/${encodeURIComponent(nodeId)}/history`
    ),

  createGraphNode: (payload: {
    title: string;
    project?: string;
    parent_id?: string | null;
    discovered_from?: string | null;
    depends_on?: string[];
    root_task_id?: string | null;
    plan?: string;
      status?: GraphNodeStatus;
    assignee?: string | null;
    delegation_mode?: DelegationMode | null;
    orchestration_provider?: string | null;
    orchestration_id?: string | null;
    assigned_agent?: string | null;
    pr_url?: string | null;
    actor?: string;
    reason?: string;
  }) =>
    request<{ ok: boolean; node: GraphNode }>("/api/graph/nodes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateGraphNode: (
    nodeId: string,
    payload: {
      title?: string;
      plan?: string;
        status?: GraphNodeStatus;
      parent_id?: string | null;
      assignee?: string | null;
      delegation_mode?: DelegationMode | null;
      orchestration_provider?: string | null;
      orchestration_id?: string | null;
      assigned_agent?: string | null;
      pr_url?: string | null;
      project?: string;
      root_task_id?: string | null;
      reason?: string;
      actor?: string;
    }
  ) =>
    request<{ ok: boolean; node: GraphNode }>(`/api/graph/nodes/${encodeURIComponent(nodeId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  getOrchestrationProviders: () =>
    request<{
      ok: boolean;
      default_provider: string | null;
      providers: OrchestrationProvider[];
    }>("/api/v1/orchestration/providers"),

  getAgentCapabilities: () =>
    request<{
      ok: boolean;
      available: boolean;
      agents: Array<{
        agent_id: string;
        name?: string;
        description?: string;
        default_interface_id?: string;
        supported_interface_ids?: string[];
        enabled?: boolean;
      }>;
      interfaces: Array<{
        interface_id: string;
        name?: string;
        available?: boolean;
      }>;
      message?: string;
    }>("/api/v1/agents/capabilities"),

  listAgentRuns: (taskId?: string, limit = 10) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (taskId) params.set("task_id", taskId);
    return request<{
      ok: boolean;
      available: boolean;
      runs: Array<{
        run_id?: string;
        id?: string;
        agent_id?: string;
        interface_id?: string;
        status?: string;
        objective?: string;
        created_at?: string;
        summary?: string;
      }>;
    }>(`/api/v1/agents/runs?${params.toString()}`);
  },

  delegateOrComposeTask: (payload: {
    task_id: string;
    agent_id: string;
    interface_id?: string;
    mode: "delegate" | "ask" | "edit";
    prompt?: string;
  }) =>
    request<{
      ok: boolean;
      run?: {
        run_id?: string;
        id?: string;
        status?: string;
        agent_id?: string;
        interface_id?: string;
      };
    }>(payload.mode === "delegate" ? "/api/v1/agents/delegate" : "/api/v1/agents/compose", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  createTaskWithAgent: (payload: {
    prompt: string;
    agent_id: string;
    project?: string;
    interface_id?: string;
  }) =>
    request<{
      ok: boolean;
      run?: {
        run_id?: string;
        id?: string;
        status?: string;
        agent_id?: string;
        interface_id?: string;
      };
    }>("/api/v1/agents/create-task", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listIssues: (opts?: {
    status?: string;
    category?: string;
    urgency?: string;
    project?: string;
    task_category?: string;
    source_agent?: string;
    tag?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }) => {
    const params = new URLSearchParams();
    if (opts?.status && opts.status !== "all") params.set("status", opts.status);
    if (opts?.category && opts.category !== "all") params.set("category", opts.category);
    if (opts?.urgency && opts.urgency !== "all") params.set("urgency", opts.urgency);
    if (opts?.project) params.set("project", opts.project);
    if (opts?.task_category && opts.task_category !== "all") params.set("task_category", opts.task_category);
    if (opts?.source_agent) params.set("source_agent", opts.source_agent);
    if (opts?.tag) params.set("tag", opts.tag);
    if (opts?.q) params.set("q", opts.q);
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const q = params.toString();
    return request<{ ok: boolean; count: number; issues: IssueItem[] }>(
      `/api/issues${q ? `?${q}` : ""}`
    );
  },

  getIssueStats: () => request<IssueStatsResponse>("/api/issues/stats"),

  createIssue: (payload: CreateIssuePayload) =>
    request<{ ok: boolean; issue: IssueItem; dispatch?: IssueDispatchInfo }>("/api/issues", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateIssue: (issueId: string, payload: UpdateIssuePayload) =>
    request<{ ok: boolean; issue: IssueItem }>(`/api/issues/${encodeURIComponent(issueId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  uploadIssueAttachment: (
    file: File,
    opts?: { issueId?: string; onProgress?: (pct: number) => void }
  ): Promise<{ ok: boolean; attachment: IssueAttachment }> =>
    new Promise((resolve, reject) => {
      const formData = new FormData();
      formData.append("file", file, file.name || "attachment");
      if (opts?.issueId) formData.append("issue_id", opts.issueId);

      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/issues/attachments");
      xhr.setRequestHeader("Accept", "application/json");

      if (opts?.onProgress && xhr.upload) {
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable && ev.total > 0) {
            opts.onProgress?.(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
          }
        };
      }

      xhr.onload = () => {
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch {
          reject(new ApiError(xhr.status, "parse_error", xhr.statusText || "Invalid JSON response"));
          return;
        }
        if (xhr.status >= 200 && xhr.status < 300 && data.ok !== false && data.attachment) {
          opts?.onProgress?.(100);
          resolve(data as { ok: boolean; attachment: IssueAttachment });
        } else {
          reject(
            new ApiError(
              xhr.status,
              String(data.error || "upload_failed"),
              String(data.message || data.error || xhr.statusText || "Upload failed"),
              data
            )
          );
        }
      };

      xhr.onerror = () => {
        reject(new ApiError(0, "network_error", "Network error while uploading attachment"));
      };

      xhr.send(formData);
    }),

  deleteIssueAttachment: (attachmentId: string) =>
    request<{ ok: boolean; deleted: boolean; id: string }>(
      `/api/issues/attachments/${encodeURIComponent(attachmentId)}`,
      { method: "DELETE" }
    ),

  getSessionsCatalog: (opts?: {
    q?: string;
    channel?: "web" | "cli" | "";
    lifecycle?: "live" | "historical" | "";
    provider?: string;
    limit?: number;
  }) => {
    const params = new URLSearchParams();
    if (opts?.q) params.set("q", opts.q);
    if (opts?.channel) params.set("channel", opts.channel);
    if (opts?.lifecycle) params.set("lifecycle", opts.lifecycle);
    if (opts?.provider) params.set("provider", opts.provider);
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    const q = params.toString();
    return request<SessionCatalogResponse>(`/api/sessions/catalog${q ? `?${q}` : ""}`);
  },

  dispatchIssue: (
    issueId: string,
    payload?: { note?: string; session_refs?: IssueSessionRef[]; urgency?: string }
  ) =>
    request<{ ok: boolean; issue_id: string; dispatched: boolean; dispatch?: Record<string, unknown> }>(
      `/api/issues/${encodeURIComponent(issueId)}/dispatch`,
      {
        method: "POST",
        body: JSON.stringify(payload || {}),
      }
    ),
};
