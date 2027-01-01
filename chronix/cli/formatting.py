"""Horological-precision visual formatting utilities for the Chronix CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from rich import box
from rich.console import Console, Group
from rich.markup import escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from chronix.core.models import DaySchedule, ScheduledTask, Task, TimeBlock
from chronix.core.tracks import resolve_track

# Unified horological palette (matches the Chronix Web UI)
CHRONIX_THEME = Theme(
    {
        "brand": "bold #e89b3c",
        "primary": "#e89b3c",
        "primary.bold": "bold #e89b3c",
        "secondary": "#38b2ac",
        "secondary.bold": "bold #38b2ac",
        "live": "bold #34d399",
        "ok": "#34d399",
        "warn": "#f59e0b",
        "warn.bold": "bold #f59e0b",
        "danger": "#f05252",
        "danger.bold": "bold #f05252",
        "muted": "#717786",
        "subtle": "#4c515d",
        "ink": "#f3f2ee",
        "ink.bold": "bold #f3f2ee",
    }
)

# Global console instance
console = Console(theme=CHRONIX_THEME)

# Below this terminal width, a two-column primary/secondary split is too
# cramped to be readable, so callers fall back to a stacked layout.
MIN_SPLIT_WIDTH = 100


def format_duration(duration: timedelta) -> str:
    """Format a timedelta as a compact human-readable string."""
    total_seconds = int(duration.total_seconds())
    if total_seconds < 0:
        return "overdue"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60

    parts = []
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or hours == 0:
        parts.append(f"{minutes}m")

    return " ".join(parts)


def _progress_bar(pct: float, width: int = 16, fill_style: str = "primary") -> Text:
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    empty = width - filled
    bar = Text()
    bar.append("━" * filled, style=fill_style)
    bar.append("─" * empty, style="subtle")
    return bar


def print_welcome_banner(version: str = "0.1.0") -> None:
    """Print the understated horological shell masthead."""
    header = Text()
    header.append("◐ ", style="primary.bold")
    header.append("chronix", style="ink.bold")
    header.append(f"  v{version}", style="muted")
    header.append("  ·  ", style="subtle")
    header.append("Time-Aware Scheduling Shell", style="muted")

    hints = Text()
    hints.append("  Tab ", style="primary")
    hints.append("complete  ", style="muted")
    hints.append("status ", style="secondary")
    hints.append("cockpit  ", style="muted")
    hints.append("today --split ", style="secondary")
    hints.append("dual tracks  ", style="muted")
    hints.append("web ", style="secondary")
    hints.append("browser UI  ", style="muted")
    hints.append("help ", style="secondary")
    hints.append("catalog", style="muted")

    console.print()
    console.print(header)
    console.print(hints)
    console.print(Rule(style="subtle"))


def print_web_banner(url: str, *, demo: bool = False) -> None:
    """Print a clean launch card when starting the Chronix Web UI."""
    body = Text()
    body.append("Web UI & API  ", style="muted")
    body.append(url, style="bold #e89b3c underline")
    if demo:
        body.append("   [DEMO WORKSPACE]", style="secondary.bold")
    body.append("\n")
    body.append("Controls      ", style="muted")
    body.append("Ctrl+C to stop server  ·  ", style="muted")
    body.append("⌘K", style="ink.bold")
    body.append(" command palette in browser", style="muted")

    console.print()
    console.print(
        Panel(
            body,
            title="[primary.bold]◐ chronix web[/primary.bold]",
            title_align="left",
            border_style="#4c515d",
            box=box.ROUNDED,
            padding=(0, 2),
        )
    )
    console.print()


def print_sync_summary(
    num_projects: int,
    total_tasks: int,
    incomplete_tasks: int,
    completed_tasks: int,
    sync_results: list = None,
) -> None:
    """Print a sleek sync telemetry summary, including per-source outcomes if provided."""
    console.print()

    if sync_results:
        success_count = sum(1 for r in sync_results if r.outcome.value == "success")
        not_found_count = sum(1 for r in sync_results if r.outcome.value == "not_found")
        failed_count = sum(1 for r in sync_results if r.outcome.value == "failed_after_retries")
        has_issues = failed_count > 0 or not_found_count > 0

        lead = Text()
        if has_issues:
            lead.append("▲ ", style="warn.bold")
            lead.append("Sync completed with issues", style="warn.bold")
        else:
            lead.append("✓ ", style="live")
            lead.append("Synced", style="ink.bold")

        lead.append(f"  ·  {success_count} project(s)", style="muted")
        if num_projects > 0:
            lead.append("  ·  ", style="subtle")
            lead.append(f"{incomplete_tasks} open", style="primary.bold")
            lead.append(f" / {completed_tasks} done", style="muted")
            lead.append(f" ({total_tasks} total)", style="subtle")
        if not_found_count:
            lead.append(f"  ·  {not_found_count} not found", style="warn")
        if failed_count:
            lead.append(f"  ·  {failed_count} failed", style="danger")

        console.print(lead)

        if has_issues:
            console.print()
            for result in sync_results:
                val = result.outcome.value
                icon = "[ok]✓[/ok]" if val == "success" else "[warn]◌[/warn]" if val == "not_found" else "[danger]✕[/danger]"
                console.print(f"  {icon} {escape(result.document_label())} [muted]· {val.replace('_', ' ')}[/muted]")
                if result.error and val != "not_found":
                    console.print(f"      [muted]{escape(str(result.error))}[/muted]")
    else:
        lead = Text()
        lead.append("✓ ", style="live")
        lead.append("Synced", style="ink.bold")
        lead.append(f"  ·  {num_projects} project(s)", style="muted")
        lead.append("  ·  ", style="subtle")
        lead.append(f"{incomplete_tasks} open", style="primary.bold")
        lead.append(f" / {completed_tasks} done", style="muted")
        lead.append(f" ({total_tasks} total)", style="subtle")
        console.print(lead)

    console.print()


def print_schedule_header(date_val, work_start: datetime, work_end: datetime, timezone_str: str) -> None:
    """Print the chronograph schedule header."""
    console.print()
    date_label = date_val.strftime("%A, %b %d, %Y") if hasattr(date_val, "strftime") else str(date_val)
    time_range = f"{work_start.strftime('%H:%M')}–{work_end.strftime('%H:%M')}"

    header = Text()
    header.append("◐ ", style="primary.bold")
    header.append(date_label, style="ink.bold")
    header.append("   ", style="")
    header.append(time_range, style="primary")
    header.append(f"  {timezone_str}", style="muted")

    console.print(header)
    console.print(Rule(style="subtle"))


def print_timeline_segment(
    index: int,
    start: datetime,
    end: datetime,
    segment_type: str,
    data: Optional[object] = None,
    display_tz=None,
    target_console: Optional[Console] = None,
    track_accent: str = "primary",
) -> None:
    """Print a single horological timeline segment."""
    out = target_console if target_console is not None else console
    if display_tz and start.tzinfo:
        start = start.astimezone(display_tz)
    if display_tz and end.tzinfo:
        end = end.astimezone(display_tz)

    time_range = f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}"
    dur_str = format_duration(end - start)

    if segment_type == "task":
        _print_task_segment(
            index,
            time_range,
            dur_str,
            data,
            display_tz=display_tz,
            target_console=out,
            track_accent=track_accent,
        )
    elif segment_type == "blocked":
        _print_blocked_segment(index, time_range, dur_str, data, target_console=out)
    elif segment_type == "paused":
        _print_paused_segment(index, time_range, dur_str, data, target_console=out)
    elif segment_type == "empty":
        _print_empty_segment(index, time_range, dur_str, target_console=out)


def _print_task_segment(
    index: int,
    time_range: str,
    dur_str: str,
    scheduled_task: ScheduledTask,
    display_tz=None,
    target_console: Optional[Console] = None,
    track_accent: str = "primary",
) -> None:
    out = target_console if target_console is not None else console
    task = scheduled_task.task

    has_hard = scheduled_task.violates_deadline_external
    has_soft = scheduled_task.violates_deadline_user

    glyph = "●" if task.is_active else "◆" if track_accent == "primary" else "◇"
    glyph_style = (
        "live"
        if task.is_active
        else "danger.bold"
        if has_hard
        else "warn.bold"
        if has_soft
        else f"{track_accent}.bold"
    )

    line = Text()
    line.append(f"{index:2} ", style="subtle")
    line.append(f"{time_range} ", style=f"{track_accent}")
    line.append(f"{glyph} ", style=glyph_style)
    line.append(task.title, style="ink.bold")

    if task.is_active:
        line.append("  LIVE", style="live")
    elif task.is_paused:
        line.append("  PAUSED", style="warn")

    if scheduled_task.is_segment:
        line.append(f"  part {scheduled_task.segment_index}/{scheduled_task.total_segments}", style="muted italic")
    if scheduled_task.is_partial:
        line.append("  (continues)", style="muted italic")

    if has_hard:
        line.append("  ✕ deadline", style="danger.bold")
    elif has_soft:
        line.append("  ▲ target", style="warn.bold")

    out.print(line)

    # Compact metadata subline aligned under the task rail
    meta = Text()
    meta.append("   ", style="")
    meta.append(f"{dur_str:>11} ", style="muted")
    meta.append("│ ", style="subtle")

    parts: list[tuple[str, str]] = []
    if task.priority is not None:
        parts.append((f"P{task.priority}", "primary"))
    if task.document_title:
        parts.append((task.document_title, "muted"))
    elif task.project:
        parts.append((task.project, "muted"))
    if task.section:
        parts.append((task.section, "subtle"))
    if task.id:
        parts.append((f"#{task.id}", "primary"))
    parts.append((task.execution_mode.replace("contiguous_preferred", "contiguous"), "subtle"))

    deadline_to_show = task.deadline_external or task.deadline_user
    deadline_tag = "ext" if task.deadline_external else "target" if task.deadline_user else None
    if deadline_to_show and deadline_tag:
        if display_tz and deadline_to_show.tzinfo:
            deadline_to_show = deadline_to_show.astimezone(display_tz)
        dl_style = "danger" if has_hard else "warn" if has_soft else "muted"
        parts.append((f"{deadline_tag} {deadline_to_show.strftime('%m-%d %H:%M')}", dl_style))

    for i, (text, style) in enumerate(parts):
        if i > 0:
            meta.append(" · ", style="subtle")
        meta.append(text, style=style)

    out.print(meta)


def _print_blocked_segment(
    index: int,
    time_range: str,
    dur_str: str,
    block: TimeBlock,
    target_console: Optional[Console] = None,
) -> None:
    out = target_console if target_console is not None else console
    label = block.label or block.kind

    glyph, style = "▪", "muted"
    if block.kind == "break":
        glyph, style = "▪", "#d4a373"
    elif block.kind == "sleep":
        glyph, style = "◐", "#818cf8"
    elif block.kind == "meeting":
        glyph, style = "▣", "#c4849e"

    line = Text()
    line.append(f"{index:2} ", style="subtle")
    line.append(f"{time_range} ", style="muted")
    line.append(f"{glyph} ", style=style)
    line.append(label, style=style)
    line.append(f"  {dur_str}", style="subtle")
    out.print(line)


def _print_paused_segment(
    index: int,
    time_range: str,
    dur_str: str,
    block: TimeBlock,
    target_console: Optional[Console] = None,
) -> None:
    out = target_console if target_console is not None else console
    label = block.label or block.kind

    line = Text()
    line.append(f"{index:2} ", style="subtle")
    line.append(f"{time_range} ", style="subtle strike")
    line.append("╳ ", style="subtle")
    line.append(f"{label}", style="subtle strike italic")
    line.append(f"  (paused · {dur_str})", style="subtle italic")
    out.print(line)


def _print_empty_segment(
    index: int,
    time_range: str,
    dur_str: str,
    target_console: Optional[Console] = None,
) -> None:
    out = target_console if target_console is not None else console
    line = Text()
    line.append(f"{index:2} ", style="subtle")
    line.append(f"{time_range} ", style="subtle")
    line.append("◌ ", style="subtle")
    line.append(f"open window  {dur_str}", style="subtle italic")
    out.print(line)


def print_timeline_footer(
    total_duration: timedelta,
    num_scheduled: int,
    num_conflicts: int,
    available_duration: Optional[timedelta] = None,
) -> None:
    """Print the chronograph schedule footer with optional utilization gauge."""
    console.print(Rule(style="subtle"))
    summary = Text()
    summary.append("Scheduled ", style="muted")
    summary.append(format_duration(total_duration), style="ink.bold")
    summary.append("  ·  ", style="subtle")
    summary.append(f"{num_scheduled} slot(s)", style="ink")

    if available_duration and available_duration > timedelta():
        pct = min(100.0, (total_duration.total_seconds() / available_duration.total_seconds()) * 100.0)
        summary.append("  ·  ", style="subtle")
        summary.append_text(_progress_bar(pct, width=14))
        summary.append(f" {int(round(pct))}%", style="muted")

    if num_conflicts > 0:
        summary.append("  ·  ", style="subtle")
        summary.append(f"▲ {num_conflicts} conflict(s)", style="danger.bold")

    console.print(summary)
    console.print()


def _build_timeline_renderable(
    day_schedule: DaySchedule,
    work_start: datetime,
    work_end: datetime,
    start_index: int = 1,
    paused_blocks: Optional[list] = None,
    track_accent: str = "primary",
) -> tuple[Text, int]:
    """Build a timeline as a styled Rich Text renderable for dual-column output."""
    segments = []
    for scheduled_task in day_schedule.scheduled_tasks:
        segments.append({"start": scheduled_task.start, "end": scheduled_task.end, "type": "task", "data": scheduled_task})
    for block in day_schedule.blocked_time:
        segments.append({"start": block.start, "end": block.end, "type": "blocked", "data": block})
    segments.sort(key=lambda x: x["start"])

    timeline = []
    current_time = work_start
    for segment in segments:
        if current_time < segment["start"]:
            timeline.append({"start": current_time, "end": segment["start"], "type": "empty", "data": None})
        timeline.append(segment)
        current_time = max(current_time, segment["end"])
    if current_time < work_end:
        timeline.append({"start": current_time, "end": work_end, "type": "empty", "data": None})

    if paused_blocks:
        for block in paused_blocks:
            timeline.append({"start": block.start, "end": block.end, "type": "paused", "data": block})
        timeline.sort(key=lambda seg: seg["start"])

    display_tz = work_start.tzinfo if work_start.tzinfo else None
    capture = Console(
        width=max(1, (console.width - 6) // 2),
        record=True,
        force_terminal=True,
        color_system="truecolor",
        theme=CHRONIX_THEME,
        file=_NullIO(),
    )
    current_index = start_index
    with capture.capture() as captured:
        for segment in timeline:
            print_timeline_segment(
                index=current_index,
                start=segment["start"],
                end=segment["end"],
                segment_type=segment["type"],
                data=segment["data"],
                display_tz=display_tz,
                target_console=capture,
                track_accent=track_accent,
            )
            current_index += 1

    return Text.from_ansi(captured.get()), current_index


class _NullIO:
    def write(self, *args, **kwargs):
        pass

    def flush(self):
        pass


def print_dual_timeline(
    primary_schedule: DaySchedule,
    secondary_schedule: DaySchedule,
    work_start: datetime,
    work_end: datetime,
    paused_blocks: Optional[list] = None,
) -> None:
    """Print primary (amber) and secondary (teal) timelines side by side."""
    if console.width < MIN_SPLIT_WIDTH:
        console.print("[primary.bold]◆ PRIMARY TRACK[/primary.bold] [muted]· deep focus[/muted]")
        console.print()
        _print_single_timeline(primary_schedule, work_start, work_end, paused_blocks=paused_blocks, track_accent="primary")
        console.print()
        console.print("[secondary.bold]◇ SECONDARY TRACK[/secondary.bold] [muted]· parallel[/muted]")
        console.print()
        _print_single_timeline(secondary_schedule, work_start, work_end, paused_blocks=paused_blocks, track_accent="secondary")
        return

    primary_renderable, _ = _build_timeline_renderable(
        primary_schedule, work_start, work_end, paused_blocks=paused_blocks, track_accent="primary"
    )
    secondary_renderable, _ = _build_timeline_renderable(
        secondary_schedule, work_start, work_end, paused_blocks=paused_blocks, track_accent="secondary"
    )

    table = Table(
        box=box.SIMPLE_HEAD,
        border_style="#4c515d",
        show_header=True,
        padding=(0, 1, 0, 0),
        expand=True,
    )
    table.add_column("[primary.bold]◆ PRIMARY TRACK[/primary.bold] [muted]· deep focus[/muted]", ratio=1, overflow="crop", no_wrap=True)
    table.add_column("[secondary.bold]◇ SECONDARY TRACK[/secondary.bold] [muted]· parallel[/muted]", ratio=1, overflow="crop", no_wrap=True)
    table.add_row(primary_renderable, secondary_renderable)
    console.print(table)


def _print_single_timeline(
    day_schedule: DaySchedule,
    work_start: datetime,
    work_end: datetime,
    paused_blocks: Optional[list] = None,
    track_accent: str = "primary",
) -> None:
    renderable, _ = _build_timeline_renderable(
        day_schedule, work_start, work_end, paused_blocks=paused_blocks, track_accent=track_accent
    )
    console.print(renderable)


def print_conflicts(conflicts: list[str]) -> None:
    """Print deadline conflicts in a focused warning strip."""
    console.print()
    lines = Text()
    for i, conflict in enumerate(conflicts):
        if i > 0:
            lines.append("\n")
        lines.append("▲ ", style="danger.bold")
        lines.append(conflict, style="ink")
    console.print(
        Panel(
            lines,
            title=f"[danger.bold]Deadline Conflicts ({len(conflicts)})[/danger.bold]",
            title_align="left",
            border_style="#f05252",
            box=box.ROUNDED,
            padding=(0, 2),
        )
    )


def print_task_details(task: Task, project_context) -> None:
    """Print detailed task dossier inside a clean horological panel."""
    console.print()

    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="muted", no_wrap=True)
    grid.add_column(style="ink")

    resolved = resolve_track(task)
    track_badge = f"[primary]{resolved}[/primary]" if resolved == "primary" else f"[secondary]{resolved}[/secondary]"
    if task.track == "auto":
        track_badge += " [muted](auto)[/muted]"

    status_label = (
        "[live]✓ Completed[/live]"
        if task.completed
        else f"[live]● Active session[/live] [muted]since {task.active_since.strftime('%H:%M %Z')}[/muted]"
        if task.is_active
        else "[warn]◐ Paused[/warn]"
        if task.is_paused
        else "[muted]○ Open[/muted]"
    )

    grid.add_row("ID", f"[primary.bold]{task.id or '—'}[/primary.bold]")
    grid.add_row("Status", status_label)
    grid.add_row("Project", f"{escape(project_context.project_name)} [muted]({project_context.source})[/muted]")
    if task.section:
        grid.add_row("Section", escape(task.section))
    if project_context and project_context.document_id:
        grid.add_row("Document", f"[secondary]{escape(project_context.document_label())}[/secondary]")

    grid.add_row("Estimate", f"{format_duration(task.estimated_duration)} [muted](remaining: {format_duration(task.remaining_duration)})[/muted]")
    grid.add_row("Execution", f"{task.execution_mode}  ·  track {track_badge}")
    if task.priority is not None:
        grid.add_row("Priority", f"[primary.bold]P{task.priority}[/primary.bold] [muted](project config)[/muted]")

    if task.deadline_external:
        grid.add_row("External DL", f"[danger]{task.deadline_external.strftime('%Y-%m-%d %H:%M %Z')}[/danger]")
    if task.deadline_user:
        grid.add_row("User Target", f"[warn]{task.deadline_user.strftime('%Y-%m-%d %H:%M %Z')}[/warn]")
    if task.deadline_computed:
        grid.add_row("Computed DL", f"[secondary]{task.deadline_computed.strftime('%Y-%m-%d %H:%M %Z')}[/secondary]")
    if task.effective_deadline:
        grid.add_row("Effective DL", f"[ink.bold]{task.effective_deadline.strftime('%Y-%m-%d %H:%M %Z')}[/ink.bold]")

    if task.ref:
        grid.add_row("Ref", f"[secondary]@{escape(task.ref)}[/secondary]")
    if task.depends_on:
        grid.add_row("Depends On", ", ".join(f"@{escape(d)}" for d in task.depends_on))

    if task.sessions:
        actual = task.actual_duration if task.actual_duration is not None else task.compute_actual_duration()
        grid.add_row("Sessions", f"{len(task.sessions)} logged · {format_duration(actual)} actual")

    body_parts = [grid]
    if task.description:
        body_parts.append(Text(""))
        desc_text = Text()
        desc_text.append("Description\n", style="muted")
        desc_text.append(task.description, style="ink")
        body_parts.append(desc_text)

    console.print(
        Panel(
            Group(*body_parts),
            title=f"[ink.bold]{escape(task.title)}[/ink.bold]",
            title_align="left",
            border_style="#e89b3c" if resolved == "primary" else "#38b2ac",
            box=box.ROUNDED,
            padding=(1, 2),
        )
    )


def print_task_position(task: Task, position: int, total_tasks: int) -> None:
    """Print scheduling queue position explanation."""
    line = Text()
    line.append("  Queue rank  ", style="muted")
    line.append(f"#{position}", style="primary.bold")
    line.append(f" of {total_tasks}", style="muted")
    line.append("  ·  ", style="subtle")
    line.append(f"{format_duration(task.remaining_duration)} remaining", style="ink")

    if task.effective_deadline:
        delta = task.effective_deadline - datetime.now(timezone.utc)
        style = "danger" if delta.total_seconds() < 0 else "warn"
        line.append("  ·  ", style="subtle")
        line.append(f"due in {format_duration(delta)}" if delta.total_seconds() >= 0 else "overdue", style=style)
    else:
        line.append("  ·  no deadline (ageing queue)", style="muted")

    console.print(line)
    console.print()


def print_document_overview(
    document_label: str,
    total_tasks: int,
    incomplete_count: int,
    completed_count: int,
) -> None:
    """Print the header and progress summary for a project's task listing."""
    console.print()
    pct = (completed_count / total_tasks * 100.0) if total_tasks else 0.0
    head = Text()
    head.append("◆ ", style="primary.bold")
    head.append(document_label, style="ink.bold")
    head.append("   ", style="")
    head.append_text(_progress_bar(pct, width=14, fill_style="ok"))
    head.append(f"  {incomplete_count} open · {completed_count} done", style="muted")
    console.print(head)
    console.print()


