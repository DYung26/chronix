"""MCP tools for Chronix's Progressive Subtask Graph & Task Evolution engine.

Allows AI agents to progressively decompose tasks into subtasks and
sub-subtasks, declare dependency / discovery edges, update plans with
evolution reasons, inspect revision timelines, and query unblocked ready work.
"""

from __future__ import annotations

from typing import Any, Optional

from chronix.core.graph import (
    CycleError,
    GraphError,
    InvalidValueError,
    NodeNotFoundError,
    TaskGraphStore,
)
from chronix.mcp.errors import command_error, not_found_error, validation_error


def _configured_providers():
    try:
        from chronix.config import ChronixConfig
        return ChronixConfig.load_or_default().get_orchestration_providers()
    except Exception:
        return None


def graph_add_node(
    title: str,
    project: str = "",
    parent_id: Optional[str] = None,
    discovered_from: Optional[str] = None,
    depends_on: Optional[list[str]] = None,
    root_task_id: Optional[str] = None,
    plan: str = "",
    status: str = "pending",
    assignee: Optional[str] = None,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    pr_url: Optional[str] = None,
    provider_id: Optional[str] = None,
    provider_session_id: Optional[str] = None,
    conversation_url: Optional[str] = None,
    identity_discovery_method: Optional[str] = None,
    identity_match_score: Optional[float] = None,
    identity_verified_at: Optional[str] = None,
    actor: str = "agent",
    reason: str = "created",
) -> dict[str, Any]:
    """Create a node in the progressive subtask graph and record its v1 revision.

    Supports recursive nesting via `parent_id`, mid-flight discovery tracking
    via `discovered_from`, DAG prerequisites via `depends_on`, and structured
    delegation metadata (`delegation_mode`, `orchestration_provider`,
    `orchestration_id`, `assigned_agent`). Subtasks do not require actor/delegation
    at creation time unless created directly with `status="done"`.
    """
    store = TaskGraphStore(providers=_configured_providers())
    try:
        node = store.create_node(
            title,
            project=project,
            parent_id=parent_id,
            discovered_from=discovered_from,
            depends_on=depends_on,
            root_task_id=root_task_id,
            plan=plan,
            status=status,
            assignee=assignee,
            delegation_mode=delegation_mode,
            orchestration_provider=orchestration_provider,
            orchestration_id=orchestration_id,
            assigned_agent=assigned_agent,
            pr_url=pr_url,
            provider_id=provider_id,
            provider_session_id=provider_session_id,
            conversation_url=conversation_url,
            identity_discovery_method=identity_discovery_method,
            identity_match_score=identity_match_score,
            identity_verified_at=identity_verified_at,
            actor=actor,
            reason=reason,
        )
        return {"ok": True, "node": node}
    except NodeNotFoundError as e:
        return not_found_error("node", str(e))
    except CycleError as e:
        return validation_error(str(e), field="depends_on")
    except InvalidValueError as e:
        return validation_error(str(e))
    except GraphError as e:
        return command_error(str(e))


def graph_update_node(
    node_id: str,
    title: Optional[str] = None,
    status: Optional[str] = None,
    plan: Optional[str] = None,
    parent_id: Optional[str] = None,
    assignee: Optional[str] = None,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    pr_url: Optional[str] = None,
    provider_id: Optional[str] = None,
    provider_session_id: Optional[str] = None,
    conversation_url: Optional[str] = None,
    identity_discovery_method: Optional[str] = None,
    identity_match_score: Optional[float] = None,
    identity_verified_at: Optional[str] = None,
    project: Optional[str] = None,
    root_task_id: Optional[str] = None,
    reason: str = "",
    actor: str = "agent",
) -> dict[str, Any]:
    """Update a graph node, bumping its version and appending a revision diff.

    Only fields passed as non-None are modified. Provide `reason` to document
    why the plan, status, or structure evolved. Transitioning a subtask to
    `status="done"` strictly requires actor/delegation metadata (`delegation_mode`
    or `assignee`) to be recorded.
    """
    store = TaskGraphStore(providers=_configured_providers())
    kwargs: dict[str, Any] = {"reason": reason, "actor": actor}
    if title is not None:
        kwargs["title"] = title
    if status is not None:
        kwargs["status"] = status
    if plan is not None:
        kwargs["plan"] = plan
    if parent_id is not None:
        kwargs["parent_id"] = None if parent_id == "" else parent_id
    if assignee is not None:
        kwargs["assignee"] = None if assignee == "" else assignee
    if delegation_mode is not None:
        kwargs["delegation_mode"] = None if delegation_mode == "" else delegation_mode
    if orchestration_provider is not None:
        kwargs["orchestration_provider"] = None if orchestration_provider == "" else orchestration_provider
    if orchestration_id is not None:
        kwargs["orchestration_id"] = None if orchestration_id == "" else orchestration_id
    if assigned_agent is not None:
        kwargs["assigned_agent"] = None if assigned_agent == "" else assigned_agent
    if pr_url is not None:
        kwargs["pr_url"] = None if pr_url in ("", "-") else pr_url
    for field, value in (
        ("provider_id", provider_id),
        ("provider_session_id", provider_session_id),
        ("conversation_url", conversation_url),
        ("identity_discovery_method", identity_discovery_method),
        ("identity_verified_at", identity_verified_at),
    ):
        if value is not None:
            kwargs[field] = value or None
    if identity_match_score is not None:
        kwargs["identity_match_score"] = identity_match_score
    if project is not None:
        kwargs["project"] = project
    if root_task_id is not None:
        kwargs["root_task_id"] = None if root_task_id == "" else root_task_id

    try:
        node = store.update_node(node_id, **kwargs)
        return {"ok": True, "node": node}
    except NodeNotFoundError:
        return not_found_error("node", node_id)
    except CycleError as e:
        return validation_error(str(e), field="parent_id")
    except InvalidValueError as e:
        return validation_error(str(e))
    except GraphError as e:
        return command_error(str(e))


