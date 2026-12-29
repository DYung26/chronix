"""Tests for explicit 3-category project/task taxonomy across Chronix."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.api.web_service import WebAppService, serialize_rich_task
from chronix.cli.app import ChronixShell
from chronix.cli.commands import (
    _context,
    add_command,
    done_command,
    graph_command,
    project_command,
    projects_command,
    sync_command,
    tasks_command,
)
from chronix.config.settings import (
    CONFIG_PATH_ENV_VAR,
    ChronixConfig,
    GoogleDocsSourceConfig,
    LocalFileSourceConfig,
    ProjectConfig,
    TaxonomyConfig,
)
from chronix.core.aggregation import ProjectTodoList, TaskAggregator
from chronix.core.graph import GRAPH_DB_ENV_VAR, InvalidValueError, TaskGraphStore
from chronix.core.models import Task
from chronix.core.taxonomy import (
    CATEGORY_DIRECTORY,
    CATEGORY_NO_PROJECT,
    CATEGORY_NON_DIRECTORY,
    NO_PROJECT_FILE_ENV_VAR,
    NON_DIR_DIR_ENV_VAR,
    REGISTRY_PATH_ENV_VAR,
    classify_project,
    ensure_local_task_file,
    load_taxonomy,
    validate_task_category,
)
from chronix.mcp import tools_graph, tools_read, tools_write
from chronix.mcp.serializers import (
    serialize_aggregated_task,
    serialize_project_context,
    serialize_task,
)


def _write_sample_registry(path: Path) -> Path:
    path.write_text(
        """\
version: 2
google_docs:
  document_id: shared-doc-registry
project_workspaces:
  afridol:
    path: afridol
projects:
  chronix:
    layout: single_repo
  maestro:
    layout: single_repo
task_categories:
  directory:
    description: "Coding projects"
    requires_workspace: true
    requires_git: optional
    aisp_storage: "$AISP_PROJECTS_ROOT/<project>/.aisp/sessions/<task>/<session-id>/"
  non_directory:
    description: "Non-dir projects"
    requires_workspace: false
    requires_git: false
    aisp_storage: "$AISP_PROJECTS_ROOT/mes-projets/.aisp/non-dir/<project>/sessions/<task>/<session-id>/"
  no_project:
    description: "Unattached tasks"
    requires_workspace: false
    requires_git: false
    aisp_storage: "$AISP_PROJECTS_ROOT/mes-projets/.aisp/no-project/sessions/<task>/<session-id>/"
non_dir_projects:
  os:
    category: non_directory
    label: "OS"
    description: "Host administration"
  workflow:
    category: non_directory
    label: "Workflow"
    google_docs_tab: workflow
    root_tab_id: t.1oiv8myvqpiy
    description: "Cross-tool practices"
  mte:
    category: non_directory
    label: "MTE"
    description: "MTE tasks"
  agentic-ai:
    category: non_directory
    label: "Agentic AI"
    google_docs_tab: "agentic ai"
    root_tab_id: t.g2nq8oriz6s9
    description: "Agentic AI research"
no_project:
  category: no_project
  sentinel: no_project
  aliases: ["_no_project", "none", ""]
  chronix_source: local_file
  aisp_storage: "$AISP_PROJECTS_ROOT/mes-projets/.aisp/no-project/sessions/<task>/<session-id>/"
aisp_storage:
  projects_root: ~/Projects