def print_task_table(tasks: list[Task], *, show_project: bool = False, queue_map: Optional[dict[str, int]] = None) -> None:
    """Print a sleek horological table of tasks."""
    table = Table(
        box=box.SIMPLE_HEAVY,
        border_style="#4c515d",
        header_style="muted",
        padding=(0, 1),
        expand=True,
    )
    if queue_map is not None:
        table.add_column("#", style="subtle", justify="right", no_wrap=True)
    table.add_column("St", justify="center", no_wrap=True)
    table.add_column("ID", style="primary", no_wrap=True)
    table.add_column("Title", style="ink", min_width=20, ratio=2, overflow="ellipsis", no_wrap=True)
    if show_project:
        table.add_column("Project", style="muted", max_width=18, overflow="ellipsis", no_wrap=True)
    table.add_column("Trk", no_wrap=True)
    table.add_column("Est", style="ink", justify="right", no_wrap=True)
    table.add_column("Deadline", style="muted", no_wrap=True)
    table.add_column("Mode", style="subtle", no_wrap=True)

    now = datetime.now(timezone.utc)
    for task in tasks:
        if task.completed:
            st = "[ok]✓[/ok]"
        elif task.is_active:
            st = "[live]●[/live]"
        elif task.is_paused:
            st = "[warn]◐[/warn]"
        else:
            st = "[subtle]○[/subtle]"

        resolved = resolve_track(task)
        trk = "[primary]PRI[/primary]" if resolved == "primary" else "[secondary]SEC[/secondary]"

        if task.effective_deadline:
            dl_text = task.effective_deadline.strftime("%m-%d %H:%M")
            if not task.completed and task.effective_deadline < now:
                dl_cell = f"[danger]{dl_text}[/danger]"
            elif task.deadline_external:
                dl_cell = f"[warn]{dl_text}[/warn]"
            else:
                dl_cell = dl_text
        else:
            dl_cell = "[subtle]—[/subtle]"

        title = task.title if len(task.title) <= 56 else task.title[:53] + "…"
        if task.completed:
            title = f"[muted strike]{escape(title)}[/muted strike]"
        else:
            title = escape(title)

        row: list[str] = []
        if queue_map is not None:
            rank = queue_map.get(task.id) if task.id else None
            row.append(str(rank) if rank else "—")
        row.extend([st, task.id or "—", title])
        if show_project:
            proj = task.project or "—"
            if task.priority is not None:
                proj = f"[primary]P{task.priority}[/primary] {escape(proj)}"
            else:
                proj = escape(proj)
            row.append(proj)
        row.extend(
            [
                trk,
                format_duration(task.estimated_duration if task.completed else task.remaining_duration),
                dl_cell,
                task.execution_mode.replace("contiguous_preferred", "contig"),
            ]
        )
        table.add_row(*row)

    console.print(table)


