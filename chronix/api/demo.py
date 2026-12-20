"""Self-contained local-file demo workspace for Chronix Web UI & CLI previews.

Creates temporary local markdown task files and a valid ChronixConfig wired
into `_context`, so every read AND write operation (add, edit, done, pause,
resume, delete, block pause/resume, deadline backfill, multi-day schedule)
runs through the real Chronix engine without touching the user's real
~/.config/chronix/config.toml or Google Docs.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from chronix.config.settings import (
    ChronixConfig,
    LocalFileSourceConfig,
    ProjectConfig,
    SchedulingConfig,
    TimeBlockConfig,
    WorkWindowConfig,
)


def _local_tz_name() -> str:
    tz = datetime.now().astimezone().tzinfo
    key = getattr(tz, "key", None)
    if key:
        try:
            ZoneInfo(key)
            return key
        except Exception:
            pass
    return "UTC"


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def setup_demo_workspace() -> tuple[ChronixConfig, Path]:
    """Create a realistic temporary local-file Chronix workspace and load it into `_context`."""
    from chronix.cli.commands import _context
    from chronix.core.models import AdHocMeeting
    from chronix.mcp import tools_read

    demo_dir = Path(tempfile.mkdtemp(prefix="chronix-demo-"))
    atexit.register(lambda: shutil.rmtree(demo_dir, ignore_errors=True))

    tz_name = _local_tz_name()
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz).replace(second=0, microsecond=0)
    today = now.date()

    # Anchor deadlines relative to today so the demo always feels alive and urgent.
    ext_today_late = datetime.combine(today, time(17, 30), tzinfo=tz)
    ext_tomorrow = datetime.combine(today + timedelta(days=1), time(14, 0), tzinfo=tz)
    user_tomorrow = datetime.combine(today + timedelta(days=1), time(18, 0), tzinfo=tz)
    ext_day3 = datetime.combine(today + timedelta(days=2), time(16, 0), tzinfo=tz)
    user_day4 = datetime.combine(today + timedelta(days=3), time(17, 0), tzinfo=tz)
    computed_day5 = datetime.combine(today + timedelta(days=4), time(18, 0), tzinfo=tz)
    active_started = now - timedelta(minutes=22)
    paused_s1_start = now - timedelta(hours=3)
    paused_s1_end = now - timedelta(hours=2, minutes=15)
    created_old = now - timedelta(days=18)
    created_recent = now - timedelta(days=2)

    from chronix.core.todo import TaskParser

    header_line = f"- [ ] {TaskParser.TASK_IDENTIFIER}"

    core_file = demo_dir / "chronix-core.md"
    core_file.write_text(
        "\n".join(
            [
                "# Chronix Core",
                "",
                "## Architecture & Engine",
                header_line,
                f"- [ ] Finalize dual-track schedule serializer ::: id=crxA1b2C; estimate=90m; external_deadline={_fmt_dt(ext_today_late)}; ref=api-schema; mode=contiguous_preferred; track=primary; active_since={_fmt_dt(active_started)}; created={_fmt_dt(created_recent)}",
                "    Ensure primary and secondary timeline segments expose utilization telemetry, deadline violation flags, and conflict diffs cleanly.",
                f"- [ ] Ship proportional timeline scrubber & live needle ::: id=crxD3e4F; estimate=2h; user_deadline={_fmt_dt(user_tomorrow)}; deps=api-schema; mode=contiguous_preferred; track=primary; created={_fmt_dt(created_recent)}",
                "    Align hour ticks to configured work windows and render active sessions with a live elapsed ring.",
                f"- [ ] Audit overnight time-block boundary clamping ::: id=crxG5h6J; estimate=90m; external_deadline={_fmt_dt(ext_tomorrow)}; mode=atomic; track=primary; sessions=[{_fmt_dt(paused_s1_start)}/{_fmt_dt(paused_s1_end)}]; created={_fmt_dt(created_old)}",
                "    Double-check sleep blocks crossing midnight in negative UTC offsets.",
                f"- [ ] Benchmark dependency topological sort on 500 tasks ::: id=crxK7m8N; estimate=30m; mode=atomic; track=auto; created={_fmt_dt(created_old)}",
                f"- [ ] Write regression tests for session pause guard ::: id=crxP9q0R; estimate=25m; user_deadline={_fmt_dt(user_tomorrow)}; mode=atomic; track=secondary; created={_fmt_dt(created_recent)}",
                f"- [x] Migrate CLI output primitives to unified theme ::: id=crxZ1x2Y; estimate=1h; actual_duration=52m; mode=atomic; track=primary; created={_fmt_dt(created_old)}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    design_file = demo_dir / "design-system.md"
    design_file.write_text(
        "\n".join(
            [
                "# Design System",
                "",
                "## Visual Craft",
                header_line,
                f"- [ ] Refine horological amber & verdigris token contrast ::: id=dsnA1c2E; estimate=1h; external_deadline={_fmt_dt(ext_tomorrow)}; ref=tokens; mode=atomic; track=primary; created={_fmt_dt(created_recent)}",
                "    Verify WCAG AA contrast across Obsidian Ink dark surfaces and Atelier Paper light surfaces.",
                f"- [ ] Polish keyboard command palette transitions ::: id=dsnF3g4H; estimate=30m; deps=tokens; mode=flex; track=secondary; created={_fmt_dt(created_recent)}",
                f"- [ ] Design empty-state cadence illustrations ::: id=dsnJ5k6L; estimate=90m; deadline_computed={_fmt_dt(computed_day5)}; mode=flex; track=auto; created={_fmt_dt(created_old)}",
                f"- [ ] Document CLI typography & box-drawing spec ::: id=dsnM7n8P; estimate=20m; mode=atomic; track=secondary; created={_fmt_dt(created_old)}",
                f"- [x] Select tabular monospace scale for timestamps ::: id=dsnQ9r0S; estimate=30m; actual_duration=28m; mode=atomic; track=secondary; created={_fmt_dt(created_old)}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    ops_file = demo_dir / "personal-ops.md"
    ops_file.write_text(
        "\n".join(
            [
                "# Personal Ops",
                "",
                "## Weekly Cadence",
                header_line,
                f"- [ ] Review Q4 infrastructure invoice & Tailscale routes ::: id=opsA1b2C; estimate=25m; external_deadline={_fmt_dt(ext_day3)}; mode=atomic; track=secondary; created={_fmt_dt(created_recent)}",
                f"- [ ] Prepare architecture review notes for Friday sync ::: id=opsD3e4F; estimate=1h; user_deadline={_fmt_dt(user_day4)}; mode=atomic; track=primary; created={_fmt_dt(created_recent)}",
                f"- [ ] Clean up stale local git worktrees and caches ::: id=opsG5h6J; estimate=20m; mode=flex; track=secondary; created={_fmt_dt(created_old)}",
                f"- [ ] Archive completed sprint docs ::: id=opsK7m8N; estimate=15m; mode=atomic; track=auto; created={_fmt_dt(created_old)}",
                f"- [x] Rotate Google OAuth desktop credentials ::: id=opsZ9y8X; estimate=20m; actual_duration=18m; mode=atomic; track=secondary; created={_fmt_dt(created_old)}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = ChronixConfig(
        scheduling=SchedulingConfig(
            work_start_time=time(8, 30),
            work_end_time=time(19, 30),
            work_windows=[
                WorkWindowConfig(start_time=time(8, 30), end_time=time(19, 30)),
            ],
            timezone=tz_name,
            default_task_duration_minutes=45,
            sleep_windows=[
                TimeBlockConfig(
                    start_time=time(23, 30),
                    end_time=time(7, 0),
                    kind="sleep",
                    label="Sleep",
                )
            ],
            breaks=[
                TimeBlockConfig(
                    start_time=time(12, 30),
                    end_time=time(13, 15),
                    kind="break",
                    label="Lunch",
                ),
                TimeBlockConfig(
                    start_time=time(16, 15),
                    end_time=time(16, 30),
                    kind="break",
                    label="Coffee Reset",
                ),
            ],
            meetings=[
                TimeBlockConfig(
                    start_time=time(15, 0),
                    end_time=time(15, 30),
                    kind="meeting",
                    label="Daily Standup",
                )
            ],
        ),
        projects=[
            ProjectConfig(
                name="Chronix Core",
                priority=1,
                sources=[LocalFileSourceConfig(file_path=str(core_file))],
            ),
            ProjectConfig(
                name="Design System",
                priority=2,
                sources=[LocalFileSourceConfig(file_path=str(design_file))],
            ),
            ProjectConfig(
                name="Personal Ops",
                priority=3,
                sources=[LocalFileSourceConfig(file_path=str(ops_file))],
            ),
        ],
    )

    config_path = demo_dir / "config.toml"
    config.to_toml(config_path)

    # Point default config path helper in demo mode? We store config on _context
    # and also return it so WebAppService knows it is running in demo mode.
    _context.config = config
    _context.disabled_blocks.clear()

    # Sync all local sources into _context directly without touching user's config.toml
    from chronix.cli.sync_helpers import _sync_single_source_with_retries
    from chronix.integrations.factory import get_client

    synced_projects = []
    for source in config.all_sources():
        client = get_client(source)
        result, project, _ = _sync_single_source_with_retries(source, client, tz=tz)
        if result.outcome.value == "success" and project is not None:
            synced_projects.append(project)

    _context.projects = synced_projects
    _context.ad_hoc_meetings = [
        AdHocMeeting(
            start=datetime.combine(today, time(17, 0), tzinfo=tz),
            end=datetime.combine(today, time(17, 30), tzinfo=tz),
            label="Design Critique",
            source="local_files",
        )
    ]
    _context.last_sync = datetime.now(tz)

    # Monkeypatch ChronixConfig.get_default_path for this demo process so
    # tools_read/tools_write/config reloads operate strictly on demo_dir/config.toml.
    ChronixConfig.get_default_path = classmethod(lambda cls: config_path)  # type: ignore[method-assign]

    return config, config_path
