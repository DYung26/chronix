from datetime import timedelta

import pytest

from chronix.core.aggregation import ProjectTodoList, TaskAggregator
from chronix.core.dependencies import DependencyError, build_dependency_graph
from chronix.core.models import Task
from chronix.core.tracks import partition_by_track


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


def test_dependency_chain_stays_on_one_schedule_track():
    prerequisite = make_task("Prerequisite", "a", track="primary", duration=120)
    dependent = make_task("Dependent", "b", deps=["a"], track="secondary", duration=15)

    primary, secondary = partition_by_track([dependent, prerequisite])

    assert [task.ref for task in primary] == ["b", "a"]
    assert secondary == []


def test_fan_in_dependencies_stay_on_one_schedule_track():
    primary_root = make_task("Primary root", "a", track="primary", duration=120)
    secondary_root = make_task("Secondary root", "b", track="secondary", duration=15)
    dependent = make_task("Dependent", "c", deps=["a", "b"], track="secondary", duration=15)

    primary, secondary = partition_by_track([dependent, secondary_root, primary_root])

    assert {task.ref for task in primary} == {"a", "b", "c"}
    assert secondary == []
