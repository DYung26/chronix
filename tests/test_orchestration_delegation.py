"""Tests for the decoupled orchestration provider contract and subtask actor/delegation enforcement."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.api.web_service import WebAppService
from chronix.cli.commands import _context, add_command, graph_command
from chronix.config import (
    ChronixConfig,
    LocalFileSourceConfig,
    OrchestrationConfig,
    OrchestrationProviderConfig,
    ProjectConfig,
)
from chronix.core.graph import GRAPH_DB_ENV_VAR, InvalidValueError, TaskGraphStore
from chronix.core.todo import TaskParser
from chronix.core.writer import NewTask
from chronix.integrations.google_docs.writer import format_task_line
from chronix.mcp import tools_graph, tools_write


@contextmanager
def _api_server(store: TaskGraphStore, web_service: WebAppService | None = None):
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


def _http_json(url: str, *, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 1. Generic Orchestration Provider Config Contract
# ---------------------------------------------------------------------------


def test_orchestration_provider_config_toml_roundtrip(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        """
[[orchestration_providers]]
name = "custom-orch"
kind = "http"
endpoint = "http://127.0.0.1:9999"
requires_orchestration_id = true
requires_assigned_agent = true

[orchestration]
default_provider = "custom-orch"

[[orchestration.providers]]
name = "lightweight-runner"
kind = "cli"
requires_orchestration_id = false
requires_assigned_agent = true
""",
        encoding="utf-8",
    )

    cfg = ChronixConfig.from_toml(cfg_path)
    providers = cfg.get_orchestration_providers()
    assert [p.name for p in providers] == ["lightweight-runner", "custom-orch"]
    assert cfg.find_orchestration_provider("CUSTOM-ORCH") is not None
    assert cfg.find_orchestration_provider("lightweight-runner").requires_orchestration_id is False


def test_duplicate_orchestration_provider_names_rejected():
    with pytest.raises(ValueError, match="Duplicate orchestration provider name"):
        ChronixConfig(
            orchestration=OrchestrationConfig(
                providers=[OrchestrationProviderConfig(name="custom")]
            ),
            orchestration_providers=[OrchestrationProviderConfig(name="Custom")],
        )


# ---------------------------------------------------------------------------
# 2. Top-level Task Delegation Metadata & Enforcement
# ---------------------------------------------------------------------------


def test_task_line_roundtrip_with_delegation_metadata():
    new_task = NewTask(
        title="Ship generic provider contract",
        duration=timedelta(hours=1),
        id="t_abc123",
        delegation_mode="provider_agent",
        orchestration_provider="custom-orch",
        orchestration_id="orch-987",
        assigned_agent="task-planner-agent",
    )
    line = format_task_line(new_task)
    assert "delegation_mode=provider_agent" in line
    assert "orchestration_provider=custom-orch" in line
    assert "orchestration_id=orch-987" in line
    assert "assigned_agent=task-planner-agent" in line

    parser = TaskParser()
    parsed = parser.parse_task_line(
        {"text": line, "bullet": {"list_id": "list1", "has_strikethrough": False}},
        checkbox_list_id="list1",
        source="local_files",
    )
    assert parsed is not None
    assert parsed.delegation_mode == "provider_agent"
    assert parsed.orchestration_provider == "custom-orch"
    assert parsed.orchestration_id == "orch-987"
    assert parsed.assigned_agent == "task-planner-agent"


def test_new_task_enforces_provider_agent_contract():
    # Missing orchestration_provider
    with pytest.raises(ValueError, match="orchestration_provider is required"):
        NewTask(title="Bad", duration=timedelta(minutes=30), delegation_mode="provider_agent")

    # Missing orchestration_id and assigned_agent
    with pytest.raises(ValueError, match="orchestration_id and assigned_agent"):
        NewTask(
            title="Bad",
            duration=timedelta(minutes=30),
            delegation_mode="provider_agent",
            orchestration_provider="custom",
        )

    # Implicit provider_agent when orchestration_provider is supplied
    with pytest.raises(ValueError, match="assigned_agent"):
        NewTask(
            title="Bad",
            duration=timedelta(minutes=30),
            orchestration_provider="custom",
            orchestration_id="orch-1",
        )

    # Human / unspecified stays backwards-compatible
    ok_human = NewTask(title="Human task", duration=timedelta(minutes=30))
    assert ok_human.delegation_mode is None

    ok_sub = NewTask(
        title="Internal subagent task",
        duration=timedelta(minutes=30),
        delegation_mode="internal_subagent",
        assigned_agent="internal:research",
    )
    assert ok_sub.delegation_mode == "internal_subagent"
    assert ok_sub.assigned_agent == "internal:research"


def test_mcp_and_cli_add_task_delegation_enforcement(tmp_path: Path, monkeypatch):
    task_file = tmp_path / "tasks.txt"
    task_file.write_text("## Backlog\n", encoding="utf-8")

    cfg = ChronixConfig(
        projects=[
            ProjectConfig(
                name="demo",
                sources=[LocalFileSourceConfig(file_path=str(task_file))],
            )
        ],
        orchestration=OrchestrationConfig(
            providers=[
                OrchestrationProviderConfig(name="custom", kind="external"),
                OrchestrationProviderConfig(
                    name="disabled-orch", kind="external", enabled=False
                ),
            ]
        ),
    )
    monkeypatch.setattr(_context, "config", cfg)
    monkeypatch.setattr(_context, "projects", [])

    # MCP: provider_agent missing orchestration_id fails validation
    bad = tools_write.add_task(
        duration="30m",
        title="Delegated missing id",
        source_token="demo",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        assigned_agent="planner-agent",
    )
    assert bad["ok"] is False
    assert bad["error"] == "validation_error"
    assert "orchestration_id" in bad["message"]

    # MCP: disabled provider fails validation
    disabled = tools_write.add_task(
        duration="30m",
        title="Disabled provider task",
        source_token="demo",
        delegation_mode="provider_agent",
        orchestration_provider="disabled-orch",
        orchestration_id="orch-1",
        assigned_agent="planner-agent",
    )
    assert disabled["ok"] is False
    assert "disabled" in disabled["message"]

    # MCP: valid provider_agent succeeds
    good = tools_write.add_task(
        duration="30m",
        title="Delegated valid",
        source_token="demo",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-42",
        assigned_agent="planner-agent",
    )
    assert good["ok"] is True
    assert good["delegation_mode"] == "provider_agent"
    assert good["orchestration_provider"] == "custom"

    # CLI: missing assigned_agent fails
    rc_bad = add_command(
        [
            "30m",
            "CLI",
            "Delegated",
            "--source",
            "demo",
            "--delegation-mode",
            "provider_agent",
            "--provider",
            "custom",
            "--orchestration-id",
            "orch-99",
        ]
    )
    assert rc_bad == 1

    # CLI: valid provider_agent succeeds
    rc_ok = add_command(
        [
            "30m",
            "CLI",
            "Delegated",
            "--source",
            "demo",
            "--delegation-mode",
            "provider_agent",
            "--provider",
            "custom",
            "--orchestration-id",
            "orch-99",
            "--assigned-agent",
            "cli-agent",
        ]
    )
    assert rc_ok == 0
    content = task_file.read_text(encoding="utf-8")
    assert "orchestration_provider=custom" in content
    assert "orchestration_id=orch-99" in content
    assert "assigned_agent=cli-agent" in content


# ---------------------------------------------------------------------------
# 3. Subtask (`graph_nodes`) SQLite Migration, Flexible Create, Strict Done
# ---------------------------------------------------------------------------


def test_sqlite_migration_adds_delegation_columns_and_migrates_legacy_assignees(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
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
            status TEXT NOT NULL DEFAULT 'pending',
            assignee TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO nodes (id, project, title, status, assignee, version, created_at, updated_at)
        VALUES
            ('n_none', 'chronix', 'No assignee', 'pending', NULL, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_blank', 'chronix', 'Blank assignee', 'pending', '   ', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_human', 'chronix', 'Human assignee', 'pending', 'Human', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_maestro_colon', 'chronix', 'Maestro colon', 'in_progress', 'maestro:planner-agent', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_maestro_space', 'chronix', 'Maestro space', 'in_progress', 'Maestro project-orchestrator', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_internal', 'chronix', 'Internal subagent', 'pending', 'internal:research', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_agent', 'chronix', 'Agent prefix', 'in_progress', 'agent:gpt-6', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
            ('n_free_human', 'chronix', 'Free text person', 'done', 'alice', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    store = TaskGraphStore(db_path)

    # Empty/blank assignees remain unmigrated (delegation_mode stays None)
    for nid in ("n_none", "n_blank"):
        node = store.get_node(nid)
        assert node is not None
        assert node["delegation_mode"] is None
        assert node["orchestration_provider"] is None
        assert node["orchestration_id"] is None
        assert node["assigned_agent"] is None

    # 'Human' -> human
    n_human = store.get_node("n_human")
    assert n_human["delegation_mode"] == "human"
    assert n_human["orchestration_provider"] is None
    assert n_human["orchestration_id"] is None
    assert n_human["assigned_agent"] is None

    # 'maestro:planner-agent' -> provider_agent
    n_mc = store.get_node("n_maestro_colon")
    assert n_mc["delegation_mode"] == "provider_agent"
    assert n_mc["orchestration_provider"] == "maestro"
    assert n_mc["orchestration_id"] == "migrated-legacy"
    assert n_mc["assigned_agent"] == "planner-agent"

    # 'Maestro project-orchestrator' -> provider_agent
    n_ms = store.get_node("n_maestro_space")
    assert n_ms["delegation_mode"] == "provider_agent"
    assert n_ms["orchestration_provider"] == "maestro"
    assert n_ms["orchestration_id"] == "migrated-legacy"
    assert n_ms["assigned_agent"] == "project-orchestrator"

    # 'internal:research' -> internal_subagent
    n_int = store.get_node("n_internal")
    assert n_int["delegation_mode"] == "internal_subagent"
    assert n_int["orchestration_provider"] is None
    assert n_int["orchestration_id"] is None
    assert n_int["assigned_agent"] == "internal:research"

    # 'agent:gpt-6' -> internal_subagent preserving original value
    n_ag = store.get_node("n_agent")
    assert n_ag["delegation_mode"] == "internal_subagent"
    assert n_ag["orchestration_provider"] is None
    assert n_ag["orchestration_id"] is None
    assert n_ag["assigned_agent"] == "agent:gpt-6"

    # Free text without agent/subagent -> human
    n_free = store.get_node("n_free_human")
    assert n_free["delegation_mode"] == "human"
    assert n_free["assigned_agent"] is None

    # Migrated rows increment version and record a consistent revision entry
    assert n_mc["version"] == 2
    mc_history = store.get_history("n_maestro_colon")
    assert len(mc_history) == 1
    assert mc_history[0]["version"] == 2
    assert mc_history[0]["actor"] == "system:migration"
    assert mc_history[0]["changes"]["delegation_mode"] == {"from": None, "to": "provider_agent"}
    assert mc_history[0]["changes"]["orchestration_provider"] == {"from": None, "to": "maestro"}
    assert mc_history[0]["changes"]["orchestration_id"] == {"from": None, "to": "migrated-legacy"}
    assert mc_history[0]["changes"]["assigned_agent"] == {"from": None, "to": "planner-agent"}
    assert mc_history[0]["snapshot"]["delegation_mode"] == "provider_agent"
    assert mc_history[0]["snapshot"]["version"] == 2

    # Migrated rows can now transition to done cleanly under strict enforcement
    from tests.test_checklist_submission_gate import _valid_base_checklist

    done_ms = store.update_node(
        "n_maestro_space",
        status="done",
        checklist=_valid_base_checklist(store.get_node("n_maestro_space")),
        reason="completed",
    )
    assert done_ms["status"] == "done"

    # Re-initializing the store is idempotent (0 rows left to migrate, existing rows untouched)
    store2 = TaskGraphStore(db_path)
    assert store2.get_node("n_maestro_colon")["assigned_agent"] == "planner-agent"
    assert store2.get_node("n_maestro_colon")["version"] == 2
    with store2._connect() as c:
        remaining = c.execute(
            "SELECT COUNT(*) FROM nodes WHERE delegation_mode IS NULL AND assignee IS NOT NULL AND TRIM(assignee) != ''"
        ).fetchone()[0]
    assert remaining == 0

    # Post-upgrade nodes created with assignee only MUST NOT be auto-migrated on reopen
    post_upgrade = store2.create_node("Post-upgrade legacy assignee", project="chronix", assignee="alice")
    store3 = TaskGraphStore(db_path)
    reopened = store3.get_node(post_upgrade["id"])
    assert reopened is not None
    assert reopened["delegation_mode"] is None
    with pytest.raises(InvalidValueError, match="Cannot mark subtask done without delegation_mode"):
        store3.update_node(post_upgrade["id"], status="done")


def test_concurrent_legacy_assignee_migration_serializes_cleanly(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor

    db_path = tmp_path / "concurrent_legacy.db"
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
            status TEXT NOT NULL DEFAULT 'pending',
            assignee TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO nodes (id, project, title, status, assignee, version, created_at, updated_at)
        VALUES ('n_race', 'chronix', 'Race node', 'in_progress', 'agent:gpt-6', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        stores = list(pool.map(lambda _: TaskGraphStore(db_path), range(6)))

    node = stores[0].get_node("n_race")
    assert node is not None
    assert node["delegation_mode"] == "internal_subagent"
    assert node["assigned_agent"] == "agent:gpt-6"
    assert node["version"] == 2
    assert len(stores[0].get_history("n_race")) == 1


def test_subtask_flexible_creation_and_strict_done_enforcement(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")

    # Creation without delegation_mode or assignee succeeds (flexible while open)
    sub = store.create_node("Explore architecture", project="chronix")
    assert sub["delegation_mode"] is None
    assert sub["assignee"] is None

    # Moving to in_progress without actor/delegation still succeeds
    sub = store.update_node(sub["id"], status="in_progress", reason="started")
    assert sub["status"] == "in_progress"

    # Marking done WITHOUT delegation_mode MUST fail
    with pytest.raises(InvalidValueError, match="Cannot mark subtask done without delegation_mode"):
        store.update_node(sub["id"], status="done", reason="finished")

    # Creating directly with status='done' without delegation_mode MUST fail
    with pytest.raises(InvalidValueError, match="Cannot mark subtask done without delegation_mode"):
        store.create_node("Instant done", project="chronix", status="done")

    # Marking done with provider_agent missing orchestration_id MUST fail
    with pytest.raises(InvalidValueError, match="orchestration_id"):
        store.update_node(
            sub["id"],
            status="done",
            delegation_mode="provider_agent",
            orchestration_provider="custom",
            assigned_agent="worker-1",
        )

    # Marking done with complete provider_agent metadata succeeds
    from tests.test_checklist_submission_gate import _valid_base_checklist

    done_sub = store.update_node(
        sub["id"],
        status="done",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-555",
        assigned_agent="worker-1",
        checklist=_valid_base_checklist(),
        reason="completed by worker-1",
    )
    assert done_sub["status"] == "done"
    assert done_sub["delegation_mode"] == "provider_agent"
    assert done_sub["orchestration_provider"] == "custom"
    assert done_sub["orchestration_id"] == "orch-555"
    assert done_sub["assigned_agent"] == "worker-1"

    # Internal subagent completion succeeds without orchestration_provider
    sub2 = store.create_node("Research docs", project="chronix")
    done_sub2 = store.update_node(
        sub2["id"],
        status="done",
        delegation_mode="internal_subagent",
        assigned_agent="internal:research",
        checklist=_valid_base_checklist(),
    )
    assert done_sub2["status"] == "done"
    assert done_sub2["delegation_mode"] == "internal_subagent"

    # Legacy assignee alone is NO LONGER sufficient when marking done (strict delegation_mode)
    sub3 = store.create_node("Manual check", project="chronix", assignee="alice")
    with pytest.raises(InvalidValueError, match="Cannot mark subtask done without delegation_mode"):
        store.update_node(sub3["id"], status="done")
    with pytest.raises(InvalidValueError, match="Cannot mark subtask done without delegation_mode"):
        store.create_node("Instant legacy done", project="chronix", status="done", assignee="alice")

    # Providing delegation_mode succeeds
    done_sub3 = store.update_node(sub3["id"], status="done", delegation_mode="human")
    assert done_sub3["status"] == "done"
    assert done_sub3["delegation_mode"] == "human"


def test_parallel_readiness_and_blocked_visibility_in_graph(tmp_path: Path):
    store = TaskGraphStore(tmp_path / "graph.db")
    a = store.create_node("Parallel A", project="p")
    b = store.create_node("Parallel B", project="p")
    c = store.create_node("Join C", project="p", depends_on=[a["id"], b["id"]])

    graph = store.get_graph(project="p")
    by_id = {n["id"]: n for n in graph["nodes"]}

    assert graph["summary"]["ready"] == 2
    assert by_id[a["id"]]["is_ready"] is True
    assert by_id[a["id"]]["is_blocked"] is False
    assert by_id[a["id"]]["blocks"] == [c["id"]]

    assert by_id[b["id"]]["is_ready"] is True
    assert by_id[c["id"]]["is_ready"] is False
    assert by_id[c["id"]]["is_blocked"] is True
    assert set(by_id[c["id"]]["blocked_by"]) == {a["id"], b["id"]}

    # Completing A still leaves C blocked by B
    store.update_node(a["id"], status="done", delegation_mode="human")
    graph2 = store.get_graph(project="p")
    by_id2 = {n["id"]: n for n in graph2["nodes"]}
    assert by_id2[c["id"]]["is_ready"] is False
    assert by_id2[c["id"]]["blocked_by"] == [b["id"]]

    # Completing B unblocks C
    from tests.test_checklist_submission_gate import _valid_base_checklist

    store.update_node(
        b["id"],
        status="done",
        delegation_mode="internal_subagent",
        checklist=_valid_base_checklist(),
    )
    graph3 = store.get_graph(project="p")
    by_id3 = {n["id"]: n for n in graph3["nodes"]}
    assert by_id3[c["id"]]["is_ready"] is True
    assert by_id3[c["id"]]["is_blocked"] is False
    assert by_id3[c["id"]]["blocked_by"] == []


def test_cli_mcp_and_http_graph_delegation_and_done_enforcement(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "end_to_end.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_file))

    # MCP: create node without delegation, reject done without actor, accept done with delegation
    created = tools_graph.graph_add_node("MCP Subtask", project="chronix")
    assert created["ok"] is True
    nid = created["node"]["id"]

    fail_done = tools_graph.graph_update_node(nid, status="done")
    assert fail_done["ok"] is False
    assert fail_done["error"] == "validation_error"

    from tests.test_checklist_submission_gate import _valid_base_checklist

    ok_done = tools_graph.graph_update_node(
        nid,
        status="done",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-mcp-1",
        assigned_agent="mcp-worker",
        checklist=_valid_base_checklist(),
        reason="done via mcp",
    )
    assert ok_done["ok"] is True
    assert ok_done["node"]["status"] == "done"

    # CLI: graph add + graph done
    assert graph_command(["add", "CLI Subtask", "--project", "chronix"]) == 0
    store = TaskGraphStore(db_file)
    cli_nodes = [n for n in store.get_graph()["nodes"] if n["title"] == "CLI Subtask"]
    assert len(cli_nodes) == 1
    cli_nid = cli_nodes[0]["id"]

    # graph done without delegation fails
    assert graph_command(["done", cli_nid]) == 1
    # graph done with human delegation succeeds
    assert graph_command(["done", cli_nid, "--delegation-mode", "human"]) == 0
    assert store.get_node(cli_nid)["status"] == "done"

    # HTTP API: PATCH done without actor returns 400; with delegation returns 200;
    # GET /api/v1/orchestration/providers returns configured providers
    cfg = ChronixConfig(
        orchestration_providers=[
            OrchestrationProviderConfig(name="custom-api", kind="http", endpoint="http://127.0.0.1:9000")
        ]
    )
    monkeypatch.setattr(_context, "config", cfg)
    svc = WebAppService()

    with _api_server(store, web_service=svc) as base_url:
        status, prov_res = _http_json(f"{base_url}/api/v1/orchestration/providers")
        assert status == 200
        assert prov_res["ok"] is True
        assert [p["name"] for p in prov_res["providers"]] == ["custom-api"]

        status, api_node = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={"title": "API Subtask", "project": "chronix"},
        )
        assert status == 201
        api_nid = api_node["node"]["id"]

        with pytest.raises(HTTPError) as err_400:
            _http_json(
                f"{base_url}/api/graph/nodes/{api_nid}",
                method="PATCH",
                body={"status": "done"},
            )
        assert err_400.value.code == 400

        status, patched = _http_json(
            f"{base_url}/api/graph/nodes/{api_nid}",
            method="PATCH",
            body={
                "status": "done",
                "delegation_mode": "internal_subagent",
                "assigned_agent": "internal:test",
                "checklist": _valid_base_checklist(),
            },
        )
        assert status == 200
        assert patched["node"]["status"] == "done"
        assert patched["node"]["delegation_mode"] == "internal_subagent"


# ---------------------------------------------------------------------------
# 4. Regression tests for Codex review findings
# ---------------------------------------------------------------------------


def test_http_graph_mutations_respect_configured_providers(tmp_path: Path, monkeypatch):
    cfg = ChronixConfig(
        orchestration_providers=[
            OrchestrationProviderConfig(name="disabled-prov", kind="http", enabled=False),
            OrchestrationProviderConfig(
                name="relaxed-prov",
                kind="cli",
                requires_orchestration_id=False,
                requires_assigned_agent=True,
            ),
        ]
    )
    monkeypatch.setattr(_context, "config", cfg)
    svc = WebAppService()
    store = TaskGraphStore(tmp_path / "providers_http.db")

    with _api_server(store, web_service=svc) as base_url:
        # Disabled provider rejected on POST
        with pytest.raises(HTTPError) as err_dis:
            _http_json(
                f"{base_url}/api/graph/nodes",
                method="POST",
                body={
                    "title": "Blocked by disabled provider",
                    "delegation_mode": "provider_agent",
                    "orchestration_provider": "disabled-prov",
                    "orchestration_id": "orch-1",
                    "assigned_agent": "agent-1",
                },
            )
        assert err_dis.value.code == 400

        # Relaxed provider without orchestration_id accepted on POST and PATCH done
        status, created = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={
                "title": "Relaxed provider subtask",
                "delegation_mode": "provider_agent",
                "orchestration_provider": "relaxed-prov",
                "assigned_agent": "agent-1",
            },
        )
        assert status == 201
        nid = created["node"]["id"]

        from tests.test_checklist_submission_gate import _valid_base_checklist

        status, done_res = _http_json(
            f"{base_url}/api/graph/nodes/{nid}",
            method="PATCH",
            body={"status": "done", "checklist": _valid_base_checklist()},
        )
        assert status == 200
        assert done_res["node"]["status"] == "done"


def test_historical_done_node_allows_unrelated_edits_without_actor(tmp_path: Path):
    db_path = tmp_path / "historical_done.db"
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
            status TEXT NOT NULL DEFAULT 'pending',
            assignee TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO nodes (id, project, title, status, version, created_at, updated_at)
        VALUES ('n_old_done', 'chronix', 'Historical done', 'done', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    store = TaskGraphStore(db_path)
    # Unrelated title/plan edit on already-done historical node succeeds
    updated = store.update_node(
        "n_old_done",
        title="Historical done (renamed)",
        plan="Clarified notes",
        reason="housekeeping",
    )
    assert updated["title"] == "Historical done (renamed)"
    assert updated["status"] == "done"


def test_mcp_update_task_loads_context_before_merging_delegation(tmp_path: Path, monkeypatch):
    task_file = tmp_path / "tasks.txt"
    task_file.write_text(
        f"# Demo\n## Backlog\n- [ ] {TaskParser.TASK_IDENTIFIER}\n",
        encoding="utf-8",
    )

    cfg = ChronixConfig(
        projects=[
            ProjectConfig(
                name="demo",
                sources=[LocalFileSourceConfig(file_path=str(task_file))],
            )
        ]
    )
    monkeypatch.setattr(_context, "config", cfg)
    monkeypatch.setattr(_context, "projects", [])
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: cfg))

    created = tools_write.add_task(
        duration="30m",
        title="Delegated task",
        source_token="demo",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-123",
        assigned_agent="agent-a",
    )
    assert created["ok"] is True, created
    tid = created["task_id"]

    # Simulate cold MCP session where _context.projects is empty
    monkeypatch.setattr(_context, "projects", [])

    # Updating only assigned_agent should preserve delegation_mode, provider, and orchestration_id
    upd = tools_write.update_task(
        task_id=tid,
        source_token="demo",
        assigned_agent="agent-b",
    )
    assert upd["ok"] is True, upd
    content = task_file.read_text(encoding="utf-8")
    assert "delegation_mode=provider_agent" in content
    assert "orchestration_provider=custom" in content
    assert "orchestration_id=orch-123" in content
    assert "assigned_agent=agent-b" in content


def test_cross_source_conflict_detection_includes_delegation_fields():
    from chronix.core.aggregation import ProjectContext, ProjectTodoList, TaskAggregator
    from chronix.core.models import Task

    t1 = Task(
        id="dup1",
        title="Shared task",
        estimated_duration=timedelta(minutes=30),
        source="google_docs",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-1",
        assigned_agent="agent-a",
    )
    t2 = Task(
        id="dup1",
        title="Shared task",
        estimated_duration=timedelta(minutes=30),
        source="local_files",
        delegation_mode="provider_agent",
        orchestration_provider="custom",
        orchestration_id="orch-1",
        assigned_agent="agent-b",
    )

    agg = TaskAggregator()
    agg.aggregate(
        [
            ProjectTodoList(
                project_name="p1",
                project_id="p1",
                source="google_docs",
                tasks=[t1],
            ),
            ProjectTodoList(
                project_name="p1",
                project_id="p1",
                source="local_files",
                tasks=[t2],
            ),
        ]
    )
    conflicts = agg.get_conflicts()
    assert len(conflicts) == 1
    assert conflicts[0].task_id == "dup1"