def print_page_footer(page: int, per_page: int, total: int, status_label: str) -> None:
    """Print pagination summary below a task table."""
    if total == 0:
        console.print(f"[muted]No {status_label} tasks.[/muted]")
        console.print()
        return

    start = (page - 1) * per_page + 1
    end = min(page * per_page, total)
    line = Text()
    line.append(f"Showing {start}–{end} of {total} {status_label} tasks", style="muted")
    if end < total:
        line.append(f"  ·  next: --page {page + 1}", style="primary")
    console.print(line)
    console.print()


def print_projects_table(rows: list[dict]) -> None:
    """Print configured projects in a refined horological table."""
    console.print()
    table = Table(box=box.SIMPLE_HEAVY, border_style="#4c515d", header_style="muted", padding=(0, 1))
    table.add_column("Pri", justify="center", no_wrap=True)
    table.add_column("Project", style="ink.bold")
    table.add_column("Category", style="secondary", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Tasks", justify="right", no_wrap=True)
    table.add_column("Sources", style="muted")

    for r in rows:
        pri = f"[primary.bold]P{r['priority']}[/primary.bold]" if r["priority"] is not None else "[subtle]—[/subtle]"
        category = r.get("task_category") or "directory"
        state = "[ok]● synced[/ok]" if r["synced"] else "[subtle]○ pending[/subtle]"
        counts = f"[ink]{r['open']}[/ink][muted]/{r['total']}[/muted]" if r["synced"] else "[subtle]—[/subtle]"
        sources_str = ", ".join(
            f"[secondary]{'local' if s['type'] == 'local_files' else 'gdoc'}[/secondary]: {escape(s['short_id'])}"
            for s in r["sources"]
        )
        table.add_row(pri, escape(r["name"]), escape(category), state, counts, sources_str)

    console.print(table)
    console.print("[muted]Tip: [primary]sync <project>[/primary] to refresh a single project · [primary]project <name>[/primary] to inspect tasks.[/muted]")
    console.print()


def print_blocks_table(rows: list[dict]) -> None:
    """Print recurring time blocks in a crisp table."""
    console.print()
    table = Table(box=box.SIMPLE_HEAVY, border_style="#4c515d", header_style="muted", padding=(0, 1))
    table.add_column("Kind", no_wrap=True)
    table.add_column("Block", style="ink.bold")
    table.add_column("Window", style="primary", no_wrap=True)
    table.add_column("Days", style="muted")
    table.add_column("Session", no_wrap=True)

    for r in rows:
        kind = r["kind"]
        kind_glyph = "▪ break" if kind == "break" else "◐ sleep" if kind == "sleep" else "▣ meeting"
        state = "[warn]╳ paused[/warn]" if r["paused"] else "[ok]● active[/ok]"
        table.add_row(kind_glyph, escape(r["name"]), r["window"], r["days"], state)

    console.print(table)
    console.print("[muted]Pausing applies to this session only; config.toml is never modified.[/muted]")
    console.print()


def print_status_dashboard(
    *,
    now: datetime,
    tz_name: str,
    work_window: str,
    active_tasks: list[Task],
    next_primary: Optional[ScheduledTask],
    next_secondary: Optional[ScheduledTask],
    primary_scheduled: timedelta,
    primary_available: timedelta,
    incomplete_count: int,
    completed_count: int,
    overdue_count: int,
    conflict_count: int,
    paused_blocks_count: int,
    last_sync: Optional[datetime],
) -> None:
    """Render the at-a-glance terminal cockpit (`chronix status`)."""
    console.print()
    header = Text()
    header.append("◐ ", style="primary.bold")
    header.append("Chronix Cockpit", style="ink.bold")
    header.append(f"   {now.strftime('%A, %b %d · %H:%M')} {tz_name}", style="muted")
    header.append(f"   [{work_window}]", style="primary")
    console.print(header)
    console.print(Rule(style="subtle"))

    # Active focus session highlight
    if active_tasks:
        for t in active_tasks:
            elapsed = t.compute_actual_duration()
            if t.active_since:
                elapsed += max(datetime.now(timezone.utc) - t.active_since, timedelta())
            pct = min(100.0, (elapsed.total_seconds() / max(1.0, t.estimated_duration.total_seconds())) * 100.0)
            row = Text()
            row.append("● LIVE  ", style="live")
            row.append(t.title, style="ink.bold")
            row.append(f"  #{t.id}", style="primary")
            row.append("\n        ", style="")
            row.append_text(_progress_bar(pct, width=18, fill_style="live"))
            row.append(f"  {format_duration(elapsed)} / {format_duration(t.estimated_duration)}", style="muted")
            console.print(Panel(row, border_style="#34d399", box=box.ROUNDED, padding=(0, 2)))

    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="muted", no_wrap=True)
    grid.add_column(style="ink")

    if next_primary:
        grid.add_row(
            "◆ Primary",
            f"[primary]{next_primary.start.strftime('%H:%M')}–{next_primary.end.strftime('%H:%M')}[/primary]  "
            f"[ink.bold]{escape(next_primary.task.title)}[/ink.bold] [muted](#{next_primary.task.id})[/muted]",
        )
    else:
        grid.add_row("◆ Primary", "[muted]No remaining primary tasks today[/muted]")

    if next_secondary:
        grid.add_row(
            "◇ Secondary",
            f"[secondary]{next_secondary.start.strftime('%H:%M')}–{next_secondary.end.strftime('%H:%M')}[/secondary]  "
            f"[ink]{escape(next_secondary.task.title)}[/ink] [muted](#{next_secondary.task.id})[/muted]",
        )
    else:
        grid.add_row("◇ Secondary", "[muted]No remaining secondary tasks today[/muted]")

    pct = (
        min(100.0, (primary_scheduled.total_seconds() / primary_available.total_seconds()) * 100.0)
        if primary_available > timedelta()
        else 0.0
    )
    load_text = Text()
    load_text.append_text(_progress_bar(pct, width=16))
    load_text.append(
        f"  {int(round(pct))}%  ({format_duration(primary_scheduled)} scheduled)",
        style="muted",
    )
    grid.add_row("Today Load", load_text)

    backlog_str = f"[ink.bold]{incomplete_count}[/ink.bold] open  ·  [ok]{completed_count}[/ok] done"
    if overdue_count:
        backlog_str += f"  ·  [danger.bold]{overdue_count} overdue[/danger.bold]"
    grid.add_row("Backlog", backlog_str)

    health_parts = []
    if last_sync:
        health_parts.append(f"[ok]synced {last_sync.astimezone(now.tzinfo).strftime('%H:%M')}[/ok]")
    if paused_blocks_count:
        health_parts.append(f"[warn]{paused_blocks_count} block(s) paused[/warn]")
    if conflict_count:
        health_parts.append(f"[danger]{conflict_count} sync conflict(s)[/danger]")
    if health_parts:
        grid.add_row("Health", "  ·  ".join(health_parts))

    console.print(grid)
    console.print()