def graph_show(
    root_id: Optional[str] = None,
    project: Optional[str] = None,
    format: str = "tree",
) -> dict[str, Any]:
    """Inspect the task graph with recursive progress rollups.

    `format` can be `"tree"` (default), `"mermaid"`, or `"json"`. Always
    includes structured `nodes`, `edges`, and `summary` alongside rendered text.
    """
    if format not in ("tree", "mermaid", "json"):
        return validation_error(
            f"Invalid format '{format}'. Expected one of: tree, mermaid, json",
            field="format",
        )

    store = TaskGraphStore()
    try:
        graph = store.get_graph(project=project, root_id=root_id)
        result: dict[str, Any] = {
            "ok": True,
            "nodes": graph["nodes"],
            "edges": graph["edges"],
            "summary": graph["summary"],
        }
        if format == "tree":
            result["tree"] = store.render_tree_text(root_id=root_id, project=project)
        elif format == "mermaid":
            result["mermaid"] = store.export_mermaid(root_id=root_id, project=project)
        return result
    except NodeNotFoundError:
        return not_found_error("node", root_id or "")
    except GraphError as e:
        return command_error(str(e))


def graph_history(node_id: str) -> dict[str, Any]:
    """Return the full append-only evolution timeline (v1 -> current) for a node."""
    store = TaskGraphStore()
    try:
        node = store.get_node(node_id)
        if node is None:
            return not_found_error("node", node_id)
        revisions = store.get_history(node_id)
        return {"ok": True, "node": node, "revisions": revisions}
    except NodeNotFoundError:
        return not_found_error("node", node_id)
    except GraphError as e:
        return command_error(str(e))


def graph_ready(project: Optional[str] = None) -> dict[str, Any]:
    """List pending graph nodes whose dependencies are all done (unblocked work)."""
    store = TaskGraphStore()
    try:
        nodes = store.get_ready_nodes(project=project)
        return {"ok": True, "count": len(nodes), "nodes": nodes}
    except GraphError as e:
        return command_error(str(e))


def graph_progress_ui(
    root_id: Optional[str] = None,
    root_task_id: Optional[str] = None,
    project: Optional[str] = None,
) -> dict[str, Any]:
    """Render the inline Chronix Task Progress MCP App card.

    Call immediately after task planning completes so the host displays a
    compact rounded task/subtask checklist card that auto-refreshes live as
    subtasks transition through pending, in_progress, blocked, and done.
    """
    import sqlite3

    from chronix.core.progress_card import build_progress_snapshot

    try:
        store = TaskGraphStore()
        return build_progress_snapshot(
            store,
            root_id=root_id,
            root_task_id=root_task_id,
            project=project,
        )
    except NodeNotFoundError as e:
        return not_found_error("node", root_id or root_task_id or str(e))
    except InvalidValueError as e:
        return validation_error(str(e))
    except (GraphError, sqlite3.Error, OSError) as e:
        return command_error(str(e))


def graph_progress_refresh(
    root_id: Optional[str] = None,
    root_task_id: Optional[str] = None,
    project: Optional[str] = None,
) -> dict[str, Any]:
    """UI-only refresh endpoint called by the Chronix Task Progress MCP App card."""
    return graph_progress_ui(
        root_id=root_id,
        root_task_id=root_task_id,
        project=project,
    )
