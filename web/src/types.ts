export type ExecutionMode = "atomic" | "flex" | "contiguous_preferred";
export type ExecutionTrack = "auto" | "primary" | "secondary";
export type ResolvedTrack = "primary" | "secondary";
export type UrgencyTier = "hard" | "soft" | "computed" | "ageing" | "completed";
export type NavView = "today" | "horizon" | "backlog" | "projects" | "blocks" | "graph" | "issues";
export type TaskSortOption =
  | "updated_desc"
  | "created_desc"
  | "priority"
  | "due_date"
  | "title_asc";
export type DelegationMode = "human" | "provider_agent" | "internal_subagent";
export type TaskCategory = "directory" | "non_directory" | "no_project";

export interface SubtaskSummary {
  root_node_id: string | null;
  total: number;
  done: number;
  in_progress: number;
  blocked: number;
  percent_complete: number;
}

export interface OrchestrationProvider {
  name: string;
  kind: string;
  endpoint: string | null;
  enabled: boolean;
  requires_orchestration_id: boolean;
  requires_assigned_agent: boolean;
  description: string | null;
}

export type GraphNodeStatus =
  | "pending"
  | "in_progress"
  | "blocked"
  | "done"
  | "cancelled"
  | "superseded";

export type GraphEdgeKind = "depends_on" | "blocks" | "discovered_from" | "supersedes";

export interface GraphNode {
  id: string;
  project: string;
  task_category?: TaskCategory;
  root_task_id: string | null;
  parent_id: string | null;
  discovered_from: string | null;
  title: string;
  plan: string;
  status: GraphNodeStatus;
  assignee: string | null;
  delegation_mode: DelegationMode | null;
  orchestration_provider: string | null;
  orchestration_id: string | null;
  assigned_agent: string | null;
  pr_url?: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  done_count?: number;
  total_count?: number;
  percent_complete?: number;
  child_count?: number;
  depends_on?: string[];
  blocks?: string[];
  blocked_by?: string[];
  is_ready?: boolean;
  is_blocked?: boolean;
}

export interface GraphEdge {
  from_id: string;
  to_id: string;
  kind: GraphEdgeKind;
  created_at: string;
}

export interface GraphSummary {
  total: number;
  pending: number;
  in_progress: number;
  blocked: number;
  done: number;
  cancelled: number;
  superseded: number;
  percent_complete: number;
}

export interface GraphResponse {
  ok: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  summary: GraphSummary;
}

export interface GraphRevision {
  id: number;
  node_id: string;
  version: number;
  changed_at: string;
  actor: string;
  reason: string;
  changes: Record<string, { from?: unknown; to?: unknown; old?: unknown; new?: unknown }>;
  snapshot: Record<string, unknown>;
}

export interface WorkSessionItem {
  start: string;
  end: string;
  duration: string;
  minutes: number;
}

export interface TaskItem {
  id: string;
  title: string;
  description: string | null;
  project: string | null;
  task_category?: TaskCategory;
  subtask_summary?: SubtaskSummary;
  section: string | null;
  document_title: string | null;
  source: string;
  duration: string;
  duration_minutes: number;
  remaining_duration: string;
  remaining_minutes: number;
  actual_duration: string | null;
  actual_minutes: number;
  live_elapsed_minutes: number;
  deadline_user: string | null;
  deadline_external: string | null;
  deadline_computed: string | null;
  effective_deadline: string | null;
  is_overdue: boolean;
  urgency_tier: UrgencyTier;
  completed: boolean;
  ref: string | null;
  depends_on: string[];
  execution_mode: ExecutionMode;
  track: ExecutionTrack;
  resolved_track: ResolvedTrack;
  priority: number | null;
  delegation_mode?: DelegationMode | null;
  orchestration_provider?: string | null;
  orchestration_id?: string | null;
  assigned_agent?: string | null;
  pr_url?: string | null;
  created: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  is_active: boolean;
  is_paused: boolean;
  active_since: string | null;
  sessions: WorkSessionItem[];
  queue_position: number | null;
  queue_length: number | null;
}

