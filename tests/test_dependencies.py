from datetime import timedelta
from io import StringIO

import pytest

from chronix.core.aggregation import ProjectTodoList, TaskAggregator
from chronix.core.dependencies import DependencyError, build_dependency_graph
from chronix.core.models import Task
from chronix.core.tracks import partition_by_track
from chronix.cli.commands import _context, deps_command
from chronix.cli.formatting import console
from chronix.mcp import tools_read


def make_task(title, ref, *, deps=None, project=None, completed=False, track="auto", duration=20):
    return Task(
        id=title.lower().replace(" ", "-"),
        title=title,
        project=project,
        estimated_duration=timedelta(minutes=duration),
        source="local_files",
        ref=ref,
        depends_on=deps or [],
        completed=completed,
        track=track,
    )


def test_dependencies_resolve_across_projects():
    prerequisite = make_task("Prepare API", "api", project="Platform")
    dependent = make_task("Build client", "client", deps=["api"], project="App")

    aggregator = TaskAggregator()
    aggregated = aggregator.aggregate([
        ProjectTodoList("Platform", [prerequisite], project_id="platform"),
        ProjectTodoList("App", [dependent], project_id="app"),
    ])

    task_pool = aggregator.get_task_pool(aggregated)
    graph = build_dependency_graph(task_pool)

    assert [(source, target) for source, target in graph.edges] == [("api", "client")]
    assert next(node for node in graph.nodes if node.task.ref == "client").blockers == ("api",)


def test_global_graph_reports_downstream_impact_and_blockers():
    tasks = [
        make_task("A", "a"),
        make_task("B", "b", deps=["a"]),
        make_task("C", "c", deps=["b"]),
        make_task("D", "d", deps=["b"]),
    ]

    graph = build_dependency_graph(tasks)
    by_ref = {node.task.ref: node for node in graph.nodes}

    assert by_ref["a"].downstream_count == 3
    assert by_ref["b"].downstream_count == 2
    assert by_ref["c"].status == "blocked"
    assert by_ref["c"].blockers == ("b",)


def test_completed_prerequisite_does_not_block_dependent():
    graph = build_dependency_graph([
        make_task("A", "a", completed=True),
        make_task("B", "b", deps=["a"]),
    ])

    dependent = next(node for node in graph.nodes if node.task.ref == "b")
    assert dependent.status == "ready"
    assert dependent.blockers == ()


def test_duplicate_dependency_refs_do_not_duplicate_graph_edges_or_blockers():
    prerequisite = make_task("Prerequisite", "api")
    dependent = make_task("Dependent", "client", deps=["api", "api"])

    graph = build_dependency_graph([prerequisite, dependent])
    node = next(node for node in graph.nodes if node.task.ref == "client")

    assert graph.edges == (("api", "client"),)
    assert node.blockers == ("api",)


def test_dependency_graph_includes_dependent_without_its_own_ref():
    prerequisite = make_task("Prerequisite", "api")
    dependent = make_task("Unreferenced dependent", None, deps=["api"])

    graph = build_dependency_graph([prerequisite, dependent])
    by_key = {node.key: node for node in graph.nodes}

    assert graph.edges == (("api", "id:unreferenced-dependent"),)
    assert by_key["api"].downstream_count == 1
    assert by_key["id:unreferenced-dependent"].blockers == ("api",)


def test_deps_command_hides_isolated_tasks_and_escapes_task_markup():
    prerequisite = make_task("API [bold]literal[/bold]", "api", project="Platform")
    dependent = make_task("Build client", "client", deps=["api"], project="App")
    isolated = make_task("Independent task", "solo", project="Other")
    projects = [
        ProjectTodoList("Platform", [prerequisite], project_id="platform"),
        ProjectTodoList("App", [dependent], project_id="app"),
        ProjectTodoList("Other", [isolated], project_id="other"),
    ]
    original_projects = _context.projects
    original_console_file = console.file
    output = StringIO()
    try:
        _context.projects = projects
        console.file = output
        assert deps_command([]) == 0
    finally:
        _context.projects = original_projects
        console.file = original_console_file

    rendered = output.getvalue()
    assert "Showing 2 dependency-connected tasks; 1 independent task hidden." in rendered
    assert "API [bold]literal[/bold]" in rendered
    assert "Independent task" not in rendered
    assert "Unlocks: client" in rendered
    assert "Blocked by: api" in rendered


