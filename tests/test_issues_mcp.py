"""Unit and integration tests for Chronix Issue Ledger MCP tools."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from chronix.cli.commands import _context
from chronix.core.issues import ISSUE_DB_ENV_VAR, IssueLedgerStore
from chronix.core.taxonomy import REGISTRY_PATH_ENV_VAR, ensure_local_task_file
from chronix.mcp import tools_issues, tools_read, tools_write


def _write_registry(path: Path) -> Path:
    path.write_text(
        """\
version: 2
projects:
  chronix:
    layout: single_repo
non_dir_projects:
  os:
    label: "OS"
    description: "Host admin"
  workflow:
    label: "Workflow"
no_project:
  sentinel: no_project
  aliases: ["_no_project", "none", ""]
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    db_path = tmp_path / "issue_ledger.db"
    registry_path = _write_registry(tmp_path / "registry.yaml")
    no_project_file = tmp_path / "no_project.md"
    non_dir_dir = tmp_path / "non_dir"
    chronix_file = tmp_path / "chronix_tasks.md"
    ensure_local_task_file(chronix_file, "chronix")
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        f"""\
[scheduling]
timezone = "UTC"

[taxonomy]
registry_path = "{registry_path}"
no_project_file = "{no_project_file}"
non_dir_dir = "{non_dir_dir}"
enable_no_project = true

[[projects]]
name = "chronix"

[[projects.sources]]
type = "local_files"
file_path = "{chronix_file}"
""",
        encoding="utf-8",
    )

    monkeypatch.setenv(ISSUE_DB_ENV_VAR, str(db_path))
    monkeypatch.setenv(REGISTRY_PATH_ENV_VAR, str(registry_path))
    monkeypatch.setenv("CHRONIX_CONFIG_PATH", str(config_file))

    prev_projects = _context.projects
    prev_meetings = _context.ad_hoc_meetings
    prev_config = _context.config
    prev_last_sync = _context.last_sync
    _context.projects = []
    _context.ad_hoc_meetings = []
    _context.config = None
    _context.last_sync = None

    yield {
        "db_path": db_path,
        "registry_path": registry_path,
        "config_file": config_file,
        "chronix_file": chronix_file,
        "no_project_file": no_project_file,
        "non_dir_dir": non_dir_dir,
    }

    _context.projects = prev_projects
    _context.ad_hoc_meetings = prev_meetings
    _context.config = prev_config
    _context.last_sync = prev_last_sync


def test_issue_log_creates_and_deduplicates(isolated_env: dict[str, Path]) -> None:
    first = tools_issues.issue_log(
        "MCP sync fails on empty tab",
        summary="Empty tab throws KeyError",
        details="Reproduced during cold MCP startup",
        proposed_fix="Check tab existence before indexing",
        why_it_matters="Breaks initial sync",
        category="error",
        urgency="high",
        project="chronix",
        source_agent="chronix-specialist",
        source_session_id="sess-1",
        evidence_refs=["path:chronix/mcp/tools_read.py"],
        tags=["mcp", "sync"],
    )
    assert first["ok"] is True
    assert first["deduplicated"] is False
    issue = first["issue"]
    assert issue["id"].startswith("i_")
    assert issue["task_category"] == "directory"
    assert issue["occurrence_count"] == 1
    assert issue["version"] == 1

    duplicate = tools_issues.issue_log(
        "  mcp sync fails on empty tab ",
        category="error",
        project="chronix",
        source_agent="other-agent",
        evidence_refs=["cmd:chronix sync"],
        tags=["sync", "cold-start"],
    )
    assert duplicate["ok"] is True
    assert duplicate["deduplicated"] is True
    assert duplicate["issue"]["id"] == issue["id"]
    assert duplicate["issue"]["occurrence_count"] == 2
    assert duplicate["issue"]["version"] == 2
    assert duplicate["issue"]["evidence_refs"] == [
        "path:chronix/mcp/tools_read.py",
        "cmd:chronix sync",
    ]
    assert duplicate["issue"]["tags"] == ["mcp", "sync", "cold-start"]

    distinct = tools_issues.issue_log(
        "MCP sync fails on empty tab",
        category="error",
        project="chronix",
        deduplicate=False,
    )
    assert distinct["ok"] is True
    assert distinct["deduplicated"] is False
    assert distinct["issue"]["id"] != issue["id"]


