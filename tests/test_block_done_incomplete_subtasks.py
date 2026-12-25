"""Tests for blocking top-level task completion when Task Graph subtasks are incomplete."""

from __future__ import annotations

import json
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.api.web_service import WebAppService
from chronix.cli import commands as cli_commands
from chronix.core.graph import GRAPH_DB_ENV_VAR, TaskGraphStore
from chronix.mcp import tools_write


@contextmanager
def _api_server(store: TaskGraphStore, web_service: WebAppService):
    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(provider, web_service=web_service, graph_store=store),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_graph_store_get_incomplete_subtasks_and_error_message(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    # Task with no subtasks
    assert store.get_incomplete_subtasks("NoSubtasks") == []
    assert store.format_incomplete_subtasks_error("NoSubtasks") is None

    # Create 3 subtasks: 1 done, 1 in_progress, 1 pending
    s1 = store.create_node(
        "Done subtask",
        root_task_id="Ep4KocEp",
        status="done",
        delegation_mode="human",
    )
    s2 = store.create_node(
        "Active subtask",
        root_task_id="Ep4KocEp",
        status="in_progress",
    )
    s3 = store.create_node(
        "Pending subtask",
        root_task_id="Ep4KocEp",
        status="pending",
    )
    # Subtask on a different root task should not interfere
    store.create_node("Other task subtask", root_task_id="Other123", status="pending")

    incomplete = store.get_incomplete_subtasks("Ep4KocEp")
    assert [n["id"] for n in incomplete] == [s2["id"], s3["id"]]

    err = store.format_incomplete_subtasks_error("Ep4KocEp")
    assert err is not None
    assert "Cannot mark task 'Ep4KocEp' done: 2 of 3 subtasks are not done yet" in err

    # Complete remaining subtasks
    store.update_node(s2["id"], status="done", delegation_mode="human")
    store.update_node(s3["id"], status="done", delegation_mode="human")
    assert store.get_incomplete_subtasks("Ep4KocEp") == []
    assert store.format_incomplete_subtasks_error("Ep4KocEp") is None
    assert len(store.get_subtasks("Ep4KocEp")) == 3
    assert s1["status"] == "done"


def test_cli_done_command_blocks_when_subtasks_incomplete(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_path))
    store = TaskGraphStore(db_path)
    s1 = store.create_node("Sub 1", root_task_id="TaskA1", status="done", delegation_mode="human")
    s2 = store.create_node("Sub 2", root_task_id="TaskA1", status="in_progress")

    with (
        patch.object(cli_commands, "_run_task_update", return_value=0) as mock_update,
        patch.object(cli_commands, "print_error") as mock_err,
    ):
        rc = cli_commands.done_command(["TaskA1"])

    assert rc == 1
    mock_update.assert_not_called()
    assert mock_err.called
    assert "1 of 2 subtasks are not done yet" in mock_err.call_args[0][0]

    # Once all subtasks are done, CLI done succeeds
    store.update_node(s2["id"], status="done", delegation_mode="human")
    with (
        patch.object(cli_commands, "_run_task_update", return_value=0) as mock_update,
        patch.object(cli_commands, "_find_task_in_context", return_value=None),
    ):
        rc2 = cli_commands.done_command(["TaskA1"])

    assert rc2 == 0
    mock_update.assert_called_once()
    assert s1["status"] == "done"


def test_mcp_mark_done_blocks_when_subtasks_incomplete(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_path))
    store = TaskGraphStore(db_path)
    sub = store.create_node("Incomplete work", root_task_id="TaskM1", status="pending")

    with (
        patch.object(tools_write, "_ensure_write_context", return_value=None),
        patch.object(tools_write, "_apply_update", return_value={"ok": True}) as mock_apply,
    ):
        res = tools_write.mark_done("TaskM1")

    assert res["ok"] is False
    assert res["error"] == "validation_error"
    assert "1 of 1 subtasks are not done yet" in res["message"]
    mock_apply.assert_not_called()

    # Complete subtask -> mark_done proceeds
    store.update_node(sub["id"], status="done", delegation_mode="human")
    from datetime import timezone

    with (
        patch.object(tools_write, "_ensure_write_context", return_value=None),
        patch.object(tools_write, "_find_task_in_context", return_value=None),
        patch.object(tools_write, "_load_config", return_value=MagicMock()),
        patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
        patch.object(tools_write, "_apply_update", return_value={"ok": True, "task_id": "TaskM1"}) as mock_apply,
    ):
        res2 = tools_write.mark_done("TaskM1")

    assert res2["ok"] is True
    mock_apply.assert_called_once()


def test_http_api_mark_done_blocks_when_subtasks_incomplete(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_path))
    store = TaskGraphStore(db_path)
    sub = store.create_node("Pending item", root_task_id="TaskApi1", status="blocked")

    service = WebAppService()
    with _api_server(store, service) as base_url:
        req = Request(
            f"{base_url}/api/v1/tasks/TaskApi1/done",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_info:
            urlopen(req)
        assert exc_info.value.code == 400
        payload = json.loads(exc_info.value.read().decode("utf-8"))
        assert payload["ok"] is False
        assert "1 of 1 subtasks are not done yet" in payload["message"]

        # Complete subtask -> endpoint delegates cleanly even if default DB has an unrelated incomplete subtask
        store.update_node(sub["id"], status="done", delegation_mode="human")
        other_db = tmp_path / "other_default.db"
        other_store = TaskGraphStore(other_db)
        other_store.create_node("Unrelated DB pending", root_task_id="TaskApi1", status="pending")
        monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(other_db))

        from datetime import timezone

        with (
            patch.object(tools_write, "_ensure_write_context", return_value=None),
            patch.object(tools_write, "_find_task_in_context", return_value=None),
            patch.object(tools_write, "_load_config", return_value=MagicMock()),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(
                tools_write,
                "_apply_update",
                return_value={"ok": True, "task_id": "TaskApi1"},
            ) as mock_apply,
        ):
            req2 = Request(
                f"{base_url}/api/v1/tasks/TaskApi1/done",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req2) as resp:
                assert resp.status == 200
                data2 = json.loads(resp.read().decode("utf-8"))
                assert data2["ok"] is True
            mock_apply.assert_called_once()
