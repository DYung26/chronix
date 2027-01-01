"""Command implementations for the chronix CLI."""

from datetime import datetime, timezone, timedelta, date, time
from typing import Any, Optional
from pathlib import Path
import json
import os
import stat
import sys
from zoneinfo import ZoneInfo

from chronix.integrations.google_docs.client import GoogleDocsClient
from chronix.integrations.google_docs.parser import GoogleDocsParser
from chronix.core.todo import TodoDeriver, parse_document_meetings, EXCLUDED_TAB_TITLES
from chronix.core.aggregation import ProjectTodoList, TaskAggregator
from chronix.core.scheduler import SchedulingEngine, create_time_block
from chronix.core.models import Task, DaySchedule
from chronix.cli.formatting import (
    console,
    format_duration,
    print_sync_summary,
    print_schedule_header,
    print_timeline_segment,
    print_timeline_footer,
    print_dual_timeline,
    print_conflicts,
    print_task_details,
    print_task_position,
    print_document_overview,
    print_task_table,
    print_page_footer,
    print_projects_table,
    print_blocks_table,
    print_help_catalog,
    print_status_dashboard,
    print_web_banner,
    print_issues_table,
    print_issue_details,
    print_issue_stats,
    print_error,
    print_warning,
    print_success,
    print_info,
)


def parse_clock_time(value: str) -> time:
    """
    Parse HH:MM time format from string.
    
    Args:
        value: Time string in HH:MM 24-hour format
        
    Returns:
        time object
        
    Raises:
        ValueError: If format is invalid or values are out of range
    """
    if not isinstance(value, str):
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM in 24-hour format.")
    
    parts = value.split(':')
    if len(parts) != 2:
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM in 24-hour format.")
    
    # Enforce exactly 2 digits for both hour and minute
    if len(parts[0]) != 2 or len(parts[1]) != 2:
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM in 24-hour format.")
    
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM in 24-hour format.")
    
    if hour < 0 or hour > 23:
        raise ValueError(f"Invalid time '{value}'. Hour must be between 00 and 23.")
    
    if minute < 0 or minute > 59:
        raise ValueError(f"Invalid time '{value}'. Minute must be between 00 and 59.")
    
    return time(hour=hour, minute=minute)


def resolve_today_start_datetime(
    time_override: Optional[str],
    today_date: date,
    tz: ZoneInfo
) -> datetime:
    """
    Resolve the effective start datetime for today's schedule.
    
    Args:
        time_override: Optional HH:MM time string, or None for current time
        today_date: Today's date in the configured timezone
        tz: Timezone to use
        
    Returns:
        timezone-aware datetime for the schedule start point
        
    Raises:
        ValueError: If time_override format is invalid
    """
    if time_override is None:
        now = datetime.now(tz)
        return now
    
    parsed_time = parse_clock_time(time_override)
    return datetime.combine(today_date, parsed_time, tzinfo=tz)


def _generate_today_schedule(time_override: Optional[str] = None) -> tuple[DaySchedule, datetime, datetime, list]:
    """
    Generate today's schedule (shared logic for `today` and `calendar` commands).

    Returns:
        Tuple of (day_schedule, work_start, work_end, paused_blocks). paused_blocks
        are the recurring config blocks (sleep/break/meeting) that fall today but
        are paused for this session via `blocks pause` -- they no longer occupy
        any time (tasks may be scheduled through them), but are returned so the
        caller can still show them, greyed out, at their original time in the
        timeline for visibility.

    Raises:
        RuntimeError: If no projects loaded
        ValueError: If time override format is invalid
    """
    day_schedule, secondary_schedule, work_start, work_end, paused_blocks = _generate_today_schedules(time_override)
    return day_schedule, work_start, work_end, paused_blocks


def _generate_today_schedules(
    time_override: Optional[str] = None,
    now_override: datetime | None = None,
) -> tuple[DaySchedule, DaySchedule, datetime, datetime, list]:
    """
    Generate today's primary and secondary track schedules.

    The two tracks are scheduled independently: tasks are partitioned by
    resolve_track (see chronix.core.tracks) into a primary pool and a
    secondary pool, then each pool is run through its own SchedulingEngine
    pass over the *same* work window and blocked time (sleep, meetings,
    off-hours). Neither pass is aware of the other's placements -- a
    secondary-track task can and will be scheduled at a time that overlaps a
    primary-track task, since the whole point of the secondary track is
    "things you could plausibly run alongside whatever the primary track has
    you doing" (e.g. in a second terminal pane), not a second set of hands
    fighting the primary track for the same minutes.

    Returns:
        Tuple of (primary_schedule, secondary_schedule, work_start, work_end,
        paused_blocks). paused_blocks are the recurring config blocks
        (sleep/break/meeting) that fall today but are paused for this session
        via `blocks pause` -- they no longer occupy any time in either track,
        but are returned so the caller can still show them, greyed out, at
        their original time in the timeline for visibility.

    Raises:
        RuntimeError: If no projects loaded
        ValueError: If time override format is invalid
    """
    if not _context.projects:
        raise RuntimeError("No projects loaded. Run 'sync' first.")
    
    from chronix.config import ChronixConfig, config_to_time_blocks, get_work_window, get_work_windows
    from chronix.core.tracks import partition_by_track
    
    config = _context.config or ChronixConfig.load_or_default()
    tz = ZoneInfo(config.scheduling.timezone)
    
    # Validate time format early if provided
    if time_override is not None:
        try:
            parse_clock_time(time_override)
        except ValueError as e:
            raise ValueError(str(e))
    
    # Aggregate all tasks
    aggregator = TaskAggregator()
    aggregated_tasks = aggregator.aggregate(_context.projects)
    _warn_on_conflicts(aggregator)
    task_pool = aggregator.get_task_pool(aggregated_tasks)
    incomplete_tasks = [t for t in task_pool if not t.completed]
    primary_tasks, secondary_tasks = partition_by_track(incomplete_tasks)
    
    # Get today's date and time
    if now_override is not None and now_override.tzinfo is None:
        raise ValueError("now_override must be timezone-aware")
    now = now_override.astimezone(tz) if now_override is not None else datetime.now(tz)
    today = now.date()

    # Get all work windows from config
    all_windows = get_work_windows(config, today)
    work_start = all_windows[0][0]
    work_end = all_windows[-1][1]

    # Determine effective start time
    if time_override is not None:
        work_start = resolve_today_start_datetime(time_override, today, tz)
    else:
        if now > work_start:
            work_start = now

    # Limit work_end to end of day
    end_of_today = datetime.combine(
        today,
        datetime.max.time(),
        tzinfo=tz
    ).replace(hour=23, minute=59, second=59)

    if work_end > end_of_today:
        work_end = end_of_today

    # Get blocked time from config, honoring any session-level pauses. Blocks
    # that are paused this session are split off separately: they no longer
    # occupy any time, but are still returned so the caller can display them
    # (greyed out) at their original slot.
    all_today_config_blocks = config_to_time_blocks(config, today)
    blocked_time = [b for b in all_today_config_blocks if _is_block_active(b)]
    paused_blocks = [b for b in all_today_config_blocks if not _is_block_active(b)]

    # Add gap blocks between work windows so the scheduler skips non-work periods
    for i in range(len(all_windows) - 1):
        gap_start = all_windows[i][1]
        gap_end = all_windows[i + 1][0]
        if gap_start < gap_end:
            from chronix.core.models import TimeBlock
            blocked_time.append(TimeBlock(start=gap_start, end=gap_end, kind="blocked", label="off hours"))

    # Add ad-hoc meetings as blocked time
    for meeting in _context.ad_hoc_meetings:
        if meeting.start.date() == today:
            blocked_time.append(meeting.to_time_block())
    
    # Schedule tasks -- both tracks share the exact same blocked time and
    # work window, and are scheduled with two independent engine runs.
    filtered_blocked = [
        block for block in blocked_time
        if block.start < work_end and block.end > work_start
    ]
    
    scheduler = SchedulingEngine()

    def _run_and_filter_to_today(tasks: list[Task]) -> DaySchedule:
        result = scheduler.schedule_tasks(
            tasks=tasks,
            start_time=work_start,
            blocked_time=filtered_blocked
        )
        today_scheduled_tasks = [
            st for st in result.scheduled_tasks
            if st.start.date() == today
        ]
        return DaySchedule(
            date=result.date,
            scheduled_tasks=today_scheduled_tasks,
            blocked_time=result.blocked_time,
            conflicts=result.conflicts,
        )

    primary_schedule = _run_and_filter_to_today(primary_tasks)
    secondary_schedule = _run_and_filter_to_today(secondary_tasks)

    # Only surface paused blocks that actually overlap the displayed window,
    # same as the filtering already applied to real blocked time above.
    paused_blocks = [
        b for b in paused_blocks
        if b.start < work_end and b.end > work_start
    ]

    return primary_schedule, secondary_schedule, work_start, work_end, paused_blocks


class ChronixContext:
    """Shared context for chronix commands."""

    def __init__(self):
        self.projects: list[ProjectTodoList] = []
        self.ad_hoc_meetings: list = []
        self.last_sync: Optional[datetime] = None
        self.google_client: Optional[GoogleDocsClient] = None
        self.config: Optional['ChronixConfig'] = None
        # Recurring config blocks (sleep/break/meeting) the user has paused
        # for this session only, keyed by their lowercased label (or kind if
        # unlabeled). Never written back to config.toml.
        self.disabled_blocks: set[str] = set()

    def _ensure_google_client(self) -> GoogleDocsClient:
        """Lazy initialize Google Docs client."""
        if self.google_client is None:
            self.google_client = GoogleDocsClient()
        return self.google_client


# Global context instance
_context = ChronixContext()


def _block_config_key(block_config) -> str:
    """Canonical session-pause key for a configured recurring time block."""
    return (block_config.label or block_config.kind).strip().lower()


def _is_block_active(time_block) -> bool:
    """Whether a domain TimeBlock built from config should still apply this session."""
    key = (time_block.label or time_block.kind).strip().lower()
    return key not in _context.disabled_blocks


def _resolve_project_token(token: str, config: 'ChronixConfig') -> Optional[str]:
    """
    Resolve a token (project name, non_dir project, or no_project alias) to the project's canonical name.
    """
    project = config.find_project(token)
    if project is not None:
        return project.name
    if hasattr(config, "resolve_project_name"):
        return config.resolve_project_name(token)
    return None


def _configured_tz(config: 'ChronixConfig') -> ZoneInfo:
    """The app's configured scheduling timezone, used to read/write naive
    metadata datetimes in Google Docs as-is (see chronix.core.metadata)."""
    return ZoneInfo(config.scheduling.timezone)


def _warn_on_conflicts(aggregator: TaskAggregator) -> None:
    """Print a warning if the most recent aggregate() call found sync conflicts.

    A conflict is a task id that appeared from two or more sources with
    disagreeing content (see chronix.core.aggregation._tasks_conflict).
    Conflicted tasks are excluded from get_task_pool's scheduling output
    entirely rather than picked between arbitrarily or double-scheduled, so
    every scheduling command must call this after aggregate() to make that
    exclusion visible -- otherwise a real task would simply, silently stop
    appearing in `today`/`schedule` with no indication why.
    """
    conflicts = aggregator.get_conflicts()
    if not conflicts:
        return
    count = len(conflicts)
    task_word = "task" if count == 1 else "tasks"
    ids = ", ".join(c.task_id for c in conflicts)
    print_warning(
        f"{count} {task_word} disagree across sources and were excluded from scheduling: {ids}"
    )
    console.print("[dim]Run 'conflicts' to see and resolve them.[/dim]")


def sync_command(args: list[str]) -> int:
    """
    Sync command: Fetch and parse configured projects (each may have a Google Docs
    source, a local file source, or both).

    Usage: sync [project ...]

    With no argument: syncs every configured project (continues on
    project-level failures). With one or more project name tokens: syncs
    only those projects (all must be configured). A project with two
    sources has both fetched together, so aggregation can merge/dedupe them
    correctly (see chronix.core.aggregation.TaskAggregator.aggregate).
    """
    try:
        tokens = args if args else None

        console.print("[dim]Starting sync...[/dim]")

        # Load configuration (global failure)
        from chronix.config import ChronixConfig

        try:
            config = ChronixConfig.load_or_default()
        except Exception as e:
            print_error(f"Failed to load configuration: {e}")
            console.print("Run [cyan]chronix config init[/cyan] to create a default configuration.")
            return 1

        # If specific tokens were requested, resolve and validate all before fetching any
        if tokens:
            unknown = [t for t in tokens if _resolve_project_token(t, config) is None]
            if unknown:
                for token in unknown:
                    print_error(f"Unknown project '{token}'")
                console.print("Configured projects:")
                for project in config.projects:
                    console.print(f"  [cyan]{project.label()}[/cyan]")
                return 1
            # Resolve tokens to canonical project names (deduplicated, preserving order)
            seen: set[str] = set()
            project_names: list[str] = []
            for t in tokens:
                resolved = _resolve_project_token(t, config)
                assert resolved is not None
                if resolved not in seen:
                    seen.add(resolved)
                    project_names.append(resolved)
            sources_to_sync = []
            for name in project_names:
                proj_sources = config.sources_for_project(name)
                for src in proj_sources:
                    config.ensure_source_file(src)
                sources_to_sync.extend(proj_sources)
        else:
            sources_to_sync = config.effective_sources()
            if not config.projects and not sources_to_sync:
                print_warning("No projects configured in your config file.")
                console.print(f"Edit [cyan]{ChronixConfig.get_default_path()}[/cyan] and add projects to sync.")
                return 1
            seen_names: set[str] = set()
            project_names = []
            for src in sources_to_sync:
                if src.project_name not in seen_names:
                    seen_names.add(src.project_name)
                    project_names.append(src.project_name)

        # Authenticate the Google Docs client only if at least one Docs source
        # is actually in scope -- local-files-only syncs need no auth step.
        needs_google_auth = any(s.type == "google_docs" for s in sources_to_sync)
        if needs_google_auth:
            client = _context._ensure_google_client()
            console.print("[dim]Authenticating with Google Docs...[/dim]")
            try:
                if not client.authenticate():
                    print_error("Authentication failed. Please check your credentials.")
                    console.print("[dim]Hint: Ensure OAuth credentials are properly configured.[/dim]")
                    return 1
            except Exception as auth_error:
                print_error(f"Authentication error: {auth_error}")
                return 1
            console.print("[dim]✓ Authenticated successfully[/dim]")

        # Sync each source with retry logic
        from chronix.cli.sync_helpers import _sync_single_source_with_retries
        from chronix.integrations.factory import get_client

        tz = _configured_tz(config)
        projects = []
        all_meetings = []
        results = []
        doc_cache: dict[str, Any] = {}

        for source in sources_to_sync:
            source_client = _context._ensure_google_client() if source.type == "google_docs" else get_client(source)
            result, project, meetings = _sync_single_source_with_retries(
                source, source_client, tz=tz, doc_cache=doc_cache
            )
            results.append(result)

            if result.outcome.value == "success":
                projects.append(project)
                all_meetings.extend(meetings)

        # Update context: merge or replace, keyed by project_id (a project's
        # two sources both carry the same project_id, so replacing "this
        # project's entries" removes both old ProjectTodoLists together
        # rather than leaving a stale one from the other source behind).
        if tokens:
            # Partial sync: merge into existing context
            if _context.projects:
                synced_project_ids = {p.project_context.project_id for p in projects}
                updated_projects = [
                    p for p in _context.projects
                    if p.project_context.project_id not in synced_project_ids
                ]
                updated_projects.extend(projects)
                _context.projects = updated_projects
                _context.ad_hoc_meetings.extend(all_meetings)
            else:
                _context.projects = projects
                _context.ad_hoc_meetings = all_meetings
                print_warning("Synced specific projects with no prior context.")
                console.print("[dim]For complete task aggregation across all projects, run:[/dim]")
                console.print("[cyan]  chronix sync[/cyan]")
        else:
            # Full sync: replace context entirely
            _context.projects = projects
            _context.ad_hoc_meetings = all_meetings

        _context.last_sync = datetime.now(timezone.utc)
        _context.config = config

        # Summary
        total_tasks = sum(len(p.tasks) for p in projects)
        incomplete_tasks = sum(
            len([t for t in p.tasks if not t.completed]) 
            for p in projects
        )
        completed_tasks = sum(
            len([t for t in p.tasks if t.completed]) 
            for p in projects
        )

        print_sync_summary(
            num_projects=len(project_names),
            total_tasks=total_tasks,
            incomplete_tasks=incomplete_tasks,
            completed_tasks=completed_tasks,
            sync_results=results
        )

        return 0

    except Exception as e:
        print_error(f"Sync failed: {e}")
        return 1


def today_command(args: list[str]) -> int:
    """
    Today command: Display today's scheduled tasks.

    Usage: today [HH:MM] [--split]
    
    Optional HH:MM argument specifies the start time for scheduling today.
    If not provided, uses current time. Times are in 24-hour format.

    --split shows the primary and secondary (parallel) tracks side by side
    instead of only the primary track. Falls back to a stacked rendering
    automatically on narrow terminals.
    """
    try:
        split = "--split" in args
        args = [a for a in args if a != "--split"]

        # Validate arguments
        if len(args) > 1:
            print_error(f"today command takes at most 1 argument, got {len(args)}")
            return 1
        
        time_override = args[0] if args else None
        
        console.print("[dim]Generating today's schedule...[/dim]")
        
        if split:
            primary_schedule, secondary_schedule, work_start, work_end, paused_blocks = _generate_today_schedules(time_override)

            print_schedule_header(primary_schedule.date, work_start, work_end, str(work_start.tzinfo))
            print_dual_timeline(primary_schedule, secondary_schedule, work_start, work_end, paused_blocks=paused_blocks)

            all_conflicts = primary_schedule.conflicts + secondary_schedule.conflicts
            if all_conflicts:
                print_conflicts(all_conflicts)

            total_duration = sum(
                (st.end - st.start for st in primary_schedule.scheduled_tasks + secondary_schedule.scheduled_tasks),
                timedelta()
            )
            blocked_dur = sum((b.end - b.start for b in primary_schedule.blocked_time), timedelta())
            avail_dur = max(timedelta(), (work_end - work_start) - blocked_dur)
            print_timeline_footer(
                total_duration=total_duration,
                num_scheduled=len(primary_schedule.scheduled_tasks) + len(secondary_schedule.scheduled_tasks),
                num_conflicts=len(all_conflicts),
                available_duration=avail_dur,
            )
            return 0

        day_schedule, work_start, work_end, paused_blocks = _generate_today_schedule(time_override)
        
        # Display schedule
        print_schedule_header(day_schedule.date, work_start, work_end, str(work_start.tzinfo))
        
        _display_continuous_timeline(day_schedule, work_start, work_end, paused_blocks=paused_blocks)
        
        # Show conflicts
        if day_schedule.conflicts:
            print_conflicts(day_schedule.conflicts)
        
        # Summary
        total_duration = sum(
            (st.end - st.start for st in day_schedule.scheduled_tasks),
            timedelta()
        )
        blocked_dur = sum((b.end - b.start for b in day_schedule.blocked_time), timedelta())
        avail_dur = max(timedelta(), (work_end - work_start) - blocked_dur)
        
        print_timeline_footer(
            total_duration=total_duration,
            num_scheduled=len(day_schedule.scheduled_tasks),
            num_conflicts=len(day_schedule.conflicts),
            available_duration=avail_dur,
        )
        
        return 0
    
    except (RuntimeError, ValueError) as e:
        print_error(f"Failed to generate schedule: {str(e)}")
        return 1
    except Exception as e:
        print_error(f"Failed to generate schedule: {e}")
        import traceback
        traceback.print_exc()
        return 1
