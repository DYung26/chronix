"""Tests for Backlog task timestamp serialization and sort options."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from chronix.api.web_service import (
    WebAppService,
    _collect_graph_updated_timestamps,
    _sort_serialized_tasks,
    serialize_rich_task,
)
from chronix.core.graph import TaskGraphStore
from chronix.core.models import Task, WorkSession


def _make_task(
    task_id: str,
    title: str,
    *,
    created: datetime | None = None,
    active_since: datetime | None = None,
    sessions: list[WorkSession] | None = None,
    priority: int | None = None,
    deadline_external: datetime | None = None,
) -> Task:
    return Task(
        id=task_id,
        title=title,
        project="demo",
        estimated_duration=timedelta(minutes=30),
        source="local_files",
        created=created,
        active_since=active_since,
        sessions=sessions or [],
        priority=priority,
        deadline_external=deadline_external,
    )


def test_serialize_rich_task_includes_created_at_and_updated_at() -> None:
    t1 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
    t4 = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)

    task = _make_task(
        "t-1",
        "Task with session and graph update",
        created=t1,
        sessions=[WorkSession(start=t1, end=t2)],
        active_since=t3,
    )

    payload_no_graph = serialize_rich_task(task, now=t4)
    assert payload_no_graph["created"] == t1.isoformat()
    assert payload_no_graph["created_at"] == t1.isoformat()
    assert payload_no_graph["updated_at"] == t3.isoformat()

    payload_with_graph = serialize_rich_task(task, now=t4, graph_updated_at=t4)
    assert payload_with_graph["updated_at"] == t4.isoformat()


def test_sort_serialized_tasks_all_modes() -> None:
    d1 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    d2 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    d3 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
    due_soon = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    due_later = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    tasks = [
        serialize_rich_task(
            _make_task("t-old", "zeta old", created=d1, priority=3, deadline_external=due_later),
            queue_position=3,
            graph_updated_at=d3,  # recently modified!
        ),
        serialize_rich_task(
            _make_task("t-new", "Alpha new", created=d3, priority=2, deadline_external=due_soon),
            queue_position=1,
        ),
        serialize_rich_task(
            _make_task("t-mid", "beta mid", created=d2, priority=1),
            queue_position=2,
        ),
        serialize_rich_task(
            _make_task("t-undated", "gamma undated"),
            queue_position=4,
        ),
    ]

    # Latest Modified: t-old (updated d3) and t-new (created/updated d3) first, undated last
    by_updated = _sort_serialized_tasks(tasks, "updated_desc")
    assert [t["id"] for t in by_updated[:2]] == ["t-new", "t-old"]
    assert by_updated[-1]["id"] == "t-undated"

    # Latest Added: t-new (d3), t-mid (d2), t-old (d1), t-undated last
    by_created = _sort_serialized_tasks(tasks, "created_desc")
    assert [t["id"] for t in by_created] == ["t-new", "t-mid", "t-old", "t-undated"]

    # Priority: P1 -> P2 -> P3 -> unranked
    by_priority = _sort_serialized_tasks(tasks, "priority")
    assert [t["id"] for t in by_priority] == ["t-mid", "t-new", "t-old", "t-undated"]

    # Due Date: soonest first, undated last
    by_due = _sort_serialized_tasks(tasks, "due_date")
    assert [t["id"] for t in by_due[:2]] == ["t-new", "t-old"]
    assert set(t["id"] for t in by_due[2:]) == {"t-mid", "t-undated"}

    # Title A -> Z (case-insensitive)
    by_title = _sort_serialized_tasks(tasks, "title_asc")
    assert [t["id"] for t in by_title] == ["t-new", "t-mid", "t-undated", "t-old"]

    # Queue preserves input order
    by_queue = _sort_serialized_tasks(tasks, "queue")
    assert [t["id"] for t in by_queue] == [t["id"] for t in tasks]


def test_list_tasks_rejects_invalid_sort() -> None:
    svc = WebAppService()
    res = svc.list_tasks(sort="not_a_real_sort")
    assert res["ok"] is False
    assert res["error"] == "validation_error"


def test_graph_store_node_updated_at_propagates_to_updated_desc(tmp_path: Path) -> None:
    store = TaskGraphStore(db_path=tmp_path / "graph.db")
    node = store.create_node(
        title="Subtask for t-old",
        project="demo",
        root_task_id="t-old",
        actor="human",
        reason="test",
    )
    assert node["updated_at"]

    # Collect updated_at directly via production helper using real TaskGraphStore.get_graph()
    graph_updated_map = _collect_graph_updated_timestamps(store)
    assert "t-old" in graph_updated_map
    node_dt = graph_updated_map["t-old"]

    d_old = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    d_mid = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)

    old_task = serialize_rich_task(
        _make_task("t-old", "Old task with fresh subtask", created=d_old),
        graph_updated_at=node_dt,
    )
    mid_task = serialize_rich_task(
        _make_task("t-mid", "Mid task without subtask", created=d_mid),
    )

    ordered = _sort_serialized_tasks([mid_task, old_task], "updated_desc")
    assert ordered[0]["id"] == "t-old"


def test_recorded_task_edit_persists_and_updates_updated_at(tmp_path: Path) -> None:
    store_file = tmp_path / "task_modified_at.json"
    svc = WebAppService(modified_store_path=store_file)

    d_old = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    d_mid = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    d_edit = datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc)

    svc._record_task_modified("t-old", when=d_edit)
    assert store_file.exists()

    # Reload from disk into a fresh service instance
    svc_reloaded = WebAppService(modified_store_path=store_file)
    recorded = svc_reloaded._get_recorded_updated_at("t-old")
    assert recorded == d_edit

    old_task = serialize_rich_task(
        _make_task("t-old", "Edited old task", created=d_old),
        recorded_updated_at=recorded,
    )
    mid_task = serialize_rich_task(
        _make_task("t-mid", "Unedited newer task", created=d_mid),
    )

    assert old_task["updated_at"] == d_edit.isoformat()
    ordered = _sort_serialized_tasks([mid_task, old_task], "updated_desc")
    assert ordered[0]["id"] == "t-old"

