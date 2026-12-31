"""Full application service backing the Chronix Web UI REST API.

Thread-safe facade over Chronix's core scheduling engine, task aggregation,
and read/write source operations. Every mutation immediately resyncs the
affected project so the Web UI always sees authoritative state.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from chronix.cli import commands as cli_commands
from chronix.cli.commands import _configured_tz, _context, _generate_today_schedules
from chronix.config import ChronixConfig, config_to_time_blocks, get_work_window, get_work_windows
from chronix.core.aggregation import TaskAggregator
from chronix.core.metadata import serialize_duration
from chronix.core.models import DaySchedule, ScheduledTask, Task, TimeBlock
from chronix.core.scheduler import SchedulingEngine
from chronix.core.taxonomy import TaskCategory, classify_project, validate_task_category
from chronix.core.tracks import partition_by_track, resolve_track
from chronix.mcp import tools_read, tools_write

logger = logging.getLogger("chronix.web_service")


def _duration_minutes(td: timedelta) -> int:
    return max(0, int(round(td.total_seconds() / 60)))


def _urgency_tier(task: Task) -> str:
    if task.completed:
        return "completed"
    if task.deadline_external is not None:
        return "hard"
    if task.deadline_user is not None:
        return "soft"
    if task.deadline_computed is not None:
        return "computed"
    return "ageing"


def _parse_iso_datetime(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _compute_task_updated_at(
    task: Task,
    *,
    graph_updated_at: Optional[datetime] = None,
    recorded_updated_at: Optional[datetime] = None,
) -> Optional[datetime]:
    """Compute the latest known modification/activity timestamp for a task."""
    candidates: list[datetime] = []
    for dt in (task.created, task.active_since, graph_updated_at, recorded_updated_at):
        if dt is not None:
            candidates.append(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
    for session in task.sessions:
        for dt in (session.end, session.start):
            if dt is not None:
                candidates.append(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
    if not candidates:
        return None
    return max(candidates)


def _collect_graph_updated_timestamps(graph_store: Optional[Any]) -> dict[str, datetime]:
    """Return latest graph-node updated_at timestamp per task ID (root_task_id or id)."""
    graph_updated_by_task: dict[str, datetime] = {}
    if graph_store is None:
        return graph_updated_by_task
    try:
        graph_data = graph_store.get_graph()
        nodes = graph_data.get("nodes", []) if isinstance(graph_data, dict) else []
        for node in nodes:
            if isinstance(node, dict):
                raw_updated = node.get("updated_at")
                root_tid = node.get("root_task_id")
                node_id = node.get("id")
            else:
                raw_updated = getattr(node, "updated_at", None)
                root_tid = getattr(node, "root_task_id", None)
                node_id = getattr(node, "id", None)
            node_dt = _parse_iso_datetime(raw_updated)
            if node_dt is None:
                continue
            for tid in (root_tid, node_id):
                if tid and (tid not in graph_updated_by_task or node_dt > graph_updated_by_task[tid]):
                    graph_updated_by_task[tid] = node_dt
    except Exception:
        logger.debug("Could not read graph node timestamps for task sorting", exc_info=True)
    return graph_updated_by_task


VALID_TASK_SORTS = frozenset(
    {"updated_desc", "created_desc", "priority", "due_date", "title_asc", "queue"}
)


def _sort_serialized_tasks(tasks: list[dict[str, Any]], sort: Optional[str]) -> list[dict[str, Any]]:
    """Sort serialized task dicts according to the requested backlog sort mode."""
    if not sort or sort == "queue":
        return tasks

    def _ts(val: Optional[str]) -> Optional[float]:
        dt = _parse_iso_datetime(val)
        return dt.timestamp() if dt is not None else None

    if sort == "updated_desc":
        return sorted(
            tasks,
            key=lambda t: (
                0 if _ts(t.get("updated_at") or t.get("created_at")) is not None else 1,
                -(_ts(t.get("updated_at") or t.get("created_at")) or 0.0),
                -(_ts(t.get("created_at")) or 0.0),
                (t.get("title") or "").casefold(),
            ),
        )
    if sort == "created_desc":
        return sorted(
            tasks,
            key=lambda t: (
                0 if _ts(t.get("created_at")) is not None else 1,
                -(_ts(t.get("created_at")) or 0.0),
                -(_ts(t.get("updated_at")) or 0.0),
                (t.get("title") or "").casefold(),
            ),
        )
    if sort == "priority":
        return sorted(
            tasks,
            key=lambda t: (
                0 if t.get("priority") is not None else 1,
                t["priority"] if t.get("priority") is not None else 10**9,
                0 if t.get("queue_position") is not None else 1,
                t["queue_position"] if t.get("queue_position") is not None else 10**9,
                (t.get("title") or "").casefold(),
            ),
        )
    if sort == "due_date":
        return sorted(
            tasks,
            key=lambda t: (
                0 if _ts(t.get("effective_deadline")) is not None else 1,
                _ts(t.get("effective_deadline")) if _ts(t.get("effective_deadline")) is not None else float("inf"),
                0 if t.get("priority") is not None else 1,
                t["priority"] if t.get("priority") is not None else 10**9,
                (t.get("title") or "").casefold(),
            ),
        )
    if sort == "title_asc":
        return sorted(
            tasks,
            key=lambda t: (
                (t.get("title") or "").casefold(),
                (t.get("id") or "").casefold(),
            ),
        )
    return tasks


def serialize_rich_task(
    task: Task,
    *,
    project_label: Optional[str] = None,
    task_category: Optional[TaskCategory] = None,
    queue_position: Optional[int] = None,
    queue_length: Optional[int] = None,
    now: Optional[datetime] = None,
    graph_updated_at: Optional[datetime] = None,
    recorded_updated_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """Serialize a Task with rich metadata for the Web UI."""
    now = now or datetime.now(timezone.utc)
    actual = task.actual_duration if task.actual_duration is not None else task.compute_actual_duration()
    live_elapsed = actual
    if task.active_since is not None:
        live_elapsed = actual + max(now - task.active_since, timedelta())

    eff = task.effective_deadline
    is_overdue = bool(eff and not task.completed and eff < now)
    created_iso = task.created.isoformat() if task.created else None
    updated_dt = _compute_task_updated_at(
        task,
        graph_updated_at=graph_updated_at,
        recorded_updated_at=recorded_updated_at,
    )
    updated_iso = updated_dt.isoformat() if updated_dt else None
    effective_project = project_label or task.project
    effective_category = task_category or task.task_category or classify_project(effective_project)

    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "project": effective_project,
        "task_category": effective_category,
        "section": task.section,
        "document_title": task.document_title,
        "source": task.source,
        "duration": serialize_duration(task.estimated_duration),
        "duration_minutes": _duration_minutes(task.estimated_duration),
        "remaining_duration": serialize_duration(task.remaining_duration),
        "remaining_minutes": _duration_minutes(task.remaining_duration),
        "actual_duration": serialize_duration(actual) if actual > timedelta() else None,
        "actual_minutes": _duration_minutes(actual),
        "live_elapsed_minutes": _duration_minutes(live_elapsed),
        "deadline_user": task.deadline_user.isoformat() if task.deadline_user else None,
        "deadline_external": task.deadline_external.isoformat() if task.deadline_external else None,
        "deadline_computed": task.deadline_computed.isoformat() if task.deadline_computed else None,
        "effective_deadline": eff.isoformat() if eff else None,
        "is_overdue": is_overdue,
        "urgency_tier": _urgency_tier(task),
        "completed": task.completed,
        "ref": task.ref,
        "depends_on": list(task.depends_on),
        "execution_mode": task.execution_mode,
        "track": task.track,
        "resolved_track": resolve_track(task),
        "priority": task.priority,
        "delegation_mode": task.delegation_mode,
        "orchestration_provider": task.orchestration_provider,
        "orchestration_id": task.orchestration_id,
        "assigned_agent": task.assigned_agent,
        "pr_url": task.pr_url,
        "created": created_iso,
        "created_at": created_iso,
        "updated_at": updated_iso,
        "is_active": task.is_active,
        "is_paused": task.is_paused,
        "active_since": task.active_since.isoformat() if task.active_since else None,
        "sessions": [
            {
                "start": s.start.isoformat(),
                "end": s.end.isoformat(),
                "duration": serialize_duration(s.duration),
                "minutes": _duration_minutes(s.duration),
            }
            for s in task.sessions
        ],
        "queue_position": queue_position,
        "queue_length": queue_length,
    }


def _serialize_scheduled_segment(
    st: ScheduledTask,
    *,
    track: str,
    queue_map: dict[str, int],
    queue_length: int,
    now: datetime,
) -> dict[str, Any]:
    return {
        "type": "task",
        "track": track,
        "start": st.start.isoformat(),
        "end": st.end.isoformat(),
        "duration_minutes": _duration_minutes(st.end - st.start),
        "violates_deadline_user": st.violates_deadline_user,
        "violates_deadline_external": st.violates_deadline_external,
        "is_segment": st.is_segment,
        "segment_index": st.segment_index,
        "total_segments": st.total_segments,
        "is_partial": st.is_partial,
        "task": serialize_rich_task(
            st.task,
            queue_position=queue_map.get(st.task.id) if st.task.id else None,
            queue_length=queue_length,
            now=now,
        ),
    }


def _serialize_block_segment(block: TimeBlock, *, paused: bool = False) -> dict[str, Any]:
    return {
        "type": "paused" if paused else "blocked",
        "start": block.start.isoformat(),
        "end": block.end.isoformat(),
        "duration_minutes": _duration_minutes(block.end - block.start),
        "kind": block.kind,
        "label": block.label or block.kind.replace("_", " ").title(),
        "block_key": (block.label or block.kind).strip().lower(),
        "paused": paused,
    }


def _serialize_rich_day_schedule(
    day_schedule: DaySchedule,
    *,
    track: str,
    work_start: Optional[datetime],
    work_end: Optional[datetime],
    paused_blocks: list[TimeBlock],
    queue_map: dict[str, int],
    queue_length: int,
    now: datetime,
) -> dict[str, Any]:
    segments: list[dict[str, Any]] = [
        _serialize_scheduled_segment(
            st,
            track=track,
            queue_map=queue_map,
            queue_length=queue_length,
            now=now,
        )
        for st in day_schedule.scheduled_tasks
    ]
    for b in day_schedule.blocked_time:
        segments.append(_serialize_block_segment(b, paused=False))

    segments.sort(key=lambda s: s["start"])

    # Fill empty gaps between work_start and work_end so the UI can render open slots cleanly
    filled: list[dict[str, Any]] = []
    if work_start is not None and work_end is not None:
        cursor = work_start
        for seg in segments:
            seg_start = datetime.fromisoformat(seg["start"])
            seg_end = datetime.fromisoformat(seg["end"])
            if cursor < seg_start:
                gap_min = _duration_minutes(seg_start - cursor)
                if gap_min >= 1:
                    filled.append(
                        {
                            "type": "empty",
                            "start": cursor.isoformat(),
                            "end": seg_start.isoformat(),
                            "duration_minutes": gap_min,
                        }
                    )
            filled.append(seg)
            if seg_end > cursor:
                cursor = seg_end
        if cursor < work_end:
            gap_min = _duration_minutes(work_end - cursor)
            if gap_min >= 1:
                filled.append(
                    {
                        "type": "empty",
                        "start": cursor.isoformat(),
                        "end": work_end.isoformat(),
                        "duration_minutes": gap_min,
                    }
                )
    else:
        filled = segments

    scheduled_minutes = sum(_duration_minutes(st.end - st.start) for st in day_schedule.scheduled_tasks)
    if work_start is not None and work_end is not None and work_end > work_start:
        window_minutes = _duration_minutes(work_end - work_start)
        blocked_minutes = 0
        for b in day_schedule.blocked_time:
            clipped_start = max(b.start, work_start)
            clipped_end = min(b.end, work_end)
            if clipped_end > clipped_start:
                blocked_minutes += _duration_minutes(clipped_end - clipped_start)
    else:
        window_minutes = 0
        blocked_minutes = sum(_duration_minutes(b.end - b.start) for b in day_schedule.blocked_time)
    available_minutes = max(0, window_minutes - blocked_minutes)
    free_minutes = max(0, available_minutes - scheduled_minutes)

    return {
        "date": day_schedule.date.isoformat(),
        "track": track,
        "segments": filled,
        "paused_blocks": [_serialize_block_segment(b, paused=True) for b in paused_blocks],
        "conflicts": list(day_schedule.conflicts),
        "total_scheduled": len(day_schedule.scheduled_tasks),
        "scheduled_minutes": scheduled_minutes,
        "blocked_minutes": blocked_minutes,
        "available_minutes": available_minutes,
        "free_minutes": free_minutes,
        "utilization_pct": min(100, round((scheduled_minutes / available_minutes) * 100)) if available_minutes > 0 else 0,
    }


def _serialize_sync_conflicts(aggregator: TaskAggregator) -> list[dict[str, Any]]:
    conflicts_out = []
    for conflict in aggregator.get_conflicts():
        versions = []
        for v in conflict.versions:
            versions.append(
                {
                    "project": v.project_context.project_name,
                    "source": v.project_context.source,
                    "document_id": v.project_context.document_id,
                    "task": serialize_rich_task(v.task, project_label=v.project_context.project_name),
                }
            )
        # Identify differing fields across versions
        diff_fields = []
        if len(versions) >= 2:
            compare_keys = (
                "title",
                "description",
                "duration",
                "deadline_user",
                "deadline_external",
                "completed",
                "ref",
                "depends_on",
                "execution_mode",
                "track",
                "delegation_mode",
                "orchestration_provider",
                "orchestration_id",
                "assigned_agent",
            )
            first = versions[0]["task"]
            for key in compare_keys:
                if any(ver["task"].get(key) != first.get(key) for ver in versions[1:]):
                    diff_fields.append(key)

        conflicts_out.append(
            {
                "task_id": conflict.task_id,
                "diff_fields": diff_fields,
                "versions": versions,
            }
        )
    return conflicts_out


class WebAppService:
    """High-level thread-safe service for the Chronix Web UI API."""

    def __init__(
        self,
        *,
        demo_mode: bool = False,
        modified_store_path: Optional[Path] = None,
    ) -> None:
        self.demo_mode = demo_mode
        self._lock = threading.RLock()
        self._pending_oauth: dict[str, tuple[float, dict[str, Any]]] = {}
        self._modified_store_path = (
            modified_store_path
            if modified_store_path is not None
            else Path.home() / ".config" / "chronix" / "task_modified_at.json"
        )
        self._task_modified_at: dict[str, str] = self._load_task_modified_at()

    def _load_task_modified_at(self) -> dict[str, str]:
        try:
            if self._modified_store_path.exists():
                raw = json.loads(self._modified_store_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {str(k): str(v) for k, v in raw.items() if k and v}
        except Exception:
            logger.debug("Could not load task_modified_at store", exc_info=True)
        return {}

    def _save_task_modified_at(self) -> None:
        try:
            self._modified_store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._modified_store_path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(self._task_modified_at, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._modified_store_path)
        except Exception:
            logger.debug("Could not persist task_modified_at store", exc_info=True)

    def _record_task_modified(self, task_id: Optional[str], when: Optional[datetime] = None) -> None:
        if not task_id:
            return
        dt = when or datetime.now(timezone.utc)
        dt_utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        self._task_modified_at[task_id] = dt_utc.isoformat()
        self._save_task_modified_at()

    def _forget_task_modified(self, task_id: Optional[str]) -> None:
        if task_id and task_id in self._task_modified_at:
            self._task_modified_at.pop(task_id, None)
            self._save_task_modified_at()

    def _get_recorded_updated_at(self, task_id: Optional[str]) -> Optional[datetime]:
        if not task_id:
            return None
        return _parse_iso_datetime(self._task_modified_at.get(task_id))

    def _config(self) -> ChronixConfig:
        if _context.config is not None:
            return _context.config
        config = ChronixConfig.load_or_default()
        _context.config = config
        return config

    def _ensure_loaded(self) -> Optional[dict[str, Any]]:
        if _context.projects:
            return None
        config = self._config()
        if not config.projects and not config.effective_sources():
            return None
        res = tools_read.sync()
        if not res.get("ok") and not _context.projects:
            return res
        return None

    def _aggregate_all(self) -> tuple[TaskAggregator, list, list[Task], dict[str, int]]:
        aggregator = TaskAggregator()
        aggregated = aggregator.aggregate(_context.projects)
        pool = aggregator.get_task_pool(aggregated)
        incomplete = [t for t in pool if not t.completed]
        queue_map = {t.id: idx + 1 for idx, t in enumerate(incomplete) if t.id}
        return aggregator, aggregated, pool, queue_map

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            sync_err = self._ensure_loaded()

            aggregator, aggregated, pool, queue_map = self._aggregate_all()
            incomplete = [t for t in pool if not t.completed]
            completed = [t for t in pool if t.completed]
            active_tasks = [
                serialize_rich_task(
                    t,
                    queue_position=queue_map.get(t.id) if t.id else None,
                    queue_length=len(incomplete),
                    now=now,
                )
                for t in incomplete
                if t.is_active
            ]
            overdue_count = sum(
                1 for t in incomplete if t.effective_deadline is not None and t.effective_deadline < now
            )
            windows = config.scheduling.effective_work_windows()

            return {
                "ok": True,
                "demo_mode": self.demo_mode,
                "server_time": now.isoformat(),
                "timezone": config.scheduling.timezone,
                "last_sync": _context.last_sync.isoformat() if _context.last_sync else None,
                "sync_warning": sync_err.get("message") if isinstance(sync_err, dict) else None,
                "config_path": str(ChronixConfig.get_default_path()),
                "work_windows": [
                    {
                        "start": w.start_time.strftime("%H:%M"),
                        "end": w.end_time.strftime("%H:%M"),
                    }
                    for w in windows
                ],
                "counts": {
                    "projects": len(config.projects),
                    "synced_projects": len({p.project_context.project_id for p in _context.projects}),
                    "total_tasks": len(pool),
                    "incomplete_tasks": len(incomplete),
                    "completed_tasks": len(completed),
                    "overdue_tasks": overdue_count,
                    "active_sessions": len(active_tasks),
                    "sync_conflicts": len(aggregator.get_conflicts()),
                    "paused_blocks": len(_context.disabled_blocks),
                },
                "active_tasks": active_tasks,
            }

    def sync(self, project_tokens: Optional[list[str]] = None) -> dict[str, Any]:
        with self._lock:
            return tools_read.sync(project_tokens=project_tokens)

    def get_today(self, time_override: Optional[str] = None, split: bool = True) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            sync_err = self._ensure_loaded()

            if not _context.projects:
                windows = get_work_windows(config, now.date())
                work_start = windows[0][0]
                work_end = windows[-1][1]
                empty_day = DaySchedule(date=now.date(), scheduled_tasks=[], blocked_time=[], conflicts=[])
                empty_primary = _serialize_rich_day_schedule(
                    empty_day,
                    track="primary",
                    work_start=work_start,
                    work_end=work_end,
                    paused_blocks=[],
                    queue_map={},
                    queue_length=0,
                    now=now,
                )
                return {
                    "ok": True,
                    "empty_workspace": True,
                    "sync_warning": sync_err.get("message") if isinstance(sync_err, dict) else None,
                    "now": now.isoformat(),
                    "timezone": config.scheduling.timezone,
                    "work_start": work_start.isoformat(),
                    "work_end": work_end.isoformat(),
                    "primary_schedule": empty_primary,
                    "secondary_schedule": {**empty_primary, "track": "secondary"},
                    "sync_conflicts": [],
                    "active_tasks": [],
                    "up_next": [],
                }

            try:
                primary, secondary, work_start, work_end, paused_blocks = _generate_today_schedules(
                    time_override
                )
            except ValueError as e:
                return {"ok": False, "error": "validation_error", "message": str(e)}
            except RuntimeError as e:
                return {"ok": False, "error": "command_error", "message": str(e)}

            aggregator, _, pool, queue_map = self._aggregate_all()
            incomplete = [t for t in pool if not t.completed]
            scheduled_ids = {
                st.task.id
                for st in primary.scheduled_tasks + secondary.scheduled_tasks
                if st.task.id
            }

            primary_out = _serialize_rich_day_schedule(
                primary,
                track="primary",
                work_start=work_start,
                work_end=work_end,
                paused_blocks=paused_blocks,
                queue_map=queue_map,
                queue_length=len(incomplete),
                now=now,
            )
            secondary_out = _serialize_rich_day_schedule(
                secondary,
                track="secondary",
                work_start=work_start,
                work_end=work_end,
                paused_blocks=paused_blocks,
                queue_map=queue_map,
                queue_length=len(incomplete),
                now=now,
            )

            active_tasks = [
                serialize_rich_task(
                    t,
                    queue_position=queue_map.get(t.id) if t.id else None,
                    queue_length=len(incomplete),
                    now=now,
                )
                for t in incomplete
                if t.is_active
            ]
            unscheduled = [
                serialize_rich_task(
                    t,
                    queue_position=queue_map.get(t.id) if t.id else None,
                    queue_length=len(incomplete),
                    now=now,
                )
                for t in incomplete
                if t.id not in scheduled_ids
            ][:12]

            return {
                "ok": True,
                "now": now.isoformat(),
                "timezone": config.scheduling.timezone,
                "time_override": time_override,
                "work_start": work_start.isoformat(),
                "work_end": work_end.isoformat(),
                "primary_schedule": primary_out,
                "secondary_schedule": secondary_out if split else None,
                "paused_blocks": [_serialize_block_segment(b, paused=True) for b in paused_blocks],
                "sync_conflicts": _serialize_sync_conflicts(aggregator),
                "active_tasks": active_tasks,
                "up_next": unscheduled,
            }

    def get_schedule(
        self,
        days: int = 7,
        day_range_start: Optional[int] = None,
        day_range_end: Optional[int] = None,
        forecast_from_day: Optional[int] = None,
        forecast_count: Optional[int] = None,
    ) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            self._ensure_loaded()

            if not _context.projects:
                return {"ok": True, "timezone": config.scheduling.timezone, "days": []}

            aggregator, _, pool, queue_map = self._aggregate_all()
            incomplete = [t for t in pool if not t.completed]
            primary_tasks, secondary_tasks = partition_by_track(incomplete)

            if forecast_from_day is not None:
                forecast_date = now.date() + timedelta(days=forecast_from_day - 1)
                forecast_work_start, _ = get_work_window(config, forecast_date)
                start_time = (
                    now if (forecast_from_day == 1 and now > forecast_work_start) else forecast_work_start
                )
                num_days = forecast_count or days
            else:
                first_day_start, _ = get_work_window(config, now.date())
                start_time = max(now, first_day_start)
                num_days = day_range_end if day_range_end is not None else days

            def daily_blocked_time(day_date: date) -> list[TimeBlock]:
                blocked = [
                    b for b in config_to_time_blocks(config, day_date) if cli_commands._is_block_active(b)
                ]
                day_windows = get_work_windows(config, day_date)
                for i in range(len(day_windows) - 1):
                    gap_start, gap_end = day_windows[i][1], day_windows[i + 1][0]
                    if gap_start < gap_end:
                        blocked.append(TimeBlock(start=gap_start, end=gap_end, kind="blocked", label="off hours"))
                for meeting in _context.ad_hoc_meetings:
                    if meeting.start.date() == day_date:
                        blocked.append(meeting.to_time_block())
                return blocked

            scheduler = SchedulingEngine()
            primary_by_day = (
                scheduler.schedule_continuous(
                    tasks=primary_tasks,
                    start_time=start_time,
                    num_days=num_days,
                    daily_blocked_time_fn=daily_blocked_time,
                )
                if primary_tasks
                else {}
            )
            secondary_by_day = (
                scheduler.schedule_continuous(
                    tasks=secondary_tasks,
                    start_time=start_time,
                    num_days=num_days,
                    daily_blocked_time_fn=daily_blocked_time,
                )
                if secondary_tasks
                else {}
            )

            all_dates = sorted(set(primary_by_day.keys()) | set(secondary_by_day.keys()))
            if not all_dates and num_days:
                base_date = start_time.date()
                all_dates = [base_date + timedelta(days=i) for i in range(num_days)]

            days_out = []
            for idx, day_date in enumerate(all_dates):
                day_number = idx + 1
                if forecast_from_day is None and day_range_start is not None and day_number < day_range_start:
                    continue
                if num_days is not None and idx >= num_days:
                    break

                windows = get_work_windows(config, day_date)
                w_start = max(start_time, windows[0][0]) if idx == 0 else windows[0][0]
                w_end = windows[-1][1]
                paused_today = [
                    b for b in config_to_time_blocks(config, day_date) if not cli_commands._is_block_active(b)
                ]
                p_sched = primary_by_day.get(
                    day_date, DaySchedule(date=day_date, scheduled_tasks=[], blocked_time=daily_blocked_time(day_date))
                )
                s_sched = secondary_by_day.get(
                    day_date, DaySchedule(date=day_date, scheduled_tasks=[], blocked_time=daily_blocked_time(day_date))
                )

                days_out.append(
                    {
                        "day_number": day_number,
                        "date": day_date.isoformat(),
                        "work_start": w_start.isoformat(),
                        "work_end": w_end.isoformat(),
                        "primary": _serialize_rich_day_schedule(
                            p_sched,
                            track="primary",
                            work_start=w_start,
                            work_end=w_end,
                            paused_blocks=paused_today,
                            queue_map=queue_map,
                            queue_length=len(incomplete),
                            now=now,
                        ),
                        "secondary": _serialize_rich_day_schedule(
                            s_sched,
                            track="secondary",
                            work_start=w_start,
                            work_end=w_end,
                            paused_blocks=paused_today,
                            queue_map=queue_map,
                            queue_length=len(incomplete),
                            now=now,
                        ),
                    }
                )

            return {
                "ok": True,
                "timezone": config.scheduling.timezone,
                "days": days_out,
                "sync_conflicts": _serialize_sync_conflicts(aggregator),
            }

    def list_tasks(
        self,
        *,
        project: Optional[str] = None,
        task_category: Optional[str] = None,
        status: str = "incomplete",
        track: Optional[str] = None,
        mode: Optional[str] = None,
        q: Optional[str] = None,
        sort: Optional[str] = None,
        graph_store: Optional[Any] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if sort and sort not in VALID_TASK_SORTS:
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": f"Invalid sort '{sort}'. Expected one of: {', '.join(sorted(VALID_TASK_SORTS))}",
                }
            try:
                clean_category = validate_task_category(task_category)
            except ValueError as exc:
                return {"ok": False, "error": "validation_error", "message": str(exc)}

            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            self._ensure_loaded()

            if not _context.projects:
                return {"ok": True, "tasks": [], "total": 0, "queue_length": 0}

            aggregator, _, pool, queue_map = self._aggregate_all()
            incomplete_count = sum(1 for t in pool if not t.completed)

            filtered = list(pool)
            if status == "incomplete":
                filtered = [t for t in filtered if not t.completed]
            elif status == "complete":
                filtered = [t for t in filtered if t.completed]
            elif status != "all":
                return {"ok": False, "error": "validation_error", "message": f"Invalid status '{status}'"}

            if project:
                taxonomy = config.get_taxonomy()
                if taxonomy.is_no_project(project):
                    filtered = [
                        t
                        for t in filtered
                        if (t.task_category or taxonomy.classify(t.project)) == "no_project"
                    ]
                else:
                    target_proj = project.strip().lower()
                    canonical = taxonomy.canonicalize_project(project).lower()
                    matching_names = {target_proj, canonical}
                    if hasattr(config, "resolve_project_name"):
                        resolved_proj = config.resolve_project_name(project)
                        if isinstance(resolved_proj, str) and resolved_proj.strip():
                            matching_names.add(resolved_proj.strip().lower())
                            matching_names.add(taxonomy.canonicalize_project(resolved_proj).lower())
                    for p in _context.projects:
                        pid = (p.project_context.project_id or "").lower()
                        pname = (p.project_context.project_name or "").lower()
                        pid_canon = taxonomy.canonicalize_project(pid).lower() if pid else ""
                        pname_canon = taxonomy.canonicalize_project(pname).lower() if pname else ""
                        if (
                            pid in matching_names
                            or pname in matching_names
                            or (pid_canon and pid_canon in matching_names)
                            or (pname_canon and pname_canon in matching_names)
                        ):
                            if pid:
                                matching_names.add(pid)
                            if pname:
                                matching_names.add(pname)
                    filtered = [t for t in filtered if (t.project or "").lower() in matching_names]
            if clean_category:
                taxonomy = config.get_taxonomy()
                filtered = [
                    t
                    for t in filtered
                    if (t.task_category or taxonomy.classify(t.project)) == clean_category
                ]
            if track and track != "all":
                filtered = [t for t in filtered if resolve_track(t) == track]
            if mode and mode != "all":
                filtered = [t for t in filtered if t.execution_mode == mode]
            if q:
                needle = q.strip().lower()
                filtered = [
                    t
                    for t in filtered
                    if needle in (t.title or "").lower()
                    or needle in (t.id or "").lower()
                    or needle in (t.description or "").lower()
                    or needle in (t.project or "").lower()
                    or needle in (t.ref or "").lower()
                ]

            graph_updated_by_task = _collect_graph_updated_timestamps(graph_store)
            subtask_summary_by_task: dict[str, dict[str, Any]] = {}
            if graph_store is not None:
                try:
                    g = graph_store.get_graph()
                    by_root: dict[str, list[dict[str, Any]]] = {}
                    for n in g.get("nodes", []):
                        rid = n.get("root_task_id")
                        if rid:
                            by_root.setdefault(str(rid), []).append(n)
                    for rid, rnodes in by_root.items():
                        root_node = next((n for n in rnodes if not n.get("parent_id")), None)
                        children = [n for n in rnodes if root_node is None or n["id"] != root_node["id"]]
                        if not children and root_node is not None:
                            children = [root_node]
                        total_c = len(children)
                        done_c = sum(1 for n in children if n.get("status") == "done")
                        in_prog_c = sum(1 for n in children if n.get("status") == "in_progress")
                        blocked_c = sum(1 for n in children if n.get("status") == "blocked" or n.get("is_blocked"))
                        subtask_summary_by_task[rid] = {
                            "root_node_id": root_node["id"] if root_node else None,
                            "total": total_c,
                            "done": done_c,
                            "in_progress": in_prog_c,
                            "blocked": blocked_c,
                            "percent_complete": round((done_c / total_c) * 100) if total_c else 0,
                        }
                except Exception:
                    subtask_summary_by_task = {}

            serialized = []
            for t in filtered:
                item = serialize_rich_task(
                    t,
                    queue_position=queue_map.get(t.id) if t.id else None,
                    queue_length=incomplete_count,
                    now=now,
                    graph_updated_at=graph_updated_by_task.get(t.id) if t.id else None,
                    recorded_updated_at=self._get_recorded_updated_at(t.id),
                )
                if t.id and t.id in subtask_summary_by_task:
                    item["subtask_summary"] = subtask_summary_by_task[t.id]
                serialized.append(item)
            serialized = _sort_serialized_tasks(serialized, sort)

            return {
                "ok": True,
                "total": len(serialized),
                "queue_length": incomplete_count,
                "tasks": serialized,
                "sync_conflicts": _serialize_sync_conflicts(aggregator),
            }

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            self._ensure_loaded()

            aggregator, aggregated, pool, queue_map = self._aggregate_all()
            incomplete_count = sum(1 for t in pool if not t.completed)

            agg_task = next((a for a in aggregated if a.task.id == task_id), None)
            if agg_task is None:
                return {"ok": False, "error": "not_found", "message": f"Task '{task_id}' not found."}

            task = agg_task.task
            # Resolve upstream & downstream dependencies by ref
            by_ref = {t.ref: t for t in pool if t.ref}
            upstream = [
                {"ref": r, "task": serialize_rich_task(by_ref[r], now=now) if r in by_ref else None}
                for r in task.depends_on
            ]
            downstream = (
                [serialize_rich_task(t, now=now) for t in pool if task.ref and task.ref in t.depends_on]
                if task.ref
                else []
            )

            # Check if scheduled today
            scheduled_today = []
            try:
                primary, secondary, *_ = _generate_today_schedules()
                for track_name, sched in (("primary", primary), ("secondary", secondary)):
                    for st in sched.scheduled_tasks:
                        if st.task.id == task_id:
                            scheduled_today.append(
                                {
                                    "track": track_name,
                                    "start": st.start.isoformat(),
                                    "end": st.end.isoformat(),
                                    "is_segment": st.is_segment,
                                    "segment_index": st.segment_index,
                                    "total_segments": st.total_segments,
                                    "violates_deadline_user": st.violates_deadline_user,
                                    "violates_deadline_external": st.violates_deadline_external,
                                }
                            )
            except Exception:
                pass

            data = serialize_rich_task(
                task,
                project_label=agg_task.project_context.project_name,
                queue_position=queue_map.get(task.id) if task.id else None,
                queue_length=incomplete_count,
                now=now,
            )
            data["upstream"] = upstream
            data["downstream"] = downstream
            data["scheduled_today"] = scheduled_today
            data["project_context"] = {
                "project_id": agg_task.project_context.project_id,
                "project_name": agg_task.project_context.project_name,
                "task_category": agg_task.project_context.task_category,
                "source": agg_task.project_context.source,
                "document_id": agg_task.project_context.document_id,
                "priority": agg_task.project_context.priority,
            }
            return {"ok": True, "task": data}

    def create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            title = (payload.get("title") or "").strip()
            duration = (payload.get("duration") or "").strip()
            if not title:
                return {"ok": False, "error": "validation_error", "message": "Title is required."}
            if not duration:
                return {"ok": False, "error": "validation_error", "message": "Duration is required (e.g. 1h, 30m)."}

            raw_task_category = payload.get("task_category")
            if raw_task_category is not None and not isinstance(raw_task_category, str):
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": "task_category must be a string or null.",
                }

            res = tools_write.add_task(
                duration=duration,
                title=title,
                source_token=payload.get("project") if "project" in payload else payload.get("source_token"),
                task_category=raw_task_category or None,
                tab=payload.get("tab") or None,
                description=payload.get("description") or None,
                external_deadline=payload.get("external_deadline") or None,
                user_deadline=payload.get("user_deadline") or None,
                mode=payload.get("mode") or None,
                track=payload.get("track") or None,
                ref=payload.get("ref") or None,
                depends=payload.get("depends") or None,
                delegation_mode=payload.get("delegation_mode") or None,
                orchestration_provider=payload.get("orchestration_provider") or None,
                orchestration_id=payload.get("orchestration_id") or None,
                assigned_agent=payload.get("assigned_agent") or None,
                pr_url=payload.get("pr_url") or None,
            )
            if res.get("ok"):
                self._record_task_modified(res.get("task_id"))
            return res

    def update_task(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            res = tools_write.update_task(
                task_id=task_id,
                source_token=payload.get("source_token") or None,
                title=payload.get("title"),
                duration=payload.get("duration"),
                description=payload.get("description"),
                external_deadline=payload.get("external_deadline"),
                user_deadline=payload.get("user_deadline"),
                mode=payload.get("mode"),
                track=payload.get("track"),
                ref=payload.get("ref"),
                depends=payload.get("depends"),
                delegation_mode=payload.get("delegation_mode"),
                orchestration_provider=payload.get("orchestration_provider"),
                orchestration_id=payload.get("orchestration_id"),
                assigned_agent=payload.get("assigned_agent"),
                pr_url=payload.get("pr_url"),
                metadata=payload.get("metadata"),
                metadata_remove=payload.get("metadata_remove"),
            )
            if res.get("ok"):
                self._record_task_modified(res.get("task_id") or task_id)
            return res

    def list_orchestration_providers(self) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            providers = [
                p.model_dump(mode="json")
                for p in config.get_orchestration_providers()
            ]
            return {
                "ok": True,
                "default_provider": config.orchestration.default_provider,
                "providers": providers,
            }

    def delete_task(self, task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            res = tools_write.delete_task(task_id=task_id, source_token=source_token)
            if res.get("ok"):
                self._forget_task_modified(task_id)
            return res

    def mark_done(
        self,
        task_id: str,
        source_token: Optional[str] = None,
        graph_store: Optional[Any] = None,
    ) -> dict[str, Any]:
        with self._lock:
            res = tools_write._mark_done_impl(
                task_id=task_id,
                source_token=source_token,
                graph_store=graph_store,
            )
            if res.get("ok"):
                self._record_task_modified(res.get("task_id") or task_id)
            return res

    def mark_undone(self, task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            res = tools_write.mark_undone(task_id=task_id, source_token=source_token)
            if res.get("ok"):
                self._record_task_modified(res.get("task_id") or task_id)
            return res

    def pause_task(
        self,
        task_id: str,
        source_token: Optional[str] = None,
        discard_session: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            res = tools_write.pause_task(
                task_id=task_id,
                source_token=source_token,
                discard_session=discard_session,
            )
            if res.get("ok"):
                self._record_task_modified(res.get("task_id") or task_id)
            return res

    def pause_all_tasks(self, discard_session: bool = False) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            if not _context.projects:
                return {"ok": True, "count": 0, "paused": [], "failed": [], "discarded": discard_session}
            _, _, pool, _ = self._aggregate_all()
            active = [t for t in pool if t.is_active and t.id]
            paused: list[str] = []
            failed: list[dict[str, str]] = []
            for task in active:
                res = tools_write.pause_task(task_id=task.id, discard_session=discard_session)
                if res.get("ok"):
                    paused.append(task.id)
                    self._record_task_modified(task.id)
                else:
                    failed.append({"task_id": task.id, "message": str(res.get("message") or res.get("error") or "pause failed")})
            return {
                "ok": True,
                "count": len(paused),
                "paused": paused,
                "failed": failed,
                "discarded": discard_session,
            }

    def resume_task(self, task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            res = tools_write.resume_task(task_id=task_id, source_token=source_token)
            if res.get("ok"):
                self._record_task_modified(res.get("task_id") or task_id)
            return res

    def list_projects(self) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            tz = ZoneInfo(config.scheduling.timezone)
            now = datetime.now(tz)
            self._ensure_loaded()

            aggregator = TaskAggregator()
            aggregated = aggregator.aggregate(_context.projects) if _context.projects else []
            by_project = aggregator.get_tasks_by_project(aggregated)
            synced_ids = {p.project_context.project_id for p in _context.projects}

            ranked = sorted(
                config.projects,
                key=lambda p: p.priority if p.priority is not None else float("inf"),
            )
            taxonomy = config.get_taxonomy()

            projects_out = []
            seen_names: set[str] = set()
            for p in ranked:
                seen_names.add(p.name)
                tasks = by_project.get(p.name, [])
                incomplete = [t for t in tasks if not t.completed]
                completed = [t for t in tasks if t.completed]
                overdue = [
                    t for t in incomplete if t.effective_deadline is not None and t.effective_deadline < now
                ]
                active = [t for t in incomplete if t.is_active]
                remaining_mins = sum(_duration_minutes(t.remaining_duration) for t in incomplete)
                projects_out.append(
                    {
                        "name": p.name,
                        "task_category": p.effective_category(taxonomy),
                        "priority": p.priority,
                        "synced": p.name in synced_ids,
                        "sources": [
                            {
                                "type": s.type,
                                "source_id": s.document_id if s.type == "google_docs" else s.file_path,
                            }
                            for s in p.sources
                        ],
                        "counts": {
                            "total": len(tasks),
                            "incomplete": len(incomplete),
                            "completed": len(completed),
                            "overdue": len(overdue),
                            "active": len(active),
                            "remaining_minutes": remaining_mins,
                        },
                    }
                )

            projects_by_name = {entry["name"]: entry for entry in projects_out}
            for source in config.effective_sources():
                if source.project_name in seen_names:
                    existing = projects_by_name.get(source.project_name)
                    if existing is not None:
                        existing_keys = {
                            (s.get("type"), s.get("source_id")) for s in existing["sources"]
                        }
                        if (source.type, source.source_id) not in existing_keys:
                            existing["sources"].append(
                                {
                                    "type": source.type,
                                    "source_id": source.source_id,
                                }
                            )
                    continue
                seen_names.add(source.project_name)
                tasks = by_project.get(source.project_name, [])
                incomplete = [t for t in tasks if not t.completed]
                completed = [t for t in tasks if t.completed]
                overdue = [
                    t for t in incomplete if t.effective_deadline is not None and t.effective_deadline < now
                ]
                active = [t for t in incomplete if t.is_active]
                remaining_mins = sum(_duration_minutes(t.remaining_duration) for t in incomplete)
                projects_out.append(
                    {
                        "name": source.project_name,
                        "task_category": source.task_category,
                        "priority": source.priority,
                        "synced": source.project_name in synced_ids,
                        "sources": [
                            {
                                "type": source.type,
                                "source_id": source.source_id,
                            }
                        ],
                        "counts": {
                            "total": len(tasks),
                            "incomplete": len(incomplete),
                            "completed": len(completed),
                            "overdue": len(overdue),
                            "active": len(active),
                            "remaining_minutes": remaining_mins,
                        },
                    }
                )

            return {
                "ok": True,
                "projects": projects_out,
                "sync_conflicts": _serialize_sync_conflicts(aggregator),
                "default_project_document_id": config.google_docs.default_project_document_id,
            }

    def create_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.demo_mode:
                return {
                    "ok": False,
                    "error": "demo_mode",
                    "message": "Project creation is disabled in demo mode. Run `chronix web` without --demo to create real Google Docs projects.",
                }

            name = payload.get("name")
            if not isinstance(name, str) or not name.strip():
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": "Project name is required.",
                }

            mode_raw = payload.get("mode")
            if mode_raw is not None:
                if not isinstance(mode_raw, str) or mode_raw not in ("tab", "new_doc"):
                    return {
                        "ok": False,
                        "error": "validation_error",
                        "message": "mode must be 'tab' or 'new_doc'.",
                    }
                new_doc = mode_raw == "new_doc"
                require_tab = mode_raw == "tab"
            else:
                new_doc = bool(payload.get("new_doc", False))
                require_tab = False

            document_id = payload.get("document_id")
            if document_id is not None and not isinstance(document_id, str):
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": "document_id must be a string.",
                }

            priority = payload.get("priority")
            if priority == "":
                priority = None
            elif priority is not None:
                if isinstance(priority, bool):
                    return {
                        "ok": False,
                        "error": "validation_error",
                        "message": "priority must be a positive integer.",
                    }
                if isinstance(priority, int):
                    pass
                elif isinstance(priority, str):
                    stripped_priority = priority.strip()
                    if not stripped_priority.isdigit():
                        return {
                            "ok": False,
                            "error": "validation_error",
                            "message": "priority must be a positive integer.",
                        }
                    priority = int(stripped_priority)
                else:
                    return {
                        "ok": False,
                        "error": "validation_error",
                        "message": "priority must be a positive integer.",
                    }

            from chronix.core.project_creation import ProjectCreationError, create_project

            try:
                google_client = _context.google_client if _context.google_client is not None else None
                result = create_project(
                    name,
                    new_doc=new_doc,
                    require_tab=require_tab,
                    document_id=document_id,
                    priority=priority,
                    google_client=google_client,
                    interactive_auth=False,
                )
            except ProjectCreationError as exc:
                return {
                    "ok": False,
                    "error": exc.error_code,
                    "message": str(exc),
                }

            _context.config = result.config
            return {
                "ok": True,
                "project": result.to_dict(),
            }

    def list_project_tabs(self, project_name: str) -> dict[str, Any]:
        with self._lock:
            return tools_read.tabs(project_name)

    def list_blocks(self) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            all_blocks = (
                config.scheduling.sleep_windows + config.scheduling.breaks + config.scheduling.meetings
            )
            blocks_out = [
                {
                    "key": cli_commands._block_config_key(b),
                    "name": b.label or b.kind.capitalize(),
                    "kind": b.kind,
                    "start_time": b.start_time.strftime("%H:%M"),
                    "end_time": b.end_time.strftime("%H:%M"),
                    "days": list(b.days),
                    "paused": cli_commands._block_config_key(b) in _context.disabled_blocks,
                }
                for b in all_blocks
            ]
            ad_hoc = [
                {
                    "label": m.label or "Meeting",
                    "start": m.start.isoformat(),
                    "end": m.end.isoformat(),
                    "source": m.source,
                }
                for m in _context.ad_hoc_meetings
            ]
            windows = [
                {
                    "start_time": w.start_time.strftime("%H:%M"),
                    "end_time": w.end_time.strftime("%H:%M"),
                }
                for w in config.scheduling.effective_work_windows()
            ]
            return {
                "ok": True,
                "timezone": config.scheduling.timezone,
                "work_windows": windows,
                "blocks": blocks_out,
                "ad_hoc_meetings": ad_hoc,
            }

    def pause_block(self, target: str) -> dict[str, Any]:
        with self._lock:
            return tools_write.pause_block(target)

    def resume_block(self, target: str) -> dict[str, Any]:
        with self._lock:
            return tools_write.resume_block(target)

    def list_conflicts(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            aggregator = TaskAggregator()
            if _context.projects:
                aggregator.aggregate(_context.projects)
            return {"ok": True, "conflicts": _serialize_sync_conflicts(aggregator)}

    def preview_deadlines(
        self,
        *,
        task_id: Optional[str] = None,
        project_token: Optional[str] = None,
        all_projects: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            return tools_read.deadlines_preview(
                task_id=task_id,
                project_token=project_token,
                all_projects=all_projects,
            )

    def apply_deadlines(
        self,
        *,
        task_id: Optional[str] = None,
        project_token: Optional[str] = None,
        all_projects: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            return tools_write.deadlines_apply(
                task_id=task_id,
                project_token=project_token,
                all_projects=all_projects,
            )

    def sync_calendar(
        self,
        *,
        time_override: Optional[str] = None,
        force: bool = False,
        split: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self.demo_mode:
                return {
                    "ok": False,
                    "error": "demo_mode",
                    "message": "Google Calendar sync is disabled in demo mode. Run `chronix web` without --demo to sync your real Google Calendar.",
                }
            self._ensure_loaded()
            try:
                primary, secondary, work_start, work_end, _ = _generate_today_schedules(time_override)
                from chronix.integrations.google_calendar import CalendarSyncService

                google_client = _context._ensure_google_client()
                if not google_client.authenticate(interactive=False):
                    return {
                        "ok": False,
                        "error": "auth_error",
                        "message": "Google authentication failed. Check credentials or authenticate via CLI first.",
                    }
                sync_service = CalendarSyncService(auth_strategy=google_client.auth_strategy)
                primary_result = sync_service.sync(
                    day_schedule=primary,
                    sync_start=work_start,
                    sync_end=work_end,
                    force=force,
                    track="primary",
                )
                secondary_result = None
                if split:
                    secondary_result = sync_service.sync(
                        day_schedule=secondary,
                        sync_start=work_start,
                        sync_end=work_end,
                        force=force,
                        track="secondary",
                    )
                def _serialize_cal_result(res):
                    return {
                        "created": getattr(res, "created_count", 0),
                        "updated": getattr(res, "updated_count", 0),
                        "deleted": getattr(res, "deleted_count", 0),
                        "conflicts": len(getattr(res, "conflicts", []) or []),
                    }

                errors: list[str] = []
                for track_name, res in (("primary", primary_result), ("secondary", secondary_result)):
                    if res is not None and not getattr(res, "success", True):
                        err_msg = getattr(res, "error_message", None)
                        if err_msg:
                            errors.append(f"{track_name}: {err_msg}")
                        elif getattr(res, "conflicts", None):
                            errors.append(f"{track_name}: {len(res.conflicts)} calendar conflict(s) detected")
                        else:
                            errors.append(f"{track_name}: calendar sync failed")

                if errors:
                    combined = "; ".join(errors)
                    lower = combined.lower()
                    is_auth = (
                        "interactive authorization" in lower
                        or "re-authenticate" in lower
                        or "invalid_grant" in lower
                        or "authentication" in lower
                    )
                    return {
                        "ok": False,
                        "error": "auth_error" if is_auth else "command_error",
                        "message": combined,
                        "primary": _serialize_cal_result(primary_result),
                        "secondary": _serialize_cal_result(secondary_result) if secondary_result is not None else None,
                    }

                return {
                    "ok": True,
                    "primary": _serialize_cal_result(primary_result),
                    "secondary": _serialize_cal_result(secondary_result) if secondary_result is not None else None,
                }
            except Exception as e:
                msg = str(e)
                if "interactive authorization" in msg.lower() or "re-authenticate" in msg.lower() or "invalid_grant" in msg.lower():
                    return {"ok": False, "error": "auth_error", "message": msg}
                return {"ok": False, "error": "command_error", "message": msg}

    # ── Google OAuth (in-dashboard) ─────────────────────────────────────

    def _get_oauth_strategy(self):
        from chronix.integrations.google_docs.auth import OAuthAuth, get_default_auth_strategy

        strategy = get_default_auth_strategy()
        if not isinstance(strategy, OAuthAuth):
            return None
        return strategy

    def get_google_auth_status(self) -> dict[str, Any]:
        with self._lock:
            if self.demo_mode:
                return {
                    "ok": True,
                    "authenticated": True,
                    "needs_reauth": False,
                    "credentials_configured": True,
                    "demo_mode": True,
                }
            try:
                strategy = self._get_oauth_strategy()
                if strategy is None:
                    return {
                        "ok": True,
                        "authenticated": True,
                        "needs_reauth": False,
                        "credentials_configured": True,
                        "strategy": "service_account",
                    }
                strategy.get_credentials(interactive=False)
                return {
                    "ok": True,
                    "authenticated": True,
                    "needs_reauth": False,
                    "credentials_configured": strategy.credentials_path.exists(),
                }
            except FileNotFoundError as e:
                return {
                    "ok": True,
                    "authenticated": False,
                    "needs_reauth": True,
                    "credentials_configured": False,
                    "message": str(e),
                }
            except Exception as e:
                return {
                    "ok": True,
                    "authenticated": False,
                    "needs_reauth": True,
                    "credentials_configured": True,
                    "message": str(e),
                }

    def start_google_auth(self) -> dict[str, Any]:
        import time

        with self._lock:
            if self.demo_mode:
                return {"ok": False, "error": "demo_mode", "message": "Google OAuth is disabled in demo mode."}
            try:
                strategy = self._get_oauth_strategy()
                if strategy is None:
                    return {
                        "ok": False,
                        "error": "validation_error",
                        "message": "Service-account authentication is configured; interactive OAuth is not needed.",
                    }
                now_ts = time.monotonic()
                # Prune pending sessions older than 15 minutes
                self._pending_oauth = {
                    k: v for k, v in self._pending_oauth.items() if now_ts - v[0] < 900
                }
                session = strategy.start_manual_oauth()
                self._pending_oauth[session["state"]] = (now_ts, session)
                return {
                    "ok": True,
                    "auth_url": session["auth_url"],
                    "state": session["state"],
                    "redirect_uri": session["redirect_uri"],
                }
            except FileNotFoundError as e:
                return {"ok": False, "error": "not_found", "message": str(e)}
            except Exception as e:
                return {"ok": False, "error": "auth_error", "message": str(e)}

    def complete_google_auth(self, state: str, callback_url: str) -> dict[str, Any]:
        with self._lock:
            if self.demo_mode:
                return {"ok": False, "error": "demo_mode", "message": "Google OAuth is disabled in demo mode."}
            if not state or not callback_url:
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": "Both state and callback_url are required.",
                }
            entry = self._pending_oauth.get(state)
            if entry is None:
                return {
                    "ok": False,
                    "error": "validation_error",
                    "message": "This sign-in session expired or is unknown. Generate a new Google sign-in link and try again.",
                }
            _, session = entry
            try:
                strategy = self._get_oauth_strategy()
                if strategy is None:
                    return {"ok": False, "error": "validation_error", "message": "OAuth is not configured."}
                strategy.complete_manual_oauth(session, callback_url)
                self._pending_oauth.pop(state, None)
                # Reset cached auth strategy on CLI context so immediate sync uses the fresh token
                if hasattr(_context, "auth_strategy"):
                    _context.auth_strategy = None
                return {"ok": True, "authenticated": True}
            except ValueError as e:
                return {"ok": False, "error": "validation_error", "message": str(e)}
            except Exception as e:
                return {"ok": False, "error": "auth_error", "message": str(e)}

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            config = self._config()
            path = ChronixConfig.get_default_path()
            raw_toml = path.read_text(encoding="utf-8") if path.exists() else ""
            return {
                "ok": True,
                "path": str(path),
                "exists": path.exists(),
                "demo_mode": self.demo_mode,
                "timezone": config.scheduling.timezone,
                "default_task_duration_minutes": config.scheduling.default_task_duration_minutes,
                "work_windows": [
                    {
                        "start_time": w.start_time.strftime("%H:%M"),
                        "end_time": w.end_time.strftime("%H:%M"),
                    }
                    for w in config.scheduling.effective_work_windows()
                ],
                "auth_method": config.google_docs.auth_method,
                "default_project_document_id": config.google_docs.default_project_document_id,
                "startup_commands": config.startup.commands,
                "raw_toml": raw_toml,
            }

    def reload_config(self) -> dict[str, Any]:
        with self._lock:
            path = ChronixConfig.get_default_path()
            if not path.exists():
                return {"ok": False, "error": "not_found", "message": f"Config file not found at {path}"}
            try:
                config = ChronixConfig.from_toml(path)
            except Exception as e:
                return {"ok": False, "error": "validation_error", "message": f"Invalid config: {e}"}
            _context.config = config
            for project in _context.projects:
                pc = config.find_project(project.project_context.project_id)
                if pc is not None:
                    project.project_context.priority = pc.priority
                    for task in project.tasks:
                        task.priority = None
            return {"ok": True, "path": str(path)}