def calendar_command(args: list[str]) -> int:
    """
    Calendar command: Sync today's schedule to Google Calendar.

    Usage: calendar [HH:MM] [--force] [--split]
    
    Optional HH:MM argument specifies the start time for scheduling today.
    --force flag allows overwriting conflicting non-Chronix calendar events.

    Without --split, only the primary track is synced and displayed (same
    as today's plain `today`). With --split, the secondary track is synced
    too -- as a distinctly colored (yellow/Banana) set of events, since they
    can legitimately overlap primary-track events in time -- and both
    tracks are displayed side by side afterward (same as `today --split`).
    """
    try:
        # Parse arguments
        time_override = None
        force = False
        split = False
        
        for arg in args:
            if arg == '--force':
                force = True
            elif arg == '--split':
                split = True
            elif arg.startswith('--'):
                print_error(f"Unknown flag: {arg}")
                return 1
            else:
                if time_override is not None:
                    print_error(f"calendar command takes at most 1 time argument")
                    return 1
                time_override = arg
        
        console.print("[dim]Generating and syncing today's schedule to Google Calendar...[/dim]")
        
        primary_schedule, secondary_schedule, work_start, work_end, paused_blocks = _generate_today_schedules(time_override)
        
        # Sync to Google Calendar -- primary track only unless --split was
        # given, in which case the secondary track is synced too (as
        # distinctly colored events -- see CalendarSyncService.sync's
        # `track` parameter). Each track is synced independently, so a
        # secondary-track task placed at the same time as a primary-track
        # one is not treated as a conflict with itself; reconciliation of
        # existing Chronix events is also scoped per track, so syncing one
        # track never touches or deletes the other's already-synced events.
        from chronix.integrations.google_calendar import CalendarSyncService
        google_client = _context._ensure_google_client()
        if not google_client.authenticate():
            print_error("Google authentication failed. Please check your credentials.")
            return 1
        sync_service = CalendarSyncService(auth_strategy=google_client.auth_strategy)
        
        primary_result = sync_service.sync(
            day_schedule=primary_schedule,
            sync_start=work_start,
            sync_end=work_end,
            force=force,
            track="primary",
        )

        if not primary_result.success:
            if primary_result.conflicts:
                print_error("Calendar sync failed due to conflicting events:")
                for conflict in primary_result.conflicts:
                    print_error(f"  - {conflict.calendar_event_title} ({conflict.calendar_event_start} - {conflict.calendar_event_end})")
                    print_error(f"    conflicts with {conflict.chronix_task_title}")
                print_info("Rerun with --force to overwrite, or resolve conflicts manually.")
            else:
                print_error(f"Calendar sync failed: {primary_result.error_message}")
            return 1

        secondary_result = None
        if split:
            secondary_result = sync_service.sync(
                day_schedule=secondary_schedule,
                sync_start=work_start,
                sync_end=work_end,
                force=force,
                track="secondary",
            )

            if not secondary_result.success:
                if secondary_result.conflicts:
                    print_error("Calendar sync failed due to conflicting events (secondary track):")
                    for conflict in secondary_result.conflicts:
                        print_error(f"  - {conflict.calendar_event_title} ({conflict.calendar_event_start} - {conflict.calendar_event_end})")
                        print_error(f"    conflicts with {conflict.chronix_task_title}")
                    print_info("Rerun with --force to overwrite, or resolve conflicts manually.")
                else:
                    print_error(f"Calendar sync failed (secondary track): {secondary_result.error_message}")
                return 1
        
        # Print sync summary (combined across both tracks if --split was used)
        created = primary_result.created_count + (secondary_result.created_count if secondary_result else 0)
        updated = primary_result.updated_count + (secondary_result.updated_count if secondary_result else 0)
        deleted = primary_result.deleted_count + (secondary_result.deleted_count if secondary_result else 0)
        shortened = primary_result.shortened_count + (secondary_result.shortened_count if secondary_result else 0)

        print_success(f"Calendar sync completed:")
        print_info(f"  Created: {created} events")
        print_info(f"  Updated: {updated} events")
        print_info(f"  Deleted: {deleted} events")
        print_info(f"  Shortened: {shortened} events")
        print()
        
        # Display schedule -- mirrors `today`/`today --split` exactly, using
        # whatever was actually synced above (secondary_schedule only
        # matters here when --split triggered its sync).
        print_schedule_header(primary_schedule.date, work_start, work_end, str(work_start.tzinfo))

        if split:
            all_conflicts = primary_schedule.conflicts + secondary_schedule.conflicts
            print_dual_timeline(primary_schedule, secondary_schedule, work_start, work_end, paused_blocks=paused_blocks)

            if all_conflicts:
                print_conflicts(all_conflicts)

            total_duration = sum(
                (st.end - st.start for st in primary_schedule.scheduled_tasks + secondary_schedule.scheduled_tasks),
                timedelta()
            )
            print_timeline_footer(
                total_duration=total_duration,
                num_scheduled=len(primary_schedule.scheduled_tasks) + len(secondary_schedule.scheduled_tasks),
                num_conflicts=len(all_conflicts)
            )
            return 0

        _display_continuous_timeline(primary_schedule, work_start, work_end, paused_blocks=paused_blocks)
        
        # Show conflicts
        if primary_schedule.conflicts:
            print_conflicts(primary_schedule.conflicts)
        
        # Summary
        total_duration = sum(
            (st.end - st.start for st in primary_schedule.scheduled_tasks),
            timedelta()
        )
        
        print_timeline_footer(
            total_duration=total_duration,
            num_scheduled=len(primary_schedule.scheduled_tasks),
            num_conflicts=len(primary_schedule.conflicts)
        )
        
        return 0
    
    except (RuntimeError, ValueError) as e:
        print_error(f"Failed to sync calendar: {str(e)}")
        return 1
    except Exception as e:
        print_error(f"Failed to sync calendar: {e}")
        import traceback
        traceback.print_exc()
        return 1


def _parse_day_range(token: str) -> Optional[tuple[int, int]]:
    """Parse a '<start>-<end>' token into 1-indexed, inclusive day offsets.

    Returns None if the token has no hyphen (i.e. isn't a range at all).
    Raises ValueError if it has a hyphen but is otherwise malformed.
    """
    if "-" not in token:
        return None
    parts = token.split("-")
    if len(parts) != 2:
        raise ValueError(f"Invalid day range '{token}'. Use format: <start>-<end>, e.g. 3-5")
    try:
        start_day, end_day = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError(f"Invalid day range '{token}'. Use format: <start>-<end>, e.g. 3-5")
    if start_day < 1 or end_day < 1:
        raise ValueError("Day range values must be positive")
    if start_day > end_day:
        raise ValueError(f"Invalid day range '{token}': start day must not exceed end day")
    return start_day, end_day


def schedule_command(args: list[str]) -> int:
    """
    Schedule command: Display schedule for multiple days.

    Usage: schedule [days] [--split]
           schedule <start>-<end>
           schedule from <day> [to <count>]

    schedule [days]: schedules all tasks from today; days limits how many
    days are shown (unlimited if omitted).

    schedule <start>-<end>: runs the same continuous simulation as
    `schedule <end>`, since later days depend on what real depletion
    happened on earlier days, but only displays days <start>..<end>
    (1-indexed, today is day 1), renumbering the task list for that range.

    schedule from <day> [to <count>]: forecasts what the schedule would
    look like if day <day> were the starting point, using the full current
    backlog as-is rather than simulating depletion of the days before it.
    <count>, if given, limits how many forecasted days are shown.

    --split shows the primary and secondary (parallel) tracks side by side
    for each day instead of only the primary track. Only supported with the
    plain `schedule [days]` form; combine with a day range or forecast by
    running `today --split` for a single day instead.
    """
    usage = "Usage: schedule [days] [--split] | schedule <start>-<end> | schedule from <day> [to <count>]"

    try:
        if not _context.projects:
            print_warning("No projects loaded. Run 'sync' first.")
            return 1

        split = "--split" in args
        args = [a for a in args if a != "--split"]

        num_days: int | None = None
        range_start: Optional[int] = None
        range_end: Optional[int] = None
        forecast_day: Optional[int] = None
        forecast_count: Optional[int] = None

        if args and args[0] == "from":
            if split:
                print_error("--split is not supported with 'schedule from'. Use 'today --split' for a single day.")
                return 1
            if len(args) not in (2, 4):
                print_error(usage)
                return 1
            try:
                forecast_day = int(args[1])
            except ValueError:
                print_error(f"Invalid day: '{args[1]}'")
                return 1
            if forecast_day < 1:
                print_error("Day must be positive")
                return 1
            if len(args) == 4:
                if args[2] != "to":
                    print_error(usage)
                    return 1
                try:
                    forecast_count = int(args[3])
                except ValueError:
                    print_error(f"Invalid day count: '{args[3]}'")
                    return 1
                if forecast_count < 1:
                    print_error("Day count must be positive")
                    return 1
        elif args:
            if len(args) > 1:
                print_error(usage)
                return 1
            try:
                day_range = _parse_day_range(args[0])
            except ValueError as e:
                print_error(str(e))
                return 1
            if day_range is not None:
                if split:
                    print_error("--split is not supported with a day range. Use 'today --split' for a single day.")
                    return 1
                range_start, range_end = day_range
                num_days = range_end
            else:
                try:
                    num_days = int(args[0])
                except ValueError:
                    print_error(f"Invalid number of days: {args[0]}")
                    return 1
                if num_days < 1:
                    print_error("Number of days must be positive")
                    return 1

        if forecast_day is not None:
            console.print(f"[dim]Generating forecast from day {forecast_day}...[/dim]")
        elif num_days is None:
            console.print(f"[dim]Generating unlimited schedule...[/dim]")
        else:
            console.print(f"[dim]Generating {num_days}-day schedule...[/dim]")

        # Load configuration
        from chronix.config import ChronixConfig, config_to_time_blocks, get_work_window, get_work_windows
        from zoneinfo import ZoneInfo

        config = _context.config or ChronixConfig.load_or_default()
        tz = ZoneInfo(config.scheduling.timezone)

        # Aggregate all tasks
        aggregator = TaskAggregator()
        aggregated_tasks = aggregator.aggregate(_context.projects)
        _warn_on_conflicts(aggregator)
        task_pool = aggregator.get_task_pool(aggregated_tasks)

        # Filter incomplete tasks only
        incomplete_tasks = [t for t in task_pool if not t.completed]

        if split:
            from chronix.core.tracks import partition_by_track
            primary_tasks, secondary_tasks = partition_by_track(incomplete_tasks)

        # Get current time
        now = datetime.now(tz)

        if forecast_day is not None:
            # Forecast mode ignores depletion on days before forecast_day:
            # start the simulation directly at that day's work window using
            # the full current backlog, rather than running days 1..N-1 first.
            forecast_date = now.date() + timedelta(days=forecast_day - 1)
            forecast_work_start, _ = get_work_window(config, forecast_date)
            if forecast_day == 1 and now > forecast_work_start:
                start_time = now
            else:
                start_time = forecast_work_start
            continuous_num_days = forecast_count
        else:
            # Adjust start time if we're past work start today
            first_day_start, _ = get_work_window(config, now.date())
            start_time = max(now, first_day_start)
            continuous_num_days = num_days

        # Schedule continuously across all days
        scheduler = SchedulingEngine()
        
        def get_daily_blocked_time(day_date: date) -> list:
            """Get blocked time for a specific day."""
            blocked = [
                b for b in config_to_time_blocks(config, day_date)
                if _is_block_active(b)
            ]
            # Add gap blocks between work windows
            day_windows = get_work_windows(config, day_date)
            for i in range(len(day_windows) - 1):
                gap_start = day_windows[i][1]
                gap_end = day_windows[i + 1][0]
                if gap_start < gap_end:
                    from chronix.core.models import TimeBlock
                    blocked.append(TimeBlock(start=gap_start, end=gap_end, kind="blocked", label="off hours"))
            # Add ad-hoc meetings for this day
            for meeting in _context.ad_hoc_meetings:
                if meeting.start.date() == day_date:
                    blocked.append(meeting.to_time_block())
            return blocked

        def get_daily_paused_blocks(day_date: date) -> list:
            """Get this session's paused recurring blocks for a specific day, for display only."""
            return [
                b for b in config_to_time_blocks(config, day_date)
                if not _is_block_active(b)
            ]

        if split:
            primary_schedules_by_day = scheduler.schedule_continuous(
                tasks=primary_tasks,
                start_time=start_time,
                num_days=continuous_num_days,
                daily_blocked_time_fn=get_daily_blocked_time
            )
            secondary_schedules_by_day = scheduler.schedule_continuous(
                tasks=secondary_tasks,
                start_time=start_time,
                num_days=continuous_num_days,
                daily_blocked_time_fn=get_daily_blocked_time
            )

            all_conflicts = []
            first_displayed = True
            all_days = sorted(set(primary_schedules_by_day.keys()) | set(secondary_schedules_by_day.keys()))
            for day_offset, day_date in enumerate(all_days):
                if num_days is not None and day_offset >= num_days:
                    break

                work_start, work_end = get_work_window(config, day_date)
                if day_offset == 0 and now > work_start:
                    work_start = now

                if not first_displayed:
                    console.print("\n" + "─" * 60 + "\n")
                first_displayed = False

                day_paused_blocks = [
                    b for b in get_daily_paused_blocks(day_date)
                    if b.start < work_end and b.end > work_start
                ]

                from chronix.core.models import DaySchedule as _DaySchedule
                primary_day = primary_schedules_by_day.get(day_date) or _DaySchedule(date=day_date, scheduled_tasks=[], blocked_time=[], conflicts=[])
                secondary_day = secondary_schedules_by_day.get(day_date) or _DaySchedule(date=day_date, scheduled_tasks=[], blocked_time=[], conflicts=[])

                print_schedule_header(day_date, work_start, work_end, config.scheduling.timezone)
                print_dual_timeline(primary_day, secondary_day, work_start, work_end, paused_blocks=day_paused_blocks)

                if primary_day.conflicts:
                    all_conflicts.extend(primary_day.conflicts)
                if secondary_day.conflicts:
                    all_conflicts.extend(secondary_day.conflicts)

            if all_conflicts:
                console.print("\n" + "─" * 60 + "\n")
                print_conflicts(all_conflicts)

            return 0

        schedules_by_day = scheduler.schedule_continuous(
            tasks=incomplete_tasks,
            start_time=start_time,
            num_days=continuous_num_days,
            daily_blocked_time_fn=get_daily_blocked_time
        )
        
        # Display each day's schedule with continuous task numbering
        all_conflicts = []
        task_counter = 1  # Global task counter across displayed days (starts at 1)
        first_displayed = True
        for day_offset, day_date in enumerate(sorted(schedules_by_day.keys())):
            day_number = day_offset + 1  # 1-indexed offset from the simulation's start

            if forecast_day is not None:
                if forecast_count is not None and day_offset >= forecast_count:
                    break
            else:
                if num_days is not None and day_offset >= num_days:
                    break
                if range_start is not None and day_number < range_start:
                    continue
            
            if day_date not in schedules_by_day:
                continue
            
            day_schedule = schedules_by_day[day_date]
            
            # Get work window for display
            work_start, work_end = get_work_window(config, day_date)
            if day_offset == 0 and now > work_start:
                work_start = now
            
            # Display separator between days
            if not first_displayed:
                console.print("\n" + "─" * 60 + "\n")
            first_displayed = False
            
            day_paused_blocks = [
                b for b in get_daily_paused_blocks(day_date)
                if b.start < work_end and b.end > work_start
            ]

            print_schedule_header(day_schedule.date, work_start, work_end, config.scheduling.timezone)
            task_counter = _display_continuous_timeline(
                day_schedule, work_start, work_end,
                start_index=task_counter, paused_blocks=day_paused_blocks
            )
            
            # Collect conflicts
            if day_schedule.conflicts:
                all_conflicts.extend(day_schedule.conflicts)
        
        # Show all conflicts at the end
        if all_conflicts:
            console.print("\n" + "─" * 60 + "\n")
            print_conflicts(all_conflicts)
        
        return 0
    
    except Exception as e:
        print_error(f"Failed to generate multi-day schedule: {e}")
        import traceback
        traceback.print_exc()
        return 1


def explain_command(args: list[str]) -> int:
    """
    Explain command: Show details about a specific task.
    
    Usage: explain <task_id>
    """
    try:
        if not args:
            print_warning("Usage: explain <task_id>")
            return 1

        task_id = args[0]

        if not _context.projects:
            print_warning("No projects loaded. Run 'sync' first.")
            return 1
        
        # Find the task
        aggregator = TaskAggregator()
        aggregated_tasks = aggregator.aggregate(_context.projects)
        
        task = None
        project_context = None

        for agg_task in aggregated_tasks:
            if agg_task.task.id == task_id:
                task = agg_task.task
                project_context = agg_task.project_context
                break
        
        if not task:
            print_error(f"Task with ID '{task_id}' not found.")
            return 1
        
        # Display task details
        print_task_details(task, project_context)
        
        # Explain scheduling position
        task_pool = aggregator.get_task_pool(aggregated_tasks)
        incomplete_tasks = [t for t in task_pool if not t.completed]
        
        try:
            position = incomplete_tasks.index(task) + 1
            print_task_position(task, position, len(incomplete_tasks))
        
        except ValueError:
            console.print("[dim]Task is completed or not in the active queue[/dim]")
            console.print()
        
        return 0
    
    except Exception as e:
        print_error(f"Failed to explain task: {e}")
        return 1


def conflicts_command(args: list[str]) -> int:
    """
    Conflicts command: Show tasks that disagree across sources.

    Usage: conflicts

    A conflict happens when the same task id appears from two or more
    configured sources (e.g. a Google Docs document and a local file) with
    different content -- title, duration, deadline, completion state, etc.
    Conflicted tasks are excluded from `today`/`schedule` until resolved:
    edit or delete one of the versions shown here (with --source <name>
    to target a specific source), then re-run `sync`.
    """
    if args:
        print_error("conflicts command takes no arguments")
        return 1

    if not _context.projects:
        print_warning("No projects loaded. Run 'sync' first.")
        return 1

    aggregator = TaskAggregator()
    aggregator.aggregate(_context.projects)
    conflicts = aggregator.get_conflicts()

    if not conflicts:
        print_success("No sync conflicts.")
        return 0

    console.print()
    console.print(f"[bold]{len(conflicts)} task(s) disagree across sources:[/bold]")
    console.print()

    for conflict in conflicts:
        console.print(f"[yellow]Task id: {conflict.task_id}[/yellow]")
        for version in conflict.versions:
            label = version.project_context.document_label()
            console.print(f"  [cyan]{label}[/cyan] ({version.project_context.source})")
            console.print(f"    title:      {version.task.title}")
            console.print(f"    duration:   {format_duration(version.task.estimated_duration)}")
            console.print(f"    completed:  {version.task.completed}")
            if version.task.deadline_external:
                console.print(f"    ext. deadline: {version.task.deadline_external}")
            if version.task.deadline_user:
                console.print(f"    user deadline: {version.task.deadline_user}")
        console.print()

    console.print("[dim]Resolve by editing or deleting one version (--source <name> selects the source), then run 'sync'.[/dim]")
    console.print()
    return 0


def projects_command(args: list[str]) -> int:
    """
    Projects command: List all configured projects and their source(s).

    Usage: projects
    """
    if args:
        print_error("projects command takes no arguments")
        return 1

    try:
        from chronix.config import ChronixConfig

        config = ChronixConfig.load_or_default()

        effective_sources = config.effective_sources()
        if not config.projects and not effective_sources:
            print_warning("No projects configured in your config file.")
            console.print(f"Edit [cyan]{ChronixConfig.get_default_path()}[/cyan] and add projects.")
            return 0

        ranked = sorted(
            config.projects,
            key=lambda p: p.priority if p.priority is not None else float("inf")
        )
        taxonomy = config.get_taxonomy()

        synced_project_ids = {p.project_context.project_id for p in _context.projects}
        aggregator = TaskAggregator()
        aggregated = aggregator.aggregate(_context.projects) if _context.projects else []
        by_project = aggregator.get_tasks_by_project(aggregated)

        rows = []
        seen_names: set[str] = set()
        for project in ranked:
            seen_names.add(project.name)
            tasks = by_project.get(project.name, [])
            open_cnt = sum(1 for t in tasks if not t.completed)
            sources_info = []
            for source in project.sources:
                raw_id = source.document_id if source.type == "google_docs" else source.file_path
                short_id = Path(raw_id).name if source.type == "local_files" else (raw_id[:18] + "…" if len(raw_id) > 20 else raw_id)
                sources_info.append({"type": source.type, "short_id": short_id})
            rows.append(
                {
                    "name": project.label(),
                    "task_category": project.effective_category(taxonomy),
                    "priority": project.priority,
                    "synced": project.name in synced_project_ids,
                    "open": open_cnt,
                    "total": len(tasks),
                    "sources": sources_info,
                }
            )

        rows_by_name = {row["name"]: row for row in rows}
        for source in effective_sources:
            short_id = Path(source.source_id).name if source.type == "local_files" else (
                source.source_id[:18] + "…" if len(source.source_id) > 20 else source.source_id
            )
            if source.project_name in seen_names:
                existing_row = rows_by_name.get(source.project_name)
                if existing_row is not None:
                    existing_keys = {
                        (s.get("type"), s.get("short_id")) for s in existing_row["sources"]
                    }
                    if (source.type, short_id) not in existing_keys:
                        existing_row["sources"].append({"type": source.type, "short_id": short_id})
                continue
            seen_names.add(source.project_name)
            tasks = by_project.get(source.project_name, [])
            open_cnt = sum(1 for t in tasks if not t.completed)
            rows.append(
                {
                    "name": source.project_name,
                    "task_category": source.task_category,
                    "priority": source.priority,
                    "synced": source.project_name in synced_project_ids,
                    "open": open_cnt,
                    "total": len(tasks),
                    "sources": [{"type": source.type, "short_id": short_id}],
                }
            )

        print_projects_table(rows)
        return 0

    except Exception as e:
        print_error(f"Failed to list projects: {e}")
        return 1


