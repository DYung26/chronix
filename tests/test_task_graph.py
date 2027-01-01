"""Comprehensive tests for Chronix's Progressive Subtask Graph & Task Evolution engine."""

from __future__ import annotations

import json
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.cli.app import ChronixShell
from chronix.cli.commands import graph_command
from chronix.core.graph import (
    GRAPH_DB_ENV_VAR,
    CycleError,
    InvalidValueError,
    NodeNotFoundError,
    TaskGraphStore,
)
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


# ---------------------------------------------------------------------------
# 1. Recursive subtask creation & progress rollups
# ---------------------------------------------------------------------------


def test_recursive_subtasks_and_progress_rollups(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    root = store.create_node(
        "Ship Subtask Graph",
        project="chronix",
        root_task_id="task-42",
        plan="Build DAG store + UI",
    )
    sub1 = store.create_node("Backend engine", parent_id=root["id"])
    sub2 = store.create_node("Browser viewer", parent_id=root["id"], status="done", delegation_mode="human")
    leaf1a = store.create_node("SQLite schema", parent_id=sub1["id"], status="done", delegation_mode="human")
    leaf1b = store.create_node("Cycle detection", parent_id=sub1["id"], status="pending")

    # Children inherit project and root_task_id when omitted.
    assert sub1["project"] == "chronix"
    assert leaf1a["project"] == "chronix"
    assert leaf1a["root_task_id"] == "task-42"

    graph = store.get_graph(project="chronix", root_id=root["id"])
    by_id = {n["id"]: n for n in graph["nodes"]}

    assert by_id[leaf1a["id"]]["done_count"] == 1
    assert by_id[leaf1a["id"]]["total_count"] == 1
    assert by_id[leaf1a["id"]]["percent_complete"] == 100.0

    assert by_id[leaf1b["id"]]["done_count"] == 0
    assert by_id[leaf1b["id"]]["total_count"] == 1
    assert by_id[leaf1b["id"]]["percent_complete"] == 0.0

    # sub1 has 2 leaf subtasks: 1 done, 1 pending -> 50%
    assert by_id[sub1["id"]]["done_count"] == 1
    assert by_id[sub1["id"]]["total_count"] == 2
    assert by_id[sub1["id"]]["percent_complete"] == 50.0

    # root has 3 leaf units total (leaf1a done, leaf1b pending, sub2 done) -> 2/3 = 66.7%
    assert by_id[root["id"]]["done_count"] == 2
    assert by_id[root["id"]]["total_count"] == 3
    assert by_id[root["id"]]["percent_complete"] == 66.7

    # Completing leaf1b rolls up to 100% on both sub1 and root.
    store.update_node(
        leaf1b["id"],
        status="done",
        delegation_mode="human",
        reason="implemented DFS check",
    )
    graph2 = store.get_graph(root_id=root["id"])
    by_id2 = {n["id"]: n for n in graph2["nodes"]}
    assert by_id2[sub1["id"]]["percent_complete"] == 100.0
    assert by_id2[root["id"]]["done_count"] == 3
    assert by_id2[root["id"]]["total_count"] == 3
    assert by_id2[root["id"]]["percent_complete"] == 100.0


# ---------------------------------------------------------------------------
# 2. Edges (`discovered_from`, `depends_on`, `blocks`) & cycle rejection
# ---------------------------------------------------------------------------


def test_ensure_root_node_records_raw_prompt_once_and_refuses_overwrite(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")
    root = store.create_node(
        "Existing orchestration",
        project="maestro",
        root_task_id="chronix-task-1",
    )
    raw_prompt = "  Preserve this prompt exactly.\n\nDo not trim it.  "

    ensured = store.ensure_root_node(
        "chronix-task-1",
        "Existing orchestration",
        project="maestro",
        raw_prompt=raw_prompt,
    )
    assert ensured["id"] == root["id"]
    assert "raw_prompt" not in ensured
    assert store.get_raw_prompt_for_root_task("chronix-task-1") == raw_prompt

    repeated = store.ensure_root_node(
        "chronix-task-1",
        "Existing orchestration",
        project="maestro",
        raw_prompt=raw_prompt,
    )
    assert repeated["id"] == root["id"]
    assert "raw_prompt" not in repeated
    assert store.get_raw_prompt_for_root_task("chronix-task-1") == raw_prompt

    with pytest.raises(InvalidValueError, match="different raw prompt"):
        store.ensure_root_node(
            "chronix-task-1",
            "Existing orchestration",
            project="maestro",
            raw_prompt="A different prompt",
        )


def test_edges_and_cycle_detection(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    a = store.create_node("Task A", project="p1")
    b = store.create_node("Task B", project="p1", depends_on=[a["id"]])
    c = store.create_node(
        "Task C",
        project="p1",
        discovered_from=b["id"],
        depends_on=[b["id"]],
    )

    graph = store.get_graph(project="p1")
    edge_tuples = {(e["from_id"], e["to_id"], e["kind"]) for e in graph["edges"]}
    assert (b["id"], a["id"], "depends_on") in edge_tuples
    assert (c["id"], b["id"], "depends_on") in edge_tuples
    assert (c["id"], b["id"], "discovered_from") in edge_tuples

    # Self-loop rejected
    with pytest.raises(CycleError):
        store.add_edge(a["id"], a["id"], "depends_on")

    # Direct 2-node cycle rejected (a depends_on b while b depends_on a)
    with pytest.raises(CycleError):
        store.add_edge(a["id"], b["id"], "depends_on")

    # Transitive 3-node cycle rejected (a depends_on c while c -> b -> a)
    with pytest.raises(CycleError):
        store.add_edge(a["id"], c["id"], "depends_on")

    # Cross depends_on / blocks cycle rejected:
    # c waits on a; adding `c blocks a` means a waits on c -> cycle!
    with pytest.raises(CycleError):
        store.add_edge(c["id"], a["id"], "blocks")

    # Parent cycle rejected: reparenting root under its own descendant
    root = store.create_node("Root", project="p1")
    child = store.create_node("Child", parent_id=root["id"])
    grandchild = store.create_node("Grandchild", parent_id=child["id"])

    with pytest.raises(CycleError):
        store.update_node(root["id"], parent_id=root["id"])
    with pytest.raises(CycleError):
        store.update_node(root["id"], parent_id=grandchild["id"])


# ---------------------------------------------------------------------------
# 3. Ready queue unblocking
# ---------------------------------------------------------------------------


def test_get_ready_nodes_unblocks_when_dependencies_finish(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    n1 = store.create_node("Design schema", project="alpha")
    n2 = store.create_node("Build API", project="alpha", depends_on=[n1["id"]])
    n3 = store.create_node("Write UI", project="alpha")
    store.add_edge(n2["id"], n3["id"], "blocks")  # n2 blocks n3
    other = store.create_node("Other project task", project="beta")

    # Initially only n1 (and other) are ready
    ready_alpha = [n["id"] for n in store.get_ready_nodes(project="alpha")]
    assert ready_alpha == [n1["id"]]

    ready_all = [n["id"] for n in store.get_ready_nodes()]
    assert set(ready_all) == {n1["id"], other["id"]}

    # Marking n1 in_progress does not unblock n2, and removes n1 from ready
    store.update_node(n1["id"], status="in_progress")
    assert [n["id"] for n in store.get_ready_nodes(project="alpha")] == []

    # Completing n1 unblocks n2 (but n3 is still blocked by n2)
    store.update_node(n1["id"], status="done", delegation_mode="human")
    assert [n["id"] for n in store.get_ready_nodes(project="alpha")] == [n2["id"]]

    # Completing n2 unblocks n3
    store.update_node(n2["id"], status="done", delegation_mode="human")
    assert [n["id"] for n in store.get_ready_nodes(project="alpha")] == [n3["id"]]


# ---------------------------------------------------------------------------
# 4. Evolution history (v1 -> v2 -> v3)
# ---------------------------------------------------------------------------


def test_evolution_history_captures_exact_diffs_and_reasons(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    node = store.create_node(
        "Implement sync",
        project="chronix",
        plan="v1: naive polling",
        assignee="human",
        actor="alice",
        reason="initial breakdown",
    )
    assert node["version"] == 1

    # No-op update should not bump version or append a revision
    same = store.update_node(node["id"], status="pending", reason="no actual change")
    assert same["version"] == 1

    v2 = store.update_node(
        node["id"],
        plan="v2: event-driven with backoff",
        status="in_progress",
        reason="polling hit rate limits",
        actor="agent-1",
    )
    assert v2["version"] == 2

    from tests.test_checklist_submission_gate import _valid_base_checklist

    v3 = store.update_node(
        node["id"],
        title="Implement adaptive sync",
        status="done",
        assignee="agent-1",
        delegation_mode="internal_subagent",
        checklist=_valid_base_checklist(),
        reason="shipped with tests",
        actor="agent-1",
    )
    assert v3["version"] == 3

    history = store.get_history(node["id"])
    assert [r["version"] for r in history] == [1, 2, 3]

    assert history[0]["actor"] == "alice"
    assert history[0]["reason"] == "initial breakdown"
    assert history[0]["changes"]["title"] == {"from": None, "to": "Implement sync"}

    assert history[1]["actor"] == "agent-1"
    assert history[1]["reason"] == "polling hit rate limits"
    assert history[1]["changes"] == {
        "plan": {"from": "v1: naive polling", "to": "v2: event-driven with backoff"},
        "status": {"from": "pending", "to": "in_progress"},
    }

    assert history[2]["reason"] == "shipped with tests"
    assert history[2]["changes"] == {
        "title": {"from": "Implement sync", "to": "Implement adaptive sync"},
        "status": {"from": "in_progress", "to": "done"},
        "assignee": {"from": "human", "to": "agent-1"},
        "delegation_mode": {"from": None, "to": "internal_subagent"},
    }
    assert history[2]["snapshot"]["version"] == 3
    assert history[2]["snapshot"]["title"] == "Implement adaptive sync"


# ---------------------------------------------------------------------------
# 5. Tree text rendering & Mermaid export
# ---------------------------------------------------------------------------


def test_tree_text_and_mermaid_export(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    root = store.create_node("Release v2", project="chronix")
    c1 = store.create_node("DB migration", parent_id=root["id"], status="done", delegation_mode="human")
    c2 = store.create_node(
        "API endpoints",
        parent_id=root["id"],
        depends_on=[c1["id"]],
        assignee="agent",
    )
    store.update_node(c2["id"], plan="Add REST endpoints", reason="clarified scope")

    tree = store.render_tree_text(root_id=root["id"])
    assert f"○ [{root['id']}] <chronix> Release v2 (1/2)" in tree
    assert f"├── ● [{c1['id']}] DB migration" in tree
    assert f"└── ○ [{c2['id']}] API endpoints v2 @agent" in tree

    mermaid = store.export_mermaid(root_id=root["id"])
    assert mermaid.startswith("flowchart TD")
    assert f"{root['id']} --> {c1['id']}" in mermaid
    assert f"{root['id']} --> {c2['id']}" in mermaid
    assert f"{c2['id']} -.->|depends_on| {c1['id']}" in mermaid
    assert "v2" in mermaid
    assert f"class {c1['id']} done" in mermaid
    assert f"class {c2['id']} pending" in mermaid


# ---------------------------------------------------------------------------
# 6. CLI `graph` subcommands
# ---------------------------------------------------------------------------


def test_cli_graph_subcommands(tmp_path: Path, monkeypatch, capsys):
    db_file = tmp_path / "cli_graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_file))

    shell = ChronixShell()
    assert shell.execute_one_shot(
        "graph",
        ["add", "Epic", "Task", "--project", "demo", "--plan", "Initial plan"],
    ) == 0
    out_add = capsys.readouterr().out
    assert "Created graph node" in out_add

    store = TaskGraphStore(db_file)
    nodes = store.get_graph(project="demo")["nodes"]
    assert len(nodes) == 1
    root_id = nodes[0]["id"]

    # Add child subtask with dependency and discovered-from
    assert graph_command(
        [
            "add",
            "Child Step",
            "--parent",
            root_id,
            "--discovered-from",
            root_id,
            "--assignee",
            "agent",
        ]
    ) == 0
    capsys.readouterr()

    child_id = [n["id"] for n in store.get_graph()["nodes"] if n["id"] != root_id][0]

    # Update child with reason
    assert graph_command(
        [
            "update",
            child_id,
            "--status",
            "in_progress",
            "--plan",
            "Step-by-step plan",
            "--reason",
            "started implementation",
        ]
    ) == 0
    out_upd = capsys.readouterr().out
    assert "v2" in out_upd

    # Show tree
    assert graph_command(["show", "--project", "demo"]) == 0
    out_show = capsys.readouterr().out
    assert "Epic Task" in out_show
    assert "Child Step" in out_show

    # Show mermaid
    assert graph_command(["show", root_id, "--mermaid"]) == 0
    out_mmd = capsys.readouterr().out
    assert "flowchart TD" in out_mmd
    assert f"{root_id} --> {child_id}" in out_mmd

    # History
    assert graph_command(["history", child_id]) == 0
    out_hist = capsys.readouterr().out
    assert "v1" in out_hist
    assert "v2" in out_hist
    assert "started implementation" in out_hist

    # Ready (root is pending, child is in_progress)
    assert graph_command(["ready", "--project", "demo"]) == 0
    out_ready = capsys.readouterr().out
    assert root_id in out_ready
    assert child_id not in out_ready


# ---------------------------------------------------------------------------
# 7. MCP graph tools
# ---------------------------------------------------------------------------


def test_mcp_graph_tools(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(tmp_path / "mcp_graph.db"))

    r1 = tools_graph.graph_add_node("Auth refactor", project="web", plan="JWT -> OAuth2")
    assert r1["ok"] is True
    n1_id = r1["node"]["id"]

    r2 = tools_graph.graph_add_node(
        "Token refresh",
        parent_id=n1_id,
        depends_on=[n1_id],
        discovered_from=n1_id,
    )
    assert r2["ok"] is True
    n2_id = r2["node"]["id"]

    ready_before = tools_graph.graph_ready(project="web")
    assert ready_before["ok"] is True
    assert [n["id"] for n in ready_before["nodes"]] == [n1_id]

    upd = tools_graph.graph_update_node(
        n1_id, status="done", delegation_mode="human", reason="completed core auth"
    )
    assert upd["ok"] is True
    assert upd["node"]["version"] == 2

    ready_after = tools_graph.graph_ready(project="web")
    assert [n["id"] for n in ready_after["nodes"]] == [n2_id]

    shown = tools_graph.graph_show(root_id=n1_id, format="mermaid")
    assert shown["ok"] is True
    assert "flowchart TD" in shown["mermaid"]
    assert shown["summary"]["total"] == 2

    hist = tools_graph.graph_history(n1_id)
    assert hist["ok"] is True
    assert len(hist["revisions"]) == 2
    assert hist["revisions"][1]["reason"] == "completed core auth"

    # Missing node returns structured error
    missing = tools_graph.graph_history("n_doesnotexist")
    assert missing["ok"] is False
    assert missing["error"] == "node_not_found"


def test_provider_conversation_identity_persists_and_validates(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "identity_graph.db")
    conversation_url = "https://chatgpt.com/g/g-p-maestro/c/6b2e7a8c-ed8c-83ea-a382-f1c6272060ba"

    node = store.create_node(
        "Recover provider conversation",
        project="maestro",
        conversation_url=conversation_url,
        identity_discovery_method="prompt_similarity",
        identity_match_score=1.0,
    )

    assert node["provider_id"] == "chatgpt"
    assert node["provider_session_id"] == "6b2e7a8c-ed8c-83ea-a382-f1c6272060ba"
    assert node["conversation_url"] == conversation_url
    assert node["identity_discovery_method"] == "prompt_similarity"
    assert node["identity_match_score"] == 1.0
    assert node["identity_verified_at"]

    updated = store.update_node(
        node["id"],
        identity_match_score=0.99,
        reason="refined prompt match confidence",
    )
    assert updated["identity_match_score"] == 0.99
    active_url = store.update_node(
        node["id"],
        identity_discovery_method="active_browser_url",
        reason="browser URL independently verified",
    )
    assert active_url["identity_match_score"] is None
    assert store.get_history(node["id"])[-2]["changes"]["identity_match_score"] == {
        "from": 1.0,
        "to": 0.99,
    }

    with pytest.raises(InvalidValueError, match="does not match"):
        store.create_node(
            "Mismatched provider session",
            provider_session_id="wrong-id",
            conversation_url=conversation_url,
        )
    with pytest.raises(InvalidValueError, match="clean HTTPS"):
        store.create_node(
            "URL containing a token",
            conversation_url=conversation_url + "?token=secret",
        )
    with pytest.raises(InvalidValueError, match="requires a conversation URL and score"):
        store.create_node(
            "Prompt match without score",
            conversation_url=conversation_url,
            identity_discovery_method="prompt_similarity",
        )

    native = store.create_node(
        "Provider-native CLI session",
        provider_id="opencode",
        provider_session_id="opencode-session-99",
    )
    assert native["provider_id"] == "opencode"
    assert native["provider_session_id"] == "opencode-session-99"
    assert native["identity_discovery_method"] == "provider_native"
    assert native["conversation_url"] is None


def test_provider_conversation_identity_is_available_through_cli_mcp_and_api(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(tmp_path / "identity_integrations.db"))
    conversation_url = "https://claude.ai/chat/claude-session-123"

    assert graph_command(
        [
            "add",
            "CLI identity task",
            "--project",
            "maestro",
            "--conversation-url",
            conversation_url,
            "--identity-discovery-method",
            "active_browser_url",
        ]
    ) == 0
    cli_node = TaskGraphStore().get_graph(project="maestro")["nodes"][0]
    assert cli_node["provider_id"] == "claude"
    assert cli_node["provider_session_id"] == "claude-session-123"
    assert graph_command(
        [
            "update",
            cli_node["id"],
            "--identity-discovery-method",
            "prompt_similarity",
            "--identity-match-score",
            "0.98",
        ]
    ) == 0
    assert TaskGraphStore().get_node(cli_node["id"])["identity_match_score"] == 0.98

    mcp_result = tools_graph.graph_add_node(
        "MCP identity task",
        project="maestro",
        conversation_url=conversation_url,
        identity_discovery_method="prompt_similarity",
        identity_match_score=1.0,
    )
    assert mcp_result["ok"] is True
    mcp_node_id = mcp_result["node"]["id"]
    mcp_updated = tools_graph.graph_update_node(
        mcp_node_id,
        identity_match_score=0.97,
        reason="score verified through MCP",
    )
    assert mcp_updated["node"]["identity_match_score"] == 0.97

    api_store = TaskGraphStore(tmp_path / "identity_api.db")
    with _graph_api_server(api_store) as base_url:
        status, created = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={
                "title": "API identity task",
                "conversation_url": conversation_url,
                "identity_discovery_method": "prompt_similarity",
                "identity_match_score": 0.98,
            },
        )
        assert status == 201
        api_node_id = created["node"]["id"]
        assert created["node"]["provider_session_id"] == "claude-session-123"
        _, updated = _http_json(
            f"{base_url}/api/graph/nodes/{api_node_id}",
            method="PATCH",
            body={"identity_match_score": 0.96},
        )
        assert updated["node"]["identity_match_score"] == 0.96


# ---------------------------------------------------------------------------
# 8. HTTP REST API + Interactive HTML viewer
# ---------------------------------------------------------------------------


def test_http_api_graph_endpoints_and_viewer(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "api_graph.db")

    with _graph_api_server(store) as base_url:
        # POST /api/graph/nodes (root)
        status, created_root = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={
                "title": "Launch Graph API",
                "project": "chronix",
                "plan": "Expose REST + HTML viewer",
            },
        )
        assert status == 201
        assert created_root["ok"] is True
        root_id = created_root["node"]["id"]

        # POST /api/graph/nodes (child depending on root)
        status, created_child = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={
                "title": "Verify UI",
                "parent_id": root_id,
                "depends_on": [root_id],
                "assignee": "human",
            },
        )
        assert status == 201
        child_id = created_child["node"]["id"]

        # GET /api/graph
        status, graph_payload = _http_json(f"{base_url}/api/graph?project=chronix")
        assert status == 200
        assert graph_payload["ok"] is True
        assert graph_payload["summary"]["total"] == 2
        assert len(graph_payload["edges"]) == 1

        # GET /api/graph/ready (only root is ready)
        status, ready_payload = _http_json(f"{base_url}/api/graph/ready?project=chronix")
        assert status == 200
        assert [n["id"] for n in ready_payload["nodes"]] == [root_id]

        # PATCH /api/graph/nodes/{id}
        status, patched = _http_json(
            f"{base_url}/api/graph/nodes/{root_id}",
            method="PATCH",
            body={"status": "done", "delegation_mode": "human", "reason": "API routes implemented"},
        )
        assert status == 200
        assert patched["node"]["version"] == 2
        assert patched["node"]["status"] == "done"

        # Now child is ready
        status, ready_after = _http_json(f"{base_url}/api/graph/ready?project=chronix")
        assert status == 200
        assert [n["id"] for n in ready_after["nodes"]] == [child_id]

        # GET /api/graph/{id}/history
        status, history_payload = _http_json(f"{base_url}/api/graph/{root_id}/history")
        assert status == 200
        assert history_payload["ok"] is True
        assert [r["version"] for r in history_payload["revisions"]] == [1, 2]
        assert history_payload["revisions"][1]["reason"] == "API routes implemented"

        # PATCH creating parent cycle returns 409
        with pytest.raises(HTTPError) as err:
            _http_json(
                f"{base_url}/api/graph/nodes/{root_id}",
                method="PATCH",
                body={"parent_id": child_id},
            )
        assert err.value.code == 409

        # GET missing node history returns 404
        with pytest.raises(HTTPError) as err_404:
            _http_json(f"{base_url}/api/graph/n_missing/history")
        assert err_404.value.code == 404

        # GET /api/graph/view returns self-contained HTML
        with urlopen(f"{base_url}/api/graph/view") as resp:
            assert resp.status == 200
            assert "text/html" in resp.headers["Content-Type"]
            html = resp.read().decode("utf-8")
            assert "Chronix — Subtask Graph" in html
            assert "/api/graph" in html
            assert "Evolution Timeline" in html


def test_raw_prompt_and_cross_project_tree_rendering(tmp_path) -> None:
    store = TaskGraphStore(tmp_path / "graph.db")
    rant = "I want agent orchestration to work across chronix and maestro."
    goal = store.create_node(
        "Make agent orchestration work",
        project="",
        plan="Coordinate chronix + maestro changes",
        root_task_id="D1s7EAI1",
    )
    goal = store.ensure_root_node(
        "D1s7EAI1",
        "Make agent orchestration work",
        project="",
        raw_prompt=rant,
    )
    assert "raw_prompt" not in goal
    assert store.get_raw_prompt_for_root_task("D1s7EAI1") == rant

    chronix_node = store.create_node(
        "Store raw_prompt and cross-project tree",
        project="chronix",
        parent_id=goal["id"],
        root_task_id="D1s7EAI1",
    )
    sub_node = store.create_node(
        "Add raw_prompt column",
        parent_id=chronix_node["id"],
    )
    maestro_node = store.create_node(
        "Add task-intake-agent",
        project="maestro",
        parent_id=goal["id"],
        root_task_id="XRxv3BpP",
    )

    tree = store.render_tree_text(root_id=goal["id"])
    assert "Make agent orchestration work" in tree
    assert "<chronix> Store raw_prompt and cross-project tree" in tree
    assert "<maestro> (task:XRxv3BpP) Add task-intake-agent" in tree
    assert sub_node["id"] in tree

    assert goal["version"] == 2
    with pytest.raises(TypeError):
        store.update_node(goal["id"], raw_prompt=rant + " v2", reason="refined prompt")
    assert store.get_raw_prompt_for_root_task("D1s7EAI1") == rant