def test_issue_log_validation_errors(isolated_env: dict[str, Path]) -> None:
    empty_title = tools_issues.issue_log("   ")
    assert empty_title["ok"] is False
    assert empty_title["error"] == "validation_error"

    bad_category = tools_issues.issue_log("Valid", category="unknown_cat")
    assert bad_category["ok"] is False
    assert bad_category["error"] == "validation_error"

    promoted_missing_task = tools_issues.issue_log(
        "Valid",
        status="promoted",
        promoted_task_id="",
    )
    assert promoted_missing_task["ok"] is False
    assert promoted_missing_task["error"] == "validation_error"


def test_issue_get_and_update_with_history(isolated_env: dict[str, Path]) -> None:
    created = tools_issues.issue_log("Disk space warning", project="os", urgency="low")
    issue_id = created["issue"]["id"]

    updated = tools_issues.issue_update(
        issue_id,
        urgency="high",
        project="chronix",
        tags=["storage", "urgent"],
        actor="triage-bot",
        reason="escalated",
    )
    assert updated["ok"] is True
    assert updated["issue"]["urgency"] == "high"
    assert updated["issue"]["project"] == "chronix"
    assert updated["issue"]["task_category"] == "directory"
    assert updated["issue"]["version"] == 2

    fetched = tools_issues.issue_get(issue_id)
    assert fetched["ok"] is True
    assert fetched["issue"]["id"] == issue_id
    assert [rev["version"] for rev in fetched["revisions"]] == [1, 2]
    assert fetched["revisions"][1]["actor"] == "triage-bot"
    assert fetched["revisions"][1]["reason"] == "escalated"

    without_history = tools_issues.issue_get(issue_id, include_history=False)
    assert without_history["ok"] is True
    assert "revisions" not in without_history

    missing = tools_issues.issue_get("i_missing")
    assert missing == {"ok": False, "error": "issue_not_found", "identifier": "i_missing"}

    blank = tools_issues.issue_get("  ")
    assert blank["ok"] is False
    assert blank["error"] == "validation_error"

    missing_update = tools_issues.issue_update("i_missing", urgency="high")
    assert missing_update == {
        "ok": False,
        "error": "issue_not_found",
        "identifier": "i_missing",
    }

    bad_promote_update = tools_issues.issue_update(issue_id, status="promoted")
    assert bad_promote_update["ok"] is False
    assert bad_promote_update["error"] == "validation_error"


def test_issue_triage_updates_verdict_and_reclassifies(
    isolated_env: dict[str, Path],
) -> None:
    created = tools_issues.issue_log("Slow startup", category="other", urgency="low")
    issue_id = created["issue"]["id"]

    triaged = tools_issues.issue_triage(
        issue_id,
        council_verdict={"decision": "fix_soon", "confidence": 0.92},
        triage_notes="Cache registry parsing",
        urgency="medium",
        category="slowness",
        proposed_fix="Memoize load_taxonomy",
    )
    assert triaged["ok"] is True
    assert triaged["issue"]["status"] == "triaged"
    assert triaged["issue"]["urgency"] == "medium"
    assert triaged["issue"]["category"] == "slowness"
    assert triaged["issue"]["proposed_fix"] == "Memoize load_taxonomy"
    assert triaged["issue"]["council_verdict"] == {
        "decision": "fix_soon",
        "confidence": 0.92,
    }
    assert triaged["issue"]["triage_notes"] == "Cache registry parsing"

    missing = tools_issues.issue_triage("i_missing", triage_notes="nope")
    assert missing["ok"] is False
    assert missing["error"] == "issue_not_found"