def print_help_catalog() -> None:
    """Print grouped, scannable command catalog."""
    console.print()
    head = Text()
    head.append("◐ ", style="primary.bold")
    head.append("Chronix Command Reference", style="ink.bold")
    console.print(head)
    console.print(Rule(style="subtle"))

    groups = [
        (
            "Schedule & Focus",
            [
                ("status", "At-a-glance cockpit: active session, next tracks, load"),
                ("next", "Show active work session & immediate next task"),
                ("today [HH:MM] [--split]", "Today's timeline (--split shows primary + secondary)"),
                ("schedule [days|s-e|from d]", "Multi-day projection, day range, or future forecast"),
                ("calendar [HH:MM] [--force] [--split]", "Sync today's schedule to Google Calendar"),
            ],
        ),
        (
            "Task Lifecycle",
            [
                ("tasks [--project P] [--track T] [--search Q]", "Unified searchable backlog across all projects"),
                ("add [<dur> <title>] [flags]", "Create task (no args opens full-screen form)"),
                ("update [<id>] [flags] [--source P]", "Edit fields (no args / ID opens form)"),
                ("done / undone [<id>] [--source P]", "Complete or reopen a task"),
                ("resume / pause [<id>] [--source P]", "Start or pause a timed work session"),
                ("explain <id>", "Full dossier & queue rank for a task"),
                ("delete [<id>] [--source P]", "Permanently delete a task"),
            ],
        ),
        (
            "Quick Task Modifiers",
            [
                ("rename <id> <title>", "Rename a task"),
                ("duration <id> <dur>", "Update duration estimate (e.g. 2h, 45m)"),
                ("deadline <id> <ISO|-> [--user]", "Set or clear external/user deadline"),
                ("deadlines <id>|--source P|--all [--dry-run]", "Backfill computed backlog deadlines"),
                ("mode <id> <atomic|flex|contiguous_preferred>", "Change execution mode"),
                ("track <id> <auto|primary|secondary>", "Assign schedule track"),
                ("meta [<id>] [k=v ...] [--remove k]", "Edit or remove arbitrary metadata"),
            ],
        ),
        (
            "Projects, Rhythm & Config",
            [
                ("sync [project ...]", "Fetch & parse all or selected projects"),
                ("projects", "List configured projects, priorities, and sources"),
                ("project <name> [--page N] [--status S]", "Paginated task table for one project"),
                ("tabs <name>", "List Google Docs tabs for a project"),
                ("conflicts", "Inspect cross-source task conflicts"),
                ("blocks [pause|resume <name|kind|all>]", "View or toggle session time blocks"),
                ("graph <add|update|show|history|ready> ...", "Manage progressive subtask DAGs and history"),
                ("issue <log|list|show|update|triage|...>", "Log, inspect, triage, and promote agent issues"),
                ("notify <status|send> ...", "Check Notify WhatsApp gateway or send alert"),
                ("config <init|show|path|validate|reload>", "Manage ~/.config/chronix/config.toml"),
            ],
        ),
        (
            "Web UI & Shell",
            [
                ("web [--port 8766] [--open] [--demo]", "Launch the Chronix Web UI & local API"),
                ("clear / cls", "Clear terminal screen"),
                ("help", "Show this command catalog"),
                ("exit / quit", "Exit the interactive shell"),
            ],
        ),
    ]

    for title, rows in groups:
        console.print(f"[primary.bold]{title}[/primary.bold]")
        table = Table(show_header=False, box=None, padding=(0, 2, 0, 2))
        table.add_column("Cmd", style="secondary", width=44, no_wrap=True)
        table.add_column("Desc", style="muted")
        for cmd, desc in rows:
            table.add_row(escape(cmd), escape(desc))
        console.print(table)
        console.print()


