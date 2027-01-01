"""Context-aware tab autocompletion for the Chronix interactive shell."""

from __future__ import annotations

import shlex
from typing import Iterable

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document

COMMAND_META: dict[str, str] = {
    "status": "At-a-glance cockpit summary",
    "next": "Active & immediate next task",
    "today": "Today's timeline [HH:MM] [--split]",
    "schedule": "Multi-day forecast [days|s-e|from d]",
    "tasks": "Searchable unified task backlog",
    "add": "Create a new task",
    "update": "Edit an existing task",
    "done": "Mark task complete",
    "undone": "Reopen completed task",
    "resume": "Start / resume work session",
    "pause": "Pause active work session",
    "explain": "Show task dossier & queue rank",
    "delete": "Delete a task permanently",
    "rename": "Rename a task",
    "duration": "Update estimated duration",
    "deadline": "Set/clear deadline [--user]",
    "deadlines": "Backfill computed deadlines",
    "mode": "Set execution mode",
    "track": "Set schedule track",
    "meta": "Set or remove metadata",
    "sync": "Sync configured projects",
    "projects": "List projects & sources",
    "project": "List tasks for one project or create a new project",
    "tabs": "List Google Docs tabs",
    "conflicts": "Show cross-source conflicts",
    "blocks": "View or pause/resume time blocks",
    "calendar": "Sync schedule to Google Calendar",
    "graph": "Manage progressive subtask DAGs & history",
    "issue": "Log, inspect, triage, and promote agent issues",
    "notify": "Check Notify WhatsApp gateway or send alert",
    "config": "Manage config.toml",
    "web": "Launch the Chronix Web UI",
    "clear": "Clear screen",
    "help": "Show command catalog",
    "exit": "Exit shell",
}

_TASK_ID_COMMANDS = frozenset(
    {
        "explain",
        "done",
        "undone",
        "pause",
        "resume",
        "update",
        "delete",
        "rename",
        "duration",
        "deadline",
        "mode",
        "track",
        "meta",
    }
)

_PROJECT_COMMANDS = frozenset({"project", "sync", "tabs"})

_COMMAND_FLAGS: dict[str, list[str]] = {
    "today": ["--split"],
    "calendar": ["--split", "--force"],
    "tasks": ["--project", "--status", "--track", "--mode", "--search", "--limit"],
    "project": ["create", "--new-doc", "--document-id", "--priority", "--page", "--per-page", "--status"],
    "deadline": ["--user", "--source"],
    "deadlines": ["--all", "--source", "--dry-run"],
    "web": ["--port", "--host", "--open", "--demo"],
    "add": ["--source", "--tab", "--desc", "--deadline", "--user-deadline", "--mode", "--track", "--ref", "--depends"],
    "update": ["--source", "--title", "--duration", "--desc", "--deadline", "--user-deadline", "--mode", "--track", "--ref", "--depends"],
    "issue": [
        "--project",
        "--category",
        "--urgency",
        "--status",
        "--task-category",
        "--source-agent",
        "--tag",
        "--tags",
        "--search",
        "--limit",
        "--offset",
        "--summary",
        "--details",
        "--proposed-fix",
        "--why-it-matters",
        "--triage-notes",
        "--council-verdict",
        "--task-id",
        "--json",
    ],
}


