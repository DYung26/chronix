"""Tests for the SQLite Issue Ledger store, deduplication, and revision history."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from chronix.core.issues import (
    DEFAULT_ISSUE_DB_PATH,
    ISSUE_DB_ENV_VAR,
    InvalidIssueValueError,
    IssueLedgerStore,
    IssueNotFoundError,
    resolve_issue_db_path,
)
from chronix.core.taxonomy import REGISTRY_PATH_ENV_VAR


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
    google_docs_tab: workflow
no_project:
  sentinel: no_project
  aliases: ["_no_project", "none", ""]
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def registry_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = _write_registry(tmp_path / "registry.yaml")
    monkeypatch.setenv(REGISTRY_PATH_ENV_VAR, str(path))
    return path


@pytest.fixture
def store(tmp_path: Path, registry_path: Path) -> IssueLedgerStore:
    return IssueLedgerStore(tmp_path / "issues.db", registry_path=registry_path)


def test_resolve_issue_db_path_default_env_and_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv(ISSUE_DB_ENV_VAR, raising=False)
    assert resolve_issue_db_path() == DEFAULT_ISSUE_DB_PATH
    assert resolve_issue_db_path("~/.local/share/chronix/issue_ledger.db") == Path(
        "~/.local/share/chronix/issue_ledger.db"
    ).expanduser()

    env_path = tmp_path / "env-issues.db"
    monkeypatch.setenv(ISSUE_DB_ENV_VAR, str(env_path))
    assert resolve_issue_db_path() == env_path

    override = tmp_path / "explicit.db"
    assert resolve_issue_db_path(override) == override
    assert resolve_issue_db_path(":memory:") == ":memory:"


def test_default_store_uses_env_override(
    tmp_path: Path, registry_path: Path, monkeypatch: pytest.MonkeyPatch
):
    env_path = tmp_path / "chronix" / "ledger.db"
    monkeypatch.setenv(ISSUE_DB_ENV_VAR, str(env_path))
    store = IssueLedgerStore(registry_path=registry_path)
    issue = store.log_issue("Env-backed issue", category="error", project="chronix")
    assert env_path.is_file()
    assert store.get_issue(issue["id"])["title"] == "Env-backed issue"


def test_memory_store_roundtrip(registry_path: Path):
    store = IssueLedgerStore(":memory:", registry_path=registry_path)
    issue = store.log_issue(
        "In-memory issue",
        category="error",
        urgency="low",
        source_agent="agent-a",
        source_session_id="session-1",
        project="os",
        evidence_refs=["log:1"],
        tags=["host"],
    )
    loaded = store.get_issue(issue["id"])
    assert loaded is not None
    assert loaded["task_category"] == "non_directory"
    assert loaded["evidence_refs"] == ["log:1"]
    assert loaded["tags"] == ["host"]


def test_log_issue_roundtrip_fields_and_taxonomy(store: IssueLedgerStore):
    issue = store.log_issue(
        "Tool crash on sync",
        summary="Sync crashed",
        details="Traceback while syncing",
        proposed_fix="Guard empty response",
        why_it_matters="Blocks daily sync",
        category="error",
        urgency="high",
        project="chronix",
        source_agent="chronix-specialist",
        source_session_id="sess-42",
        evidence_refs=["path:chronix/core/todo.py", "cmd:chronix sync"],
        tags=["sync", "crash"],
        council_verdict={"decision": "promote", "confidence": 0.9},
        triage_notes="needs owner",
    )

    assert issue["id"].startswith("i_")
    assert issue["status"] == "open"
    assert issue["task_category"] == "directory"
    assert issue["occurrence_count"] == 1
    assert issue["council_verdict"] == {"decision": "promote", "confidence": 0.9}
    assert issue["promoted_task_id"] == ""
    assert issue["version"] == 1
    assert issue["created_at"] == issue["updated_at"]

    loaded = store.get_issue(issue["id"])
    assert loaded == issue
    assert store.get_issue("i_missing") is None


def test_taxonomy_classification_for_non_directory_and_no_project(
    store: IssueLedgerStore,
):
    non_dir = store.log_issue("Host disk full", project="os")
    assert non_dir["project"] == "os"
    assert non_dir["task_category"] == "non_directory"

    no_project_default = store.log_issue("Orphan observation")
    assert no_project_default["project"] == ""
    assert no_project_default["task_category"] == "no_project"

    no_project_alias = store.log_issue("Alias observation", project="none")
    assert no_project_alias["project"] == "no_project"
    assert no_project_alias["task_category"] == "no_project"


def test_update_project_recomputes_task_category(store: IssueLedgerStore):
    issue = store.log_issue("Misclassified issue", project="chronix")
    assert issue["task_category"] == "directory"

    updated = store.update_issue(issue["id"], project="workflow")
    assert updated["project"] == "workflow"
    assert updated["task_category"] == "non_directory"

    reset = store.update_issue(issue["id"], project="")
    assert reset["project"] == ""
    assert reset["task_category"] == "no_project"


def test_invalid_field_values_are_rejected(store: IssueLedgerStore):
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("   ")
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("Bad category", category="nope")
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("Bad urgency", urgency="extreme")
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("Bad status", status="unknown")
    with pytest.raises(InvalidIssueValueError):
        store.log_issue(
            "Promoted without task", status="promoted", promoted_task_id=""
        )
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("Bad refs", evidence_refs=[1, 2])
    with pytest.raises(InvalidIssueValueError):
        store.log_issue("Bad tags", tags=["valid", 123])

    issue = store.log_issue("Valid issue")
    with pytest.raises(InvalidIssueValueError):
        store.update_issue(issue["id"], title="")
    with pytest.raises(InvalidIssueValueError):
        store.update_issue(issue["id"], category="nope")
    with pytest.raises(InvalidIssueValueError):
        store.update_issue(issue["id"], occurrence_count=0)
    with pytest.raises(InvalidIssueValueError):
        store.update_issue(issue["id"], status="promoted")
    with pytest.raises(IssueNotFoundError):
        store.update_issue("i_missing", title="nope")


def test_dedup_bumps_occurrence_and_merges_evidence(store: IssueLedgerStore):
    first = store.log_issue(
        "CLI hangs on empty source",
        category="slowness",
        urgency="medium",
        project="chronix",
        source_agent="agent-a",
        source_session_id="session-a",
        evidence_refs=["log:a"],
        tags=["cli"],
        summary="initial summary",
    )
    second = store.log_issue(
        "  CLI   hangs on empty source ",
        category="slowness",
        project="Chronix",
        source_agent="agent-b",
        source_session_id="session-b",
        evidence_refs=["log:b", "log:a"],
        tags=["cli", "hang"],
        details="new details",
    )

    assert second["id"] == first["id"]
    assert second["occurrence_count"] == 2
    assert second["evidence_refs"] == ["log:a", "log:b"]
    assert second["tags"] == ["cli", "hang"]
    assert second["summary"] == "initial summary"
    assert second["details"] == "new details"
    assert second["source_agent"] == "agent-a"
    assert second["source_session_id"] == "session-a"
    assert second["version"] == 2

    history = store.get_history(first["id"])
    assert [entry["version"] for entry in history] == [1, 2]
    assert history[1]["changes"]["occurrence_count"] == {"from": 1, "to": 2}
    assert history[1]["reason"] == "occurred again"

    other_project = store.log_issue(
        "CLI hangs on empty source", category="slowness", project="os"
    )
    assert other_project["id"] != first["id"]

    other_category = store.log_issue(
        "CLI hangs on empty source", category="error", project="chronix"
    )
    assert other_category["id"] != first["id"]

    no_dedup = store.log_issue(
        "CLI hangs on empty source",
        category="slowness",
        project="chronix",
        deduplicate=False,
    )
    assert no_dedup["id"] != first["id"]


def test_update_refreshes_derived_dedup_fingerprint(store: IssueLedgerStore):
    issue = store.log_issue("Disk latency", category="error", project="chronix")
    store.update_issue(issue["id"], project="os")

    bumped = store.log_issue("Disk latency", category="error", project="os")
    assert bumped["id"] == issue["id"]
    assert bumped["occurrence_count"] == 2

    original = store.log_issue("Disk latency", category="error", project="chronix")
    assert original["id"] != issue["id"]

    store.update_issue(issue["id"], title="Disk latency spike", category="slowness")
    retitled = store.log_issue("Disk latency spike", category="slowness", project="os")
    assert retitled["id"] == issue["id"]
    assert retitled["occurrence_count"] == 3

    store.update_issue(issue["id"], project="")
    moved_to_no_project = store.log_issue(
        "Disk latency spike", category="slowness", project="none"
    )
    assert moved_to_no_project["id"] == issue["id"]
    assert moved_to_no_project["occurrence_count"] == 4
    assert moved_to_no_project["project"] == ""


def test_update_preserves_explicit_dedup_key(store: IssueLedgerStore):
    first = store.log_issue(
        "Gateway timeout", category="transient", project="chronix", dedup_key="gw-timeout"
    )
    updated = store.update_issue(
        first["id"],
        title="Gateway timeout after retries",
        category="error",
        project="os",
    )
    assert updated["title"] == "Gateway timeout after retries"

    bumped = store.log_issue(
        "Different wording same key", category="transient", dedup_key="GW-TIMEOUT"
    )
    assert bumped["id"] == first["id"]
    assert bumped["occurrence_count"] == 2
    assert bumped["category"] == "error"
    assert bumped["project"] == "os"


def test_no_project_aliases_deduplicate_with_omitted_project(store: IssueLedgerStore):
    omitted = store.log_issue("Orphan observation")
    aliased = store.log_issue("Orphan observation", project="none")
    sentinel = store.log_issue("Orphan observation", project="no_project")
    underscore = store.log_issue("Orphan observation", project="_no_project")

    assert {aliased["id"], sentinel["id"], underscore["id"]} == {omitted["id"]}
    assert underscore["occurrence_count"] == 4
    assert omitted["project"] == ""
    assert aliased["project"] == ""
    assert sentinel["project"] == ""
    assert underscore["project"] == ""

    explicit_first = store.log_issue("Alias first", project="none")
    assert explicit_first["project"] == "no_project"
    omitted_repeat = store.log_issue("Alias first")
    assert omitted_repeat["id"] == explicit_first["id"]
    assert omitted_repeat["project"] == "no_project"
    assert omitted_repeat["occurrence_count"] == 2


def test_explicit_dedup_key_and_terminal_status_behavior(store: IssueLedgerStore):
    first = store.log_issue("Gateway timeout", category="transient", dedup_key="gw-timeout")
    bumped = store.log_issue(
        "Different wording same key", category="error", dedup_key="GW-TIMEOUT"
    )
    assert bumped["id"] == first["id"]
    assert bumped["occurrence_count"] == 2

    resolved = store.update_issue(first["id"], status="resolved")
    assert resolved["status"] == "resolved"
    fresh = store.log_issue(
        "Gateway timeout", category="transient", dedup_key="gw-timeout"
    )
    assert fresh["id"] != first["id"]
    assert fresh["occurrence_count"] == 1


def test_update_records_append_only_revisions(store: IssueLedgerStore):
    issue = store.log_issue("Initial title", category="ux_friction", project="chronix")
    updated = store.update_issue(
        issue["id"],
        title="Updated title",
        urgency="critical",
        status="triaged",
        triage_notes="triaged by owner",
        actor="agent-b",
        reason="refinement",
    )
    assert updated["title"] == "Updated title"
    assert updated["urgency"] == "critical"
    assert updated["status"] == "triaged"
    assert updated["triage_notes"] == "triaged by owner"
    assert updated["version"] == 2

    unchanged = store.update_issue(issue["id"], title="Updated title")
    assert unchanged == updated

    history = store.get_history(issue["id"])
    assert len(history) == 2
    assert history[0]["version"] == 1
    assert history[0]["snapshot"]["title"] == "Initial title"
    assert history[1]["version"] == 2
    assert history[1]["actor"] == "agent-b"
    assert history[1]["reason"] == "refinement"
    assert history[1]["changes"]["title"] == {
        "from": "Initial title",
        "to": "Updated title",
    }
    assert history[1]["snapshot"]["title"] == "Updated title"

    with pytest.raises(IssueNotFoundError):
        store.get_history("i_missing")


def test_revisions_are_immutable_at_database_level(store: IssueLedgerStore):
    issue = store.log_issue("Immutable history", category="error")
    store.update_issue(issue["id"], urgency="high")

    conn = sqlite3.connect(str(store.db_path))
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE issue_revisions SET reason = 'tampered' WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM issue_revisions WHERE id = 1")
        count = conn.execute("SELECT COUNT(*) FROM issue_revisions").fetchone()[0]
    finally:
        conn.close()
    assert count == 2


def test_triage_issue_updates_verdict_notes_and_classification(store: IssueLedgerStore):
    issue = store.log_issue("Stale skill guidance", category="other", urgency="low")
    triaged = store.triage_issue(
        issue["id"],
        council_verdict={"verdict": "promote", "votes": [2, 1]},
        triage_notes="Promote to skill maintenance task",
        urgency="high",
        category="stale_skill",
        proposed_fix="Update skill reference",
    )
    assert triaged["status"] == "triaged"
    assert triaged["urgency"] == "high"
    assert triaged["category"] == "stale_skill"
    assert triaged["council_verdict"] == {"verdict": "promote", "votes": [2, 1]}
    assert triaged["triage_notes"] == "Promote to skill maintenance task"
    assert triaged["proposed_fix"] == "Update skill reference"

    history = store.get_history(issue["id"])
    assert history[-1]["actor"] == "council"
    assert history[-1]["reason"] == "triaged"


def test_promote_issue_links_task_and_marks_promoted(store: IssueLedgerStore):
    issue = store.log_issue("Promotable issue", category="error")
    promoted = store.promote_issue(
        issue["id"],
        "n_abcdef12",
        triage_notes="linked to execution node",
        council_verdict="promote",
        actor="agent-a",
    )
    assert promoted["status"] == "promoted"
    assert promoted["promoted_task_id"] == "n_abcdef12"
    assert promoted["triage_notes"] == "linked to execution node"
    assert promoted["council_verdict"] == "promote"
    assert promoted["version"] == 2
    assert store.get_history(issue["id"])[-1]["reason"] == "promoted to task"

    with pytest.raises(InvalidIssueValueError):
        store.promote_issue(issue["id"], "   ")
    with pytest.raises(IssueNotFoundError):
        store.promote_issue("i_missing", "n_deadbeef")


def test_list_issues_filters_search_and_pagination(store: IssueLedgerStore):
    first = store.log_issue(
        "Chronix CLI hangs",
        summary="empty source deadlock",
        category="slowness",
        urgency="high",
        project="chronix",
        source_agent="agent-a",
        tags=["cli", "hang"],
        evidence_refs=["cmd:chronix today"],
    )
    second = store.log_issue(
        "OS package drift",
        summary="host package mismatch",
        category="stale_agents_md",
        urgency="low",
        project="os",
        source_agent="agent-b",
        tags=["host"],
    )
    third = store.log_issue(
        "Orphan note",
        category="ux_friction",
        urgency="petty",
        tags=["ui"],
    )
    store.update_issue(second["id"], status="triaged")
    store.update_issue(third["id"], status="resolved")

    all_issues = store.list_issues()
    assert {issue["id"] for issue in all_issues} == {
        first["id"],
        second["id"],
        third["id"],
    }

    assert [i["id"] for i in store.list_issues(status="open")] == [first["id"]]
    assert [i["id"] for i in store.list_issues(status="triaged")] == [second["id"]]
    assert [i["id"] for i in store.list_issues(category="ux_friction")] == [third["id"]]
    assert [i["id"] for i in store.list_issues(urgency="high")] == [first["id"]]
    assert [i["id"] for i in store.list_issues(project="chronix")] == [first["id"]]
    assert [i["id"] for i in store.list_issues(project="OS")] == [second["id"]]
    assert {i["id"] for i in store.list_issues(task_category="no_project")} == {
        third["id"]
    }
    assert [i["id"] for i in store.list_issues(source_agent="agent-b")] == [
        second["id"]
    ]
    assert [i["id"] for i in store.list_issues(tag="hang")] == [first["id"]]
    assert [i["id"] for i in store.list_issues(search="deadlock")] == [first["id"]]
    assert [i["id"] for i in store.list_issues(search="chronix today")] == [
        first["id"]
    ]

    limited = store.list_issues(limit=1)
    assert len(limited) == 1
    paged = store.list_issues(offset=1, limit=1)
    assert len(paged) == 1
    assert paged[0]["id"] != limited[0]["id"]

    with pytest.raises(InvalidIssueValueError):
        store.list_issues(status="nope")
    with pytest.raises(InvalidIssueValueError):
        store.list_issues(task_category="nope")
    with pytest.raises(InvalidIssueValueError):
        store.list_issues(offset=-1)
    with pytest.raises(InvalidIssueValueError):
        store.list_issues(limit=-1)


def test_stats_counts_by_dimensions(store: IssueLedgerStore):
    first = store.log_issue(
        "Recurring failure",
        category="error",
        urgency="high",
        project="chronix",
        evidence_refs=["a"],
    )
    store.log_issue(
        "Recurring failure",
        category="error",
        urgency="high",
        project="chronix",
        evidence_refs=["b"],
    )
    second = store.log_issue(
        "Slow host task",
        category="slowness",
        urgency="petty",
        project="os",
    )
    store.update_issue(second["id"], status="triaged")
    store.log_issue("Loose note", category="other")
    store.update_issue(first["id"], status="resolved")

    stats = store.get_stats()
    assert stats["total"] == 3
    assert stats["total_occurrences"] == 4
    assert stats["by_status"]["resolved"] == 1
    assert stats["by_status"]["triaged"] == 1
    assert stats["by_status"]["open"] == 1
    assert stats["by_category"]["error"] == 1
    assert stats["by_category"]["slowness"] == 1
    assert stats["by_category"]["other"] == 1
    assert stats["by_urgency"]["high"] == 1
    assert stats["by_urgency"]["petty"] == 1
    assert stats["by_urgency"]["medium"] == 1
    assert stats["by_task_category"]["directory"] == 1
    assert stats["by_task_category"]["non_directory"] == 1
    assert stats["by_task_category"]["no_project"] == 1
    assert stats["by_project"]["chronix"] == 1
    assert stats["by_project"]["os"] == 1
    assert stats["by_project"]["no_project"] == 1


def test_file_store_persists_and_sets_private_permissions(tmp_path: Path, registry_path: Path):
    db_path = tmp_path / "ledger.db"
    store = IssueLedgerStore(db_path, registry_path=registry_path)
    issue = store.log_issue("Persisted issue", category="wrong_behavior", project="chronix")

    reopened = IssueLedgerStore(db_path, registry_path=registry_path)
    loaded = reopened.get_issue(issue["id"])
    assert loaded is not None
    assert loaded["title"] == "Persisted issue"
    assert [entry["version"] for entry in reopened.get_history(issue["id"])] == [1]
    assert (db_path.stat().st_mode & 0o777) == 0o600