def test_issue_list_filters_and_stats(isolated_env: dict[str, Path]) -> None:
    first = tools_issues.issue_log(
        "SQLite lock timeout",
        category="error",
        urgency="critical",
        project="chronix",
        source_agent="agent-alpha",
        tags=["sqlite", "timeout"],
        details="Deadlock under concurrent writes",
    )["issue"]
    tools_issues.issue_log(
        "SQLite lock timeout",
        category="error",
        project="chronix",
    )
    second = tools_issues.issue_log(
        "Stale systemd instructions",
        category="stale_agents_md",
        urgency="medium",
        project="os",
        source_agent="agent-beta",
        tags=["docs"],
    )["issue"]
    tools_issues.issue_triage(second["id"], triage_notes="refresh unit guide")
    third = tools_issues.issue_log(
        "No project friction",
        category="ux_friction",
        urgency="low",
    )["issue"]

    by_status = tools_issues.issue_list(status="triaged")
    assert by_status["ok"] is True
    assert by_status["count"] == 1
    assert by_status["issues"][0]["id"] == second["id"]

    by_search = tools_issues.issue_list(search="concurrent writes")
    assert [i["id"] for i in by_search["issues"]] == [first["id"]]

    by_tag = tools_issues.issue_list(tag="docs")
    assert [i["id"] for i in by_tag["issues"]] == [second["id"]]

    by_task_cat = tools_issues.issue_list(task_category="no_project")
    assert [i["id"] for i in by_task_cat["issues"]] == [third["id"]]

    paged = tools_issues.issue_list(limit=2, offset=1)
    assert paged["ok"] is True
    assert paged["count"] == 2

    invalid_filter = tools_issues.issue_list(status="bogus")
    assert invalid_filter["ok"] is False
    assert invalid_filter["error"] == "validation_error"

    stats = tools_issues.issue_stats()
    assert stats["ok"] is True
    assert stats["total"] == 3
    assert stats["total_occurrences"] == 4
    assert stats["by_status"]["open"] == 2
    assert stats["by_status"]["triaged"] == 1
    assert stats["by_category"]["error"] == 1
    assert stats["by_urgency"]["critical"] == 1
    assert stats["by_task_category"]["directory"] == 1
    assert stats["by_task_category"]["non_directory"] == 1
    assert stats["by_task_category"]["no_project"] == 1
    assert stats["by_project"] == {"chronix": 1, "os": 1, "no_project": 1}


def test_issue_promote_links_existing_task_id(isolated_env: dict[str, Path]) -> None:
    created = tools_issues.issue_log("Existing task candidate", project="chronix")
    issue_id = created["issue"]["id"]

    linked = tools_issues.issue_promote(
        issue_id,
        task_id="task-existing-42",
        triage_notes="already tracked",
        council_verdict="link",
        actor="reviewer",
    )
    assert linked["ok"] is True
    assert linked["created_task"] is False
    assert linked["task_id"] == "task-existing-42"
    assert linked["issue"]["status"] == "promoted"
    assert linked["issue"]["promoted_task_id"] == "task-existing-42"
    assert linked["issue"]["triage_notes"] == "already tracked"
    assert linked["issue"]["council_verdict"] == "link"

    empty_task = tools_issues.issue_promote(issue_id, task_id="   ")
    assert empty_task["ok"] is False
    assert empty_task["error"] == "validation_error"

    missing = tools_issues.issue_promote("i_missing", task_id="task-1")
    assert missing["ok"] is False
    assert missing["error"] == "issue_not_found"


def test_issue_promote_creates_chronix_task_via_add_task(
    isolated_env: dict[str, Path],
) -> None:
    created = tools_issues.issue_log(
        "Fix duplicate ref check on non-dir tasks",
        summary="Duplicate ref allowed in fallback files",
        details="Reproduced when adding two tasks with same ref",
        proposed_fix="Sync all effective sources before ref check",
        why_it_matters="Prevents ref collisions",
        category="wrong_behavior",
        urgency="high",
        project="chronix",
    )
    issue_id = created["issue"]["id"]

    with patch.object(tools_write, "add_task", wraps=tools_write.add_task) as add_spy:
        promoted = tools_issues.issue_promote(
            issue_id,
            duration="45m",
            ref="fix-dup-ref-nondir",
            delegation_mode="human",
            triage_notes="Approved by council",
            council_verdict={"decision": "promote"},
        )
    assert promoted["ok"] is True
    assert promoted["created_task"] is True
    task_id = promoted["task_id"]
    assert promoted["task"]["ok"] is True
    assert promoted["task"]["task_id"] == task_id
    assert promoted["task"]["project_name"] == "chronix"
    assert promoted["issue"]["status"] == "promoted"
    assert promoted["issue"]["promoted_task_id"] == task_id
    assert promoted["issue"]["triage_notes"] == "Approved by council"

    add_spy.assert_called_once()
    passed_description = add_spy.call_args.kwargs["description"]
    assert "Duplicate ref allowed in fallback files" in passed_description
    assert "Proposed fix: Sync all effective sources before ref check" in passed_description
    assert "Why it matters: Prevents ref collisions" in passed_description
    assert f"Source issue: {issue_id}" in passed_description

    explained = tools_read.explain(task_id)
    assert explained["ok"] is True
    assert explained["task"]["title"] == "Fix duplicate ref check on non-dir tasks"
    assert explained["task"]["duration"] == "45minutes"
    assert explained["task"]["ref"] == "fix-dup-ref-nondir"

    double_promote = tools_issues.issue_promote(issue_id)
    assert double_promote["ok"] is False
    assert double_promote["error"] == "validation_error"

    no_project_issue = tools_issues.issue_log("General workflow friction")["issue"]
    no_proj_promoted = tools_issues.issue_promote(no_project_issue["id"])
    assert no_proj_promoted["ok"] is True
    assert no_proj_promoted["created_task"] is True
    assert no_proj_promoted["task"]["task_category"] == "no_project"
    assert no_proj_promoted["issue"]["promoted_task_id"] == no_proj_promoted["task_id"]