def project_create_command(args: list[str]) -> int:
    """
    Create a new Chronix project in Google Docs and persist it to config.toml.

    Usage: project create <name> [--new-doc] [--document-id <id>] [--doc <id>] [--priority <N>]
    """
    usage = "Usage: project create <name> [--new-doc] [--document-id <id>] [--doc <id>] [--priority <N>]"
    if not args or args[0] in ("-h", "--help"):
        console.print(f"[muted]{usage}[/muted]")
        return 0 if args and args[0] in ("-h", "--help") else 1

    new_doc = False
    document_id: Optional[str] = None
    priority: Optional[int] = None
    positional: list[str] = []

    i = 0
    while i < len(args):
        flag = args[i]
        if flag == "--new-doc":
            new_doc = True
            i += 1
        elif flag in ("--document-id", "--doc") and i + 1 < len(args):
            document_id = args[i + 1]
            i += 2
        elif flag == "--priority" and i + 1 < len(args):
            try:
                priority = int(args[i + 1])
            except ValueError:
                print_error(f"Invalid priority: '{args[i + 1]}' (expected positive integer)")
                return 1
            i += 2
        elif flag.startswith("-"):
            print_error(f"Unknown or incomplete flag: {flag}")
            return 1
        else:
            positional.append(flag)
            i += 1

    if len(positional) != 1:
        print_error(usage)
        return 1

    name = positional[0].strip()
    from chronix.core.project_creation import ProjectCreationError, create_project

    try:
        google_client = _context.google_client if _context.google_client is not None else None
        result = create_project(
            name,
            new_doc=new_doc,
            document_id=document_id,
            priority=priority,
            google_client=google_client,
            interactive_auth=True,
        )
    except ProjectCreationError as e:
        print_error(str(e))
        return 1

    _context.config = result.config
    if result.mode == "tab":
        print_success(
            f"Created project '{result.name}' as tab '{result.tab_id}' in document '{result.document_id}' "
            f"and saved to {result.config_path}"
        )
    else:
        print_success(
            f"Created project '{result.name}' with new Google Doc '{result.document_id}' "
            f"and saved to {result.config_path}"
        )
    return 0


def project_command(args: list[str]) -> int:
    """
    Project command: Show a project's task list, paginated, or create a new project.

    Usage:
      project <name> [--page N] [--per-page N] [--status incomplete|complete|all]
      project create <name> [--new-doc] [--document-id <id>] [--priority <N>]

    Defaults to incomplete tasks, 20 per page. Shows tasks aggregated across
    all of the project's sources (see chronix.core.aggregation.TaskAggregator),
    so a task appearing in only one of two configured sources still shows up
    here. Requires the project to already be synced (the REPL syncs at
    startup; one-shot mode syncs it automatically before running this
    command).
    """
    if args and args[0] == "create":
        return project_create_command(args[1:])

    DEFAULT_PER_PAGE = 20
    VALID_STATUS = ("incomplete", "complete", "all")

    usage = "Usage: project <name> [--page N] [--per-page N] [--status incomplete|complete|all] | project create <name> [--new-doc] [--document-id <id>]"

    page = 1
    per_page = DEFAULT_PER_PAGE
    status = "incomplete"
    remaining: list[str] = []

    i = 0
    while i < len(args):
        if args[i] == "--page" and i + 1 < len(args):
            try:
                page = int(args[i + 1])
            except ValueError:
                print_error(f"Invalid page number: '{args[i + 1]}'")
                return 1
            if page < 1:
                print_error("Page number must be positive")
                return 1
            i += 2
        elif args[i] == "--per-page" and i + 1 < len(args):
            try:
                per_page = int(args[i + 1])
            except ValueError:
                print_error(f"Invalid --per-page value: '{args[i + 1]}'")
                return 1
            if per_page < 1:
                print_error("--per-page must be positive")
                return 1
            i += 2
        elif args[i] == "--status" and i + 1 < len(args):
            status = args[i + 1]
            if status not in VALID_STATUS:
                print_error(f"Invalid status '{status}'. Valid: incomplete, complete, all")
                return 1
            i += 2
        elif args[i].startswith("--"):
            print_error(f"Unknown flag: {args[i]}")
            return 1
        else:
            remaining.append(args[i])
            i += 1

    if len(remaining) != 1:
        print_error(usage)
        return 1

    project_token = remaining[0]

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    project_name = _resolve_project_token(project_token, config)
    if project_name is None:
        print_error(f"Unknown project: '{project_token}'")
        return 1

    project_todos = [
        p for p in _context.projects if p.project_context.project_id == project_name
    ]
    if not project_todos:
        print_warning(f"Project not synced yet. Run 'sync {project_token}' first.")
        return 1

    aggregator = TaskAggregator()
    aggregated_tasks = aggregator.aggregate(project_todos)
    all_tasks = [agg.task for agg in aggregated_tasks]

    incomplete_count = sum(1 for t in all_tasks if not t.completed)
    completed_count = len(all_tasks) - incomplete_count

    print_document_overview(
        document_label=project_todos[0].project_context.document_label(),
        total_tasks=len(all_tasks),
        incomplete_count=incomplete_count,
        completed_count=completed_count,
    )

    if status == "incomplete":
        filtered = [t for t in all_tasks if not t.completed]
    elif status == "complete":
        filtered = [t for t in all_tasks if t.completed]
    else:
        filtered = all_tasks

    start = (page - 1) * per_page
    page_tasks = filtered[start:start + per_page]

    if not page_tasks and filtered:
        print_error(f"Page {page} is out of range ({len(filtered)} {status} task(s) total).")
        return 1

    print_task_table(page_tasks)
    print_page_footer(page=page, per_page=per_page, total=len(filtered), status_label=status)

    return 0


def tabs_command(args: list[str]) -> int:
    """
    Tabs command: List the tabs in a project's Google Docs source, for use with add's --tab flag.

    Usage: tabs <name>

    Only applies to Google Docs sources -- local files have no tab concept.
    """
    if len(args) != 1:
        print_error("Usage: tabs <name>")
        return 1

    doc_token = args[0]

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    source = config.resolve_source(doc_token)
    if source is None:
        print_error(f"Unknown project: '{doc_token}'")
        return 1
    if source.type != "google_docs":
        print_error(f"'{doc_token}' is a local file, which has no tabs. Tabs only apply to Google Docs sources.")
        return 1
    doc_id = source.source_id

    try:
        client = _context._ensure_google_client()
        console.print("[dim]Authenticating with Google Docs...[/dim]")
        if not client.authenticate():
            print_error("Authentication failed. Please check your credentials.")
            return 1
        doc = client.fetch_document(doc_id)
    except Exception as e:
        print_error(f"Failed to fetch document: {e}")
        return 1

    from chronix.integrations.google_docs.tabs import RootTabNotFoundError

    try:
        structure = GoogleDocsParser().parse_document(
            doc,
            root_tab_id=source.root_tab_id,
            project_tab=source.project_tab,
        )
    except RootTabNotFoundError as e:
        print_error(str(e))
        return 1

    if not structure.tabs:
        print_warning("No tabs found in this document.")
        return 0

    console.print()
    console.print(f"[bold]Tabs in {source.label()}:[/bold]")
    console.print()

    for tab in structure.tabs:
        title = tab.title or "(untitled)"
        notes = []
        if tab.checkbox_list_id is None:
            notes.append("no TASKS section")
        if title.strip().lower() in EXCLUDED_TAB_TITLES:
            notes.append("excluded from auto-select")
        suffix = f" [dim]({', '.join(notes)})[/dim]" if notes else ""
        console.print(f"  [cyan]{title}[/cyan] [dim]({tab.tab_id})[/dim]{suffix}")

    console.print()
    console.print("Use a tab's title (or ID) with [cyan]add ... --tab <title|id>[/cyan]")
    console.print()
    return 0


def blocks_command(args: list[str]) -> int:
    """
    Blocks command: list or pause/resume recurring config time blocks for this session.

    Usage: blocks
           blocks pause <label|kind>
           blocks resume <label|kind>|all

    Lists (or toggles) the sleep windows, breaks, and recurring meetings
    defined in config.toml. Pausing a block stops it from being treated as
    blocked time in `today`, `schedule`, and `calendar` for the rest of this
    session only — config.toml itself is never modified, and the block
    reactivates on the next session (or via 'blocks resume').

    A block is identified by its label if it has one (e.g. "Netflix"),
    otherwise by its kind (e.g. "sleep"). Pausing by kind pauses every
    block of that kind that has no label of its own.
    """
    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    all_block_configs = (
        config.scheduling.sleep_windows
        + config.scheduling.breaks
        + config.scheduling.meetings
    )

    if not args:
        if not all_block_configs:
            print_info("No recurring blocks configured (sleep windows, breaks, or meetings).")
            return 0

        rows = []
        for block in all_block_configs:
            name = block.label or block.kind.capitalize()
            paused = _block_config_key(block) in _context.disabled_blocks
            time_range = f"{block.start_time.strftime('%H:%M')}–{block.end_time.strftime('%H:%M')}"
            days_str = "Every day" if len(block.days) == 7 else ", ".join(d[:3] for d in block.days)
            rows.append(
                {
                    "kind": block.kind,
                    "name": name,
                    "window": time_range,
                    "days": days_str,
                    "paused": paused,
                }
            )
        print_blocks_table(rows)
        return 0

    usage = "Usage: blocks | blocks pause <label|kind> | blocks resume <label|kind>|all"
    action = args[0]
    if action not in ("pause", "resume") or len(args) < 2:
        print_error(usage)
        return 1

    # Labels can contain spaces (e.g. "Weekly Planning"), so join the rest of
    # the args rather than taking args[1] alone. No quoting needed.
    raw_target = " ".join(args[1:]).strip()
    target = raw_target.lower()

    if action == "resume" and target == "all":
        count = len(_context.disabled_blocks)
        _context.disabled_blocks.clear()
        print_success(f"Resumed {count} paused block(s).")
        return 0

    if not any(_block_config_key(b) == target for b in all_block_configs):
        print_error(f"No configured block matches '{raw_target}'.")
        console.print("[dim]Run 'blocks' to see configured block names.[/dim]")
        return 1

    if action == "pause":
        _context.disabled_blocks.add(target)
        print_success(f"Paused '{raw_target}' for this session.")
    else:
        _context.disabled_blocks.discard(target)
        print_success(f"Resumed '{raw_target}'.")

    return 0


def help_command(args: list[str]) -> int:
    """Help command: Show grouped command catalog. Usage: help"""
    print_help_catalog()
    return 0


def _format_duration(duration: timedelta) -> str:
    """Format a timedelta as a human-readable string (legacy compatibility)."""
    return format_duration(duration)


def _parse_add_duration(value: str) -> timedelta:
    """Parse a duration string from the add command into a timedelta.

    Accepts: 2h, 30m, 2hours, 2hour, 30minutes, 30minute
    """
    import re
    v = value.strip().lower()
    if re.fullmatch(r'\d+h', v):
        return timedelta(hours=int(v[:-1]))
    if re.fullmatch(r'\d+m', v):
        return timedelta(minutes=int(v[:-1]))
    m = re.fullmatch(r'(\d+)hours?', v)
    if m:
        return timedelta(hours=int(m.group(1)))
    m = re.fullmatch(r'(\d+)minutes?', v)
    if m:
        return timedelta(minutes=int(m.group(1)))
    raise ValueError(
        f"Invalid duration '{value}'. Use: 2h, 30m, 2hours, 30minutes"
    )


def add_command(args: list[str]) -> int:
    """
    Add command: Create a new task in a project's source.

    Usage: add <duration> <title> [--source <name>] [--tab <title|id>] [--description <text>]
                [--external-deadline <ISO>] [--user-deadline <ISO>] [--mode <mode>]
                [--track <auto|primary|secondary>] [--ref <ref>] [--deps <ref1,ref2,...>]

    Duration examples: 2h, 30m, 2hours, 30minutes

    --source selects a project's source (its Google Docs document or local
    file); required when a project has both. There's no auto-detection
    here (unlike edit commands), since a brand-new task has no existing
    location to detect from.

    Without --tab, the task is inserted into the first tab that has a
    TASKS section (matching prior behavior). --tab only applies to a
    google_docs source.

    --description inserts the given text as an indented block immediately
    below the task line (a Tab-indented paragraph in Google Docs), separate
    from the ` ::: ` metadata line. Multiple lines can be passed by including
    literal newlines in the shell argument, or entered via the interactive form.

    Called with no arguments at all, opens a full-screen interactive form for
    every field instead. A flag given without its value (e.g. `add --title`)
    prompts only for that value on a plain line, leaving every other
    already-given flag as typed.
    """
    from chronix.core.metadata import parse_deadline
    from chronix.core.todo import TaskParser

    if not args:
        return _add_command_interactive()

    source_token: Optional[str] = None
    task_category: Optional[str] = None
    tab_token: Optional[str] = None
    description: Optional[str] = None
    external_deadline_str: Optional[str] = None
    user_deadline_str: Optional[str] = None
    mode: Optional[str] = None
    track: Optional[str] = None
    ref: Optional[str] = None
    deps: Optional[str] = None
    delegation_mode: Optional[str] = None
    orchestration_provider: Optional[str] = None
    orchestration_id: Optional[str] = None
    assigned_agent: Optional[str] = None
    pr_url: Optional[str] = None
    remaining: list[str] = []

    from chronix.cli.interactive_prompts import prompt_value

    i = 0
    while i < len(args):
        arg = args[i]
        has_value = i + 1 < len(args) and not (args[i + 1].startswith("--") and len(args[i + 1]) > 2)
        if arg in ("--source", "--project"):
            source_token = args[i + 1] if has_value else prompt_value("Source (project name)")
            i += 2 if has_value else 1
        elif arg in ("--category", "--task-category"):
            task_category = args[i + 1] if has_value else prompt_value("Task category (directory/non_directory/no_project)")
            i += 2 if has_value else 1
        elif arg == "--tab":
            tab_token = args[i + 1] if has_value else prompt_value("Tab (title or ID)")
            i += 2 if has_value else 1
        elif arg == "--description":
            description = args[i + 1] if has_value else prompt_value("Description")
            i += 2 if has_value else 1
        elif arg == "--external-deadline":
            external_deadline_str = args[i + 1] if has_value else prompt_value("External deadline (ISO-8601)")
            i += 2 if has_value else 1
        elif arg == "--user-deadline":
            user_deadline_str = args[i + 1] if has_value else prompt_value("User deadline (ISO-8601)")
            i += 2 if has_value else 1
        elif arg == "--mode":
            mode = args[i + 1] if has_value else prompt_value("Mode (atomic/flex/contiguous_preferred)")
            i += 2 if has_value else 1
        elif arg == "--track":
            track = args[i + 1] if has_value else prompt_value("Track (auto/primary/secondary)")
            i += 2 if has_value else 1
        elif arg == "--ref":
            ref = args[i + 1] if has_value else prompt_value("Ref")
            i += 2 if has_value else 1
        elif arg == "--deps":
            deps = args[i + 1] if has_value else prompt_value("Deps (comma-separated refs)")
            i += 2 if has_value else 1
        elif arg == "--delegation-mode":
            delegation_mode = args[i + 1] if has_value else prompt_value("Delegation mode (human/provider_agent/internal_subagent)")
            i += 2 if has_value else 1
        elif arg in ("--provider", "--orchestration-provider"):
            orchestration_provider = args[i + 1] if has_value else prompt_value("Orchestration provider")
            i += 2 if has_value else 1
        elif arg == "--orchestration-id":
            orchestration_id = args[i + 1] if has_value else prompt_value("Orchestration ID")
            i += 2 if has_value else 1
        elif arg == "--assigned-agent":
            assigned_agent = args[i + 1] if has_value else prompt_value("Assigned agent")
            i += 2 if has_value else 1
        elif arg == "--pr-url":
            pr_url = args[i + 1] if has_value else prompt_value("PR URL")
            i += 2 if has_value else 1
        elif arg.startswith("--"):
            print_error(f"Unknown flag: {arg}")
            return 1
        else:
            remaining.append(arg)
            i += 1

    if len(remaining) < 2:
        print_error("Usage: add <duration> <title> [flags] (or 'add' alone for the interactive form)")
        return 1

    duration_str = remaining[0]
    title = " ".join(remaining[1:])

    try:
        duration = _parse_add_duration(duration_str)
    except ValueError as e:
        print_error(str(e))
        return 1

    if mode is not None and mode not in TaskParser.VALID_MODES:
        print_error(f"Invalid mode '{mode}'. Valid: atomic, flex, contiguous_preferred")
        return 1
    if track is not None and track not in TaskParser.VALID_TRACKS:
        print_error(f"Invalid track '{track}'. Valid: auto, primary, secondary")
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    tz = _configured_tz(config)
    try:
        external_deadline = parse_deadline(external_deadline_str, tz) if external_deadline_str else None
        user_deadline = parse_deadline(user_deadline_str, tz) if user_deadline_str else None
    except ValueError as e:
        print_error(str(e))
        return 1

    from chronix.core.taxonomy import CATEGORY_NO_PROJECT, validate_task_category

    try:
        clean_category = validate_task_category(task_category)
    except ValueError as e:
        print_error(str(e))
        return 1

    all_sources = config.all_sources()
    if source_token is not None:
        source = config.resolve_source(source_token, task_category=clean_category)
        if source is None:
            print_error(f"Unknown source: '{source_token}'")
            return 1
    elif clean_category == CATEGORY_NO_PROJECT or (clean_category is None and config.taxonomy.enable_no_project):
        source = config.resolve_source(None, task_category=CATEGORY_NO_PROJECT)
        if source is None:
            print_error("No sources configured. Run 'chronix config init' to set up.")
            return 1
    elif len(all_sources) == 1:
        source = all_sources[0]
        if clean_category is not None and source.task_category != clean_category:
            print_error(
                f"Source '{source.project_name}' is configured with category "
                f"'{source.task_category}', not '{clean_category}'."
            )
            return 1
    elif not all_sources:
        print_error("No sources configured. Run 'chronix config init' to set up.")
        return 1
    else:
        print_error("Multiple sources configured. Specify one with --source <name>")
        for s in all_sources:
            console.print(f"  [cyan]{s.label()}[/cyan]")
        return 1

    from chronix.core.delegation import validate_delegation_fields
    from chronix.core.metadata import normalize_pr_url
    from chronix.core.models import generate_task_id
    from chronix.core.writer import DuplicateRefError, NewTask

    normalized_ref = ref.strip() or None if ref is not None else None
    if not _validate_unique_ref_for_cli(normalized_ref, config):
        return 1

    providers = tuple(config.get_orchestration_providers())
    try:
        clean_del_mode, clean_provider, clean_orch_id, clean_agent = validate_delegation_fields(
            delegation_mode=delegation_mode,
            orchestration_provider=orchestration_provider,
            orchestration_id=orchestration_id,
            assigned_agent=assigned_agent,
            providers=providers,
        )
        clean_pr_url = normalize_pr_url(pr_url)
    except ValueError as e:
        print_error(str(e))
        return 1

    if clean_pr_url:
        sync_err = _ensure_all_sources_loaded_for_pr_check(config)
        if sync_err:
            print_error(sync_err)
            return 1
        conflict = _find_duplicate_pr_url_task(clean_pr_url)
        if conflict is not None:
            print_error(
                f"PR URL '{clean_pr_url}' is already linked to task '{conflict.title}' "
                f"(id={conflict.id}); each feature must have its own PR."
            )
            return 1

    try:
        config.ensure_source_file(source)
        writer = _get_task_writer(tz, source_type=source.type, source=source)
        task_id = generate_task_id()
        writer.create_task(
            source.source_id,
            NewTask(
                title=title,
                duration=duration,
                id=task_id,
                tab=tab_token,
                description=description,
                external_deadline=external_deadline,
                user_deadline=user_deadline,
                mode=mode,
                track=track,
                ref=normalized_ref,
                depends=deps,
                delegation_mode=clean_del_mode,
                orchestration_provider=clean_provider,
                orchestration_id=clean_orch_id,
                assigned_agent=clean_agent,
                pr_url=clean_pr_url,
                delegation_providers=providers,
            ),
        )
        _resync_project_sources(source.project_name, config)
        print_success(
            f"Task added: {title} ({duration_str}) [id={task_id}, project={source.project_name}, category={source.task_category}]"
        )
        return 0
    except DuplicateRefError as e:
        print_error(str(e))
        return 1
    except Exception as e:
        print_error(f"Failed to add task: {e}")
        return 1


def _add_command_interactive() -> int:
    """Full-screen interactive form for creating a task, invoked by `add` with no args.

    Resolves the target project/source/tab up front (same rules as the
    flagged path: a single configured source auto-selected, multiple
    requires a choice), then opens the shared TaskForm with every field
    starting empty. When more than one source is configured, the project is
    chosen first, and then, only if that project itself has two sources,
    the source picker is scoped to that project's own sources rather than
    every source in config. Submitting creates the task; cancelling
    (Escape) aborts with no changes made.
    """
    from chronix.core.metadata import parse_deadline
    from chronix.core.models import generate_task_id
    from chronix.core.todo import TaskParser
    from chronix.core.writer import NewTask
    from chronix.cli.interactive_form import TaskForm, build_task_form_fields
    from chronix.cli.interactive_prompts import prompt_value

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    all_sources = config.all_sources()
    if not all_sources:
        print_error("No sources configured. Run 'chronix config init' to set up.")
        return 1

    if len(all_sources) == 1:
        source = all_sources[0]
    else:
        project_labels = [p.label() for p in config.projects if p.sources]
        console.print("[cyan]Configured projects:[/cyan] " + ", ".join(project_labels))
        project_token = prompt_value("Project (name)")
        if not project_token:
            print_warning("Cancelled: a project is required.")
            return 1
        project = config.find_project(project_token)
        if project is None:
            print_error(f"Unknown project: '{project_token}'")
            return 1
        project_sources = config.sources_for_project(project.name)
        if not project_sources:
            print_error(f"Project '{project.name}' has no sources configured.")
            return 1
        if len(project_sources) == 1:
            source = project_sources[0]
        else:
            labels = [s.label() for s in project_sources]
            console.print("[cyan]This project has two sources:[/cyan] " + ", ".join(labels))
            source_token = prompt_value("Source (project name)")
            if not source_token:
                print_warning("Cancelled: a source is required.")
                return 1
            resolved = config.resolve_source(source_token)
            source = resolved if resolved in project_sources else None
            if source is None:
                print_error(f"Unknown source: '{source_token}'")
                return 1

    fields = build_task_form_fields(include_tab_field=True)
    form = TaskForm(title="Add Task", fields=fields)
    result = form.run()
    if result is None:
        print_info("Cancelled. No task was created.")
        return 1

    tz = _configured_tz(config)
    try:
        duration = _parse_add_duration(result["duration"])
        external_deadline = parse_deadline(result["external_deadline"], tz) if result["external_deadline"].strip() else None
        user_deadline = parse_deadline(result["user_deadline"], tz) if result["user_deadline"].strip() else None
    except ValueError as e:
        print_error(str(e))
        return 1

    mode = result["mode"].strip() or None
    track = result["track"].strip() or None
    if mode is not None and mode not in TaskParser.VALID_MODES:
        print_error(f"Invalid mode '{mode}'. Valid: atomic, flex, contiguous_preferred")
        return 1
    if track is not None and track not in TaskParser.VALID_TRACKS:
        print_error(f"Invalid track '{track}'. Valid: auto, primary, secondary")
        return 1

    from chronix.core.writer import DuplicateRefError

    normalized_ref = result["ref"].strip() or None
    if not _validate_unique_ref_for_cli(normalized_ref, config):
        return 1

    try:
        writer = _get_task_writer(tz, source_type=source.type, source=source)
        task_id = generate_task_id()
        writer.create_task(
            source.source_id,
            NewTask(
                title=result["title"],
                duration=duration,
                id=task_id,
                tab=result["tab"].strip() or None,
                description=result["description"].strip() or None,
                external_deadline=external_deadline,
                user_deadline=user_deadline,
                mode=mode,
                track=track,
                ref=normalized_ref,
                depends=result["deps"].strip() or None,
            ),
        )
        _resync_project_sources(source.project_name, config)
        print_success(f"Task added: {result['title']} [id={task_id}]")
        return 0
    except DuplicateRefError as e:
        print_error(str(e))
        return 1
    except Exception as e:
        print_error(f"Failed to add task: {e}")
        return 1


