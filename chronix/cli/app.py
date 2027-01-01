"""CLI application entry point, interactive shell, and command wiring."""

from __future__ import annotations

import difflib
import os
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings

from chronix.cli.commands import (
    _context,
    _parse_edit_flags,
    add_command,
    blocks_command,
    calendar_command,
    conflicts_command,
    deadline_command,
    deadlines_command,
    delete_command,
    done_command,
    duration_command,
    explain_command,
    graph_command,
    help_command,
    issue_command,
    meta_command,
    mode_command,
    next_command,
    notify_command,
    pause_command,
    project_command,
    projects_command,
    rename_command,
    resume_command,
    schedule_command,
    status_command,
    sync_command,
    tabs_command,
    tasks_command,
    today_command,
    track_command,
    undone_command,
    update_command,
    web_command,
)
from chronix.cli.completer import ChronixCompleter
from chronix.cli.config_commands import config_command
from chronix.cli.formatting import console, format_duration, print_welcome_banner
from chronix.cli.highlighting import ChronixCommandLexer, chronix_style

# Commands that read from `_context` and need a full sync when invoked one-shot.
_FULL_CONTEXT_COMMANDS = frozenset(
    {"today", "schedule", "calendar", "explain", "deadlines", "conflicts", "status", "next", "tasks"}
)
_TASK_LOOKUP_COMMANDS = frozenset({"done", "pause", "resume"})
_INTERACTIVE_TASK_COMMANDS = frozenset({"done", "pause", "resume", "undone", "delete", "meta", "update"})
_SINGLE_PROJECT_COMMANDS = frozenset({"project"})


def _resolve_project_token_for_source(source_token: str, config) -> Optional[str]:
    """Resolve a --source token given in one-shot mode to its project name."""
    source = config.resolve_source(source_token)
    if source is not None:
        return source.project_name
    if hasattr(config, "resolve_project_name"):
        return config.resolve_project_name(source_token)
    project = config.find_project(source_token)
    return project.name if project is not None else None


def _create_history():
    """Use persistent ~/.config/chronix/.history when writable, falling back to InMemoryHistory."""
    try:
        hist_dir = Path.home() / ".config" / "chronix"
        hist_dir.mkdir(parents=True, exist_ok=True)
        return FileHistory(str(hist_dir / ".history"))
    except Exception:
        return InMemoryHistory()