""",
        encoding="utf-8",
    )
    return path


@contextmanager
def _test_server(web_service: WebAppService, store: TaskGraphStore):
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
# 1. Taxonomy loading & classification
# ---------------------------------------------------------------------------


def test_taxonomy_loads_registry_and_classifies_all_three_categories(tmp_path: Path):
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    taxonomy = load_taxonomy(reg_path)

    assert taxonomy.loaded_from_file is True
    assert set(taxonomy.task_categories.keys()) == {
        CATEGORY_DIRECTORY,
        CATEGORY_NON_DIRECTORY,
        CATEGORY_NO_PROJECT,
    }
    assert set(taxonomy.non_dir_projects.keys()) == {"os", "workflow", "mte", "agentic-ai"}
    assert taxonomy.no_project.sentinel == "no_project"
    assert set(taxonomy.no_project.aliases) == {"_no_project", "none", ""}
    assert "chronix" in taxonomy.projects
    assert "afridol" in taxonomy.project_workspaces
    assert taxonomy.aisp_storage["projects_root"] == "~/Projects"

    # Directory projects (single-repo, multi-repo workspace, unknown coding project)
    assert taxonomy.classify("chronix") == CATEGORY_DIRECTORY
    assert taxonomy.classify("afridol") == CATEGORY_DIRECTORY
    assert taxonomy.classify("brand-new-repo") == CATEGORY_DIRECTORY

    # Non-directory projects (canonical names, labels, Google Docs tab aliases)
    for token in ("os", "OS", "workflow", "Workflow", "mte", "MTE", "agentic-ai", "Agentic AI", "agentic ai"):
        assert taxonomy.classify(token) == CATEGORY_NON_DIRECTORY

    # No-project sentinel and aliases
    for token in (None, "", "   ", "no_project", "_no_project", "none", "NONE"):
        assert taxonomy.is_no_project(token) is True
        assert taxonomy.classify(token) == CATEGORY_NO_PROJECT
        assert taxonomy.canonicalize_project(token) == "no_project"

    # Explicit override + validation
    assert taxonomy.classify("custom-topic", explicit_category="non_directory") == CATEGORY_NON_DIRECTORY
    with pytest.raises(ValueError, match="Invalid task_category"):
        validate_task_category("unknown_cat")


def test_taxonomy_clean_fallback_when_registry_absent(tmp_path: Path):
    missing_path = tmp_path / "does-not-exist.yaml"
    taxonomy = load_taxonomy(missing_path)

    assert taxonomy.loaded_from_file is False
    assert set(taxonomy.non_dir_projects.keys()) == {"os", "workflow", "mte", "agentic-ai"}
    assert taxonomy.classify("chronix") == CATEGORY_DIRECTORY
    assert taxonomy.classify("os") == CATEGORY_NON_DIRECTORY
    assert taxonomy.classify("workflow") == CATEGORY_NON_DIRECTORY
    assert taxonomy.classify("mte") == CATEGORY_NON_DIRECTORY
    assert taxonomy.classify("agentic-ai") == CATEGORY_NON_DIRECTORY
    assert taxonomy.classify(None) == CATEGORY_NO_PROJECT
    assert taxonomy.classify("") == CATEGORY_NO_PROJECT
    assert taxonomy.classify("none") == CATEGORY_NO_PROJECT
    assert taxonomy.classify("_no_project") == CATEGORY_NO_PROJECT
    assert taxonomy.classify("no_project") == CATEGORY_NO_PROJECT


# ---------------------------------------------------------------------------
# 2. End-to-end tasks for directory, non_directory, and no_project
# ---------------------------------------------------------------------------


def _build_isolated_config(tmp_path: Path, monkeypatch) -> tuple[ChronixConfig, Path, Path, Path]:
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    dir_file = ensure_local_task_file(tmp_path / "chronix.md", "chronix")
    non_dir_root = tmp_path / "non_dir"
    no_proj_file = tmp_path / "no_project.md"
    cfg_path = tmp_path / "config.toml"

    cfg = ChronixConfig(
        projects=[
            ProjectConfig(
                name="chronix",
                priority=1,
                sources=[LocalFileSourceConfig(file_path=str(dir_file))],
            )
        ],
        taxonomy=TaxonomyConfig(
            registry_path=str(reg_path),
            non_dir_dir=str(non_dir_root),
            no_project_file=str(no_proj_file),
            enable_no_project=True,
        ),
    )
    cfg.to_toml(cfg_path)

    monkeypatch.setenv(CONFIG_PATH_ENV_VAR, str(cfg_path))
    monkeypatch.setenv(REGISTRY_PATH_ENV_VAR, str(reg_path))
    monkeypatch.setenv(NON_DIR_DIR_ENV_VAR, str(non_dir_root))
    monkeypatch.setenv(NO_PROJECT_FILE_ENV_VAR, str(no_proj_file))
    monkeypatch.setattr(_context, "config", cfg)
    monkeypatch.setattr(_context, "projects", [])
    monkeypatch.setattr(_context, "ad_hoc_meetings", [])
    monkeypatch.setattr(_context, "last_sync", None)
    return cfg, cfg_path, non_dir_root, no_proj_file


def test_mcp_create_list_schedule_and_complete_all_three_categories(tmp_path: Path, monkeypatch):
    cfg, _, non_dir_root, no_proj_file = _build_isolated_config(tmp_path, monkeypatch)

    # 1. Directory project task
    res_dir = tools_write.add_task(
        duration="1h",
        title="Ship taxonomy module",
        source_token="chronix",
    )
    assert res_dir["ok"] is True, res_dir
    assert res_dir["project_name"] == "chronix"
    assert res_dir["task_category"] == CATEGORY_DIRECTORY

    # 2. Non-directory project tasks (os, workflow, mte) via local-file fallback
    res_os = tools_write.add_task(
        duration="30m",
        title="Upgrade Arch kernel",
        source_token="os",
    )
    assert res_os["ok"] is True, res_os
    assert res_os["project_name"] == "os"
    assert res_os["task_category"] == CATEGORY_NON_DIRECTORY
    assert cfg.non_dir_file_path("os").is_file()

    res_workflow = tools_write.add_task(
        duration="45m",
        title="Refine morning review routine",
        source_token="workflow",
    )
    assert res_workflow["ok"] is True, res_workflow
    assert res_workflow["project_name"] == "workflow"
    assert res_workflow["task_category"] == CATEGORY_NON_DIRECTORY
    assert cfg.non_dir_file_path("workflow").is_file()

    res_mte = tools_write.add_task(
        duration="30m",
        title="Prepare MTE lecture notes",
        source_token="mte",
    )
    assert res_mte["ok"] is True, res_mte
    assert res_mte["project_name"] == "mte"
    assert res_mte["task_category"] == CATEGORY_NON_DIRECTORY
    assert cfg.non_dir_file_path("mte").is_file()

    # 3. No-project tasks via omitted source_token and aliases ("no_project", "none", "")
    res_np_omit = tools_write.add_task(
        duration="20m",
        title="Renew passport",
    )
    assert res_np_omit["ok"] is True, res_np_omit
    assert res_np_omit["project_name"] == "no_project"
    assert res_np_omit["task_category"] == CATEGORY_NO_PROJECT
    assert no_proj_file.is_file()

    res_np_none = tools_write.add_task(
        duration="15m",
        title="Buy groceries",
        source_token="none",
    )
    assert res_np_none["ok"] is True, res_np_none
    assert res_np_none["project_name"] == "no_project"
    assert res_np_none["task_category"] == CATEGORY_NO_PROJECT

    res_np_empty = tools_write.add_task(
        duration="15m",
        title="Call dentist",
        source_token="",
    )
    assert res_np_empty["ok"] is True, res_np_empty
    assert res_np_empty["project_name"] == "no_project"
    assert res_np_empty["task_category"] == CATEGORY_NO_PROJECT

    # Cold sync picks up directory, non_directory fallbacks, and no_project together
    monkeypatch.setattr(_context, "projects", [])
    sync_res = tools_read.sync()
    assert sync_res["ok"] is True, sync_res
    assert sync_res["total_tasks"] == 7

    # Projects listing exposes task_category for all active sources
    proj_list = tools_read.projects()
    assert proj_list["ok"] is True
    by_name = {p["name"]: p for p in proj_list["projects"]}
    assert by_name["chronix"]["task_category"] == CATEGORY_DIRECTORY
    assert by_name["os"]["task_category"] == CATEGORY_NON_DIRECTORY
    assert by_name["workflow"]["task_category"] == CATEGORY_NON_DIRECTORY
    assert by_name["mte"]["task_category"] == CATEGORY_NON_DIRECTORY
    assert by_name["no_project"]["task_category"] == CATEGORY_NO_PROJECT

    # Listing by project works for no_project aliases and non_dir projects
    np_view = tools_read.project("none")
    assert np_view["ok"] is True
    assert np_view["project"]["task_category"] == CATEGORY_NO_PROJECT
    assert np_view["total_tasks"] == 3
    assert all(t["task_category"] == CATEGORY_NO_PROJECT for t in np_view["tasks"])

    os_view = tools_read.project("os")
    assert os_view["ok"] is True
    assert os_view["project"]["task_category"] == CATEGORY_NON_DIRECTORY
    assert [t["title"] for t in os_view["tasks"]] == ["Upgrade Arch kernel"]

    # Scheduling includes tasks across all 3 categories
    sched = tools_read.schedule(days=3)
    assert sched["ok"] is True
    scheduled_tasks = [
        seg["task"]
        for day in sched["days"]
        for seg in day["segments"]
        if seg["type"] == "task"
    ]
    scheduled_ids = {t["id"] for t in scheduled_tasks}
    assert {
        res_dir["task_id"],
        res_os["task_id"],
        res_workflow["task_id"],
        res_mte["task_id"],
        res_np_omit["task_id"],
        res_np_none["task_id"],
        res_np_empty["task_id"],
    }.issubset(scheduled_ids)
    categories_scheduled = {t["task_category"] for t in scheduled_tasks}
    assert categories_scheduled == {
        CATEGORY_DIRECTORY,
        CATEGORY_NON_DIRECTORY,
        CATEGORY_NO_PROJECT,
    }

    # Explain exposes task_category
    explained = tools_read.explain(res_np_omit["task_id"])
    assert explained["ok"] is True
    assert explained["task"]["task_category"] == CATEGORY_NO_PROJECT

    # Complete a no_project task and a non_directory task
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(tmp_path / "graph_empty.db"))
    done_np = tools_write.mark_done(res_np_omit["task_id"])
    assert done_np["ok"] is True, done_np
    assert done_np["task_category"] == CATEGORY_NO_PROJECT

    done_os = tools_write.mark_done(res_os["task_id"], source_token="os")
    assert done_os["ok"] is True, done_os
    assert done_os["task_category"] == CATEGORY_NON_DIRECTORY

    np_completed = tools_read.project("no_project", status="complete")
    assert np_completed["ok"] is True
    assert [t["id"] for t in np_completed["tasks"]] == [res_np_omit["task_id"]]


def test_configured_google_doc_tab_for_non_dir_project_is_preferred(tmp_path: Path):
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    cfg = ChronixConfig(
        projects=[
            ProjectConfig(
                name="workflow",
                sources=[
                    GoogleDocsSourceConfig(
                        document_id="shared-doc-1",
                        root_tab_id="t.1oiv8myvqpiy",
                        project_tab="workflow",
                    )
                ],
            )
        ],
        taxonomy=TaxonomyConfig(
            registry_path=str(reg_path),
            non_dir_dir=str(tmp_path / "non_dir"),
            no_project_file=str(tmp_path / "no_project.md"),
        ),
    )

    resolved = cfg.resolve_source("workflow")
    assert resolved is not None
    assert resolved.type == "google_docs"
    assert resolved.source_id == "shared-doc-1"
    assert resolved.root_tab_id == "t.1oiv8myvqpiy"
    assert resolved.task_category == CATEGORY_NON_DIRECTORY

    # Unconfigured non-dir project still falls back to local markdown file
    os_source = cfg.resolve_source("os")
    assert os_source is not None
    assert os_source.type == "local_files"
    assert os_source.project_name == "os"
    assert os_source.task_category == CATEGORY_NON_DIRECTORY
    assert Path(os_source.source_id) == cfg.non_dir_file_path("os").resolve()


def test_cli_add_list_filter_and_done_for_non_dir_and_no_project(tmp_path: Path, monkeypatch, capsys):
    _build_isolated_config(tmp_path, monkeypatch)
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(tmp_path / "cli_graph.db"))

    # Add unattached no_project task by omitting --source
    assert add_command(["25m", "Book", "flight"]) == 0
    out_np = capsys.readouterr().out
    assert "category=no_project" in out_np

    # Add non_directory task for mte
    assert add_command(["40m", "Grade", "MTE", "lab", "--source", "mte"]) == 0
    out_mte = capsys.readouterr().out
    assert "category=non_directory" in out_mte

    # Add directory task for chronix
    assert add_command(["1h", "Update", "scheduler", "--project", "chronix"]) == 0
    out_dir = capsys.readouterr().out
    assert "category=directory" in out_dir

    # Sync all and inspect via CLI commands
    assert sync_command([]) == 0
    capsys.readouterr()

    assert projects_command([]) == 0
    out_projects = capsys.readouterr().out
    assert "no_project" in out_projects
    assert "non_directory" in out_projects
    assert "directory" in out_projects

    assert project_command(["no_project"]) == 0
    out_proj = capsys.readouterr().out
    assert "Book flight" in out_proj

    assert tasks_command(["--category", "non_directory"]) == 0
    out_tasks_nd = capsys.readouterr().out
    assert "Grade MTE lab" in out_tasks_nd
    assert "Book flight" not in out_tasks_nd

    assert tasks_command(["--project", "none"]) == 0
    out_tasks_np = capsys.readouterr().out
    assert "Book flight" in out_tasks_np
    assert "Grade MTE lab" not in out_tasks_np

    # Complete no_project task via one-shot ChronixShell using alias --source none
    np_tasks = tools_read.project("no_project")["tasks"]
    np_id = np_tasks[0]["id"]
    shell = ChronixShell()
    assert shell.execute_one_shot("done", [np_id, "--source", "none"]) == 0
    capsys.readouterr()

    assert tools_read.project("no_project", status="complete")["total_matching"] == 1


def test_serializers_expose_task_category(tmp_path: Path, monkeypatch):
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    monkeypatch.setenv(REGISTRY_PATH_ENV_VAR, str(reg_path))

    todo_dir = ProjectTodoList(
        project_name="chronix",
        project_id="chronix",
        tasks=[Task(id="t1", title="Code", estimated_duration=timedelta(hours=1), source="local_files")],
    )
    todo_nd = ProjectTodoList(
        project_name="os",
        project_id="os",
        tasks=[Task(id="t2", title="Patch OS", estimated_duration=timedelta(minutes=30), source="local_files")],
    )
    todo_np = ProjectTodoList(
        project_name="no_project",
        project_id="no_project",
        tasks=[Task(id="t3", title="Errand", estimated_duration=timedelta(minutes=15), source="local_files")],
    )

    agg = TaskAggregator().aggregate([todo_dir, todo_nd, todo_np])
    serialized = {a.task.id: serialize_aggregated_task(a) for a in agg}

    assert serialized["t1"]["task_category"] == CATEGORY_DIRECTORY
    assert serialized["t2"]["task_category"] == CATEGORY_NON_DIRECTORY
    assert serialized["t3"]["task_category"] == CATEGORY_NO_PROJECT

    assert serialize_project_context(todo_nd.project_context)["task_category"] == CATEGORY_NON_DIRECTORY
    assert serialize_project_context(todo_np.project_context)["task_category"] == CATEGORY_NO_PROJECT

    # Direct serialize_task & serialize_rich_task auto-classify when task_category is unset
    bare = Task(id="t4", title="Solo", project="workflow", estimated_duration=timedelta(minutes=20), source="local_files")
    assert serialize_task(bare)["task_category"] == CATEGORY_NON_DIRECTORY
    assert serialize_rich_task(bare)["task_category"] == CATEGORY_NON_DIRECTORY


# ---------------------------------------------------------------------------
# 3. Task Graph nodes, CLI, MCP, migration, and HTTP API
# ---------------------------------------------------------------------------


def test_task_graph_categories_auto_resolution_inheritance_updates_and_filters(tmp_path: Path):
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    store = TaskGraphStore(tmp_path / "graph.db", registry_path=reg_path)

    dir_root = store.create_node("Build Chronix feature", project="chronix")
    dir_child = store.create_node("Write tests", parent_id=dir_root["id"])
    nd_os = store.create_node("Configure Wayland", project="os")
    nd_wf = store.create_node("Audit weekly review", project="workflow")
    nd_mte = store.create_node("Draft MTE slides", project="mte")
    nd_ai = store.create_node("Explore multi-agent routing", project="Agentic AI")
    np_omit = store.create_node("File taxes")
    np_alias = store.create_node("Book hotel", project="none")
    explicit_override = store.create_node(
        "Custom non-dir initiative",
        project="custom-ops",
        task_category="non_directory",
    )

    assert dir_root["task_category"] == CATEGORY_DIRECTORY
    assert dir_child["task_category"] == CATEGORY_DIRECTORY
    assert nd_os["task_category"] == CATEGORY_NON_DIRECTORY
    assert nd_wf["task_category"] == CATEGORY_NON_DIRECTORY
    assert nd_mte["task_category"] == CATEGORY_NON_DIRECTORY
    assert nd_ai["task_category"] == CATEGORY_NON_DIRECTORY
    assert np_omit["task_category"] == CATEGORY_NO_PROJECT
    assert np_omit["project"] == ""
    assert np_alias["task_category"] == CATEGORY_NO_PROJECT
    assert np_alias["project"] == "no_project"
    assert explicit_override["task_category"] == CATEGORY_NON_DIRECTORY

    # Invalid task_category rejected
    with pytest.raises(InvalidValueError):
        store.create_node("Bad cat", task_category="invalid")

    # Filtering by task_category and no_project alias
    graph_nd = store.get_graph(task_category="non_directory")
    assert {n["id"] for n in graph_nd["nodes"]} == {
        nd_os["id"],
        nd_wf["id"],
        nd_mte["id"],
        nd_ai["id"],
        explicit_override["id"],
    }

    graph_np = store.get_graph(project="no_project")
    assert {n["id"] for n in graph_np["nodes"]} == {np_omit["id"], np_alias["id"]}

    full_graph = store.get_graph()
    assert full_graph["summary"]["by_category"] == {
        "directory": 2,
        "non_directory": 5,
        "no_project": 2,
    }

    ready_np = store.get_ready_nodes(task_category="no_project")
    assert {n["id"] for n in ready_np} == {np_omit["id"], np_alias["id"]}

    # Updating project re-classifies task_category and logs revision diff
    moved = store.update_node(np_omit["id"], project="os", reason="moved under OS")
    assert moved["project"] == "os"
    assert moved["task_category"] == CATEGORY_NON_DIRECTORY
    history = store.get_history(np_omit["id"])
    assert history[-1]["changes"]["task_category"] == {
        "from": CATEGORY_NO_PROJECT,
        "to": CATEGORY_NON_DIRECTORY,
    }

    # Tree rendering shows category badges for non_directory and no_project
    tree_nd = store.render_tree_text(task_category="non_directory")
    assert "[non_directory]" in tree_nd
    tree_np = store.render_tree_text(task_category="no_project")
    assert "[no_project]" in tree_np


def test_task_graph_migrates_legacy_db_without_task_category_column(tmp_path: Path):
    reg_path = _write_sample_registry(tmp_path / "registry.yaml")
    db_path = tmp_path / "legacy.db"
    now = datetime.now(timezone.utc).isoformat()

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
            pr_url TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.executemany(
        "INSERT INTO nodes (id, project, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        [
            ("n_dir", "chronix", "Dir task", now, now),
            ("n_nd", "workflow", "Workflow task", now, now),
            ("n_np", "", "Unattached task", now, now),
        ],
    )
    conn.commit()
    conn.close()

    store = TaskGraphStore(db_path, registry_path=reg_path)
    assert store.get_node("n_dir")["task_category"] == CATEGORY_DIRECTORY
    assert store.get_node("n_nd")["task_category"] == CATEGORY_NON_DIRECTORY
    assert store.get_node("n_np")["task_category"] == CATEGORY_NO_PROJECT


def test_cli_mcp_and_http_api_expose_task_category(tmp_path: Path, monkeypatch, capsys):
    _build_isolated_config(tmp_path, monkeypatch)
    db_file = tmp_path / "graph_all.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_file))

    # CLI graph commands
    assert graph_command(["add", "OS backup", "--project", "os"]) == 0
    out_add = capsys.readouterr().out
    assert "category=non_directory" in out_add

    assert graph_command(["add", "Standalone chore"]) == 0
    out_np = capsys.readouterr().out
    assert "category=no_project" in out_np

    assert graph_command(["show", "--category", "non_directory"]) == 0
    out_show = capsys.readouterr().out
    assert "OS backup" in out_show
    assert "Standalone chore" not in out_show

    assert graph_command(["ready", "--category", "no_project"]) == 0
    out_ready = capsys.readouterr().out
    assert "Standalone chore" in out_ready
    assert "OS backup" not in out_ready

    # MCP graph tools
    m_dir = tools_graph.graph_add_node("Chronix API", project="chronix")
    assert m_dir["ok"] is True
    assert m_dir["node"]["task_category"] == CATEGORY_DIRECTORY

    m_upd = tools_graph.graph_update_node(m_dir["node"]["id"], task_category="non_directory", reason="reclassified")
    assert m_upd["ok"] is True
    assert m_upd["node"]["task_category"] == CATEGORY_NON_DIRECTORY

    m_show = tools_graph.graph_show(task_category="non_directory")
    assert m_show["ok"] is True
    assert {n["title"] for n in m_show["nodes"]} == {"OS backup", "Chronix API"}

    m_ready = tools_graph.graph_ready(task_category="no_project")
    assert m_ready["ok"] is True
    assert m_ready["count"] == 1

    # HTTP API graph + tasks endpoints
    tools_write.add_task("30m", "HTTP no-project task")
    tools_write.add_task("30m", "HTTP OS task", source_token="os")
    tools_write.add_task("30m", "HTTP Chronix task", source_token="chronix")

    store = TaskGraphStore(db_file)
    web_service = WebAppService(modified_store_path=tmp_path / "modified.json")
    with _test_server(web_service, store) as base_url:
        status_post, created = _http_json(
            f"{base_url}/api/graph/nodes",
            method="POST",
            body={"title": "API MTE node", "project": "mte"},
        )
        assert status_post == 201
        assert created["node"]["task_category"] == CATEGORY_NON_DIRECTORY

        status_get, g_nd = _http_json(f"{base_url}/api/graph?task_category=non_directory")
        assert status_get == 200
        assert any(n["title"] == "API MTE node" for n in g_nd["nodes"])

        status_patch, patched = _http_json(
            f"{base_url}/api/graph/nodes/{created['node']['id']}",
            method="PATCH",
            body={"task_category": "no_project", "reason": "detaching"},
        )
        assert status_patch == 200
        assert patched["node"]["task_category"] == CATEGORY_NO_PROJECT

        status_tasks, tasks_np = _http_json(f"{base_url}/api/v1/tasks?task_category=no_project")
        assert status_tasks == 200
        assert [t["title"] for t in tasks_np["tasks"]] == ["HTTP no-project task"]
        assert tasks_np["tasks"][0]["task_category"] == CATEGORY_NO_PROJECT