export interface TaskDetail extends TaskItem {
  upstream: Array<{ ref: string; task: TaskItem | null }>;
  downstream: TaskItem[];
  scheduled_today: Array<{
    track: ResolvedTrack;
    start: string;
    end: string;
    is_segment: boolean;
    segment_index: number | null;
    total_segments: number | null;
    violates_deadline_user: boolean;
    violates_deadline_external: boolean;
  }>;
  project_context: {
    project_id: string;
    project_name: string;
    source: string;
    document_id: string | null;
    priority: number | null;
  };
}

export interface ScheduledTaskSegment {
  type: "task";
  track: ResolvedTrack;
  start: string;
  end: string;
  duration_minutes: number;
  violates_deadline_user: boolean;
  violates_deadline_external: boolean;
  is_segment: boolean;
  segment_index: number | null;
  total_segments: number | null;
  is_partial: boolean;
  task: TaskItem;
}

export interface BlockSegment {
  type: "blocked" | "paused";
  start: string;
  end: string;
  duration_minutes: number;
  kind: string;
  label: string;
  block_key: string;
  paused: boolean;
}

export interface EmptySegment {
  type: "empty";
  start: string;
  end: string;
  duration_minutes: number;
}

export type TimelineSegment = ScheduledTaskSegment | BlockSegment | EmptySegment;

export interface RichDaySchedule {
  date: string;
  track: ResolvedTrack;
  segments: TimelineSegment[];
  paused_blocks: BlockSegment[];
  conflicts: string[];
  total_scheduled: number;
  scheduled_minutes: number;
  blocked_minutes: number;
  available_minutes: number;
  free_minutes: number;
  utilization_pct: number;
}

export interface SyncConflict {
  task_id: string;
  diff_fields: string[];
  versions: Array<{
    project: string;
    source: string;
    document_id: string | null;
    task: TaskItem;
  }>;
}

export interface StatusResponse {
  ok: boolean;
  demo_mode: boolean;
  server_time: string;
  timezone: string;
  last_sync: string | null;
  sync_warning: string | null;
  config_path: string;
  work_windows: Array<{ start: string; end: string }>;
  counts: {
    projects: number;
    synced_projects: number;
    total_tasks: number;
    incomplete_tasks: number;
    completed_tasks: number;
    overdue_tasks: number;
    active_sessions: number;
    sync_conflicts: number;
    paused_blocks: number;
  };
  active_tasks: TaskItem[];
}

export interface TodayResponse {
  ok: boolean;
  empty_workspace?: boolean;
  sync_warning?: string | null;
  now: string;
  timezone: string;
  time_override?: string | null;
  work_start: string;
  work_end: string;
  primary_schedule: RichDaySchedule;
  secondary_schedule: RichDaySchedule | null;
  paused_blocks: BlockSegment[];
  sync_conflicts: SyncConflict[];
  active_tasks: TaskItem[];
  up_next: TaskItem[];
}

export interface HorizonDay {
  day_number: number;
  date: string;
  work_start: string;
  work_end: string;
  primary: RichDaySchedule;
  secondary: RichDaySchedule;
}

export interface ScheduleResponse {
  ok: boolean;
  timezone: string;
  days: HorizonDay[];
  sync_conflicts: SyncConflict[];
}

export interface ProjectInfo {
  name: string;
  priority: number | null;
  synced: boolean;
  sources: Array<{ type: "google_docs" | "local_files"; source_id: string }>;
  counts: {
    total: number;
    incomplete: number;
    completed: number;
    overdue: number;
    active: number;
    remaining_minutes: number;
  };
}

export interface BlockConfigItem {
  key: string;
  name: string;
  kind: "sleep" | "break" | "meeting" | "blocked";
  start_time: string;
  end_time: string;
  days: string[];
  paused: boolean;
}

export interface BlocksResponse {
  ok: boolean;
  timezone: string;
  work_windows: Array<{ start_time: string; end_time: string }>;
  blocks: BlockConfigItem[];
  ad_hoc_meetings: Array<{
    label: string;
    start: string;
    end: string;
    source: string;
  }>;
}

