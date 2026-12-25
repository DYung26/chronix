"""Tests for PR URL normalization, unique-per-feature enforcement, and CLI/MCP/API wiring."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.cli.commands import graph_command
from chronix.core.graph import GRAPH_DB_ENV_VAR, InvalidValueError, TaskGraphStore
from chronix.core.metadata import KEY_PR_URL, normalize_pr_url
from chronix.core.todo import TaskParser
from chronix.core.writer import NewTask
from chronix.integrations.google_docs.writer import format_task_line
from chronix.mcp import tools_graph


@contextmanager
def _graph_api_server(store: TaskGraphStore):
    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(provider, graph_store=store)
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _http_json(url: str, *, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_normalize_pr_url_canonical_forms_and_validation():
    assert normalize_pr_url(None) is None
    assert normalize_pr_url("") is None
    assert normalize_pr_url("   ") is None
    assert normalize_pr_url("-") is None

    expected = "https://github.com/dyung26/chronix/pull/68"
    assert normalize_pr_url("https://github.com/DYung26/chronix/pull/68") == expected
    assert normalize_pr_url("https://github.com/DYung26/Chronix/pull/68/") == expected
    assert normalize_pr_url("http://www.github.com/DYung26/chronix/pull/68/files#diff-1") == expected
    assert normalize_pr_url("https://github.com:443/DYung26/chronix/pull/68/files") == expected
    assert normalize_pr_url("http://github.com:80/DYung26/chronix/pull/68") == expected
    assert normalize_pr_url("https://github.com/dyung26/chronix/pull/68/commits?w=1") == expected

    # Non-GitHub PR/MR URLs (including default port normalization)
    assert (
        normalize_pr_url("https://GitLab.com:443/Org/Repo/-/merge_requests/42/")
        == "https://gitlab.com/org/repo/-/merge_requests/42"
    )

    with pytest.raises(ValueError, match="Invalid PR URL"):
        normalize_pr_url("not-a-url")
    with pytest.raises(ValueError, match="Invalid PR URL"):
        normalize_pr_url("ftp://github.com/org/repo/pull/1")
    with pytest.raises(ValueError, match="pull request path"):
        normalize_pr_url("https://github.com")


def test_sqlite_migration_adds_pr_url_column_and_enforces_uniqueness(tmp_path: Path):
    db_path = tmp_path / "legacy_graph.db"
    # Simulate an older DB without pr_url column
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE nodes (
            id TEXT PRIMARY KEY,
            project TEXT NOT NULL DEFAULT '',
            root_task_id TEXT,
            parent_id TEXT,
            discovered_from TEXT,
            title TEXT NOT NULL,
            plan TEXT NOT NULL DEFAULT '',
            raw_prompt TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            assignee TEXT,
            delegation_mode TEXT,
            orchestration_provider TEXT,
            orchestration_id TEXT,
            assigned_agent TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE edges (
            from_id TEXT NOT NULL,
            to_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (from_id, to_id, kind)
        );
        CREATE TABLE revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            changed_at TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'user',
            reason TEXT NOT NULL DEFAULT '',
            changes_json TEXT NOT NULL,
            snapshot_json TEXT NOT NULL
        );
        CREATE TABLE schema_migrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()

    store = TaskGraphStore(db_path)

    # Multiple subtasks with NULL pr_url are allowed
    n1 = store.create_node("Feature A", pr_url=None)
    n2 = store.create_node("Feature B", pr_url="https://github.com/DYung26/chronix/pull/101/")
    assert n1["pr_url"] is None
    assert n2["pr_url"] == "https://github.com/dyung26/chronix/pull/101"

    # Creating another subtask with the same normalized PR URL is rejected
    with pytest.raises(InvalidValueError) as exc_info:
        store.create_node(
            "Feature C duplicate PR",
            pr_url="http://www.github.com/dyung26/CHRONIX/pull/101/files",
        )
    assert f"already linked to subtask {n2['id']}" in str(exc_info.value)
    assert "each feature must have its own PR" in str(exc_info.value)

    # Updating n1 to the same PR URL is rejected
    with pytest.raises(InvalidValueError) as exc_info2:
        store.update_node(n1["id"], pr_url="https://github.com/DYung26/chronix/pull/101")
    assert f"already linked to subtask {n2['id']}" in str(exc_info2.value)

    # Updating n2 with its own PR URL (different casing) is allowed (no-op)
    updated_same = store.update_node(
        n2["id"], pr_url="https://github.com/DYung26/chronix/pull/101"
    )
    assert updated_same["pr_url"] == "https://github.com/dyung26/chronix/pull/101"

    # Clearing n2's PR URL allows n1 to claim it
    store.update_node(n2["id"], pr_url=None, reason="moved PR")
    claimed = store.update_node(n1["id"], pr_url="https://github.com/DYung26/chronix/pull/101")
    assert claimed["pr_url"] == "https://github.com/dyung26/chronix/pull/101"


def test_cli_mcp_and_http_api_pr_url_enforcement(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_path))

    # CLI graph add with --pr-url
    rc = graph_command(
        ["add", "CLI Feature", "--pr-url", "https://github.com/DYung26/chronix/pull/200"]
    )
    assert rc == 0

    # CLI graph add with duplicate --pr-url fails
    rc_dup = graph_command(
        ["add", "CLI Duplicate", "--pr-url", "https://github.com/dyung26/chronix/pull/200/"]
    )
    assert rc_dup == 1

    # MCP graph_add_node with unique PR succeeds, duplicate fails
    res_ok = tools_graph.graph_add_node(
        "MCP Feature", pr_url="https://github.com/DYung26/chronix/pull/201"
    )
    assert res_ok["ok"] is True
    assert res_ok["node"]["pr_url"] == "https://github.com/dyung26/chronix/pull/201"

    res_dup = tools_graph.graph_add_node(
        "MCP Duplicate", pr_url="https://github.com/dyung26/chronix/pull/201/commits"
    )
    assert res_dup["ok"] is False
    assert res_dup["error"] == "validation_error"
    assert "already linked to subtask" in res_dup["message"]

    # HTTP API POST & PATCH
    store = TaskGraphStore(db_path)
    with _graph_api_server(store) as base_url:
        status, created = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={
                "title": "API Feature",
                "pr_url": "https://github.com/DYung26/chronix/pull/202",
            },
        )
        assert status == 201
        assert created["node"]["pr_url"] == "https://github.com/dyung26/chronix/pull/202"

        with pytest.raises(HTTPError) as exc_info:
            _http_json(
                f"{base_url}/api/graph/nodes",
                method="POST",
                body={
                    "title": "API Duplicate",
                    "pr_url": "https://github.com/dyung26/chronix/pull/202/",
                },
            )
        assert exc_info.value.code == 400
        err_body = json.loads(exc_info.value.read().decode("utf-8"))
        assert "already linked to subtask" in err_body["error"]


def test_top_level_task_pr_url_serialization_and_parsing():
    new_task = NewTask(
        title="Ship PR URL support",
        duration=timedelta(hours=1),
        id="TaskPr01",
        pr_url="https://github.com/DYung26/chronix/pull/69/",
    )
    assert new_task.pr_url == "https://github.com/dyung26/chronix/pull/69"

    line = format_task_line(new_task, tz=timezone.utc)
    assert f"{KEY_PR_URL}=https://github.com/dyung26/chronix/pull/69" in line

    parser = TaskParser(tz=timezone.utc)
    parsed = parser.parse_task_line(
        {"bullet": {"list_id": "list1"}, "text": line, "strikethrough": False},
        checkbox_list_id="list1",
    )
    assert parsed is not None
    assert parsed.pr_url == "https://github.com/dyung26/chronix/pull/69"


def test_mcp_top_level_task_pr_url_duplicate_rejection():
    from unittest.mock import MagicMock, patch
    from chronix.mcp import tools_write

    existing = MagicMock(id="TaskExist1", title="Existing Feature", pr_url="https://github.com/dyung26/chronix/pull/69")

    with (
        patch.object(tools_write, "_load_config", return_value=MagicMock(get_orchestration_providers=lambda: [])),
        patch.object(tools_write, "_ensure_write_context", return_value=None),
        patch.object(tools_write, "_find_duplicate_pr_url_task", return_value=existing),
    ):
        res_add = tools_write.add_task(
            duration="1h",
            title="Duplicate Feature",
            pr_url="https://github.com:443/DYung26/chronix/pull/69/files",
        )
    assert res_add["ok"] is False
    assert res_add["error"] == "validation_error"
    assert "TaskExist1" in res_add["message"]

    with (
        patch.object(tools_write, "_load_config", return_value=MagicMock()),
        patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
        patch.object(tools_write, "_ensure_write_context", return_value=None) as mock_ctx,
        patch.object(tools_write, "_find_duplicate_pr_url_task", return_value=existing),
    ):
        res_upd = tools_write.update_task(
            task_id="TaskOther2",
            pr_url="https://github.com/dyung26/chronix/pull/69/",
        )
    assert res_upd["ok"] is False
    assert res_upd["error"] == "validation_error"
    assert "TaskExist1" in res_upd["message"]
    mock_ctx.assert_called_once_with()

    # Arbitrary metadata={"pr_url": ...} and set_metadata must also validate & reject duplicates
    with (
        patch.object(tools_write, "_load_config", return_value=MagicMock()),
        patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
        patch.object(tools_write, "_ensure_write_context", return_value=None),
        patch.object(tools_write, "_find_duplicate_pr_url_task", return_value=existing),
    ):
        res_meta_upd = tools_write.update_task(
            task_id="TaskOther2",
            metadata={"pr_url": "https://github.com/DYung26/chronix/pull/69/files"},
        )
        res_set_meta = tools_write.set_metadata(
            task_id="TaskOther2",
            metadata={"PR_URL": "https://github.com/DYung26/chronix/pull/69"},
        )
    assert res_meta_upd["ok"] is False and "TaskExist1" in res_meta_upd["message"]
    assert res_set_meta["ok"] is False and "TaskExist1" in res_set_meta["message"]


def test_conflict_comparison_includes_pr_url():
    from chronix.core.aggregation import _CONFLICT_COMPARISON_FIELDS, _tasks_conflict
    from chronix.core.models import Task

    assert "pr_url" in _CONFLICT_COMPARISON_FIELDS
    t1 = Task(id="T1", title="Feature", source="google_docs", estimated_duration=timedelta(hours=1), pr_url="https://github.com/dyung26/chronix/pull/1")
    t2 = Task(id="T1", title="Feature", source="local_files", estimated_duration=timedelta(hours=1), pr_url="https://github.com/dyung26/chronix/pull/2")
    assert _tasks_conflict(t1, t2) is True