def test_deps_command_can_filter_by_fallback_id_key():
    prerequisite = make_task("Prerequisite", "api", project="Platform")
    dependent = make_task("Unreferenced dependent", None, deps=["api"], project="App")
    projects = [
        ProjectTodoList("Platform", [prerequisite], project_id="platform"),
        ProjectTodoList("App", [dependent], project_id="app"),
    ]
    original_projects = _context.projects
    original_console_file = console.file
    output = StringIO()
    try:
        _context.projects = projects
        console.file = output
        assert deps_command(["id:unreferenced-dependent"]) == 0
    finally:
        _context.projects = original_projects
        console.file = original_console_file

    rendered = output.getvalue()
    assert "id:unreferenced-dependent" in rendered
    assert "Depends on: api" in rendered
    assert "No task found" not in rendered


def test_mcp_dependency_graph_returns_connected_nodes_and_counts_isolated(monkeypatch):
    prerequisite = make_task("Prerequisite", "api", project="Platform")
    dependent = make_task("Dependent", "client", deps=["api"], project="App")
    isolated = make_task("Independent", "solo", project="Other")
    projects = [
        ProjectTodoList("Platform", [prerequisite], project_id="platform"),
        ProjectTodoList("App", [dependent], project_id="app"),
        ProjectTodoList("Other", [isolated], project_id="other"),
    ]
    monkeypatch.setattr(_context, "projects", projects)
    monkeypatch.setattr(tools_read, "_ensure_context", lambda require_all=False: None)

    result = tools_read.dependency_graph()

    assert result["ok"] is True
    assert {node["ref"] for node in result["nodes"]} == {"api", "client"}
    assert result["summary"]["task_count"] == 3
    assert result["summary"]["connected_task_count"] == 2
    assert result["summary"]["isolated_task_count"] == 1
    assert result["summary"]["dependency_count"] == 1


def test_duplicate_refs_across_projects_are_rejected():
    aggregator = TaskAggregator()
    aggregated = aggregator.aggregate([
        ProjectTodoList("One", [make_task("A", "shared")], project_id="one"),
        ProjectTodoList("Two", [make_task("B", "shared")], project_id="two"),
    ])

    with pytest.raises(ValueError, match="Duplicate ref 'shared'"):
        aggregator.get_task_pool(aggregated)


def test_cycles_across_projects_are_rejected():
    with pytest.raises(DependencyError, match="Circular dependency"):
        build_dependency_graph([
            make_task("A", "a", deps=["b"], project="One"),
            make_task("B", "b", deps=["a"], project="Two"),
        ])


def test_dependency_chain_stays_together_and_respects_explicit_track():
    prerequisite = make_task("Prerequisite", "a", track="primary", duration=120)
    dependent = make_task("Dependent", "b", deps=["a"], track="auto", duration=15)

    primary, secondary = partition_by_track([dependent, prerequisite])

    assert [task.ref for task in primary] == ["b", "a"]
    assert secondary == []


def test_dependency_chain_rejects_conflicting_explicit_tracks():
    prerequisite = make_task("Prerequisite", "a", track="primary", duration=120)
    dependent = make_task("Dependent", "b", deps=["a"], track="secondary", duration=15)

    with pytest.raises(ValueError, match="conflicting explicit tracks"):
        partition_by_track([dependent, prerequisite])


def test_fan_in_rejects_conflicting_explicit_root_tracks():
    primary_root = make_task("Primary root", "a", track="primary", duration=120)
    secondary_root = make_task("Secondary root", "b", track="secondary", duration=15)
    dependent = make_task("Dependent", "c", deps=["a", "b"], track="auto", duration=15)

    with pytest.raises(ValueError, match="conflicting explicit tracks"):
        partition_by_track([dependent, secondary_root, primary_root])