def test_issue_promote_propagates_add_task_error_without_mutating_issue(
    isolated_env: dict[str, Path],
) -> None:
    created = tools_issues.issue_log("Task creation failure case", project="chronix")
    issue_id = created["issue"]["id"]

    failed = tools_issues.issue_promote(issue_id, duration="not-a-duration")
    assert failed["ok"] is False
    assert failed["error"] == "validation_error"
    assert failed["field"] == "duration"

    still_open = IssueLedgerStore().get_issue(issue_id)
    assert still_open is not None
    assert still_open["status"] == "open"
    assert still_open["promoted_task_id"] == ""

    # Reservation was released on failure, so retrying promotion succeeds.
    retried = tools_issues.issue_promote(issue_id, duration="30m", ref="retry-after-fail")
    assert retried["ok"] is True
    assert retried["created_task"] is True
    assert retried["issue"]["status"] == "promoted"


def test_issue_promote_concurrent_callers_only_create_one_task(
    isolated_env: dict[str, Path],
) -> None:
    created = tools_issues.issue_log("Concurrent promotion race", project="chronix")
    issue_id = created["issue"]["id"]

    start_barrier = threading.Barrier(2)
    entered_add_task = threading.Event()
    release_add_task = threading.Event()
    add_task_calls: list[str] = []
    calls_lock = threading.Lock()

    def slow_add_task(**kwargs: object) -> dict[str, object]:
        with calls_lock:
            idx = len(add_task_calls) + 1
            task_id = f"task-concurrent-{idx}"
            add_task_calls.append(task_id)
        entered_add_task.set()
        release_add_task.wait(timeout=5.0)
        return {"ok": True, "task_id": task_id, "project_name": "chronix"}

    results: list[dict[str, object]] = []
    results_lock = threading.Lock()

    def worker(actor_name: str) -> None:
        start_barrier.wait(timeout=5.0)
        res = tools_issues.issue_promote(issue_id, actor=actor_name)
        with results_lock:
            results.append(res)

    with patch.object(tools_write, "add_task", side_effect=slow_add_task):
        t1 = threading.Thread(target=worker, args=("agent-1",))
        t2 = threading.Thread(target=worker, args=("agent-2",))
        t1.start()
        t2.start()

        assert entered_add_task.wait(timeout=5.0)
        # Wait briefly so the losing thread hits the active reservation before release.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with results_lock:
                if len(results) >= 1:
                    break
            time.sleep(0.01)

        # Explicit relink and direct issue_update promotion edits are blocked mid-flight.
        midflight_link = tools_issues.issue_promote(issue_id, task_id="task-manual-conflict")
        assert midflight_link["ok"] is False
        assert midflight_link["error"] == "validation_error"
        assert midflight_link["field"] == "issue_id"

        midflight_update = tools_issues.issue_update(
            issue_id,
            status="promoted",
            promoted_task_id="task-bypass-conflict",
        )
        assert midflight_update["ok"] is False
        assert midflight_update["error"] == "validation_error"
        assert midflight_update["field"] == "issue_id"

        release_add_task.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

    assert len(add_task_calls) == 1
    assert len(results) == 2
    successes = [r for r in results if r["ok"]]
    failures = [r for r in results if not r["ok"]]
    assert len(successes) == 1
    assert len(failures) == 1
    assert successes[0]["task_id"] == add_task_calls[0]
    assert failures[0]["error"] == "validation_error"
    assert failures[0]["field"] == "issue_id"

    final_issue = IssueLedgerStore().get_issue(issue_id)
    assert final_issue is not None
    assert final_issue["status"] == "promoted"
    assert final_issue["promoted_task_id"] == add_task_calls[0]

    with sqlite3.connect(str(isolated_env["db_path"])) as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM issue_promotion_reservations WHERE issue_id = ?",
            (issue_id,),
        ).fetchone()[0]
    assert remaining == 0