class ChronixShell:
    """Interactive horological REPL shell for Chronix."""

    def __init__(self):
        self.running = False
        self.commands = {
            "status": status_command,
            "next": next_command,
            "today": today_command,
            "schedule": schedule_command,
            "tasks": tasks_command,
            "add": add_command,
            "sync": sync_command,
            "calendar": calendar_command,
            "projects": projects_command,
            "project": project_command,
            "tabs": tabs_command,
            "blocks": blocks_command,
            "explain": explain_command,
            "conflicts": conflicts_command,
            "config": config_command,
            "update": update_command,
            "rename": rename_command,
            "duration": duration_command,
            "deadline": deadline_command,
            "deadlines": deadlines_command,
            "mode": mode_command,
            "track": track_command,
            "done": done_command,
            "undone": undone_command,
            "pause": pause_command,
            "resume": resume_command,
            "meta": meta_command,
            "delete": delete_command,
            "graph": graph_command,
            "issue": issue_command,
            "notify": notify_command,
            "web": web_command,
            "help": help_command,
            "exit": self._exit_command,
            "quit": self._exit_command,
            "clear": self._clear_command,
            "cls": self._clear_command,
        }

        self.history = _create_history()
        self.history_nav_buffer = None
        self.history_nav_index = None

        kb = self._create_key_bindings()

        self.prompt_session = PromptSession(
            history=self.history,
            enable_history_search=True,
            key_bindings=kb,
            lexer=ChronixCommandLexer(known_commands=frozenset(self.commands)),
            completer=ChronixCompleter(self.commands.keys()),
            complete_while_typing=False,
            style=chronix_style,
            bottom_toolbar=self._render_bottom_toolbar,
        )

    def _render_bottom_toolbar(self):
        """Compact live status bar anchored to the bottom of the interactive shell."""
        parts: list[tuple[str, str]] = [("class:toolbar.accent", " ◐ chronix ")]

        if _context.projects:
            all_tasks = [t for p in _context.projects for t in p.tasks]
            open_tasks = [t for t in all_tasks if not t.completed]
            active_tasks = [t for t in open_tasks if t.is_active]

            parts.append(("class:toolbar.muted", "│ "))
            parts.append(("class:bottom-toolbar", f"{len(_context.projects)} proj · {len(open_tasks)} open "))

            if active_tasks:
                t = active_tasks[0]
                elapsed = t.compute_actual_duration()
                if t.active_since:
                    elapsed += max(datetime.now(timezone.utc) - t.active_since, timedelta())
                short_title = t.title if len(t.title) <= 28 else t.title[:25] + "…"
                parts.append(("class:toolbar.muted", "│ "))
                parts.append(("class:toolbar.live", f"● {short_title} ({format_duration(elapsed)}) "))

            if _context.disabled_blocks:
                parts.append(("class:toolbar.muted", "│ "))
                parts.append(("class:toolbar.warn", f"{len(_context.disabled_blocks)} block paused "))
        else:
            parts.append(("class:toolbar.muted", "│ not synced "))

        parts.append(("class:toolbar.muted", "│ Tab complete · web UI · Ctrl+R history "))
        return parts

    def _create_key_bindings(self) -> KeyBindings:
        """Create custom key bindings for history navigation with buffer support."""
        kb = KeyBindings()

        @kb.add("up")
        def _(event):
            buffer = event.app.current_buffer
            if buffer.complete_state:
                buffer.complete_previous()
                return
            history_items = buffer.history.get_strings()
            if self.history_nav_index is None:
                self.history_nav_buffer = buffer.text
                self.history_nav_index = len(history_items) - 1
            else:
                self.history_nav_index -= 1
            if self.history_nav_index < 0:
                self.history_nav_index = 0
            if history_items and self.history_nav_index < len(history_items):
                item = history_items[self.history_nav_index]
                buffer.document = Document(item, len(item))

        @kb.add("down")
        def _(event):
            buffer = event.app.current_buffer
            if buffer.complete_state:
                buffer.complete_next()
                return
            history_items = buffer.history.get_strings()
            if self.history_nav_index is not None:
                self.history_nav_index += 1
                if self.history_nav_index >= len(history_items):
                    restored = self.history_nav_buffer or ""
                    buffer.document = Document(restored, len(restored))
                    self.history_nav_index = None
                    self.history_nav_buffer = None
                else:
                    item = history_items[self.history_nav_index]
                    buffer.document = Document(item, len(item))

        return kb

    def _exit_command(self, args: list[str]) -> int:
        self.running = False
        console.print("[muted]Goodbye.[/muted]")
        return 0

    def _clear_command(self, args: list[str]) -> int:
        os.system("cls" if os.name == "nt" else "clear")
        print_welcome_banner()
        return 0

    def _suggest_command(self, command_name: str) -> None:
        console.print(f"[warn.bold]Unknown command:[/warn.bold] {command_name}")
        matches = difflib.get_close_matches(command_name, self.commands.keys(), n=3, cutoff=0.5)
        if matches:
            suggestions = ", ".join(f"[primary]{m}[/primary]" for m in matches)
            console.print(f"[muted]Did you mean:[/muted] {suggestions}?")
        else:
            console.print("[muted]Type 'help' for the command catalog.[/muted]")

    def _read_continued_input(self, initial_input: str) -> str:
        combined = initial_input
        while combined.rstrip().endswith("\\"):
            combined = combined.rstrip()[:-1].rstrip()
            next_line = self.prompt_session.prompt([("class:prompt.arrow", "  … ")]).strip()
            combined = combined + " " + next_line if next_line else combined
        return combined

    def _execute_command_chain(self, user_input: str) -> bool:
        """Execute command chain with && and ; support."""
        semicolon_segments = user_input.split(";")
        overall_success = True

        for segment in semicolon_segments:
            segment = segment.strip()
            if not segment:
                continue

            and_commands = segment.split("&&")
            segment_success = True

            for command_str in and_commands:
                command_str = command_str.strip()
                if not command_str:
                    continue

                try:
                    parts = shlex.split(command_str)
                except ValueError as e:
                    console.print(f"[danger]Error parsing command:[/danger] {e}")
                    segment_success = False
                    break

                if not parts:
                    continue

                command_name = parts[0]
                args = parts[1:]

                if command_name not in self.commands:
                    self._suggest_command(command_name)
                    segment_success = False
                    break

                command = self.commands[command_name]
                try:
                    result = command(args)
                    if result != 0:
                        segment_success = False
                        break
                except KeyboardInterrupt:
                    console.print("\n^C")
                    segment_success = False
                    break
                except Exception as e:
                    console.print(f"[danger]Error executing command:[/danger] {e}")
                    segment_success = False
                    break

            if not segment_success:
                overall_success = False

        return overall_success

    def _run_startup_commands(self) -> None:
        from chronix.config import ChronixConfig

        try:
            config = ChronixConfig.load_or_default()
        except Exception as e:
            console.print(f"[warn.bold]▲[/warn.bold] Failed to load configuration for startup commands: {e}")
            return

        for tokens in config.startup.commands:
            command_name, args = tokens[0], tokens[1:]
            console.print(f"[muted]▸ {' '.join(tokens)}[/muted]")

            command = self.commands.get(command_name)
            if command is None:
                console.print(f"[warn.bold]▲[/warn.bold] Unknown startup command: '{command_name}'")
                continue

            try:
                command(args)
            except Exception as e:
                console.print(f"[warn.bold]▲[/warn.bold] Startup command '{command_name}' failed: {e}")

    def run(self):
        """Run the interactive shell."""
        os.system("cls" if os.name == "nt" else "clear")
        self.running = True
        print_welcome_banner()
        self._run_startup_commands()

        prompt_tokens = [
            ("class:prompt.glyph", "◐ "),
            ("class:prompt.name", "chronix"),
            ("class:prompt.arrow", " › "),
        ]

        while self.running:
            try:
                user_input = self.prompt_session.prompt(prompt_tokens).strip()
                if not user_input:
                    continue

                user_input = self._read_continued_input(user_input)
                self._execute_command_chain(user_input)

                self.history_nav_buffer = None
                self.history_nav_index = None
            except KeyboardInterrupt:
                console.print("\n[muted]Use 'exit' or 'quit' to leave the shell.[/muted]")
                self.history_nav_buffer = None
                self.history_nav_index = None
                continue
            except EOFError:
                console.print("\n[muted]Goodbye.[/muted]")
                break

    def execute_one_shot(self, command_name: str, args: list[str]) -> int:
        """Execute a single command and exit."""
        if command_name in ("-h", "--help"):
            return help_command([])
        if command_name in ("-v", "--version"):
            console.print("[primary.bold]◐ chronix[/primary.bold] [muted]v0.1.0[/muted]")
            return 0
        if command_name not in self.commands:
            self._suggest_command(command_name)
            return 1

        try:
            self._ensure_context_for_one_shot(command_name, args)
        except Exception as e:
            console.print(f"[danger.bold]✕ Error:[/danger.bold] {e}")
            return 1

        command = self.commands[command_name]
        try:
            return command(args)
        except Exception as e:
            console.print(f"[danger.bold]✕ Error:[/danger.bold] {e}")
            return 1

    def _ensure_context_for_one_shot(self, command_name: str, args: list[str]) -> None:
        if not args and command_name in _INTERACTIVE_TASK_COMMANDS:
            raise ValueError(
                f"'{command_name}' requires a task_id when run as a one-shot command "
                f"(its interactive prompt has no synced context to resolve a task_id against here). "
                f"Run the chronix shell for the interactive form, or pass a task_id directly."
            )

        if command_name in _FULL_CONTEXT_COMMANDS:
            sync_command([])
        elif command_name in _TASK_LOOKUP_COMMANDS:
            doc_token, remaining = _parse_edit_flags(args)
            from chronix.config import ChronixConfig

            config = ChronixConfig.load_or_default()
            if doc_token is None:
                resolved_project: str | None = None
                positional_id = next((tok for tok in remaining if not tok.startswith("-")), None)
                if positional_id:
                    try:
                        from chronix.core.graph import TaskGraphStore

                        store = TaskGraphStore()
                        graph = store.get_graph()
                        for node in graph.get("nodes", []):
                            if node.get("root_task_id") == positional_id and node.get("project"):
                                cand = _resolve_project_token_for_source(str(node["project"]), config)
                                if cand:
                                    resolved_project = cand
                                    break
                    except Exception:
                        resolved_project = None
                if resolved_project:
                    sync_command([resolved_project])
                else:
                    sync_command([])
            else:
                project_name = _resolve_project_token_for_source(doc_token, config)
                if project_name is None:
                    raise ValueError(f"Unknown source or project: '{doc_token}'")
                sync_command([project_name])
        elif command_name in _SINGLE_PROJECT_COMMANDS:
            if args and not args[0].startswith("--") and args[0] != "create":
                sync_command([args[0]])


def main():
    """Main CLI entry point."""
    shell = ChronixShell()

    if len(sys.argv) > 1:
        command_name = sys.argv[1]
        args = sys.argv[2:]
        return shell.execute_one_shot(command_name, args)
    else:
        try:
            shell.run()
            return 0
        except KeyboardInterrupt:
            console.print("\n[muted]Goodbye.[/muted]")
            return 0


if __name__ == "__main__":
    sys.exit(main())