def print_error(message: str) -> None:
    """Print an error message."""
    console.print(f"[danger.bold]✕ Error:[/danger.bold] {escape(message)}")


def print_warning(message: str) -> None:
    """Print a warning message."""
    console.print(f"[warn.bold]▲[/warn.bold] {escape(message)}")


def print_success(message: str) -> None:
    """Print a success message."""
    console.print(f"[live]✓[/live] {escape(message)}")


def print_info(message: str) -> None:
    """Print an informational message."""
    console.print(f"[secondary]◐[/secondary] {escape(message)}")


def print_section_header(text: str) -> None:
    """Print a section header."""
    console.print()
    console.print(f"[ink.bold]{escape(text)}[/ink.bold]")
    console.print()


_ISSUE_STATUS_STYLES: dict[str, str] = {
    "open": "primary",
    "triaged": "secondary",
    "promoted": "ok",
    "resolved": "live",
    "wont_fix": "muted",
    "duplicate": "subtle",
}

_ISSUE_URGENCY_STYLES: dict[str, str] = {
    "critical": "danger.bold",
    "high": "warn.bold",
    "medium": "primary",
    "low": "muted",
    "petty": "subtle",
}


def _styled_choice(value: str, styles: dict[str, str], default_style: str = "ink") -> str:
    style = styles.get(value, default_style)
    return f"[{style}]{escape(value)}[/{style}]"