class ChronixCompleter(Completer):
    """Smart completer for commands, task IDs (with titles), projects, blocks, and flags."""

    def __init__(self, known_commands: Iterable[str]):
        self._commands = sorted(set(known_commands))

    def _get_projects(self) -> list[str]:
        from chronix.cli.commands import _context
        from chronix.config import ChronixConfig

        try:
            config = _context.config or ChronixConfig.load_or_default()
            return [p.name for p in config.projects]
        except Exception:
            return []

    def _get_tasks(self) -> list[tuple[str, str]]:
        from chronix.cli.commands import _context

        seen: set[str] = set()
        items: list[tuple[str, str]] = []
        for proj in _context.projects:
            for t in proj.tasks:
                if t.id and t.id not in seen:
                    seen.add(t.id)
                    status = "done" if t.completed else "live" if t.is_active else "open"
                    title = t.title if len(t.title) <= 44 else t.title[:41] + "…"
                    items.append((t.id, f"[{status}] {title}"))
        return items

    def _get_block_names(self) -> list[str]:
        from chronix.cli.commands import _context
        from chronix.config import ChronixConfig

        try:
            config = _context.config or ChronixConfig.load_or_default()
            all_blocks = (
                config.scheduling.sleep_windows + config.scheduling.breaks + config.scheduling.meetings
            )
            return sorted({(b.label or b.kind) for b in all_blocks})
        except Exception:
            return []

    def get_completions(self, document: Document, complete_event):
        text_before = document.text_before_cursor
        # Only consider the segment after the last && or ;
        for sep in ("&&", ";"):
            if sep in text_before:
                text_before = text_before.rsplit(sep, 1)[-1]

        stripped = text_before.lstrip()
        ends_with_space = bool(text_before) and text_before[-1].isspace()

        try:
            tokens = shlex.split(stripped)
        except ValueError:
            tokens = stripped.split()

        if not tokens or (len(tokens) == 1 and not ends_with_space):
            prefix = tokens[0].lower() if tokens else ""
            for cmd in self._commands:
                if cmd.startswith(prefix):
                    yield Completion(
                        cmd,
                        start_position=-len(prefix),
                        display_meta=COMMAND_META.get(cmd, ""),
                    )
            return

        cmd = tokens[0]
        arg_tokens = tokens[1:]
        current = "" if ends_with_space else (arg_tokens[-1] if arg_tokens else "")
        prev = (
            (arg_tokens[-1] if arg_tokens else "")
            if ends_with_space
            else (arg_tokens[-2] if len(arg_tokens) >= 2 else "")
        )
        arg_pos = len(arg_tokens) if ends_with_space else max(0, len(arg_tokens) - 1)

        # Flag value completions
        if prev in ("--source", "--project"):
            for proj in self._get_projects():
                if proj.lower().startswith(current.lower()):
                    val = f'"{proj}"' if " " in proj else proj
                    yield Completion(val, start_position=-len(current), display_meta="project")
            return
        if prev == "--status":
            if cmd == "issue":
                from chronix.core.issues import VALID_STATUSES

                for s in VALID_STATUSES:
                    if s.startswith(current.lower()):
                        yield Completion(s, start_position=-len(current))
                return
            for s in ("incomplete", "complete", "all"):
                if s.startswith(current.lower()):
                    yield Completion(s, start_position=-len(current))
            return
        if cmd == "issue" and prev == "--category":
            from chronix.core.issues import VALID_CATEGORIES

            for c in VALID_CATEGORIES:
                if c.startswith(current.lower()):
                    yield Completion(c, start_position=-len(current))
            return
        if cmd == "issue" and prev == "--urgency":
            from chronix.core.issues import VALID_URGENCIES

            for u in VALID_URGENCIES:
                if u.startswith(current.lower()):
                    yield Completion(u, start_position=-len(current))
            return
        if prev == "--mode":
            for m in ("atomic", "flex", "contiguous_preferred"):
                if m.startswith(current.lower()):
                    yield Completion(m, start_position=-len(current))
            return
        if prev == "--track":
            for t in ("auto", "primary", "secondary"):
                if t.startswith(current.lower()):
                    yield Completion(t, start_position=-len(current))
            return

        # Flag name completions
        if current.startswith("-"):
            for flag in _COMMAND_FLAGS.get(cmd, []):
                if flag.startswith(current):
                    yield Completion(flag, start_position=-len(current))
            return

        # Subcommand & positional completions
        if cmd == "issue" and arg_pos == 0:
            for sub, meta in (
                ("log", "Log a new issue or bump duplicate"),
                ("list", "List and filter issues"),
                ("show", "Show issue details and history"),
                ("update", "Update issue fields"),
                ("triage", "Record council triage verdict and notes"),
                ("promote", "Promote an issue to a Chronix task"),
                ("stats", "Show aggregate issue statistics"),
            ):
                if sub.startswith(current.lower()):
                    yield Completion(sub, start_position=-len(current), display_meta=meta)
            return

        if cmd == "config" and arg_pos == 0:
            for sub, meta in (
                ("show", "Display current configuration"),
                ("validate", "Validate config.toml"),
                ("reload", "Reload config into session"),
                ("path", "Print config path"),
                ("init", "Initialize default config"),
            ):
                if sub.startswith(current.lower()):
                    yield Completion(sub, start_position=-len(current), display_meta=meta)
            return

        if cmd == "blocks":
            if arg_pos == 0:
                for sub in ("pause", "resume"):
                    if sub.startswith(current.lower()):
                        yield Completion(sub, start_position=-len(current))
            elif arg_pos == 1:
                names = self._get_block_names()
                if arg_tokens and arg_tokens[0] == "resume":
                    names = ["all"] + names
                for name in names:
                    if name.lower().startswith(current.lower()):
                        yield Completion(name, start_position=-len(current), display_meta="block")
            return

        if cmd in _PROJECT_COMMANDS:
            for proj in self._get_projects():
                if proj.lower().startswith(current.lower()):
                    val = f'"{proj}"' if " " in proj else proj
                    yield Completion(val, start_position=-len(current), display_meta="project")
            return

        if cmd in _TASK_ID_COMMANDS and arg_pos == 0:
            for tid, meta in self._get_tasks():
                if tid.lower().startswith(current.lower()) or current.lower() in meta.lower():
                    yield Completion(tid, start_position=-len(current), display_meta=meta)
            return

        if cmd == "mode" and arg_pos == 1:
            for m in ("atomic", "flex", "contiguous_preferred"):
                if m.startswith(current.lower()):
                    yield Completion(m, start_position=-len(current))
            return

        if cmd == "track" and arg_pos == 1:
            for t in ("auto", "primary", "secondary"):
                if t.startswith(current.lower()):
                    yield Completion(t, start_position=-len(current))
            return
