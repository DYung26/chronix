"""Tests for Chronix MCP Apps Task Progress UI and `chronix graph card` CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from rich.console import Console

from chronix.cli import commands
from chronix.core.graph import TaskGraphStore
from chronix.core.progress_card import (
    build_progress_snapshot,
    render_progress_card_rich,
)
from chronix.mcp import tools_graph
from chronix.mcp.ui_task_progress import (
    MCP_APP_MIME_TYPE,
    TASK_PROGRESS_APP_HTML,
    TASK_PROGRESS_RESOURCE_URI,
)


def _seed_graph(db_path: Path) -> tuple[TaskGraphStore, str, str, str, str]:
    store = TaskGraphStore(db_path)
    root = store.create_node(
        "Ship MCP Apps UI",
        project="workflow",
        root_task_id="T_ROOT1",
        status="in_progress",
    )
    done_child = store.create_node(
        "Audit comment timelines across our recent PRs",
        project="chronix",
        parent_id=root["id"],
        status="done",
        delegation_mode="human",
    )
    active_child = store.create_node(
        "Fix retrigger and gate leaks in Maestro code and tests",
        project="maestro",
        parent_id=root["id"],
        status="in_progress",
    )
    pending_child = store.create_node(
        "Open, verify, and merge Maestro and skills PRs",
        project="skills",
        parent_id=root["id"],
        depends_on=[active_child["id"]],
        status="pending",
    )
    return store, root["id"], done_child["id"], active_child["id"], pending_child["id"]


def test_build_progress_snapshot_hierarchy_and_root_task_lookup(tmp_path: Path) -> None:
    db_path = tmp_path / "graph.db"
    store, root_id, done_id, active_id, pending_id = _seed_graph(db_path)

    snap = build_progress_snapshot(store, root_task_id="T_ROOT1")

    assert snap["ok"] is True
    assert snap["root_id"] == root_id
    assert snap["root_task_id"] == "T_ROOT1"
    assert snap["project"] is None  # Only set when caller explicitly filters by project
    assert snap["summary"]["total"] == 4
    assert snap["summary"]["done"] == 1
    assert snap["summary"]["in_progress"] == 2
    assert snap["summary"]["pending"] == 1

    items = snap["items"]
    assert [it["id"] for it in items] == [root_id, done_id, active_id, pending_id]
    assert [it["depth"] for it in items] == [0, 1, 1, 1]
    assert items[1]["status"] == "done"
    assert items[2]["status"] == "in_progress"
    assert items[3]["is_blocked"] is True
    assert items[3]["blocked_by"] == [active_id]


def test_graph_progress_mcp_tools_and_rich_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "graph.db"
    _, root_id, _, _, _ = _seed_graph(db_path)
    monkeypatch.setenv("CHRONIX_GRAPH_DB", str(db_path))

    res = tools_graph.graph_progress_ui(root_id=root_id)
    assert res["ok"] is True
    assert len(res["items"]) == 4

    refreshed = tools_graph.graph_progress_refresh(root_task_id="T_ROOT1")
    assert refreshed["ok"] is True
    assert refreshed["root_id"] == root_id

    missing = tools_graph.graph_progress_ui(root_task_id="DOES_NOT_EXIST")
    assert missing["ok"] is False

    console = Console(record=True, width=100)
    console.print(render_progress_card_rich(res))
    rendered = console.export_text()
    assert "Ship MCP Apps UI" in rendered
    assert "Audit comment timelines across our recent PRs" in rendered
    assert "1/4 done" in rendered


def test_cli_graph_card_json_and_panel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "graph.db"
    _, root_id, _, _, _ = _seed_graph(db_path)
    monkeypatch.setenv("CHRONIX_GRAPH_DB", str(db_path))

    rec = Console(record=True, width=80)
    monkeypatch.setattr(commands, "console", rec)

    # Also verify long titles do not get hard-wrapped inside JSON strings at 80 columns.
    long_title = "Ship MCP Apps UI " + ("with-a-very-long-non-wrapping-title-segment-" * 3)
    TaskGraphStore(db_path).update_node(root_id, title=long_title)

    rc = commands.graph_command(["card", root_id, "--json"])
    assert rc == 0
    payload = json.loads(rec.export_text())
    assert payload["ok"] is True
    assert payload["root_id"] == root_id
    assert payload["items"][0]["title"] == long_title
    assert len(payload["items"]) == 4

    rec_panel = Console(record=True, width=120)
    monkeypatch.setattr(commands, "console", rec_panel)
    rc2 = commands.graph_command(["card", "--root-task", "T_ROOT1"])
    assert rc2 == 0
    assert "Ship MCP Apps UI" in rec_panel.export_text()


def test_mcp_server_registers_task_progress_app_metadata_and_resource() -> None:
    mcp_mod = pytest.importorskip("chronix.mcp.server")

    tools = asyncio.run(mcp_mod.mcp.list_tools())
    by_name = {t.name: t for t in tools}

    assert "graph_progress_ui" in by_name
    assert "graph_progress_refresh" in by_name

    ui_meta = by_name["graph_progress_ui"].meta or {}
    assert ui_meta["ui"]["resourceUri"] == TASK_PROGRESS_RESOURCE_URI
    assert ui_meta["ui/resourceUri"] == TASK_PROGRESS_RESOURCE_URI

    refresh_meta = by_name["graph_progress_refresh"].meta or {}
    assert refresh_meta["ui"]["resourceUri"] == TASK_PROGRESS_RESOURCE_URI
    assert refresh_meta["ui"]["visibility"] == ["app"]

    resources = asyncio.run(mcp_mod.mcp.list_resources())
    by_uri = {str(r.uri): r for r in resources}
    assert TASK_PROGRESS_RESOURCE_URI in by_uri
    assert by_uri[TASK_PROGRESS_RESOURCE_URI].mime_type == MCP_APP_MIME_TYPE

    html = mcp_mod.task_progress_ui_resource()
    assert html == TASK_PROGRESS_APP_HTML
    assert "ui/initialize" in html
    assert "ui/notifications/tool-result" in html
    assert "graph_progress_refresh" in html
    assert "RPC_TIMEOUT_MS" in html
    assert 'it.status === "blocked"' in html


def test_ambiguous_root_task_id_and_non_finite_watch_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "ambig.db"
    store = TaskGraphStore(db_path)
    n1 = store.create_node("First", project="a", root_task_id="DUP_1")
    n2 = store.create_node("Second", project="b")
    store.update_node(n2["id"], root_task_id="DUP_1")
    monkeypatch.setenv("CHRONIX_GRAPH_DB", str(db_path))

    res = tools_graph.graph_progress_ui(root_task_id="DUP_1")
    assert res["ok"] is False
    assert "Ambiguous" in res["message"]
    assert n1["id"] in res["message"]

    rec = Console(record=True, width=100)
    monkeypatch.setattr(commands, "console", rec)
    assert commands.graph_command(["card", "--watch", "nan"]) == 1
    assert commands.graph_command(["card", "--watch", "inf"]) == 1