def _format_verdict_text(verdict: Any) -> str:
    if verdict in ("", None):
        return ""
    if isinstance(verdict, str):
        return verdict
    import json

    return json.dumps(verdict, ensure_ascii=False, sort_keys=True)


def print_issues_table(issues: list[dict]) -> None:
    """Render a list of issues in a Rich horological table."""
    console.print()
    if not issues:
        print_info("No issues match your filters.")
        console.print()
        return

    table = Table(
        box=box.SIMPLE_HEAVY,
        border_style="#4c515d",
        header_style="muted",
        padding=(0, 1),
        expand=True,
    )
    table.add_column("ID", style="primary", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Urgency", no_wrap=True)
    table.add_column("Category", style="secondary", no_wrap=True)
    table.add_column("Project", style="muted", max_width=20, overflow="ellipsis", no_wrap=True)
    table.add_column("Occ", style="ink", justify="right", no_wrap=True)
    table.add_column("Title", style="ink", min_width=20, ratio=2, overflow="ellipsis", no_wrap=True)
    table.add_column("Ver", style="subtle", justify="right", no_wrap=True)

    for issue in issues:
        proj_label = issue.get("project") or issue.get("task_category") or "—"
        title = issue.get("title") or ""
        if len(title) > 64:
            title = title[:61] + "…"
        table.add_row(
            escape(str(issue.get("id", "—"))),
            _styled_choice(str(issue.get("status", "open")), _ISSUE_STATUS_STYLES),
            _styled_choice(str(issue.get("urgency", "medium")), _ISSUE_URGENCY_STYLES),
            escape(str(issue.get("category", "other"))),
            escape(str(proj_label)),
            f"×{issue.get('occurrence_count', 1)}",
            escape(title),
            f"v{issue.get('version', 1)}",
        )

    console.print(table)
    console.print(f"[muted]{len(issues)} issue(s).[/muted]")
    console.print()


def print_issue_details(issue: dict, revisions: list[dict]) -> None:
    """Render a detailed issue dossier and its append-only revision timeline."""
    console.print()

    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="muted", no_wrap=True)
    grid.add_column(style="ink")

    grid.add_row("ID", f"[primary.bold]{escape(str(issue['id']))}[/primary.bold]")
    grid.add_row("Status", _styled_choice(str(issue["status"]), _ISSUE_STATUS_STYLES))
    grid.add_row("Urgency", _styled_choice(str(issue["urgency"]), _ISSUE_URGENCY_STYLES))
    grid.add_row("Category", f"[secondary]{escape(str(issue['category']))}[/secondary]")

    project_label = issue.get("project") or "—"
    grid.add_row(
        "Project",
        f"{escape(str(project_label))} [muted]({escape(str(issue.get('task_category', 'no_project')))})[/muted]",
    )
    grid.add_row(
        "Occurrences",
        f"{issue.get('occurrence_count', 1)}  [muted]·  version v{issue.get('version', 1)}[/muted]",
    )

    if issue.get("source_agent") or issue.get("source_session_id"):
        agent = issue.get("source_agent") or "—"
        sess = issue.get("source_session_id")
        source_val = f"{escape(agent)}" + (f" [muted](session: {escape(sess)})[/muted]" if sess else "")
        grid.add_row("Source", source_val)

    if issue.get("promoted_task_id"):
        grid.add_row("Promoted Task", f"[ok]{escape(str(issue['promoted_task_id']))}[/ok]")
    if issue.get("tags"):
        grid.add_row("Tags", ", ".join(escape(str(t)) for t in issue["tags"]))
    if issue.get("evidence_refs"):
        grid.add_row("Evidence", ", ".join(escape(str(r)) for r in issue["evidence_refs"]))

    verdict_str = _format_verdict_text(issue.get("council_verdict"))
    if verdict_str:
        grid.add_row("Verdict", escape(verdict_str))
    if issue.get("triage_notes"):
        grid.add_row("Triage Notes", escape(str(issue["triage_notes"])))

    grid.add_row("Created", f"[muted]{escape(str(issue.get('created_at', '')))}[/muted]")
    grid.add_row("Updated", f"[muted]{escape(str(issue.get('updated_at', '')))}[/muted]")

    body_parts: list[Any] = [grid]
    for label, field in (
        ("Summary", "summary"),
        ("Details", "details"),
        ("Proposed Fix", "proposed_fix"),
        ("Why It Matters", "why_it_matters"),
    ):
        value = issue.get(field)
        if value:
            body_parts.append(Text(""))
            section = Text()
            section.append(f"{label}\n", style="muted")
            section.append(str(value), style="ink")
            body_parts.append(section)

    urgency = str(issue.get("urgency", "medium"))
    border_style = (
        "#f05252"
        if urgency == "critical"
        else "#f59e0b"
        if urgency == "high"
        else "#e89b3c"
    )
    console.print(
        Panel(
            Group(*body_parts),
            title=f"[ink.bold]{escape(str(issue['title']))}[/ink.bold]",
            title_align="left",
            border_style=border_style,
            box=box.ROUNDED,
            padding=(1, 2),
        )
    )

    if revisions:
        console.print(f"[bold]Revision history ({len(revisions)}):[/bold]")
        for rev in revisions:
            reason_part = f" — {escape(str(rev['reason']))}" if rev.get("reason") else ""
            console.print(
                f"  [cyan]v{rev['version']}[/cyan] [dim]{escape(str(rev['changed_at']))}[/dim] "
                f"({escape(str(rev['actor']))}){reason_part}"
            )
            for field_name, diff in (rev.get("changes") or {}).items():
                old_val = diff.get("from")
                new_val = diff.get("to")
                console.print(f"      {field_name}: {old_val!r} → {new_val!r}", markup=False)
        console.print()