def _display_continuous_timeline(day_schedule, work_start: datetime, work_end: datetime, start_index: int = 1, paused_blocks: Optional[list] = None) -> int:
    """
    Display a continuous timeline including tasks, blocked time, and empty slots.
    
    Args:
        day_schedule: The day's schedule to display
        work_start: Start of work day
        work_end: End of work day
        start_index: Starting index for task numbering (for continuous numbering across days)
        paused_blocks: Recurring config blocks paused for this session that fall
            within work_start/work_end. These are display-only: they never occupy
            time (tasks may be scheduled straight through them) but are still shown,
            greyed out, at their original slot so it's visible that a block used to
            be there. They're layered onto the timeline after it's built, so they
            never affect gap-filling or task scheduling.
    
    Returns:
        The next index to use for the next day (last_index + 1)
    """
    from chronix.core.models import DaySchedule
    
    # Build a list of all time segments
    segments = []
    
    # Add scheduled tasks
    for scheduled_task in day_schedule.scheduled_tasks:
        segments.append({
            'start': scheduled_task.start,
            'end': scheduled_task.end,
            'type': 'task',
            'data': scheduled_task
        })
    
    # Add blocked time
    for block in day_schedule.blocked_time:
        segments.append({
            'start': block.start,
            'end': block.end,
            'type': 'blocked',
            'data': block
        })
    
    # Sort by start time
    segments.sort(key=lambda x: x['start'])
    
    # Build continuous timeline by filling gaps
    timeline = []
    current_time = work_start
    
    for segment in segments:
        # If there's a gap before this segment, add an empty slot. Segments
        # can overlap (e.g. a short meeting nested inside a longer transit
        # block), so track the furthest point covered so far rather than
        # the end of the most recently processed segment.
        if current_time < segment['start']:
            timeline.append({
                'start': current_time,
                'end': segment['start'],
                'type': 'empty',
                'data': None
            })
        
        # Add the segment
        timeline.append(segment)
        current_time = max(current_time, segment['end'])
    
    # If there's time remaining until work_end, add final empty slot
    if current_time < work_end:
        timeline.append({
            'start': current_time,
            'end': work_end,
            'type': 'empty',
            'data': None
        })

    # Layer paused blocks on top of the already-built timeline, purely for
    # display: they're inserted at their original chronological position but
    # never touched current_time above, so they don't displace or shrink
    # whatever real segment (task/blocked/empty) already covers that slot.
    if paused_blocks:
        for block in paused_blocks:
            timeline.append({
                'start': block.start,
                'end': block.end,
                'type': 'paused',
                'data': block,
            })
        timeline.sort(key=lambda seg: seg['start'])
    
    # Display the timeline
    console.print("[bold]⏰ Today's Timeline[/bold]")
    console.print()
    
    # Get display timezone from work_start
    display_tz = work_start.tzinfo if work_start.tzinfo else None
    
    current_index = start_index
    for segment in timeline:
        print_timeline_segment(
            index=current_index,
            start=segment['start'],
            end=segment['end'],
            segment_type=segment['type'],
            data=segment['data'],
            display_tz=display_tz
        )
        current_index += 1
    
    return current_index


# ---------------------------------------------------------------------------
# Task editing commands
# ---------------------------------------------------------------------------


def _get_task_writer(
    tz: ZoneInfo,
    source_type: str = "google_docs",
    *,
    source: Optional[Any] = None,
    root_tab_id: Optional[str] = None,
    project_tab: Optional[str] = None,
):
    """Return a TaskWriter for the given source type.

    For google_docs, this reuses the shared authenticated client (so a
    single OAuth flow serves every write in the session); local_files needs
    no client/auth at all. Defaults to google_docs so every pre-existing
    call site that hasn't been updated to pass source_type keeps working
    unchanged.
    """
    from chronix.integrations.factory import get_writer, get_writer_for_client
    if source is not None:
        source_type = source.type
        root_tab_id = source.root_tab_id
        project_tab = source.project_tab
    if source_type == "google_docs":
        client = _context._ensure_google_client()
        return get_writer_for_client(
            source_type,
            client,
            tz=tz,
            root_tab_id=root_tab_id,
            project_tab=project_tab,
        )
    return get_writer(source_type, tz=tz)


def _resync_project_sources(project_name: str, config) -> None:
    """Refresh in-memory task state for every source of a project after a write.

    A project with two sources needs both refreshed together after any write
    to either one: merge/conflict logic in TaskAggregator.aggregate only sees
    what's currently in `_context.projects`, so leaving the other source
    stale would let a real conflict go undetected until the next full sync.
    Never raises: a refresh failure here must not be mistaken for the write
    itself failing.
    """
    from chronix.cli.sync_helpers import _sync_single_source_with_retries
    from chronix.integrations.factory import get_client

    sources = config.sources_for_project(project_name)
    if not sources:
        print_warning("Could not refresh local state: project is no longer configured. Run 'sync' to pick up the change.")
        return

    refreshed = []
    for source in sources:
        try:
            client = _context._ensure_google_client() if source.type == "google_docs" else get_client(source)
            result, project, _meetings = _sync_single_source_with_retries(
                source, client, tz=_configured_tz(config)
            )
        except Exception:
            print_warning(f"Could not refresh local state for {source.label()}. Run 'sync' to pick up the change.")
            continue

        if result.outcome.value != "success":
            print_warning(f"Could not refresh local state for {source.label()}. Run 'sync' to pick up the change.")
            continue

        refreshed.append(project)

    if not refreshed:
        return

    _context.projects = [
        p for p in _context.projects if p.project_context.project_id != project_name
    ] + refreshed
    _context.last_sync = datetime.now(timezone.utc)
    _context.config = config


def _find_project_for_task(task_id: str) -> Optional[str]:
    """Return the project_name of the currently-synced project containing task_id.

    Only looks at in-memory `_context.projects`, so this is only useful after
    a sync has populated it (e.g. the REPL's startup sync, or a preceding
    `sync` in the same session). Returns None if not found there.
    """
    for project in _context.projects:
        for task in project.tasks:
            if task.id == task_id:
                return project.project_context.project_name
    return None


def _find_source_for_task(task_id: str, config) -> Optional['SourceRef']:
    """Find which of a task's project's sources actually contains task_id.

    A task belongs to exactly one source even when its project has two (see
    chronix.core.aggregation.TaskAggregator.aggregate: cross-source entries
    merge by id, they don't fan out from one source into the other). This
    searches `_context.projects` -- which holds one ProjectTodoList per
    source -- for the specific ProjectTodoList whose own tasks include
    task_id, then resolves that source's SourceRef from config.
    """
    for project_todo in _context.projects:
        if any(t.id == task_id for t in project_todo.tasks):
            return next(
                (
                    s for s in config.sources_for_project(project_todo.project_context.project_id)
                    if s.type == project_todo.project_context.source
                ),
                None,
            )
    return None


def _resolve_edit_source(task_id: str, source_token: Optional[str], config) -> Optional['SourceRef']:
    """Resolve the source a task-editing command should write to.

    With an explicit --source token, that source wins outright. Otherwise,
    auto-detect by searching the task's project's sources for whichever one
    actually holds task_id (see _find_source_for_task) -- this is the
    settled default for edit commands, since the task's existing location is
    unambiguous and doesn't need the user to specify it. Falls back to the
    single configured/effective source if there's only one and detection found
    nothing (e.g. a task not yet synced into context).
    """
    if source_token is not None:
        return config.resolve_source(source_token)
    found = _find_source_for_task(task_id, config)
    if found is not None:
        return found
    all_sources = config.effective_sources() if hasattr(config, "effective_sources") else config.all_sources()
    if len(all_sources) == 1:
        return all_sources[0]
    return None


def _parse_edit_flags(args: list[str]) -> tuple[Optional[str], list[str]]:
    """Extract --source <token> from args. Returns (source_token, remaining_args)."""
    source_token: Optional[str] = None
    remaining: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--source" and i + 1 < len(args):
            source_token = args[i + 1]
            i += 2
        else:
            remaining.append(args[i])
            i += 1
    return source_token, remaining


def _reject_flag_as_task_id(task_id: str, usage: str) -> bool:
    """Print an error and return True if task_id looks like a flag, not an id.

    Guards against a missing positional task_id causing the next flag token
    to be silently swallowed as the id (e.g. `update --remove-meta foo ...`
    treating '--remove-meta' as the task_id and shifting every argument
    after it out of place).
    """
    if task_id.startswith("--"):
        print_error(f"Expected <task_id> as the first argument, got flag '{task_id}'.")
        console.print(f"[dim]{usage}[/dim]")
        return True
    return False


def _run_task_update(task_id: str, update, source_token: Optional[str] = None) -> int:
    from chronix.core.metadata import KEY_REF
    from chronix.core.writer import DuplicateRefError, TaskNotFoundError
    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    pr_err = _validate_and_normalize_task_update_pr_url(update, task_id, config)
    if pr_err:
        print_error(pr_err)
        return 1

    normalized_meta: dict[str, str] = {}
    for k, v in update.metadata.items():
        norm_key = k.strip().lower() if isinstance(k, str) else k
        normalized_meta[norm_key] = v
    update.metadata = normalized_meta
    if KEY_REF in update.metadata:
        raw_ref = update.metadata[KEY_REF]
        normalized_ref = str(raw_ref).strip() if raw_ref is not None else ""
        update.metadata[KEY_REF] = normalized_ref
        if normalized_ref and not _validate_unique_ref_for_cli(
            normalized_ref, config, exclude_task_id=task_id
        ):
            return 1

    source = _resolve_edit_source(task_id, source_token, config)
    if source is None:
        eff_sources = config.effective_sources() if hasattr(config, "effective_sources") else config.all_sources()
        if not eff_sources:
            print_error("No sources configured.")
        else:
            print_error("Multiple sources configured for this task's project. Specify one with --source <name>")
            for s in eff_sources:
                console.print(f"  [cyan]{s.label()}[/cyan]")
        return 1

    try:
        writer = _get_task_writer(_configured_tz(config), source_type=source.type, source=source)
        writer.update_task(source.source_id, task_id, update)
        _resync_project_sources(source.project_name, config)
        return 0
    except DuplicateRefError as e:
        print_error(str(e))
        return 1
    except TaskNotFoundError:
        print_error(f"No task with id='{task_id}' found.")
        return 1
    except Exception as e:
        print_error(f"Update failed: {e}")
        return 1


def _find_duplicate_ref_task(ref_value: str, task_id: Optional[str] = None) -> Optional[Task]:
    """Return another task already using ref_value, if any (excluding task_id itself)."""
    normalized = ref_value.strip()
    if not normalized or not _context.projects:
        return None
    aggregator = TaskAggregator()
    for agg_task in aggregator.aggregate(_context.projects):
        t = agg_task.task
        if t.ref and t.ref.strip() == normalized and (task_id is None or t.id != task_id):
            return t
    return None


def _ensure_all_sources_loaded_for_pr_check(config) -> Optional[str]:
    """Ensure every configured source across all projects is loaded in ``_context.projects``."""
    if hasattr(config, "effective_sources"):
        all_sources = config.effective_sources()
    elif hasattr(config, "all_sources"):
        all_sources = config.all_sources()
    else:
        all_sources = []
    configured_sources = {(s.project_name, s.type, s.source_id) for s in all_sources}
    if not configured_sources:
        return None
    loaded_sources = {
        (p.project_context.project_id, p.project_context.source, p.project_context.document_id)
        for p in _context.projects
    }
    if not configured_sources.issubset(loaded_sources):
        sync_rc = sync_command([])
        loaded_sources = {
            (p.project_context.project_id, p.project_context.source, p.project_context.document_id)
            for p in _context.projects
        }
        if sync_rc != 0 or not configured_sources.issubset(loaded_sources):
            missing = sorted(
                f"{proj} ({stype})" for proj, stype, _ in configured_sources - loaded_sources
            )
            return (
                "Cannot validate PR URL uniqueness because one or more configured sources "
                f"failed to sync: {', '.join(missing) or 'unknown source'}."
            )
    return None


def _validate_and_normalize_task_update_pr_url(
    update,
    task_id: Optional[str],
    config,
) -> Optional[str]:
    """Normalize any pr_url in ``update.metadata`` and reject duplicates across all sources."""
    from chronix.core.metadata import KEY_PR_URL, normalize_pr_url

    pr_keys = [k for k in list(update.metadata.keys()) if k.strip().lower() == KEY_PR_URL]
    if not pr_keys:
        return None
    raw_value = update.metadata[pr_keys[-1]]
    for k in pr_keys:
        del update.metadata[k]

    try:
        clean_pr_url = normalize_pr_url(raw_value)
    except ValueError as e:
        return str(e)

    if clean_pr_url is None:
        if KEY_PR_URL not in update.metadata_remove:
            update.metadata_remove.append(KEY_PR_URL)
        return None

    sync_err = _ensure_all_sources_loaded_for_pr_check(config)
    if sync_err:
        return sync_err

    conflict = _find_duplicate_pr_url_task(clean_pr_url, exclude_task_id=task_id)
    if conflict is not None:
        return (
            f"PR URL '{clean_pr_url}' is already linked to task '{conflict.title}' "
            f"(id={conflict.id}); each feature must have its own PR."
        )
    update.metadata[KEY_PR_URL] = clean_pr_url
    return None


def _find_duplicate_pr_url_task(
    pr_url_value: str, exclude_task_id: Optional[str] = None
) -> Optional[Task]:
    """Return another task already using the same normalized pr_url, if any."""
    if not _context.projects or not pr_url_value:
        return None
    from chronix.core.metadata import normalize_pr_url

    try:
        target = normalize_pr_url(pr_url_value)
    except ValueError:
        target = pr_url_value.strip().lower()
    if not target:
        return None

    aggregator = TaskAggregator()
    for agg_task in aggregator.aggregate(_context.projects):
        t = agg_task.task
        if exclude_task_id is not None and t.id == exclude_task_id:
            continue
        if not t.pr_url:
            continue
        try:
            existing = normalize_pr_url(t.pr_url)
        except ValueError:
            existing = t.pr_url.strip().lower()
        if existing == target:
            return t
    return None


def _ensure_full_context_for_ref_check(config) -> bool:
    """Refresh all sources noninteractively before validating ref uniqueness."""
    from chronix.mcp.tools_read import sync as mcp_sync

    prev_projects = list(getattr(_context, "projects", []))
    prev_task_list = getattr(_context, "task_list", None)
    sync_res = mcp_sync()
    if not sync_res.get("ok") or sync_res.get("failures"):
        _context.projects = prev_projects
        if hasattr(_context, "task_list"):
            _context.task_list = prev_task_list
        print_error("Cannot verify ref uniqueness because full project sync failed.")
        return False
    return True


def _validate_unique_ref_for_cli(
    ref_value: Optional[str],
    config,
    *,
    exclude_task_id: Optional[str] = None,
) -> bool:
    """Validate that ref_value is valid and globally unique across all configured projects."""
    normalized = (ref_value or "").strip()
    if not normalized:
        return True
    if any(ch in normalized for ch in (";", "=", "\n", "\r")):
        print_error(
            f"Invalid ref '{normalized}': ref must not contain ';', '=', or newline characters."
        )
        return False
    existing_sources = (
        config.effective_sources()
        if hasattr(config, "effective_sources")
        else config.all_sources()
    )
    if not existing_sources:
        return True
    if not _ensure_full_context_for_ref_check(config):
        return False
    conflict = _find_duplicate_ref_task(normalized, exclude_task_id)
    if conflict is not None:
        project_name = _find_project_for_task(conflict.id) if conflict.id else None
        location = f" in project '{project_name}'" if project_name else ""
        print_error(
            f"Duplicate ref '{normalized}': already used by task "
            f"'{conflict.title}' (id={conflict.id}){location}."
        )
        return False
    return True


def _update_command_interactive(task_id: str, doc_token: Optional[str] = None) -> int:
    """Open a full-screen form prefilled with task_id's current values and apply edits.

    Requires the task to already be visible in `_context.projects` (i.e. a
    prior sync); this mirrors every other edit command's `_find_task_in_context`
    dependency rather than triggering an implicit sync here.
    """
    from chronix.core.metadata import (
        KEY_DEPENDS, KEY_REF, parse_deadline, parse_duration,
        serialize_deadline, serialize_duration,
    )
    from chronix.core.todo import TaskParser
    from chronix.core.writer import TaskUpdate
    from chronix.cli.interactive_form import TaskForm, build_task_form_fields

    task = _find_task_in_context(task_id)
    if task is None:
        print_error(f"Task '{task_id}' not found. Run 'sync' first.")
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1
    tz = _configured_tz(config)

    fields = build_task_form_fields(
        title=task.title,
        duration_str=serialize_duration(task.estimated_duration),
        description=task.description or "",
        external_deadline_str=serialize_deadline(task.deadline_external, tz) if task.deadline_external else "",
        user_deadline_str=serialize_deadline(task.deadline_user, tz) if task.deadline_user else "",
        mode=task.execution_mode,
        track=task.track,
        ref=task.ref or "",
        deps=",".join(task.depends_on),
        include_tab_field=False,
    )
    form = TaskForm(title=f"Update Task ({task_id})", fields=fields)
    result = form.run()
    if result is None:
        print_info("Cancelled. No changes made.")
        return 1

    try:
        duration = parse_duration(result["duration"])
        if duration is None:
            print_error(f"Invalid duration: '{result['duration']}'. Use: 2h, 30m, 2hours, 30minutes")
            return 1
        external_deadline = parse_deadline(result["external_deadline"], tz) if result["external_deadline"].strip() else None
        user_deadline = parse_deadline(result["user_deadline"], tz) if result["user_deadline"].strip() else None
    except ValueError as e:
        print_error(str(e))
        return 1

    mode = result["mode"].strip() or None
    track = result["track"].strip() or None
    if mode is not None and mode not in TaskParser.VALID_MODES:
        print_error(f"Invalid mode '{mode}'. Valid: atomic, flex, contiguous_preferred")
        return 1
    if track is not None and track not in TaskParser.VALID_TRACKS:
        print_error(f"Invalid track '{track}'. Valid: auto, primary, secondary")
        return 1

    new_ref = result["ref"].strip() or None

    update = TaskUpdate(
        title=result["title"],
        duration=duration,
        description=result["description"].strip() or None,
        external_deadline=external_deadline,
        user_deadline=user_deadline,
        mode=mode,
        track=track,
    )
    update.metadata[KEY_REF] = new_ref or ""
    update.metadata[KEY_DEPENDS] = result["deps"].strip()

    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' updated.")
    return rc