def test_issue_promote_releases_reservation_on_exception_and_reclaims_expired(
    isolated_env: dict[str, Path],
) -> None:
    created = tools_issues.issue_log("Recover from task crash", project="chronix")
    issue_id = created["issue"]["id"]

    with patch.object(tools_write, "add_task", side_effect=RuntimeError("boom")):
        crashed = tools_issues.issue_promote(issue_id)
    assert crashed["ok"] is False
    assert crashed["error"] == "command_failed"
    assert "boom" in crashed["message"]

    # Reservation was released even when add_task raised; if promote_issue fails
    # after add_task succeeds, the orphaned task is rolled back via delete_task.
    with (
        patch.object(
            tools_write,
            "add_task",
            return_value={"ok": True, "task_id": "task-orphan-1", "project_name": "chronix"},
        ),
        patch.object(
            tools_write,
            "delete_task",
            return_value={"ok": True, "task_id": "task-orphan-1"},
        ) as delete_spy,
        patch.object(
            IssueLedgerStore,
            "promote_issue",
            side_effect=sqlite3.OperationalError("disk full"),
        ),
    ):
        link_failed = tools_issues.issue_promote(issue_id)
    assert link_failed["ok"] is False
    assert link_failed["error"] == "command_failed"
    assert "task-orphan-1" in link_failed["message"]
    assert "Rolled back orphaned task" in link_failed["message"]
    delete_spy.assert_called_once_with("task-orphan-1", source_token="chronix")

    # Non-finite TTL values are rejected.
    store = IssueLedgerStore()
    for bad_ttl in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            store.reserve_promotion(issue_id, ttl_seconds=bad_ttl)

    # Simulate a crashed process leaving behind an expired reservation.
    _, stale_token = store.reserve_promotion(issue_id, actor="dead-agent", ttl_seconds=0.01)
    assert stale_token
    with sqlite3.connect(str(isolated_env["db_path"])) as conn:
        conn.execute(
            "UPDATE issue_promotion_reservations SET expires_at = ? WHERE issue_id = ?",
            (time.time() - 60.0, issue_id),
        )
        conn.commit()

    recovered = tools_issues.issue_promote(issue_id, ref="recovered-after-expiry")
    assert recovered["ok"] is True
    assert recovered["created_task"] is True
    assert recovered["issue"]["status"] == "promoted"


def test_mcp_server_registers_issue_tools_and_executes_roundtrip(
    isolated_env: dict[str, Path],
) -> None:
    mcp_mod = pytest.importorskip("chronix.mcp.server")

    tools = asyncio.run(mcp_mod.mcp.list_tools())
    tool_names = {t.name for t in tools}
    expected = {
        "issue_log",
        "issue_list",
        "issue_get",
        "issue_update",
        "issue_triage",
        "issue_promote",
        "issue_stats",
    }
    assert expected.issubset(tool_names)

    async def _call_tool(name: str, arguments: dict) -> dict:
        result = await mcp_mod.mcp.call_tool(name, arguments)
        if isinstance(result, tuple):
            return result[1]
        if getattr(result, "structured_content", None) is not None:
            return result.structured_content
        return json.loads(result.content[0].text)

    async def _exercise_mcp_tools() -> None:
        log_payload = await _call_tool(
            "issue_log",
            {"title": "Live MCP server roundtrip", "project": "chronix"},
        )
        assert log_payload["ok"] is True
        issue_id = log_payload["issue"]["id"]

        triage_payload = await _call_tool(
            "issue_triage",
            {"issue_id": issue_id, "triage_notes": "Verified over MCP"},
        )
        assert triage_payload["ok"] is True
        assert triage_payload["issue"]["status"] == "triaged"

        list_payload = await _call_tool(
            "issue_list",
            {"project": "chronix"},
        )
        assert list_payload["count"] == 1

        stats_payload = await _call_tool("issue_stats", {})
        assert stats_payload["total"] == 1

        get_payload = await _call_tool(
            "issue_get",
            {"issue_id": issue_id},
        )
        assert [r["version"] for r in get_payload["revisions"]] == [1, 2]

        promote_payload = await _call_tool(
            "issue_promote",
            {"issue_id": issue_id, "ref": "live-mcp-roundtrip"},
        )
        assert promote_payload["ok"] is True
        assert promote_payload["created_task"] is True
        assert promote_payload["issue"]["status"] == "promoted"

    asyncio.run(_exercise_mcp_tools())