def print_issue_stats(stats: dict) -> None:
    """Render aggregate issue ledger statistics using Rich tables."""
    console.print()
    header = Text()
    header.append("◐ ", style="primary.bold")
    header.append("Issue Ledger Stats", style="ink.bold")
    header.append(f"  ·  {stats.get('total', 0)} issue(s)", style="primary.bold")
    header.append(f"  ·  {stats.get('total_occurrences', 0)} total occurrence(s)", style="muted")
    console.print(header)
    console.print(Rule(style="subtle"))

    def _render_bucket_table(title: str, mapping: dict[str, int], style_map: Optional[dict[str, str]] = None) -> None:
        table = Table(
            title=title,
            title_style="primary.bold",
            title_justify="left",
            box=box.SIMPLE_HEAVY,
            border_style="#4c515d",
            header_style="muted",
            padding=(0, 1),
        )
        table.add_column("Key", no_wrap=True)
        table.add_column("Count", justify="right", style="ink.bold", no_wrap=True)
        if not mapping:
            table.add_row("[muted](none)[/muted]", "0")
        else:
            for key, count in mapping.items():
                label = _styled_choice(key, style_map) if style_map else escape(str(key))
                table.add_row(label, str(count))
        console.print(table)

    _render_bucket_table("By Status", stats.get("by_status", {}), _ISSUE_STATUS_STYLES)
    _render_bucket_table("By Urgency", stats.get("by_urgency", {}), _ISSUE_URGENCY_STYLES)
    _render_bucket_table("By Category", stats.get("by_category", {}))
    _render_bucket_table("By Task Category", stats.get("by_task_category", {}))
    by_project = stats.get("by_project", {})
    sorted_projects = dict(sorted(by_project.items(), key=lambda item: (-item[1], item[0])))
    _render_bucket_table("By Project", sorted_projects)
    console.print()
