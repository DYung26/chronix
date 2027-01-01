"""Tests for the `chronix issue` CLI subcommand group."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from rich.console import Console

from chronix.cli import app as cli_app
from chronix.cli import commands, formatting
from chronix.cli.app import ChronixShell
from chronix.cli.commands import issue_command
from chronix.cli.completer import ChronixCompleter
from chronix.core.issues import ISSUE_DB_ENV_VAR, IssueLedgerStore
from chronix.core.taxonomy import REGISTRY_PATH_ENV_VAR


def _write_registry(path: Path) -> Path:
    path.write_text(
        """\
version: 2
projects:
  chronix:
    layout: single_repo
  maestro:
    layout: single_repo
non_dir_projects:
  os:
    label: "OS"
    description: "Host admin"
no_project:
  sentinel: no_project
  aliases: ["_no_project", "none", ""]
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def issue_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    reg_path = _write_registry(tmp_path / "registry.yaml")
    db_path = tmp_path / "issues.db"
    monkeypatch.setenv(REGISTRY_PATH_ENV_VAR, str(reg_path))
    monkeypatch.setenv(ISSUE_DB_ENV_VAR, str(db_path))
    return db_path


def test_issue_help_and_unknown_subcommand(
    issue_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert issue_command([]) == 0
    help_out = capsys.readouterr().out
    for subcmd in ("log", "list", "show", "update", "triage", "promote", "stats"):
        assert subcmd in help_out

    assert issue_command(["log", "--help"]) == 0
    assert "Usage: issue log" in capsys.readouterr().out

    assert issue_command(["bogus"]) == 1
    assert "Unknown issue subcommand" in capsys.readouterr().out

    shell = ChronixShell()
    assert shell.execute_one_shot("help", []) == 0
    assert "issue <log|list|show|update|triage|...>" in capsys.readouterr().out


def test_issue_log_flags_dedup_and_validation(
    issue_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    long_title = "Sync crash on long payload " + ("segment-" * 15)
    rc = ChronixShell().execute_one_shot(
        "issue",
        [
            "log",
            long_title,
            "--summary",
            "Crashed when syncing empty tab",
            "--details",
            "Traceback in parser",
            "--proposed-fix",
            "Return early on empty body",
            "--why-it-matters",
            "Breaks scheduled sync",
            "--category",
            "error",
            "--urgency",
            "high",
            "--project",
            "chronix",
            "--source-agent",
            "codex",
            "--source-session-id",
            "sess-1",
            "--tag",
            "sync",
            "--tags",
            "cli,parser",
            "--evidence-ref",
            "path:chronix/core/todo.py",
            "--evidence-refs",
            "cmd:chronix sync",
            "--council-verdict",
            '{"decision": "promote", "score": 0.95}',
            "--triage-notes",
            "Initial note",
            "--actor",
            "agent-cli",
            "--json",
        ],
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    issue = payload["issue"]
    assert issue["title"] == long_title
    assert issue["category"] == "error"
    assert issue["urgency"] == "high"
    assert issue["status"] == "open"
    assert issue["project"] == "chronix"
    assert issue["task_category"] == "directory"
    assert issue["tags"] == ["sync", "cli", "parser"]
    assert issue["evidence_refs"] == ["path:chronix/core/todo.py", "cmd:chronix sync"]
    assert issue["council_verdict"] == {"decision": "promote", "score": 0.95}
    assert issue["occurrence_count"] == 1

    # Logging the same active fingerprint bumps occurrence_count instead of duplicating.
    assert (
        issue_command(
            [
                "log",
                "--title",
                long_title,
                "--category",
                "error",
                "--project",
                "chronix",
                "--tag",
                "repeat",
            ]
        )
        == 0
    )
    dedup_out = capsys.readouterr().out
    assert "Deduplicated into existing issue" in dedup_out
    assert "occurrences=2" in dedup_out

    # --no-deduplicate forces a separate row.
    assert (
        issue_command(
            [
                "log",
                long_title,
                "--category",
                "error",
                "--project",
                "chronix",
                "--no-deduplicate",
                "--json",
            ]
        )
        == 0
    )
    second = json.loads(capsys.readouterr().out)["issue"]
    assert second["id"] != issue["id"]
    assert second["occurrence_count"] == 1

    # Validation failures return exit code 1.
    assert issue_command(["log"]) == 1
    assert "Title is required" in capsys.readouterr().out

    assert issue_command(["log", "Positional", "--title", "Flag"]) == 1
    assert "not both" in capsys.readouterr().out

    assert issue_command(["log", "Bad cat", "--category", "invalid_cat"]) == 1
    assert "Invalid category" in capsys.readouterr().out


def test_issue_list_filters_and_rich_table(
    issue_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = IssueLedgerStore(issue_env)
    store.log_issue(
        "CLI table [ERROR] rendering",
        category="error",
        urgency="critical",
        project="chronix",
        source_agent="agent-a",
        tags=["ui", "rich"],
    )
    store.log_issue(
        "Host disk latency spike",
        category="slowness",
        urgency="medium",
        status="triaged",
        project="os",
        source_agent="agent-b",
        tags=["host"],
    )
    store.log_issue(
        "Standalone note friction",
        category="ux_friction",
        urgency="low",
        project="none",
        tags=["ux"],
    )

    # Filter by --project, --category, --urgency, --status in JSON mode.
    assert (
        issue_command(
            [
                "list",
                "--project",
                "chronix",
                "--category",
                "error",
                "--urgency",
                "critical",
                "--status",
                "open",
                "--json",
            ]
        )
        == 0
    )
    filtered = json.loads(capsys.readouterr().out)
    assert filtered["ok"] is True
    assert filtered["count"] == 1
    assert filtered["issues"][0]["title"] == "CLI table [ERROR] rendering"

    # Filter by --project none (alias for no_project), --tag, --search, --limit.
    assert issue_command(["list", "--project", "none", "--json"]) == 0
    no_proj = json.loads(capsys.readouterr().out)
    assert no_proj["count"] == 1
    assert no_proj["issues"][0]["task_category"] == "no_project"

    assert issue_command(["list", "--source-agent", "agent-b", "--tag", "host", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1

    assert issue_command(["list", "--search", "latency", "--limit", "1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1

    # Rich table rendering.
    rec_console = Console(record=True, width=120, theme=formatting.CHRONIX_THEME)
    monkeypatch.setattr(formatting, "console", rec_console)
    monkeypatch.setattr(commands, "console", rec_console)
    assert issue_command(["list"]) == 0
    table_text = rec_console.export_text()
    assert "CLI table [ERROR] rendering" in table_text
    assert "Host disk latency spike" in table_text
    assert "3 issue(s)." in table_text

    # Empty list message and invalid filter handling.
    assert issue_command(["list", "--search", "nonexistent-needle"]) == 0
    assert "No issues match your filters." in rec_console.export_text()

    assert issue_command(["list", "--limit", "-1"]) == 1
    assert issue_command(["list", "--status", "bogus"]) == 1


def test_issue_show_update_triage_promote_and_stats(
    issue_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = IssueLedgerStore(issue_env)
    i1 = store.log_issue(
        "Bracketed [WARN] sync error",
        summary="Sync fails intermittently",
        category="error",
        urgency="medium",
        project="chronix",
        tags=["sync", "retry"],
        evidence_refs=["log:1"],
    )
    i2 = store.log_issue(
        "Skill doc outdated",
        category="stale_skill",
        urgency="low",
        project="maestro",
    )

    # Update fields and clear list/text fields using '-'.
    assert (
        issue_command(
            [
                "update",
                i1["id"],
                "--urgency",
                "high",
                "--occurrence-count",
                "3",
                "--tags",
                "-",
                "--evidence-refs",
                "log:1,log:2",
                "--reason",
                "escalated after repro",
                "--actor",
                "reviewer",
                "--json",
            ]
        )
        == 0
    )
    updated = json.loads(capsys.readouterr().out)["issue"]
    assert updated["urgency"] == "high"
    assert updated["occurrence_count"] == 3
    assert updated["tags"] == []
    assert updated["evidence_refs"] == ["log:1", "log:2"]
    assert updated["version"] == 2

    assert issue_command(["update", i1["id"], "--occurrence-count", "abc"]) == 1
    capsys.readouterr()

    # Triage.
    assert (
        issue_command(
            [
                "triage",
                i1["id"],
                "--council-verdict",
                '{"decision": "fix_now", "confidence": 0.9}',
                "--triage-notes",
                "Confirmed reproducible",
                "--proposed-fix",
                "Add exponential backoff",
                "--json",
            ]
        )
        == 0
    )
    triaged = json.loads(capsys.readouterr().out)["issue"]
    assert triaged["status"] == "triaged"
    assert triaged["council_verdict"] == {"decision": "fix_now", "confidence": 0.9}
    assert triaged["triage_notes"] == "Confirmed reproducible"
    assert triaged["proposed_fix"] == "Add exponential backoff"
    assert triaged["version"] == 3

    # Promote (supports both positional task_id and --task-id).
    assert issue_command(["promote", i1["id"], "task_abc", "--task-id", "task_xyz"]) == 1
    assert "not both" in capsys.readouterr().out

    assert issue_command(["promote", i1["id"]]) == 1
    assert "Task ID is required" in capsys.readouterr().out

    assert (
        issue_command(
            [
                "promote",
                i1["id"],
                "--task-id",
                "task_900",
                "--triage-notes",
                "Scheduled for Sprint 4",
                "--json",
            ]
        )
        == 0
    )
    promoted = json.loads(capsys.readouterr().out)["issue"]
    assert promoted["status"] == "promoted"
    assert promoted["promoted_task_id"] == "task_900"
    assert promoted["version"] == 4

    assert issue_command(["promote", i2["id"], "task_901"]) == 0
    assert "Promoted issue" in capsys.readouterr().out

    # Show JSON + Rich detail panel with revisions.
    assert issue_command(["show", i1["id"], "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["ok"] is True
    assert shown["issue"]["id"] == i1["id"]
    assert [r["version"] for r in shown["revisions"]] == [1, 2, 3, 4]

    rec_console = Console(record=True, width=120, theme=formatting.CHRONIX_THEME)
    monkeypatch.setattr(formatting, "console", rec_console)
    monkeypatch.setattr(commands, "console", rec_console)
    assert issue_command(["show", i1["id"]]) == 0
    detail_text = rec_console.export_text()
    assert "Bracketed [WARN] sync error" in detail_text
    assert "Add exponential backoff" in detail_text
    assert "Revision history (4)" in detail_text
    assert "escalated after repro" in detail_text

    assert issue_command(["show", "i_missing"]) == 1
    capsys.readouterr()

    # Stats (unfiltered + filtered, JSON + Rich).
    assert issue_command(["stats", "--json"]) == 0
    all_stats = json.loads(capsys.readouterr().out)
    assert all_stats["ok"] is True
    assert all_stats["stats"]["total"] == 2
    assert all_stats["stats"]["total_occurrences"] == 4
    assert all_stats["stats"]["by_status"]["promoted"] == 2
    assert all_stats["stats"]["by_project"] == {"chronix": 1, "maestro": 1}

    assert issue_command(["stats", "--project", "chronix", "--urgency", "high", "--json"]) == 0
    filtered_stats = json.loads(capsys.readouterr().out)["stats"]
    assert filtered_stats["total"] == 1
    assert filtered_stats["total_occurrences"] == 3
    assert filtered_stats["by_project"] == {"chronix": 1}

    assert issue_command(["stats"]) == 0
    stats_text = rec_console.export_text()
    assert "Issue Ledger Stats" in stats_text
    assert "By Status" in stats_text
    assert "By Project" in stats_text


def test_issue_main_entrypoint_and_completer(
    issue_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["chronix", "issue", "log", "Entrypoint issue", "--project", "chronix", "--json"],
    )
    assert cli_app.main() == 0
    created = json.loads(capsys.readouterr().out)["issue"]
    assert created["title"] == "Entrypoint issue"

    completer = ChronixCompleter(["issue", "graph", "help"])
    subcmds = [
        c.text
        for c in completer.get_completions(Document("issue "), CompleteEvent())
    ]
    assert set(["log", "list", "show", "update", "triage", "promote", "stats"]).issubset(
        set(subcmds)
    )

    statuses = [
        c.text
        for c in completer.get_completions(Document("issue list --status "), CompleteEvent())
    ]
    assert "triaged" in statuses
    assert "promoted" in statuses

    categories = [
        c.text
        for c in completer.get_completions(Document("issue log foo --category "), CompleteEvent())
    ]
    assert "stale_skill" in categories

    urgencies = [
        c.text
        for c in completer.get_completions(Document("issue log foo --urgency "), CompleteEvent())
    ]
    assert "critical" in urgencies