export interface ConfigResponse {
  ok: boolean;
  path: string;
  exists: boolean;
  demo_mode: boolean;
  timezone: string;
  default_task_duration_minutes: number;
  work_windows: Array<{ start_time: string; end_time: string }>;
  auth_method: string;
  default_project_document_id?: string | null;
  startup_commands: string[][];
  raw_toml: string;
}

export interface CreatedProjectInfo {
  name: string;
  mode: "tab" | "new_doc";
  source: "google_docs";
  document_id: string;
  tab_id: string | null;
  project_tab: string | null;
  priority: number | null;
  config_path: string;
}

export interface DeadlinePreviewItem {
  task_id: string;
  title: string;
  document_title: string | null;
  computed_deadline: string;
}

export interface ToastMessage {
  id: string;
  kind: "success" | "error" | "info" | "warning";
  title: string;
  detail?: string;
  actionLabel?: string;
  onAction?: () => void;
}

export type IssueCategory =
  | "error"
  | "slowness"
  | "wrong_behavior"
  | "stale_skill"
  | "stale_agents_md"
  | "transient"
  | "ux_friction"
  | "other";

export type IssueUrgency = "petty" | "low" | "medium" | "high" | "critical";

export type IssueStatus =
  | "open"
  | "triaged"
  | "promoted"
  | "resolved"
  | "wont_fix"
  | "duplicate";

export interface IssueAttachment {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  is_image: boolean;
  url: string;
  issue_id: string | null;
  created_at: string;
}

export interface IssueQuote {
  text: string;
  note?: string;
  source_ref?: string;
}

export interface SessionCatalogEntry {
  ref_id: string;
  channel: "web" | "cli" | string;
  provider: string;
  lifecycle: "live" | "historical" | string;
  title: string;
  url?: string;
  session_id?: string;
  project?: string;
  updated_at?: string;
  created_at?: string;
  device?: string;
  account?: string;
}

export type IssueSessionRef = string | Record<string, string>;

export interface IssueItem {
  id: string;
  title: string;
  summary: string;
  details: string;
  proposed_fix: string;
  why_it_matters: string;
  category: IssueCategory;
  urgency: IssueUrgency;
  status: IssueStatus;
  project: string;
  task_category: TaskCategory;
  source_agent: string;
  source_session_id: string;
  evidence_refs: string[];
  tags: string[];
  quotes: IssueQuote[];
  session_refs: IssueSessionRef[];
  attachments?: IssueAttachment[];
  occurrence_count: number;
  council_verdict: unknown;
  triage_notes: string;
  promoted_task_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface IssueStatsResponse {
  ok: boolean;
  total: number;
  total_occurrences: number;
  by_status: Record<string, number>;
  by_category: Record<string, number>;
  by_urgency: Record<string, number>;
  by_task_category: Record<string, number>;
  by_project: Record<string, number>;
}

export interface SessionCatalogResponse {
  ok: boolean;
  source: "maestro" | "unavailable" | string;
  count: number;
  sessions: SessionCatalogEntry[];
  warning?: string;
}

export interface IssueDispatchInfo {
  ok: boolean;
  dispatched?: boolean;
  error?: string;
  [key: string]: unknown;
}

export interface CreateIssuePayload {
  title: string;
  summary?: string;
  details?: string;
  proposed_fix?: string;
  why_it_matters?: string;
  category?: IssueCategory;
  urgency?: IssueUrgency;
  status?: IssueStatus;
  project?: string;
  tags?: string[];
  quotes?: IssueQuote[];
  session_refs?: IssueSessionRef[];
  attachment_ids?: string[];
  dispatch_now?: boolean;
  deduplicate?: boolean;
  actor?: string;
}

export interface UpdateIssuePayload {
  title?: string;
  summary?: string;
  details?: string;
  proposed_fix?: string;
  why_it_matters?: string;
  category?: IssueCategory;
  urgency?: IssueUrgency;
  status?: IssueStatus;
  project?: string;
  tags?: string[];
  quotes?: IssueQuote[];
  session_refs?: IssueSessionRef[];
  triage_notes?: string;
  actor?: string;
  reason?: string;
}