def update_command(args: list[str]) -> int:
    """
    Update command: Modify one or more fields of a task by its ID.

    Usage: update <task_id> [--title <title>] [--duration <duration>]
                            [--description <text>|-]
                            [--external-deadline <ISO|->] [--user-deadline <ISO|->]
                            [--mode <mode>] [--ref <ref>|-] [--deps <ref1,ref2,...>|-]
                            [--meta <key=value> ...]
                            [--remove-meta <key> ...]
                            [--source <name>]

    At least one field flag must be supplied when task_id and flags are both
    given. Called as `update` alone, prompts for a task_id then opens a
    full-screen interactive form prefilled with that task's current values.
    Called as `update <task_id>` with no flags, skips straight to that form.
    A flag given without its value (e.g. `update abc123 --title`) prompts
    only for that value on a plain line, leaving every other field untouched.
    """
    from chronix.core.metadata import KEY_DEPENDS, KEY_REF, parse_deadline, parse_duration
    from chronix.core.todo import TaskParser
    from chronix.core.writer import TaskUpdate
    from chronix.cli.interactive_prompts import prompt_task_id, prompt_value

    VALID_FLAGS = (
        "--title", "--duration", "--description", "--external-deadline", "--user-deadline",
        "--mode", "--track", "--ref", "--deps", "--meta", "--remove-meta", "--source",
    )

    usage = (
        "Usage: update <task_id> [--title <title>] [--duration <duration>] "
        "[--description <text>|-] "
        "[--external-deadline <ISO|->] [--user-deadline <ISO|->] [--mode <mode>] "
        "[--track <auto|primary|secondary>] "
        "[--ref <ref>|-] [--deps <ref1,ref2,...>|-] [--meta key=value ...] "
        "[--remove-meta key ...] [--source <name>]"
    )

    if not args:
        task_id = prompt_task_id("update")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
        return _update_command_interactive(task_id)

    task_id = args[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    doc_token, flags = _parse_edit_flags(args[1:])

    if not flags:
        return _update_command_interactive(task_id, doc_token)

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1
    tz = _configured_tz(config)

    update = TaskUpdate()
    i = 0
    while i < len(flags):
        flag = flags[i]
        has_value = i + 1 < len(flags) and not (flags[i + 1].startswith("--") and len(flags[i + 1]) > 2)
        if flag == "--title":
            update.title = flags[i + 1] if has_value else prompt_value("Title")
            i += 2 if has_value else 1
        elif flag == "--duration":
            dur_str = flags[i + 1] if has_value else prompt_value("Duration (e.g. 2h, 30m)")
            dur = parse_duration(dur_str) if dur_str else None
            if dur is None:
                print_error(f"Invalid duration: '{dur_str}'. Use: 2h, 30m, 2hours, 30minutes")
                return 1
            update.duration = dur
            i += 2 if has_value else 1
        elif flag == "--description":
            desc_value = flags[i + 1] if has_value else prompt_value("Description (or '-' to clear)")
            update.description = None if desc_value == "-" else desc_value
            i += 2 if has_value else 1
        elif flag == "--external-deadline":
            value = flags[i + 1] if has_value else prompt_value("External deadline (ISO-8601, or '-' to clear)")
            try:
                update.external_deadline = parse_deadline(value, tz)
            except ValueError as e:
                print_error(str(e))
                return 1
            i += 2 if has_value else 1
        elif flag == "--user-deadline":
            value = flags[i + 1] if has_value else prompt_value("User deadline (ISO-8601, or '-' to clear)")
            try:
                update.user_deadline = parse_deadline(value, tz)
            except ValueError as e:
                print_error(str(e))
                return 1
            i += 2 if has_value else 1
        elif flag == "--mode":
            new_mode = flags[i + 1] if has_value else prompt_value("Mode (atomic/flex/contiguous_preferred)")
            if new_mode not in TaskParser.VALID_MODES:
                print_error(f"Invalid mode '{new_mode}'. Valid: atomic, flex, contiguous_preferred")
                return 1
            update.mode = new_mode
            i += 2 if has_value else 1
        elif flag == "--track":
            new_track = flags[i + 1] if has_value else prompt_value("Track (auto/primary/secondary)")
            if new_track not in TaskParser.VALID_TRACKS:
                print_error(f"Invalid track '{new_track}'. Valid: auto, primary, secondary")
                return 1
            update.track = new_track
            i += 2 if has_value else 1
        elif flag == "--ref":
            ref_value = flags[i + 1] if has_value else prompt_value("Ref (or '-' to clear)")
            update.metadata[KEY_REF] = "" if ref_value == "-" else (ref_value or "")
            i += 2 if has_value else 1
        elif flag == "--deps":
            deps_value = flags[i + 1] if has_value else prompt_value("Deps (comma-separated refs, or '-' to clear)")
            update.metadata[KEY_DEPENDS] = "" if deps_value == "-" else (deps_value or "")
            i += 2 if has_value else 1
        elif flag == "--meta":
            if i + 1 >= len(flags):
                print_error("--meta requires key=value (e.g. priority=high)")
                return 1
            pair = flags[i + 1]
            if "=" not in pair:
                print_error(f"--meta value must be key=value, got: '{pair}'")
                return 1
            k, _, v = pair.partition("=")
            update.metadata[k.strip()] = v.strip()
            i += 2
        elif flag == "--remove-meta":
            if i + 1 >= len(flags):
                print_error("--remove-meta requires a key")
                return 1
            update.metadata_remove.append(flags[i + 1])
            i += 2
        else:
            print_error(f"Unknown flag: {flag}. Valid flags: {', '.join(VALID_FLAGS)}")
            return 1

    if not any([
        update.title,
        update.duration,
        update.has_description_change(),
        update.has_external_deadline_change(),
        update.has_user_deadline_change(),
        update.mode,
        update.track,
        update.metadata,
        update.metadata_remove,
        update.completed is not None,
    ]):
        print_error("No fields to update. Provide at least one flag.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    new_ref = (update.metadata.get(KEY_REF) or "").strip()
    if KEY_REF in update.metadata:
        update.metadata[KEY_REF] = new_ref

    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' updated.")
    return rc


def rename_command(args: list[str]) -> int:
    """
    Rename command: Change the title of a task.

    Usage: rename <task_id> <new title> [--source <name>]
    """
    from chronix.core.writer import TaskUpdate

    usage = "Usage: rename <task_id> <new title> [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)
    if len(remaining) < 2:
        print_error(usage)
        return 1

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    new_title = " ".join(remaining[1:])
    update = TaskUpdate(title=new_title)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' renamed to '{new_title}'.")
    return rc


def duration_command(args: list[str]) -> int:
    """
    Duration command: Update the estimated duration of a task.

    Usage: duration <task_id> <duration> [--source <name>]

    Duration examples: 2h, 30m, 2hours, 30minutes
    """
    from chronix.core.metadata import parse_duration
    from chronix.core.writer import TaskUpdate

    usage = "Usage: duration <task_id> <duration> [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)
    if len(remaining) < 2:
        print_error(usage)
        return 1

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    dur = parse_duration(remaining[1])
    if dur is None:
        print_error(f"Invalid duration: '{remaining[1]}'. Use: 2h, 30m, 2hours, 30minutes")
        return 1

    task = _find_task_in_context(task_id)
    if task is not None and not task.completed:
        actual = task.compute_actual_duration()
        if dur <= actual:
            print_error(
                f"New duration ({remaining[1]}) must exceed already-logged time "
                f"({format_duration(actual)})."
            )
            return 1

    update = TaskUpdate(duration=dur)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' duration set to '{remaining[1]}'.")
    return rc


def deadline_command(args: list[str]) -> int:
    """
    Deadline command: Set the external or user deadline of a task.

    Usage: deadline <task_id> <ISO-date|-> [--user] [--source <name>]

    Without --user, updates external_deadline.
    With --user, updates user_deadline.
    Use '-' to clear a deadline.
    """
    from chronix.core.metadata import parse_deadline
    from chronix.core.writer import TaskUpdate

    use_user = "--user" in args
    args = [a for a in args if a != "--user"]
    doc_token, remaining = _parse_edit_flags(args)

    usage = "Usage: deadline <task_id> <ISO-date|-> [--user] [--source <name>]"
    if len(remaining) < 2:
        print_error(usage)
        return 1

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    try:
        dt = parse_deadline(remaining[1], _configured_tz(config))
    except ValueError as e:
        print_error(str(e))
        return 1

    update = TaskUpdate()
    if use_user:
        update.user_deadline = dt
    else:
        update.external_deadline = dt

    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        kind = "user" if use_user else "external"
        value = remaining[1]
        print_success(f"Task '{task_id}' {kind} deadline set to '{value}'.")
    return rc


def deadlines_command(args: list[str]) -> int:
    """
    Deadlines command: Backfill deadline_computed for tasks with no real deadline.

    Usage: deadlines <task_id> [--dry-run]
           deadlines --source <name> [--dry-run]
           deadlines --all [--dry-run]

    Exactly one scope must be given:
    - <task_id>: backfill only that task.
    - --source <name>: backfill every eligible task in that project.
    - --all: backfill every eligible task across all synced projects.

    There is no bulk default: a task with no deadline may simply not have
    one, so touching more than a single task always requires an explicit
    --source or --all.

    Eligible tasks are incomplete tasks with neither an external nor a user
    deadline. Projection always considers the full synced task pool so
    timing stays realistic across projects, even when only writing back to
    a narrower scope: tasks are ordered oldest-created first and stacked
    sequentially, each claiming a slice of time equal to its
    estimated_duration, starting after the later of now or the latest
    deadline already committed elsewhere in the backlog.

    --dry-run previews the computed deadlines without writing them.
    Re-running this command recomputes and overwrites deadline_computed for
    the tasks in scope; it is not a one-time stamp.
    """
    from chronix.core.deadline_backfill import compute_backlog_deadlines
    from chronix.core.metadata import KEY_DEADLINE_COMPUTED, serialize_deadline
    from chronix.core.writer import TaskUpdate

    usage = "Usage: deadlines <task_id> | --source <name> | --all [--dry-run]"

    dry_run = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    all_scope = "--all" in args
    args = [a for a in args if a != "--all"]
    doc_token, remaining = _parse_edit_flags(args)

    if len(remaining) > 1:
        print_error(usage)
        return 1

    if remaining and remaining[0].startswith("--"):
        print_error(f"Unknown flag: '{remaining[0]}'")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    scopes_given = sum([bool(remaining), doc_token is not None, all_scope])
    if scopes_given == 0:
        print_error(usage)
        console.print("[dim]Specify a single task, a project with --source, or --all for the whole backlog.[/dim]")
        return 1
    if scopes_given > 1:
        print_error("Specify only one of: <task_id>, --source <name>, --all")
        return 1

    task_id = remaining[0] if remaining else None

    if not _context.projects:
        print_warning("No projects loaded. Run 'sync' first.")
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    aggregator = TaskAggregator()
    aggregated_tasks = aggregator.aggregate(_context.projects)
    all_tasks = [agg.task for agg in aggregated_tasks]

    if task_id is not None and not any(t.id == task_id for t in all_tasks):
        print_error(f"Task with ID '{task_id}' not found.")
        return 1

    source = None
    if doc_token is not None:
        source = config.resolve_source(doc_token)
        if source is None:
            print_error(f"Unknown source: '{doc_token}'")
            return 1

    now = datetime.now(timezone.utc)
    results = compute_backlog_deadlines(all_tasks, now)

    if task_id is not None:
        results = [r for r in results if r.task.id == task_id]
    elif source is not None:
        source_task_ids = {
            t.id for p in _context.projects
            if p.project_context.project_id == source.project_name
            for t in p.tasks
        }
        results = [r for r in results if r.task.id in source_task_ids]
    # --all: no further filtering

    if not results:
        print_info(
            "No eligible tasks to backfill (all tasks in scope already have a "
            "real deadline, or none matched the given scope)."
        )
        return 0

    console.print()
    for r in results:
        label = f"[{r.task.document_title}] " if r.task.document_title else ""
        console.print(
            f"  {label}{r.task.title} ({r.task.id}) -> "
            f"{r.deadline.strftime('%Y-%m-%d %H:%M')} UTC"
        )
    console.print()

    if dry_run:
        print_info(f"Dry run: {len(results)} task(s) would be updated. No changes written.")
        return 0

    failures = 0
    for r in results:
        if r.task.id is None:
            print_warning(f"Skipping '{r.task.title}': task has no id yet. Run 'sync' first.")
            failures += 1
            continue
        update = TaskUpdate(metadata={KEY_DEADLINE_COMPUTED: serialize_deadline(r.deadline, _configured_tz(config))})
        rc = _run_task_update(r.task.id, update)
        if rc != 0:
            failures += 1

    updated = len(results) - failures
    print_success(f"Backfilled deadline_computed for {updated} task(s).")
    if failures:
        print_warning(f"{failures} task(s) failed to update.")
    return 1 if failures else 0


def mode_command(args: list[str]) -> int:
    """
    Mode command: Set the execution mode of a task.

    Usage: mode <task_id> <atomic|flex|contiguous_preferred> [--source <name>]
    """
    from chronix.core.writer import TaskUpdate

    VALID_MODES = {"atomic", "flex", "contiguous_preferred"}
    doc_token, remaining = _parse_edit_flags(args)

    usage = "Usage: mode <task_id> <atomic|flex|contiguous_preferred> [--source <name>]"
    if len(remaining) < 2:
        print_error(usage)
        return 1

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    new_mode = remaining[1]
    if new_mode not in VALID_MODES:
        print_error(f"Invalid mode '{new_mode}'. Valid: atomic, flex, contiguous_preferred")
        return 1

    update = TaskUpdate(mode=new_mode)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' mode set to '{new_mode}'.")
    return rc


def track_command(args: list[str]) -> int:
    """
    Track command: Set which independently-scheduled timeline a task belongs to.

    Usage: track <task_id> <auto|primary|secondary> [--source <name>]

    "auto" clears any explicit override and lets chronix infer the track from
    the task's execution mode and duration at scheduling time (see
    chronix.core.tracks.resolve_track). "primary" and "secondary" pin the
    task to that lane regardless of the auto heuristic.
    """
    from chronix.core.writer import TaskUpdate

    VALID_TRACKS = {"auto", "primary", "secondary"}
    doc_token, remaining = _parse_edit_flags(args)

    usage = "Usage: track <task_id> <auto|primary|secondary> [--source <name>]"
    if len(remaining) < 2:
        print_error(usage)
        return 1

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    new_track = remaining[1]
    if new_track not in VALID_TRACKS:
        print_error(f"Invalid track '{new_track}'. Valid: auto, primary, secondary")
        return 1

    update = TaskUpdate(track=new_track)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' track set to '{new_track}'.")
    return rc


def _find_task_in_context(task_id: str) -> Optional[Task]:
    """Return the Task with the given id from the current context, or None."""
    if not _context.projects:
        return None
    from chronix.core.aggregation import TaskAggregator
    aggregator = TaskAggregator()
    for agg_task in aggregator.aggregate(_context.projects):
        if agg_task.task.id == task_id:
            return agg_task.task
    return None


# Fallback lookback when a task has no recorded `created` timestamp (e.g.
# synced before that field existed). Matches the old fixed-window behavior.
_DEFAULT_CALENDAR_SEARCH_LOOKBACK = timedelta(days=14)


def _get_calendar_task_start(task_id: str, created: Optional[datetime] = None) -> Optional[datetime]:
    """Look up the scheduled calendar start time for a task, or return None.

    Searches from the task's creation time through now, so a task's calendar
    event is still found even if it was scheduled well in the past (e.g. an
    overdue task only just salvaged) -- searching to the deadline instead of
    now would miss events created after an already-blown deadline.
    """
    try:
        from chronix.integrations.google_calendar import CalendarSyncService
        google_client = _context._ensure_google_client()
        sync_service = CalendarSyncService(auth_strategy=google_client.auth_strategy)
        search_end = datetime.now(timezone.utc)
        search_start = created if created is not None else search_end - _DEFAULT_CALENDAR_SEARCH_LOOKBACK
        return sync_service.find_task_scheduled_start(task_id, search_start, search_end)
    except Exception:
        return None


def done_command(args: list[str]) -> int:
    """
    Done command: Mark a task as complete, recording actual work duration.

    Closes any active session, computes actual_duration from all sessions,
    and marks the task complete. If no sessions exist and a calendar event
    is found, a session from the calendar start to now is recorded.

    Usage: done <task_id> [--source <name>]

    Called with no arguments, prompts for a task_id.
    """
    from chronix.core.writer import TaskUpdate
    from chronix.core.models import WorkSession
    from chronix.core.metadata import (
        KEY_ACTIVE_SINCE,
        KEY_SESSION_DISCARDED,
        KEY_ACTUAL_DURATION,
        KEY_SESSIONS,
        serialize_duration,
        serialize_sessions,
    )
    from chronix.cli.interactive_prompts import prompt_task_id

    usage = "Usage: done <task_id> [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)

    if not remaining:
        task_id = prompt_task_id("mark done")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
    else:
        task_id = remaining[0]
        if _reject_flag_as_task_id(task_id, usage):
            return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    from chronix.core.graph import TaskGraphStore

    subtask_err = TaskGraphStore(
        registry_path=getattr(getattr(config, "taxonomy", None), "registry_path", None)
    ).format_incomplete_subtasks_error(task_id)
    if subtask_err:
        print_error(subtask_err)
        return 1

    now = datetime.now(timezone.utc)

    update = TaskUpdate(completed=True)

    task = _find_task_in_context(task_id)
    if task is not None:
        sessions = list(task.sessions)

        if task.active_since is not None:
            sessions.append(WorkSession(start=task.active_since, end=now))
            update.metadata_remove.append(KEY_ACTIVE_SINCE)
        elif not sessions and not task.session_discarded:
            calendar_start = _get_calendar_task_start(task_id, created=task.created)
            if calendar_start is not None:
                sessions.append(WorkSession(start=calendar_start, end=now))
            else:
                print_warning(
                    f"No work sessions recorded for '{task_id}' and no scheduled calendar event found. "
                    f"actual_duration will not be set. "
                    f"Run 'calendar' before completing tasks to enable automatic session tracking."
                )
        if task.session_discarded:
            update.metadata_remove.append(KEY_SESSION_DISCARDED)

        if sessions:
            actual = sum((s.duration for s in sessions), timedelta())
            update.metadata[KEY_SESSIONS] = serialize_sessions(sessions, _configured_tz(config))
            update.metadata[KEY_ACTUAL_DURATION] = serialize_duration(actual)

    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' marked as done.")
    return rc


def pause_command(args: list[str]) -> int:
    """
    Pause command: Close the currently active work session.

    For the first pause, uses the task's scheduled calendar start as the
    session start time. Subsequent pauses use the active_since timestamp
    set by resume.

    Usage: pause <task_id> [--source <name>]

    Called with no arguments, prompts for a task_id.
    """
    from chronix.core.writer import TaskUpdate
    from chronix.core.models import WorkSession
    from chronix.core.metadata import (
        KEY_ACTIVE_SINCE,
        KEY_SESSION_DISCARDED,
        KEY_SESSIONS,
        serialize_sessions,
    )
    from chronix.cli.interactive_prompts import prompt_task_id

    usage = "Usage: pause <task_id> [--discard] [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)
    discard_session = "--discard" in remaining
    remaining = [a for a in remaining if a != "--discard"]

    if not remaining:
        task_id = prompt_task_id("pause")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
    else:
        task_id = remaining[0]
        if _reject_flag_as_task_id(task_id, usage):
            return 1

    task = _find_task_in_context(task_id)
    if task is None:
        print_error(f"Task '{task_id}' not found. Run 'sync' first.")
        return 1

    if (task.is_paused or task.session_discarded) and task.active_since is None:
        print_error(f"Task '{task_id}' is already paused.")
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    if discard_session:
        if task.active_since is None:
            print_error(f"Task '{task_id}' has no active session to discard.")
            return 1
        update = TaskUpdate(
            metadata={KEY_SESSION_DISCARDED: "true"},
            metadata_remove=[KEY_ACTIVE_SINCE],
        )
        rc = _run_task_update(task_id, update, doc_token)
        if rc == 0:
            print_success(f"Task '{task_id}' timer stopped (active session discarded).")
        return rc

    now = datetime.now(timezone.utc)

    if task.active_since is not None:
        session_start = task.active_since
    else:
        session_start = _get_calendar_task_start(task_id, created=task.created)
        if session_start is None:
            print_error(
                f"Task '{task_id}' has no scheduled calendar event. "
                f"Run 'calendar' first to schedule the task."
            )
            return 1

    new_session = WorkSession(start=session_start, end=now)
    sessions = task.sessions + [new_session]
    prospective_actual = sum((s.duration for s in sessions), timedelta())

    update = TaskUpdate(
        metadata={KEY_SESSIONS: serialize_sessions(sessions, _configured_tz(config))},
        metadata_remove=[KEY_ACTIVE_SINCE, KEY_SESSION_DISCARDED],
    )

    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(
            f"Task '{task_id}' paused. "
            f"Session: {format_duration(new_session.duration)}"
        )
        if prospective_actual >= task.estimated_duration:
            print_warning(
                f"Logged time ({format_duration(prospective_actual)}) has reached or exceeded "
                f"the {format_duration(task.estimated_duration)} estimate. "
                "Extend the estimate with 'duration' if more work remains, or run 'done'."
            )
    return rc


def resume_command(args: list[str]) -> int:
    """
    Resume command: Begin a new work session starting at the current time.

    Usage: resume <task_id> [--source <name>]

    Called with no arguments, prompts for a task_id.
    """
    from chronix.core.writer import TaskUpdate
    from chronix.core.metadata import KEY_ACTIVE_SINCE, KEY_SESSION_DISCARDED, serialize_active_since
    from chronix.cli.interactive_prompts import prompt_task_id

    usage = "Usage: resume <task_id> [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)

    if not remaining:
        task_id = prompt_task_id("resume")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
    else:
        task_id = remaining[0]
        if _reject_flag_as_task_id(task_id, usage):
            return 1

    task = _find_task_in_context(task_id)
    if task is None:
        print_error(f"Task '{task_id}' not found. Run 'sync' first.")
        return 1

    if task.active_since is not None:
        print_error(f"Task '{task_id}' is already active.")
        return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    now = datetime.now(timezone.utc)
    update = TaskUpdate(
        metadata={KEY_ACTIVE_SINCE: serialize_active_since(now, _configured_tz(config))},
        metadata_remove=[KEY_SESSION_DISCARDED],
    )
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' resumed.")
    return rc


def undone_command(args: list[str]) -> int:
    """
    Undone command: Mark a task as incomplete.

    Usage: undone <task_id> [--source <name>]

    Called with no arguments, prompts for a task_id.
    """
    from chronix.core.writer import TaskUpdate
    from chronix.cli.interactive_prompts import prompt_task_id

    usage = "Usage: undone <task_id> [--source <name>]"
    doc_token, remaining = _parse_edit_flags(args)

    if not remaining:
        task_id = prompt_task_id("mark incomplete")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
    else:
        task_id = remaining[0]
        if _reject_flag_as_task_id(task_id, usage):
            return 1
    update = TaskUpdate(completed=False)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' marked as incomplete.")
    return rc


def _meta_command_interactive(task_id: str, doc_token: Optional[str] = None) -> int:
    """Interactively collect key=value pairs to set, then optional keys to remove.

    Loops on plain line prompts (a key=value pair per line, blank line to
    finish) rather than the full-screen form, since metadata is an open-ended
    set of pairs rather than a fixed field list.
    """
    from chronix.core.writer import TaskUpdate

    task = _find_task_in_context(task_id)
    if task is None:
        print_error(f"Task '{task_id}' not found. Run 'sync' first.")
        return 1

    console.print(f"[cyan]Editing metadata for '{task.title}' (id={task_id})[/cyan]")
    console.print("[dim]Enter key=value pairs to set, one per line. Blank line to finish.[/dim]")

    metadata: dict[str, str] = {}
    while True:
        try:
            line = console.input("[cyan]key=value:[/cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not line:
            break
        if "=" not in line:
            print_error(f"Expected key=value, got: '{line}'")
            continue
        k, _, v = line.partition("=")
        metadata[k.strip()] = v.strip()

    console.print("[dim]Enter keys to remove, one per line. Blank line to finish.[/dim]")
    metadata_remove: list[str] = []
    while True:
        try:
            line = console.input("[cyan]remove key:[/cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not line:
            break
        metadata_remove.append(line)

    if not metadata and not metadata_remove:
        print_info("No metadata changes specified. Cancelled.")
        return 1

    update = TaskUpdate(metadata=metadata, metadata_remove=metadata_remove)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' metadata updated.")
    return rc


def meta_command(args: list[str]) -> int:
    """
    Meta command: Set or remove arbitrary metadata fields on a task.

    Usage: meta <task_id> [key=value ...] [--remove key ...] [--source <name>]

    Examples:
        meta abc123 priority=high area=work
        meta abc123 --remove priority

    Called with no arguments, prompts for a task_id then loops asking for
    key=value pairs to set (blank line to finish), one at a time.
    """
    from chronix.core.writer import TaskUpdate
    from chronix.cli.interactive_prompts import prompt_task_id

    usage = "Usage: meta <task_id> [key=value ...] [--remove key ...] [--source <name>]"

    doc_token, remaining = _parse_edit_flags(args)

    if not remaining:
        task_id = prompt_task_id("edit metadata for")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
        return _meta_command_interactive(task_id, doc_token)

    task_id = remaining[0]
    if _reject_flag_as_task_id(task_id, usage):
        return 1
    rest = remaining[1:]

    metadata: dict[str, str] = {}
    metadata_remove: list[str] = []
    i = 0
    while i < len(rest):
        if rest[i] == "--remove":
            if i + 1 >= len(rest):
                print_error("--remove requires a key")
                return 1
            metadata_remove.append(rest[i + 1])
            i += 2
        elif "=" in rest[i]:
            k, _, v = rest[i].partition("=")
            metadata[k.strip()] = v.strip()
            i += 1
        else:
            print_error(f"Expected key=value or --remove, got: '{rest[i]}'")
            return 1

    if not metadata and not metadata_remove:
        print_error("No metadata changes specified.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    update = TaskUpdate(metadata=metadata, metadata_remove=metadata_remove)
    rc = _run_task_update(task_id, update, doc_token)
    if rc == 0:
        print_success(f"Task '{task_id}' metadata updated.")
    return rc


def delete_command(args: list[str]) -> int:
    """
    Delete command: Remove a task from its source.

    Usage: delete <task_id> [--source <name>]

    Called with no arguments, prompts for a task_id, shows the task, and
    asks for confirmation before deleting.
    """
    from chronix.core.writer import TaskNotFoundError
    from chronix.cli.interactive_prompts import confirm, prompt_task_id

    usage = "Usage: delete <task_id> [--source <name>]"
    source_token, remaining = _parse_edit_flags(args)

    if not remaining:
        task_id = prompt_task_id("delete")
        if task_id is None:
            print_warning("Cancelled: a task ID is required.")
            return 1
        task = _find_task_in_context(task_id)
        if task is not None:
            console.print(f"  [yellow]{task.title}[/yellow] [dim](id={task_id})[/dim]")
        if not confirm(f"Delete task '{task_id}'?"):
            print_info("Cancelled.")
            return 1
    else:
        task_id = remaining[0]
        if _reject_flag_as_task_id(task_id, usage):
            return 1

    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1

    source = _resolve_edit_source(task_id, source_token, config)
    if source is None:
        eff_sources = config.effective_sources() if hasattr(config, "effective_sources") else config.all_sources()
        if not eff_sources:
            print_error("No sources configured.")
        else:
            print_error("Multiple sources configured for this task's project. Specify one with --source <name>")
            for s in eff_sources:
                console.print(f"  [cyan]{s.label()}[/cyan]")
        return 1

    try:
        writer = _get_task_writer(_configured_tz(config), source_type=source.type, source=source)
        writer.delete_task(source.source_id, task_id)
        _resync_project_sources(source.project_name, config)
        print_success(f"Task '{task_id}' deleted.")
        return 0
    except TaskNotFoundError:
        print_error(f"No task with id='{task_id}' found.")
        return 1
    except Exception as e:
        print_error(f"Delete failed: {e}")
        return 1


def _parse_graph_flags(
    args: list[str],
    *,
    value_flags: set[str] | frozenset[str] = frozenset(),
    bool_flags: set[str] | frozenset[str] = frozenset(),
    multi_flags: set[str] | frozenset[str] = frozenset(),
) -> tuple[list[str], dict[str, Any]]:
    """Parse --flag value, repeatable multi-flags, and --bool-flag tokens from args."""
    positionals: list[str] = []
    flags: dict[str, Any] = {}
    i = 0
    while i < len(args):
        token = args[i]
        if token in bool_flags:
            flags[token] = True
            i += 1
        elif token in multi_flags:
            if i + 1 >= len(args):
                raise ValueError(f"{token} requires a value")
            flags.setdefault(token, []).append(args[i + 1])
            i += 2
        elif token in value_flags:
            if i + 1 >= len(args):
                raise ValueError(f"{token} requires a value")
            flags[token] = args[i + 1]
            i += 2
        elif token.startswith("--") or (token.startswith("-") and len(token) > 1):
            raise ValueError(f"Unknown flag: '{token}'")
        else:
            positionals.append(token)
            i += 1
    return positionals, flags


def _configured_graph_registry_path():
    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
        return config.taxonomy.registry_path
    except Exception:
        return None


def _configured_graph_providers():
    try:
        from chronix.config import ChronixConfig
        config = _context.config or ChronixConfig.load_or_default()
        return config.get_orchestration_providers()
    except Exception:
        return None


def _graph_ensure_root_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = (
        "Usage: graph ensure-root --root-task <task_id> --title <title> "
        "--raw-prompt-file <path> [--project <project>] [--actor <actor>]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={"--root-task", "--title", "--raw-prompt-file", "--project", "--actor"},
        )
        if positionals:
            raise ValueError("graph ensure-root does not accept positional arguments")
        root_task_id = flags.get("--root-task")
        title = flags.get("--title")
        prompt_file = flags.get("--raw-prompt-file")
        if not root_task_id or not title or not prompt_file:
            raise ValueError("--root-task, --title, and --raw-prompt-file are required")
        prompt_path = Path(prompt_file)
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(prompt_path, open_flags)
        try:
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("raw prompt input must be a regular file, not a symlink")
            if stat.S_IMODE(metadata.st_mode) & 0o077:
                raise ValueError("raw prompt input file must be private (0600 or stricter)")
            with os.fdopen(fd, "r", encoding="utf-8") as prompt_stream:
                fd = -1
                raw_prompt = prompt_stream.read()
        finally:
            if fd >= 0:
                os.close(fd)
        node = TaskGraphStore(providers=_configured_graph_providers()).ensure_root_node(
            root_task_id,
            title,
            project=flags.get("--project", ""),
            raw_prompt=raw_prompt,
            actor=flags.get("--actor", "maestro"),
        )
    except (OSError, ValueError, GraphError) as error:
        print_error(str(error))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    console.print(json.dumps({"id": node["id"], "root_task_id": root_task_id, "raw_prompt_saved": True}))
    return 0


def _graph_prompt_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = "Usage: graph prompt --root-task <task_id> --output-file <private_path>"
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={"--root-task", "--output-file"},
        )
        if positionals:
            raise ValueError("graph prompt does not accept positional arguments")
        root_task_id = flags.get("--root-task")
        output_file = flags.get("--output-file")
        if not root_task_id or not output_file:
            raise ValueError("--root-task and --output-file are required")
        raw_prompt = TaskGraphStore(providers=_configured_graph_providers()).get_raw_prompt_for_root_task(root_task_id)
        if not raw_prompt:
            raise ValueError("root task has no saved raw prompt")
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        import tempfile

        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".chronix-prompt-", dir=str(output_path.parent))
        try:
            os.fchmod(tmp_fd, 0o600)
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as output:
                tmp_fd = -1
                output.write(raw_prompt)
                output.flush()
                os.fsync(output.fileno())
            os.link(tmp_name, output_path)
        finally:
            if tmp_fd >= 0:
                os.close(tmp_fd)
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
    except (OSError, ValueError, GraphError) as error:
        print_error(str(error))
        console.print(f"[dim]{usage}[/dim]")
        return 1
    console.print(json.dumps({"raw_prompt_written": True}))
    return 0


def _graph_add_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = (
        "Usage: graph add <title> [--project <p>] [--category <directory|non_directory|no_project>] "
        "[--parent <id>] [--discovered-from <id>] [--depends <id1,id2>] [--root-task <task_id>] "
        "[--plan <text>] [--assignee <name>] "
        "[--delegation-mode <human|provider_agent|internal_subagent>] "
        "[--provider <name>] [--orchestration-id <id>] [--assigned-agent <agent>] "
        "[--provider-id <id>] [--provider-session-id <id>] [--conversation-url <url>] "
        "[--identity-discovery-method <method>] [--identity-match-score <0..1>] "
        "[--identity-verified-at <ISO-8601>] [--status <s>]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--project",
                "--category",
                "--task-category",
                "--parent",
                "--discovered-from",
                "--depends",
                "--root-task",
                "--plan",
                "--assignee",
                "--delegation-mode",
                "--provider",
                "--orchestration-provider",
                "--orchestration-id",
                "--assigned-agent",
                "--pr-url",
                "--provider-id",
                "--provider-session-id",
                "--conversation-url",
                "--identity-discovery-method",
                "--identity-match-score",
                "--identity-verified-at",
                "--status",
                "--actor",
                "--reason",
            },
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    title = " ".join(positionals).strip()
    if not title:
        print_error("Title is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    depends_raw = flags.get("--depends", "")
    depends_on = [d.strip() for d in depends_raw.split(",") if d.strip()] if depends_raw else None
    provider = flags.get("--provider") or flags.get("--orchestration-provider")
    task_category = flags.get("--category") or flags.get("--task-category")

    store = TaskGraphStore(
        providers=_configured_graph_providers(),
        registry_path=_configured_graph_registry_path(),
    )
    try:
        node = store.create_node(
            title,
            project=flags.get("--project", ""),
            task_category=task_category,
            parent_id=flags.get("--parent"),
            discovered_from=flags.get("--discovered-from"),
            depends_on=depends_on,
            root_task_id=flags.get("--root-task"),
            plan=flags.get("--plan", ""),
            status=flags.get("--status", "pending"),
            assignee=flags.get("--assignee"),
            delegation_mode=flags.get("--delegation-mode"),
            orchestration_provider=provider,
            orchestration_id=flags.get("--orchestration-id"),
            assigned_agent=flags.get("--assigned-agent"),
            pr_url=flags.get("--pr-url"),
            provider_id=flags.get("--provider-id"),
            provider_session_id=flags.get("--provider-session-id"),
            conversation_url=flags.get("--conversation-url"),
            identity_discovery_method=flags.get("--identity-discovery-method"),
            identity_match_score=flags.get("--identity-match-score"),
            identity_verified_at=flags.get("--identity-verified-at"),
            actor=flags.get("--actor", "user"),
            reason=flags.get("--reason", "created"),
        )
    except GraphError as e:
        print_error(str(e))
        return 1

    print_success(
        f"Created graph node [{node['id']}] {node['title']} "
        f"(category={node['task_category']}, v{node['version']})"
    )
    return 0


def _graph_update_command(args: list[str]) -> int:
    from chronix.core.graph import _UNSET, GraphError, TaskGraphStore

    usage = (
        "Usage: graph update <id> [--title <t>] [--status <s>] [--plan <text>] "
        "[--parent <id>] [--assignee <name>] "
        "[--delegation-mode <human|provider_agent|internal_subagent>] "
        "[--provider <name>] [--orchestration-id <id>] [--assigned-agent <agent>] "
        "[--provider-id <id>] [--provider-session-id <id>] [--conversation-url <url>] "
        "[--identity-discovery-method <method>] [--identity-match-score <0..1>] "
        "[--identity-verified-at <ISO-8601>] [--project <p>] [--root-task <id>] [--reason <why>] [--notify]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--title",
                "--status",
                "--plan",
                "--parent",
                "--assignee",
                "--delegation-mode",
                "--provider",
                "--orchestration-provider",
                "--orchestration-id",
                "--assigned-agent",
                "--pr-url",
                "--provider-id",
                "--provider-session-id",
                "--conversation-url",
                "--identity-discovery-method",
                "--identity-match-score",
                "--identity-verified-at",
                "--project",
                "--category",
                "--task-category",
                "--root-task",
                "--reason",
                "--actor",
            },
            bool_flags={"--notify"},
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if not positionals:
        print_error("Node ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    node_id = positionals[0]
    kwargs: dict[str, Any] = {
        "reason": flags.get("--reason", ""),
        "actor": flags.get("--actor", "user"),
    }
    if "--title" in flags:
        kwargs["title"] = flags["--title"]
    if "--status" in flags:
        kwargs["status"] = flags["--status"]
    if "--plan" in flags:
        kwargs["plan"] = flags["--plan"]
    if "--parent" in flags:
        kwargs["parent_id"] = None if flags["--parent"] in ("-", "none", "") else flags["--parent"]
    if "--assignee" in flags:
        kwargs["assignee"] = None if flags["--assignee"] in ("-", "none", "") else flags["--assignee"]
    if "--delegation-mode" in flags:
        kwargs["delegation_mode"] = (
            None if flags["--delegation-mode"] in ("-", "none", "") else flags["--delegation-mode"]
        )
    if "--provider" in flags or "--orchestration-provider" in flags:
        raw_prov = flags.get("--provider", flags.get("--orchestration-provider", ""))
        kwargs["orchestration_provider"] = None if raw_prov in ("-", "none", "") else raw_prov
    if "--orchestration-id" in flags:
        kwargs["orchestration_id"] = (
            None if flags["--orchestration-id"] in ("-", "none", "") else flags["--orchestration-id"]
        )
    if "--assigned-agent" in flags:
        kwargs["assigned_agent"] = (
            None if flags["--assigned-agent"] in ("-", "none", "") else flags["--assigned-agent"]
        )
    if "--checklist-file" in flags or "--checklist-json" in flags:
        import json as _json
        from pathlib import Path as _Path

        try:
            raw_text = (
                _Path(flags["--checklist-file"]).expanduser().read_text(encoding="utf-8")
                if "--checklist-file" in flags
                else flags["--checklist-json"]
            )
            kwargs["checklist"] = _json.loads(raw_text)
        except (OSError, ValueError) as exc:
            print_error(f"Invalid checklist JSON: {exc}")
            return 1
    if "--pr-url" in flags:
        kwargs["pr_url"] = (
            None if flags["--pr-url"] in ("-", "none", "") else flags["--pr-url"]
        )
    for flag, field in (
        ("--provider-id", "provider_id"),
        ("--provider-session-id", "provider_session_id"),
        ("--conversation-url", "conversation_url"),
        ("--identity-discovery-method", "identity_discovery_method"),
        ("--identity-verified-at", "identity_verified_at"),
    ):
        if flag in flags:
            kwargs[field] = None if flags[flag] in ("-", "none", "") else flags[flag]
    if "--identity-match-score" in flags:
        kwargs["identity_match_score"] = flags["--identity-match-score"]
    if "--project" in flags:
        kwargs["project"] = flags["--project"]
    if "--category" in flags or "--task-category" in flags:
        raw_cat = flags.get("--category", flags.get("--task-category", ""))
        kwargs["task_category"] = None if raw_cat in ("-", "auto", "") else raw_cat
    if "--root-task" in flags:
        kwargs["root_task_id"] = None if flags["--root-task"] in ("-", "none", "") else flags["--root-task"]

    store = TaskGraphStore(
        providers=_configured_graph_providers(),
        registry_path=_configured_graph_registry_path(),
    )
    try:
        node = store.update_node(node_id, **kwargs)
    except GraphError as e:
        print_error(str(e))
        return 1

    print_success(
        f"Updated [{node['id']}] {node['title']} [status={node['status']}, v{node['version']}]"
    )

    status_became_blocked = kwargs.get("status") == "blocked"
    explicit_notify = bool(flags.get("--notify", False))
    if node["status"] == "blocked" and (status_became_blocked or explicit_notify):
        try:
            from chronix.config import ChronixConfig
            from chronix.integrations.notify import NotifyClient

            config = ChronixConfig.load_or_default()
            should_notify = (
                (config.notify.enabled and config.notify.notify_on_blocked)
                or explicit_notify
            )
            if should_notify:
                client = NotifyClient(config.notify)
                result = client.send_task_blocked(node, reason=kwargs.get("reason", ""))
                if result.get("skipped"):
                    if explicit_notify:
                        print_warning("Notify is disabled in configuration; skipped WhatsApp alert.")
                else:
                    print_info(f"Sent WhatsApp alert for blocked node [{node['id']}].")
        except Exception as exc:
            print_warning(f"Failed to send blocked-task WhatsApp alert: {exc}")

    return 0


def _graph_checklist_command(args: list[str]) -> int:
    """Manage checklist templates and validated submissions for graph nodes."""
    import json as _json
    from pathlib import Path as _Path

    from chronix.core.graph import GraphError, TaskGraphStore

    usage = (
        "Usage: graph checklist <template|submit|show> <node_id> "
        "[--file <path>] [--json <json>] [--actor <actor>]"
    )
    if len(args) < 2:
        print_error(usage)
        return 1

    action = args[0]
    try:
        positionals, flags = _parse_graph_flags(
            args[1:],
            value_flags={"--file", "--json", "--actor"},
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if not positionals:
        print_error("Node ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1
    node_id = positionals[0]
    store = TaskGraphStore()

    try:
        if action == "template":
            tpl = store.get_checklist_template(node_id)
            print(_json.dumps(tpl, indent=2, sort_keys=True))
            return 0
        if action == "show":
            latest = store.get_latest_checklist(node_id)
            print(_json.dumps(latest, indent=2, sort_keys=True))
            return 0
        if action == "submit":
            if "--file" in flags:
                raw_text = _Path(flags["--file"]).expanduser().read_text(encoding="utf-8")
            elif "--json" in flags:
                raw_text = flags["--json"]
            else:
                print_error("Provide --file <path> or --json <json> to submit a checklist.")
                return 1
            payload = _json.loads(raw_text)
            res = store.submit_checklist(
                node_id,
                payload,
                actor=flags.get("--actor", "agent"),
            )
            print(_json.dumps(res, indent=2, sort_keys=True))
            return 0
        print_error(f"Unknown checklist action '{action}'. Expected: template, submit, show")
        return 1
    except (OSError, ValueError, GraphError) as exc:
        print_error(str(exc))
        return 1


def _graph_done_command(args: list[str]) -> int:
    """Shortcut for marking a graph subtask done with required actor/delegation metadata."""
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = (
        "Usage: graph done <id> [--delegation-mode <human|provider_agent|internal_subagent>] "
        "[--provider <name>] [--orchestration-id <id>] [--assigned-agent <agent>] "
        "[--assignee <name>] [--checklist-file <path>] [--checklist-json <json>] "
        "[--reason <why>] [--actor <actor>]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--delegation-mode",
                "--provider",
                "--orchestration-provider",
                "--orchestration-id",
                "--assigned-agent",
                "--pr-url",
                "--assignee",
                "--checklist-file",
                "--checklist-json",
                "--reason",
                "--actor",
            },
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if not positionals:
        print_error("Node ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    node_id = positionals[0]
    kwargs: dict[str, Any] = {
        "status": "done",
        "reason": flags.get("--reason", "completed"),
        "actor": flags.get("--actor", "user"),
    }
    if "--assignee" in flags:
        kwargs["assignee"] = None if flags["--assignee"] in ("-", "none", "") else flags["--assignee"]
    if "--delegation-mode" in flags:
        kwargs["delegation_mode"] = (
            None if flags["--delegation-mode"] in ("-", "none", "") else flags["--delegation-mode"]
        )
    if "--provider" in flags or "--orchestration-provider" in flags:
        raw_prov = flags.get("--provider", flags.get("--orchestration-provider", ""))
        kwargs["orchestration_provider"] = None if raw_prov in ("-", "none", "") else raw_prov
    if "--orchestration-id" in flags:
        kwargs["orchestration_id"] = (
            None if flags["--orchestration-id"] in ("-", "none", "") else flags["--orchestration-id"]
        )
    if "--assigned-agent" in flags:
        kwargs["assigned_agent"] = (
            None if flags["--assigned-agent"] in ("-", "none", "") else flags["--assigned-agent"]
        )
    if "--checklist-file" in flags or "--checklist-json" in flags:
        import json as _json
        from pathlib import Path as _Path

        try:
            raw_text = (
                _Path(flags["--checklist-file"]).expanduser().read_text(encoding="utf-8")
                if "--checklist-file" in flags
                else flags["--checklist-json"]
            )
            kwargs["checklist"] = _json.loads(raw_text)
        except (OSError, ValueError) as exc:
            print_error(f"Invalid checklist JSON: {exc}")
            return 1
    if "--pr-url" in flags:
        kwargs["pr_url"] = (
            None if flags["--pr-url"] in ("-", "none", "") else flags["--pr-url"]
        )

    store = TaskGraphStore(
        providers=_configured_graph_providers(),
        registry_path=_configured_graph_registry_path(),
    )
    try:
        node = store.update_node(node_id, **kwargs)
    except GraphError as e:
        print_error(str(e))
        return 1

    print_success(
        f"Marked done [{node['id']}] {node['title']} [v{node['version']}]"
    )
    return 0


def _graph_show_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = "Usage: graph show [<id>] [--project <p>] [--category <directory|non_directory|no_project>] [--mermaid]"
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={"--project", "--category", "--task-category"},
            bool_flags={"--mermaid"},
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    root_id = positionals[0] if positionals else None
    project = flags.get("--project")
    task_category = flags.get("--category") or flags.get("--task-category")
    as_mermaid = bool(flags.get("--mermaid", False))

    store = TaskGraphStore(registry_path=_configured_graph_registry_path())
    try:
        if as_mermaid:
            output = store.export_mermaid(
                root_id=root_id, project=project, task_category=task_category
            )
        else:
            output = store.render_tree_text(
                root_id=root_id, project=project, task_category=task_category
            )
    except GraphError as e:
        print_error(str(e))
        return 1

    console.print(output, markup=False)
    return 0


def _graph_history_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = "Usage: graph history <id>"
    if not args or args[0].startswith("--"):
        print_error("Node ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    node_id = args[0]
    store = TaskGraphStore(registry_path=_configured_graph_registry_path())
    try:
        node = store.get_node(node_id)
        revisions = store.get_history(node_id)
    except GraphError as e:
        print_error(str(e))
        return 1

    assert node is not None
    console.print(f"[bold]Evolution history for [{node['id']}] {node['title']}[/bold]")
    for rev in revisions:
        reason_part = f" — {rev['reason']}" if rev["reason"] else ""
        console.print(
            f"  [cyan]v{rev['version']}[/cyan] [dim]{rev['changed_at']}[/dim] "
            f"({rev['actor']}){reason_part}"
        )
        for field, diff in rev["changes"].items():
            old_val = diff.get("from")
            new_val = diff.get("to")
            console.print(f"      {field}: {old_val!r} → {new_val!r}", markup=False)
    return 0


def _graph_ready_command(args: list[str]) -> int:
    from chronix.core.graph import GraphError, TaskGraphStore

    usage = "Usage: graph ready [--project <p>] [--root-task <task_id>] [--category <directory|non_directory|no_project>]"
    try:
        _, flags = _parse_graph_flags(
            args, value_flags={"--project", "--root-task", "--category", "--task-category"}
        )
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    task_category = flags.get("--category") or flags.get("--task-category")
    store = TaskGraphStore(registry_path=_configured_graph_registry_path())
    try:
        ready = store.get_ready_nodes(
            project=flags.get("--project"),
            task_category=task_category,
            root_task_id=flags.get("--root-task"),
        )
    except GraphError as e:
        print_error(str(e))
        return 1

    if not ready:
        print_info("No ready nodes.")
        return 0

    console.print(f"[bold]Ready nodes ({len(ready)}):[/bold]")
    for node in ready:
        proj = f" [{node['project']}]" if node["project"] else ""
        cat = (
            f" ({node['task_category']})"
            if node.get("task_category") in ("non_directory", "no_project")
            else ""
        )
        assignee = f" @{node['assignee']}" if node.get("assignee") else ""
        ver = f" v{node['version']}" if node["version"] > 1 else ""
        console.print(
            f"  ○ [{node['id']}] {node['title']}{proj}{cat}{assignee}{ver}",
            markup=False,
        )
    return 0


def _graph_card_command(args: list[str]) -> int:
    import json
    import math
    import sqlite3
    import sys
    import time

    from rich.live import Live

    from chronix.core.graph import GraphError, TaskGraphStore
    from chronix.core.progress_card import (
        build_progress_snapshot,
        render_progress_card_rich,
    )

    usage = "Usage: graph card [<id>] [--root-task <task_id>] [--project <p>] [--json] [--watch <seconds>]"
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={"--root-task", "--project", "--watch"},
            bool_flags={"--json"},
        )
        if len(positionals) > 1:
            raise ValueError("graph card accepts at most one optional node ID")
    except ValueError as e:
        print_error(str(e))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    root_id = positionals[0] if positionals else None
    root_task_id = flags.get("--root-task")
    project = flags.get("--project")
    as_json = bool(flags.get("--json"))
    watch_raw = flags.get("--watch")
    watch_interval: Optional[float] = None
    if watch_raw is not None:
        try:
            watch_interval = float(watch_raw)
            if not math.isfinite(watch_interval) or watch_interval <= 0 or watch_interval > 86400:
                raise ValueError("--watch interval must be a finite number in (0, 86400]")
        except ValueError as e:
            print_error(f"Invalid --watch value: {e}")
            return 1

    def _load() -> dict:
        store = TaskGraphStore()
        return build_progress_snapshot(
            store,
            root_id=root_id,
            root_task_id=root_task_id,
            project=project,
        )

    try:
        snapshot = _load()
    except (GraphError, sqlite3.Error, OSError) as e:
        print_error(str(e))
        return 1

    if as_json:
        sys.stdout.write(json.dumps(snapshot, indent=2) + "\n")
        return 0

    if watch_interval is None:
        console.print(render_progress_card_rich(snapshot))
        return 0

    try:
        with Live(render_progress_card_rich(snapshot), console=console, refresh_per_second=4) as live:
            while True:
                time.sleep(watch_interval)
                try:
                    snapshot = _load()
                    live.update(render_progress_card_rich(snapshot))
                except (GraphError, sqlite3.Error, OSError) as exc:
                    live.update(render_progress_card_rich(snapshot, error_note=str(exc)))
    except KeyboardInterrupt:
        return 0


def graph_command(args: list[str]) -> int:
    """
    Graph command: Progressive subtask DAG and task evolution history.

    Subcommands:
      graph add <title> [--project <p>] [--parent <id>] [--discovered-from <id>]
                [--depends <id1,id2>] [--root-task <task_id>] [--plan <text>] [--assignee <name>]
      graph update <id> [--title <t>] [--status <s>] [--plan <text>]
                   [--parent <id>] [--assignee <name>] [--reason <why>]
      graph show [<id>] [--project <p>] [--mermaid]
      graph card [<id>] [--root-task <task_id>] [--project <p>] [--json] [--watch <seconds>]
      graph history <id>
      graph ready [--project <p>]
    """
    if not args or args[0] in ("-h", "--help", "help"):
        console.print("[bold]Usage:[/bold]")
        console.print("  graph ensure-root --root-task <task_id> --title <title> --raw-prompt-file <private_path>")
        console.print("  graph prompt --root-task <task_id> --output-file <private_path>")
        console.print("  graph add <title> [--project <p>] [--category <directory|non_directory|no_project>] [--parent <id>] [--discovered-from <id>] [--depends <id1,id2>] [--root-task <task_id>] [--plan <text>] [--assignee <name>] [--delegation-mode <m>] [--provider <p>] [--orchestration-id <oid>] [--assigned-agent <a>]")
        console.print("  graph update <id> [--title <t>] [--status <s>] [--plan <text>] [--parent <id>] [--assignee <name>] [--delegation-mode <m>] [--provider <p>] [--orchestration-id <oid>] [--assigned-agent <a>] [--project <p>] [--category <c>] [--reason <why>]")
        console.print("  graph done <id> [--delegation-mode <m>] [--provider <p>] [--orchestration-id <oid>] [--assigned-agent <a>] [--assignee <name>] [--checklist-file <path>] [--checklist-json <json>] [--reason <why>]")
        console.print("  graph checklist <template|submit|show> <node_id> [--file <path>] [--json <json>] [--actor <actor>]")
        console.print("  graph show [<id>] [--project <p>] [--category <directory|non_directory|no_project>] [--mermaid]")
        console.print("  graph card [<id>] [--root-task <task_id>] [--project <p>] [--json] [--watch <seconds>]")
        console.print("  graph history <id>")
        console.print("  graph ready [--project <p>] [--category <directory|non_directory|no_project>]")
        return 0

    subcmd, rest = args[0], args[1:]
    handlers = {
        "add": _graph_add_command,
        "ensure-root": _graph_ensure_root_command,
        "prompt": _graph_prompt_command,
        "update": _graph_update_command,
        "done": _graph_done_command,
        "checklist": _graph_checklist_command,
        "show": _graph_show_command,
        "card": _graph_card_command,
        "history": _graph_history_command,
        "ready": _graph_ready_command,
    }
    handler = handlers.get(subcmd)
    if handler is None:
        print_error(f"Unknown graph subcommand: '{subcmd}'. Expected: add, ensure-root, update, done, show, card, history, ready")
        return 1
    return handler(rest)


def _notify_status_command(args: list[str]) -> int:
    from chronix.config import ChronixConfig
    from chronix.integrations.notify import NotifyClient

    if args:
        print_error("Usage: notify status")
        return 1

    try:
        config = ChronixConfig.load_or_default()
    except Exception as exc:
        print_error(f"Failed to load configuration: {exc}")
        return 1

    notify_cfg = config.notify
    client = NotifyClient(notify_cfg)

    if notify_cfg.api_key:
        api_key_state = "configured (config)"
    elif notify_cfg.effective_api_key():
        api_key_state = "configured (NOTIFY_API_KEY env)"
    else:
        api_key_state = "not set"

    console.print("[bold]Notify Gateway Status[/bold]")
    console.print(f"  Enabled:           {notify_cfg.enabled}")
    console.print(f"  Configured:        {client.is_configured()}")
    console.print(f"  API URL:           {notify_cfg.effective_api_url()}")
    console.print(f"  API Key:           {api_key_state}")
    console.print(f"  Source:            {notify_cfg.source}")
    console.print(f"  Recipient:         {notify_cfg.recipient or '(default allowlist)'}")
    console.print(f"  Notify on blocked: {notify_cfg.notify_on_blocked}")
    return 0


def _notify_send_command(args: list[str]) -> int:
    from chronix.config import ChronixConfig
    from chronix.integrations.notify import VALID_TEMPLATES, NotifyClient, NotifyError

    usage = (
        "Usage: notify send <title> <body> "
        "[--template alert|event|message|health] [--key <idempotency_key>] [--recipient <phone>]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={"--template", "--key", "--recipient", "--source"},
        )
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if len(positionals) < 2:
        print_error("Both <title> and <body> are required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    title = positionals[0]
    body = " ".join(positionals[1:])
    template = flags.get("--template", "alert")
    if template not in VALID_TEMPLATES:
        print_error(f"Invalid template '{template}'. Expected one of: {', '.join(VALID_TEMPLATES)}")
        return 1

    try:
        config = ChronixConfig.load_or_default()
        client = NotifyClient(config.notify)
        result = client.send(
            template,
            title,
            body,
            idempotency_key=flags.get("--key"),
            recipient=flags.get("--recipient"),
            source=flags.get("--source"),
        )
    except NotifyError as exc:
        print_error(str(exc))
        return 1
    except Exception as exc:
        print_error(f"Failed to send notification: {exc}")
        return 1

    if result.get("skipped"):
        print_warning("Notify is disabled in configuration; notification was skipped.")
        return 0

    notif_id = result.get("id") or result.get("notificationId")
    if notif_id:
        print_success(f"Notification sent via template '{template}' (id={notif_id}).")
    else:
        print_success(f"Notification sent via template '{template}'.")
    return 0


def notify_command(args: list[str]) -> int:
    """
    Notify command: Inspect Notify gateway status or send WhatsApp notifications.

    Subcommands:
      notify status
      notify send <title> <body> [--template alert|event|message|health] [--key <idempotency_key>]
    """
    if not args or args[0] in ("-h", "--help", "help"):
        console.print("[bold]Usage:[/bold]")
        console.print("  notify status")
        console.print(
            "  notify send <title> <body> [--template alert|event|message|health] [--key <idempotency_key>]"
        )
        return 0

    subcmd, rest = args[0], args[1:]
    handlers = {
        "status": _notify_status_command,
        "send": _notify_send_command,
    }
    handler = handlers.get(subcmd)
    if handler is None:
        print_error(f"Unknown notify subcommand: '{subcmd}'. Expected: status, send")
        return 1
    return handler(rest)


def status_command(args: list[str]) -> int:
    """Show the at-a-glance Chronix terminal cockpit. Usage: status"""
    if args:
        print_error("status command takes no arguments")
        return 1
    if not _context.projects:
        print_warning("No projects loaded. Run 'sync' first.")
        return 1

    try:
        from chronix.config import ChronixConfig

        config = _context.config or ChronixConfig.load_or_default()
        tz = ZoneInfo(config.scheduling.timezone)
        now = datetime.now(tz)

        primary, secondary, work_start, work_end, _ = _generate_today_schedules()
        aggregator = TaskAggregator()
        aggregated = aggregator.aggregate(_context.projects)
        pool = aggregator.get_task_pool(aggregated)
        incomplete = [t for t in pool if not t.completed]
        completed = [t for t in pool if t.completed]
        active_tasks = [t for t in incomplete if t.is_active]
        overdue_count = sum(
            1 for t in incomplete if t.effective_deadline is not None and t.effective_deadline < now
        )

        primary_sched = sum((st.end - st.start for st in primary.scheduled_tasks), timedelta())
        blocked = sum((b.end - b.start for b in primary.blocked_time), timedelta())
        available = max(timedelta(), (work_end - work_start) - blocked)

        print_status_dashboard(
            now=now,
            tz_name=config.scheduling.timezone,
            work_window=f"{work_start.strftime('%H:%M')}–{work_end.strftime('%H:%M')}",
            active_tasks=active_tasks,
            next_primary=primary.scheduled_tasks[0] if primary.scheduled_tasks else None,
            next_secondary=secondary.scheduled_tasks[0] if secondary.scheduled_tasks else None,
            primary_scheduled=primary_sched,
            primary_available=available,
            incomplete_count=len(incomplete),
            completed_count=len(completed),
            overdue_count=overdue_count,
            conflict_count=len(aggregator.get_conflicts()),
            paused_blocks_count=len(_context.disabled_blocks),
            last_sync=_context.last_sync,
        )
        return 0
    except Exception as e:
        print_error(f"Failed to render status: {e}")
        return 1


def next_command(args: list[str]) -> int:
    """Show the active work session and immediate next scheduled task(s). Usage: next"""
    if args:
        print_error("next command takes no arguments")
        return 1
    if not _context.projects:
        print_warning("No projects loaded. Run 'sync' first.")
        return 1

    try:
        from rich.markup import escape

        primary, secondary, *_ = _generate_today_schedules()
        aggregator = TaskAggregator()
        pool = aggregator.get_task_pool(aggregator.aggregate(_context.projects))
        active = [t for t in pool if not t.completed and t.is_active]

        console.print()
        if active:
            t = active[0]
            elapsed = t.compute_actual_duration()
            if t.active_since:
                elapsed += max(datetime.now(timezone.utc) - t.active_since, timedelta())
            console.print(
                f"  [live]● LIVE[/live]       [ink.bold]{escape(t.title)}[/ink.bold]  "
                f"[primary]#{t.id}[/primary]  [muted]({format_duration(elapsed)} / {format_duration(t.estimated_duration)})[/muted]"
            )
        if primary.scheduled_tasks:
            st = primary.scheduled_tasks[0]
            console.print(
                f"  [primary.bold]◆ PRIMARY[/primary.bold]    [primary]{st.start.strftime('%H:%M')}–{st.end.strftime('%H:%M')}[/primary]  "
                f"[ink.bold]{escape(st.task.title)}[/ink.bold]  [muted]#{st.task.id} · {format_duration(st.end - st.start)}[/muted]"
            )
        else:
            console.print("  [primary.bold]◆ PRIMARY[/primary.bold]    [muted]No remaining primary tasks today[/muted]")

        if secondary.scheduled_tasks:
            st = secondary.scheduled_tasks[0]
            console.print(
                f"  [secondary.bold]◇ SECONDARY[/secondary.bold]  [secondary]{st.start.strftime('%H:%M')}–{st.end.strftime('%H:%M')}[/secondary]  "
                f"[ink]{escape(st.task.title)}[/ink]  [muted]#{st.task.id} · {format_duration(st.end - st.start)}[/muted]"
            )
        else:
            console.print("  [secondary.bold]◇ SECONDARY[/secondary.bold]  [muted]No remaining secondary tasks today[/muted]")
        console.print()
        return 0
    except Exception as e:
        print_error(f"Failed to resolve next task: {e}")
        return 1


def tasks_command(args: list[str]) -> int:
    """Unified searchable task browser across all synced projects.

    Usage: tasks [--project NAME] [--status incomplete|complete|all]
                 [--track primary|secondary] [--mode atomic|flex|contiguous_preferred]
                 [--search QUERY] [--limit N]
    """
    from chronix.core.tracks import resolve_track

    if not _context.projects:
        print_warning("No projects loaded. Run 'sync' first.")
        return 1

    project_filter = None
    category_filter = None
    status = "incomplete"
    track_filter = None
    mode_filter = None
    search_query = None
    limit = 30

    from chronix.core.taxonomy import classify_project, load_taxonomy, validate_task_category

    i = 0
    while i < len(args):
        flag = args[i]
        if flag in ("--project", "-p") and i + 1 < len(args):
            project_filter = args[i + 1]
            i += 2
        elif flag in ("--category", "--task-category") and i + 1 < len(args):
            try:
                category_filter = validate_task_category(args[i + 1])
            except ValueError as e:
                print_error(str(e))
                return 1
            i += 2
        elif flag in ("--status", "-s") and i + 1 < len(args):
            status = args[i + 1]
            if status not in ("incomplete", "complete", "all"):
                print_error(f"Invalid status '{status}'. Valid: incomplete, complete, all")
                return 1
            i += 2
        elif flag == "--track" and i + 1 < len(args):
            track_filter = args[i + 1]
            if track_filter not in ("primary", "secondary"):
                print_error(f"Invalid track '{track_filter}'. Valid: primary, secondary")
                return 1
            i += 2
        elif flag == "--mode" and i + 1 < len(args):
            mode_filter = args[i + 1]
            if mode_filter not in ("atomic", "flex", "contiguous_preferred"):
                print_error(f"Invalid mode '{mode_filter}'. Valid: atomic, flex, contiguous_preferred")
                return 1
            i += 2
        elif flag in ("--search", "-q") and i + 1 < len(args):
            search_query = args[i + 1]
            i += 2
        elif flag == "--limit" and i + 1 < len(args):
            try:
                limit = int(args[i + 1])
                if limit < 1:
                    raise ValueError
            except ValueError:
                print_error("--limit must be a positive integer")
                return 1
            i += 2
        else:
            print_error(f"Unknown argument: {flag}")
            return 1

    aggregator = TaskAggregator()
    pool = aggregator.get_task_pool(aggregator.aggregate(_context.projects))
    incomplete = [t for t in pool if not t.completed]
    queue_map = {t.id: idx + 1 for idx, t in enumerate(incomplete) if t.id}

    filtered = list(pool)
    if status == "incomplete":
        filtered = [t for t in filtered if not t.completed]
    elif status == "complete":
        filtered = [t for t in filtered if t.completed]
    if project_filter is not None:
        taxonomy = _context.config.get_taxonomy() if _context.config is not None else load_taxonomy()
        if taxonomy.is_no_project(project_filter):
            filtered = [
                t
                for t in filtered
                if (t.task_category or taxonomy.classify(t.project)) == "no_project"
            ]
        else:
            target_proj = project_filter.strip().lower()
            canonical = taxonomy.canonicalize_project(project_filter).lower()
            matching_names = {target_proj, canonical}
            if _context.config is not None and hasattr(_context.config, "resolve_project_name"):
                resolved_proj = _context.config.resolve_project_name(project_filter)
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
    if category_filter:
        taxonomy = _context.config.get_taxonomy() if _context.config is not None else load_taxonomy()
        filtered = [
            t
            for t in filtered
            if (t.task_category or taxonomy.classify(t.project)) == category_filter
        ]
    if track_filter:
        filtered = [t for t in filtered if resolve_track(t) == track_filter]
    if mode_filter:
        filtered = [t for t in filtered if t.execution_mode == mode_filter]
    if search_query:
        needle = search_query.lower()
        filtered = [
            t
            for t in filtered
            if needle in (t.title or "").lower()
            or needle in (t.id or "").lower()
            or needle in (t.description or "").lower()
            or needle in (t.project or "").lower()
        ]

    console.print()
    total = len(filtered)
    shown = filtered[:limit]
    if not shown:
        print_info("No tasks match your filters.")
        console.print()
        return 0

    print_task_table(shown, show_project=True, queue_map=queue_map)
    if total > limit:
        console.print(f"[muted]Showing {limit} of {total} matching tasks · use --limit {total} to view all.[/muted]")
    else:
        console.print(f"[muted]{total} matching task(s).[/muted]")
    console.print()
    return 0


def web_command(args: list[str]) -> int:
    """Launch the Chronix Web UI & local HTTP API server.

    Usage: web [--host 127.0.0.1] [--port 8766] [--open] [--demo]
    """
    import os
    from chronix.api.server import run_server

    host = os.environ.get("CHRONIX_API_HOST", "127.0.0.1")
    port = int(os.environ.get("CHRONIX_API_PORT", "8766"))
    open_browser = False
    demo = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--host" and i + 1 < len(args):
            host = args[i + 1]
            i += 2
        elif arg == "--port" and i + 1 < len(args):
            try:
                port = int(args[i + 1])
            except ValueError:
                print_error(f"Invalid port: '{args[i + 1]}'")
                return 1
            i += 2
        elif arg == "--open":
            open_browser = True
            i += 1
        elif arg == "--demo":
            demo = True
            i += 1
        else:
            print_error(f"Unknown argument: {arg}")
            console.print("[muted]Usage: web [--host 127.0.0.1] [--port 8766] [--open] [--demo][/muted]")
            return 1

    url = f"http://{host}:{port}"
    print_web_banner(url, demo=demo)
    try:
        run_server(host=host, port=port, demo=demo, open_browser=open_browser)
        return 0
    except OSError as e:
        print_error(f"Unable to bind {host}:{port} — {e}")
        return 1


def _emit_json(payload: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0


def _collect_list_flag_values(
    flags: dict[str, Any], singular_flag: str, plural_flag: str
) -> Optional[list[str]]:
    if singular_flag not in flags and plural_flag not in flags:
        return None
    raw_entries: list[str] = list(flags.get(singular_flag, []))
    if plural_flag in flags:
        raw_plural = flags[plural_flag]
        if raw_plural.strip() in ("", "-"):
            if not raw_entries:
                return []
        else:
            raw_entries.append(raw_plural)
    items: list[str] = []
    seen: set[str] = set()
    for entry in raw_entries:
        for part in entry.split(","):
            item = part.strip()
            if not item or item == "-" or item in seen:
                continue
            seen.add(item)
            items.append(item)
    return items


def _parse_council_verdict_arg(raw: str) -> Any:
    stripped = raw.strip()
    if stripped in ("", "-"):
        return ""
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return stripped


def _normalize_clearable_text(raw: str) -> str:
    return "" if raw.strip() == "-" else raw


def _parse_int_flag(
    flags: dict[str, Any], flag_name: str, *, minimum: int = 0
) -> Optional[int]:
    if flag_name not in flags:
        return None
    try:
        value = int(flags[flag_name])
    except ValueError as exc:
        raise ValueError(f"{flag_name} must be an integer.") from exc
    if value < minimum:
        raise ValueError(f"{flag_name} must be >= {minimum}.")
    return value


def _build_issue_store():
    from chronix.core.issues import IssueLedgerStore

    return IssueLedgerStore(registry_path=_configured_graph_registry_path())


def _summarize_issue_stats(issues: list[dict[str, Any]]) -> dict[str, Any]:
    from chronix.core.issues import VALID_CATEGORIES, VALID_STATUSES, VALID_URGENCIES

    by_status = {value: 0 for value in VALID_STATUSES}
    by_category = {value: 0 for value in VALID_CATEGORIES}
    by_urgency = {value: 0 for value in VALID_URGENCIES}
    by_task_category: dict[str, int] = {
        "directory": 0,
        "non_directory": 0,
        "no_project": 0,
    }
    by_project: dict[str, int] = {}
    total_occurrences = 0
    for issue in issues:
        by_status[issue["status"]] += 1
        by_category[issue["category"]] += 1
        by_urgency[issue["urgency"]] += 1
        by_task_category[issue["task_category"]] = (
            by_task_category.get(issue["task_category"], 0) + 1
        )
        project_key = issue["project"] or "no_project"
        by_project[project_key] = by_project.get(project_key, 0) + 1
        total_occurrences += issue["occurrence_count"]

    return {
        "total": len(issues),
        "total_occurrences": total_occurrences,
        "by_status": by_status,
        "by_category": by_category,
        "by_urgency": by_urgency,
        "by_task_category": by_task_category,
        "by_project": by_project,
    }


def _issue_log_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue log [<title>] [--title <t>] [--summary <s>] [--details <d>] "
        "[--proposed-fix <text>] [--why-it-matters <text>] "
        "[--category <cat>] [--urgency <urg>] [--status <s>] [--project <p>] "
        "[--source-agent <a>] [--source-session-id <sid>] "
        "[--evidence-ref <ref>] [--evidence-refs <r1,r2>] "
        "[--tag <t>] [--tags <t1,t2>] [--dedup-key <key>] [--no-deduplicate] "
        "[--council-verdict <json|text>] [--triage-notes <text>] "
        "[--promoted-task-id <id>] [--id <issue_id>] [--actor <actor>] "
        "[--reason <why>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--title",
                "--summary",
                "--details",
                "--proposed-fix",
                "--why-it-matters",
                "--category",
                "--urgency",
                "--status",
                "--project",
                "-p",
                "--source-agent",
                "--source-session-id",
                "--evidence-refs",
                "--tags",
                "--dedup-key",
                "--council-verdict",
                "--verdict",
                "--triage-notes",
                "--notes",
                "--promoted-task-id",
                "--id",
                "--actor",
                "--reason",
            },
            bool_flags={"--no-deduplicate", "--no-dedupe", "--json", "-h", "--help"},
            multi_flags={"--evidence-ref", "--tag"},
        )
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    positional_title = " ".join(positionals).strip()
    flag_title = flags.get("--title", "").strip()
    if positional_title and flag_title:
        print_error("Provide the title either positionally or via --title, not both.")
        console.print(f"[dim]{usage}[/dim]")
        return 1
    title = positional_title or flag_title
    if not title:
        print_error("Title is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    kwargs: dict[str, Any] = {
        "summary": flags.get("--summary", ""),
        "details": flags.get("--details", ""),
        "proposed_fix": flags.get("--proposed-fix", ""),
        "why_it_matters": flags.get("--why-it-matters", ""),
        "category": flags.get("--category", "other"),
        "urgency": flags.get("--urgency", "medium"),
        "status": flags.get("--status", "open"),
        "project": flags.get("--project", flags.get("-p", "")),
        "source_agent": flags.get("--source-agent", ""),
        "source_session_id": flags.get("--source-session-id", ""),
        "evidence_refs": _collect_list_flag_values(flags, "--evidence-ref", "--evidence-refs"),
        "tags": _collect_list_flag_values(flags, "--tag", "--tags"),
        "dedup_key": flags.get("--dedup-key"),
        "deduplicate": not bool(flags.get("--no-deduplicate") or flags.get("--no-dedupe")),
        "triage_notes": flags.get("--triage-notes", flags.get("--notes", "")),
        "promoted_task_id": flags.get("--promoted-task-id", ""),
        "issue_id": flags.get("--id"),
        "actor": flags.get("--actor", "user"),
        "reason": flags.get("--reason", ""),
    }
    raw_verdict = flags.get("--council-verdict", flags.get("--verdict"))
    if raw_verdict is not None:
        kwargs["council_verdict"] = _parse_council_verdict_arg(raw_verdict)

    try:
        issue = _build_issue_store().log_issue(title, **kwargs)
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issue": issue})

    if issue["occurrence_count"] > 1:
        print_success(
            f"Deduplicated into existing issue [{issue['id']}] {issue['title']} "
            f"(occurrences={issue['occurrence_count']}, v{issue['version']})"
        )
    else:
        print_success(
            f"Logged issue [{issue['id']}] {issue['title']} "
            f"(category={issue['category']}, urgency={issue['urgency']}, status={issue['status']})"
        )
    return 0


def _issue_list_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue list [--project <p>] [--category <cat>] [--urgency <urg>] "
        "[--status <s>] [--task-category <tc>] [--source-agent <a>] [--tag <t>] "
        "[--search <q>] [--limit <N>] [--offset <N>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--project",
                "-p",
                "--category",
                "--urgency",
                "--status",
                "--task-category",
                "--source-agent",
                "--tag",
                "--search",
                "-q",
                "--limit",
                "--offset",
            },
            bool_flags={"--json", "-h", "--help"},
        )
        if positionals:
            raise ValueError(f"Unexpected argument(s): {' '.join(positionals)}")
        limit = _parse_int_flag(flags, "--limit", minimum=0)
        offset = _parse_int_flag(flags, "--offset", minimum=0)
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    try:
        issues = _build_issue_store().list_issues(
            status=flags.get("--status"),
            category=flags.get("--category"),
            urgency=flags.get("--urgency"),
            project=flags.get("--project", flags.get("-p")),
            task_category=flags.get("--task-category"),
            source_agent=flags.get("--source-agent"),
            tag=flags.get("--tag"),
            search=flags.get("--search", flags.get("-q")),
            limit=limit,
            offset=offset if offset is not None else 0,
        )
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issues": issues, "count": len(issues)})

    print_issues_table(issues)
    return 0


def _issue_show_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = "Usage: issue show <id> [--history] [--json]"
    try:
        positionals, flags = _parse_graph_flags(
            args,
            bool_flags={"--history", "--json", "-h", "--help"},
        )
        if len(positionals) > 1:
            raise ValueError("issue show accepts a single issue ID")
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    if not positionals:
        print_error("Issue ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    issue_id = positionals[0]
    store = _build_issue_store()
    try:
        issue = store.get_issue(issue_id)
        if issue is None:
            print_error(f"Issue '{issue_id}' not found.")
            return 1
        revisions = store.get_history(issue_id)
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issue": issue, "revisions": revisions})

    print_issue_details(issue, revisions)
    return 0


def _issue_update_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue update <id> [--title <t>] [--summary <s>] [--details <d>] "
        "[--proposed-fix <text>] [--why-it-matters <text>] "
        "[--category <cat>] [--urgency <urg>] [--status <s>] [--project <p>] "
        "[--source-agent <a>] [--source-session-id <sid>] "
        "[--evidence-ref <ref>] [--evidence-refs <r1,r2>] "
        "[--tag <t>] [--tags <t1,t2>] [--occurrence-count <N>] "
        "[--council-verdict <json|text>] [--triage-notes <text>] "
        "[--promoted-task-id <id>] [--actor <actor>] [--reason <why>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--title",
                "--summary",
                "--details",
                "--proposed-fix",
                "--why-it-matters",
                "--category",
                "--urgency",
                "--status",
                "--project",
                "-p",
                "--source-agent",
                "--source-session-id",
                "--evidence-refs",
                "--tags",
                "--occurrence-count",
                "--council-verdict",
                "--verdict",
                "--triage-notes",
                "--notes",
                "--promoted-task-id",
                "--actor",
                "--reason",
            },
            bool_flags={"--json", "-h", "--help"},
            multi_flags={"--evidence-ref", "--tag"},
        )
        if len(positionals) > 1:
            raise ValueError("issue update accepts a single issue ID")
        occurrence_count = _parse_int_flag(flags, "--occurrence-count", minimum=1)
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    if not positionals:
        print_error("Issue ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    issue_id = positionals[0]
    kwargs: dict[str, Any] = {
        "actor": flags.get("--actor", "user"),
        "reason": flags.get("--reason", ""),
    }
    if "--title" in flags:
        kwargs["title"] = flags["--title"]
    for flag_name, field_name in (
        ("--summary", "summary"),
        ("--details", "details"),
        ("--proposed-fix", "proposed_fix"),
        ("--why-it-matters", "why_it_matters"),
        ("--source-agent", "source_agent"),
        ("--source-session-id", "source_session_id"),
        ("--promoted-task-id", "promoted_task_id"),
    ):
        if flag_name in flags:
            kwargs[field_name] = _normalize_clearable_text(flags[flag_name])
    if "--triage-notes" in flags or "--notes" in flags:
        kwargs["triage_notes"] = _normalize_clearable_text(
            flags.get("--triage-notes", flags.get("--notes", ""))
        )
    if "--category" in flags:
        kwargs["category"] = flags["--category"]
    if "--urgency" in flags:
        kwargs["urgency"] = flags["--urgency"]
    if "--status" in flags:
        kwargs["status"] = flags["--status"]
    if "--project" in flags or "-p" in flags:
        kwargs["project"] = _normalize_clearable_text(
            flags.get("--project", flags.get("-p", ""))
        )
    evidence_refs = _collect_list_flag_values(flags, "--evidence-ref", "--evidence-refs")
    if evidence_refs is not None:
        kwargs["evidence_refs"] = evidence_refs
    tags = _collect_list_flag_values(flags, "--tag", "--tags")
    if tags is not None:
        kwargs["tags"] = tags
    if occurrence_count is not None:
        kwargs["occurrence_count"] = occurrence_count
    if "--council-verdict" in flags or "--verdict" in flags:
        kwargs["council_verdict"] = _parse_council_verdict_arg(
            flags.get("--council-verdict", flags.get("--verdict", ""))
        )

    try:
        issue = _build_issue_store().update_issue(issue_id, **kwargs)
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issue": issue})

    print_success(
        f"Updated issue [{issue['id']}] {issue['title']} "
        f"[status={issue['status']}, urgency={issue['urgency']}, v{issue['version']}]"
    )
    return 0


def _issue_triage_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue triage <id> [--council-verdict <json|text>] [--triage-notes <text>] "
        "[--urgency <urg>] [--category <cat>] [--proposed-fix <text>] "
        "[--status <s>] [--actor <actor>] [--reason <why>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--council-verdict",
                "--verdict",
                "--triage-notes",
                "--notes",
                "--urgency",
                "--category",
                "--proposed-fix",
                "--status",
                "--actor",
                "--reason",
            },
            bool_flags={"--json", "-h", "--help"},
        )
        if len(positionals) > 1:
            raise ValueError("issue triage accepts a single issue ID")
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    if not positionals:
        print_error("Issue ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    issue_id = positionals[0]
    kwargs: dict[str, Any] = {}
    if "--council-verdict" in flags or "--verdict" in flags:
        kwargs["council_verdict"] = _parse_council_verdict_arg(
            flags.get("--council-verdict", flags.get("--verdict", ""))
        )
    if "--triage-notes" in flags or "--notes" in flags:
        kwargs["triage_notes"] = _normalize_clearable_text(
            flags.get("--triage-notes", flags.get("--notes", ""))
        )
    if "--urgency" in flags:
        kwargs["urgency"] = flags["--urgency"]
    if "--category" in flags:
        kwargs["category"] = flags["--category"]
    if "--proposed-fix" in flags:
        kwargs["proposed_fix"] = _normalize_clearable_text(flags["--proposed-fix"])
    if "--status" in flags:
        kwargs["status"] = flags["--status"]
    if "--actor" in flags:
        kwargs["actor"] = flags["--actor"]
    if "--reason" in flags:
        kwargs["reason"] = flags["--reason"]

    try:
        issue = _build_issue_store().triage_issue(issue_id, **kwargs)
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issue": issue})

    print_success(
        f"Triaged issue [{issue['id']}] {issue['title']} "
        f"[status={issue['status']}, urgency={issue['urgency']}, v{issue['version']}]"
    )
    return 0


def _issue_promote_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue promote <id> [<task_id>] [--task-id <task_id>] "
        "[--triage-notes <text>] [--council-verdict <json|text>] "
        "[--actor <actor>] [--reason <why>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--task-id",
                "--triage-notes",
                "--notes",
                "--council-verdict",
                "--verdict",
                "--actor",
                "--reason",
            },
            bool_flags={"--json", "-h", "--help"},
        )
        if len(positionals) > 2:
            raise ValueError("issue promote accepts at most <id> and <task_id>")
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    if not positionals:
        print_error("Issue ID is required.")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    issue_id = positionals[0]
    pos_task_id = positionals[1] if len(positionals) > 1 else None
    flag_task_id = flags.get("--task-id")
    if pos_task_id and flag_task_id:
        print_error("Provide task ID either positionally or via --task-id, not both.")
        console.print(f"[dim]{usage}[/dim]")
        return 1
    task_id = pos_task_id or flag_task_id
    if not task_id:
        print_error("Task ID is required (pass <task_id> or --task-id <task_id>).")
        console.print(f"[dim]{usage}[/dim]")
        return 1

    kwargs: dict[str, Any] = {}
    if "--triage-notes" in flags or "--notes" in flags:
        kwargs["triage_notes"] = _normalize_clearable_text(
            flags.get("--triage-notes", flags.get("--notes", ""))
        )
    if "--council-verdict" in flags or "--verdict" in flags:
        kwargs["council_verdict"] = _parse_council_verdict_arg(
            flags.get("--council-verdict", flags.get("--verdict", ""))
        )
    if "--actor" in flags:
        kwargs["actor"] = flags["--actor"]
    if "--reason" in flags:
        kwargs["reason"] = flags["--reason"]

    try:
        issue = _build_issue_store().promote_issue(issue_id, task_id, **kwargs)
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "issue": issue})

    print_success(
        f"Promoted issue [{issue['id']}] -> task {issue['promoted_task_id']} [v{issue['version']}]"
    )
    return 0


def _issue_stats_command(args: list[str]) -> int:
    from chronix.core.issues import IssueError

    usage = (
        "Usage: issue stats [--project <p>] [--category <cat>] [--urgency <urg>] "
        "[--status <s>] [--task-category <tc>] [--json]"
    )
    try:
        positionals, flags = _parse_graph_flags(
            args,
            value_flags={
                "--project",
                "-p",
                "--category",
                "--urgency",
                "--status",
                "--task-category",
            },
            bool_flags={"--json", "-h", "--help"},
        )
        if positionals:
            raise ValueError(f"Unexpected argument(s): {' '.join(positionals)}")
    except ValueError as exc:
        print_error(str(exc))
        console.print(f"[dim]{usage}[/dim]")
        return 1

    if flags.get("--help") or flags.get("-h"):
        console.print(f"[dim]{usage}[/dim]")
        return 0

    project = flags.get("--project", flags.get("-p"))
    category = flags.get("--category")
    urgency = flags.get("--urgency")
    status = flags.get("--status")
    task_category = flags.get("--task-category")

    store = _build_issue_store()
    try:
        if any(val is not None for val in (project, category, urgency, status, task_category)):
            filtered = store.list_issues(
                project=project,
                category=category,
                urgency=urgency,
                status=status,
                task_category=task_category,
            )
            stats = _summarize_issue_stats(filtered)
        else:
            stats = store.get_stats()
    except IssueError as exc:
        print_error(str(exc))
        return 1

    if flags.get("--json"):
        return _emit_json({"ok": True, "stats": stats})

    print_issue_stats(stats)
    return 0


def issue_command(args: list[str]) -> int:
    """
    Issue command: Log, inspect, triage, promote, and summarize durable issues.

    Subcommands:
      issue log     Log a new issue or deduplicate into an active match
      issue list    List and filter issues
      issue show    Show full issue details and revision history
      issue update  Update mutable issue fields
      issue triage  Record council triage verdict and notes
      issue promote Promote an issue to a Chronix task
      issue stats   Show aggregate issue counts
    """
    if not args or args[0] in ("-h", "--help", "help"):
        console.print("[bold]Usage:[/bold]")
        console.print("  issue log [<title>] [--title <t>] [--category <cat>] [--urgency <urg>] [--project <p>] [--json]")
        console.print("  issue list [--project <p>] [--category <cat>] [--urgency <urg>] [--status <s>] [--json]")
        console.print("  issue show <id> [--history] [--json]")
        console.print("  issue update <id> [--title <t>] [--status <s>] [--urgency <urg>] [--category <cat>] [--json]")
        console.print("  issue triage <id> [--council-verdict <json|text>] [--triage-notes <text>] [--urgency <urg>] [--json]")
        console.print("  issue promote <id> [<task_id> | --task-id <task_id>] [--triage-notes <text>] [--json]")
        console.print("  issue stats [--project <p>] [--category <cat>] [--urgency <urg>] [--status <s>] [--json]")
        return 0

    subcmd, rest = args[0], args[1:]
    handlers = {
        "log": _issue_log_command,
        "list": _issue_list_command,
        "show": _issue_show_command,
        "update": _issue_update_command,
        "triage": _issue_triage_command,
        "promote": _issue_promote_command,
        "stats": _issue_stats_command,
    }
    handler = handlers.get(subcmd)
    if handler is None:
        print_error(
            f"Unknown issue subcommand: '{subcmd}'. "
            "Expected: log, list, show, update, triage, promote, stats"
        )
        return 1
    return handler(rest)
