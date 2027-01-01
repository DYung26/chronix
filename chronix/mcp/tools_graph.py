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


def _build_graph_store(*, include_providers: bool = False) -> tuple[Optional[TaskGraphStore], Optional[dict[str, Any]]]:
    try:
        from chronix.config import ChronixConfig
        cfg = ChronixConfig.load_or_default()
        reg_path = cfg.taxonomy.registry_path
        providers = cfg.get_orchestration_providers() if include_providers else None
    except Exception as exc:
        return None, command_error(f"Failed to load Chronix configuration: {exc}")
    if include_providers:
        return TaskGraphStore(providers=providers, registry_path=reg_path), None
    return TaskGraphStore(registry_path=reg_path), None


def graph_add_node(
    title: str,
    project: str = "",
    task_category: Optional[str] = None,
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
    via `discovered_from`, DAG prerequisites via `depends_on`, explicit
    `task_category` (`directory`, `non_directory`, or `no_project`; auto-resolved
    from registry.yaml when omitted), and structured delegation metadata
    (`delegation_mode`, `orchestration_provider`, `orchestration_id`,
    `assigned_agent`). Subtasks do not require actor/delegation at creation time
    unless created directly with `status="done"`.
    """
    store, cfg_err = _build_graph_store(include_providers=True)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        node = store.create_node(
            title,
            project=project,
            task_category=task_category,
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
    task_category: Optional[str] = None,
    root_task_id: Optional[str] = None,
    checklist: Optional[dict[str, Any]] = None,
    reason: str = "",
    actor: str = "agent",
) -> dict[str, Any]:
    """Update a graph node, bumping its version and appending a revision diff.

    Only fields passed as non-None are modified. Provide `reason` to document
    why the plan, status, or structure evolved. Transitioning a subtask to
    `status="done"` strictly requires actor/delegation metadata (`delegation_mode`
    or `assignee`) to be recorded.
    """
    store, cfg_err = _build_graph_store(include_providers=True)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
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
    if task_category is not None:
        kwargs["task_category"] = None if task_category == "" else task_category
    if root_task_id is not None:
        kwargs["root_task_id"] = None if root_task_id == "" else root_task_id
    if checklist is not None:
        kwargs["checklist"] = checklist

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
    task_category: Optional[str] = None,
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

    store, cfg_err = _build_graph_store(include_providers=False)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        graph = store.get_graph(project=project, root_id=root_id, task_category=task_category)
        result: dict[str, Any] = {
            "ok": True,
            "nodes": graph["nodes"],
            "edges": graph["edges"],
            "summary": graph["summary"],
        }
        if format == "tree":
            result["tree"] = store.render_tree_text(
                root_id=root_id, project=project, task_category=task_category
            )
        elif format == "mermaid":
            result["mermaid"] = store.export_mermaid(
                root_id=root_id, project=project, task_category=task_category
            )
        return result
    except NodeNotFoundError:
        return not_found_error("node", root_id or "")
    except InvalidValueError as e:
        return validation_error(str(e), field="task_category")
    except GraphError as e:
        return command_error(str(e))


def graph_history(node_id: str) -> dict[str, Any]:
    """Return the full append-only evolution timeline (v1 -> current) for a node."""
    store, cfg_err = _build_graph_store(include_providers=False)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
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


def graph_ready(
    project: Optional[str] = None,
    task_category: Optional[str] = None,
    root_task_id: Optional[str] = None,
) -> dict[str, Any]:
    """List pending graph nodes whose dependencies are all done (unblocked work)."""
    store, cfg_err = _build_graph_store(include_providers=False)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        nodes = store.get_ready_nodes(
            project=project,
            task_category=task_category,
            root_task_id=root_task_id,
        )
        return {"ok": True, "count": len(nodes), "nodes": nodes}
    except InvalidValueError as e:
        return validation_error(str(e), field="task_category")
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


def graph_checklist_template(node_id: str) -> dict[str, Any]:
    """Return a pre-populated checklist submission template for a graph node."""
    store, cfg_err = _build_graph_store(include_providers=True)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        template = store.get_checklist_template(node_id)
        return {"ok": True, "node_id": node_id, "template": template}
    except NodeNotFoundError:
        return not_found_error("node", node_id)
    except GraphError as e:
        return command_error(str(e))


def graph_submit_checklist(
    node_id: str,
    checklist: dict[str, Any],
    actor: str = "agent",
) -> dict[str, Any]:
    """Validate and persist an agent checklist submission for a graph node.

    Evaluates all required items, context-conditioned items (explicit and
    inferred from node state), transitive upstream-item dependencies, and
    the Skill Selection Record. Must pass before an agent-delegated node
    can transition to status='done'.
    """
    store, cfg_err = _build_graph_store(include_providers=True)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        result = store.submit_checklist(node_id, checklist, actor=actor)
        return {"ok": True, **result}
    except NodeNotFoundError:
        return not_found_error("node", node_id)
    except InvalidValueError as e:
        return validation_error(str(e), field="checklist")
    except GraphError as e:
        return command_error(str(e))


def graph_get_checklist(node_id: str) -> dict[str, Any]:
    """Return the latest validated checklist submission for a graph node."""
    store, cfg_err = _build_graph_store(include_providers=True)
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize graph store")
    try:
        latest = store.get_latest_checklist(node_id)
        return {"ok": True, "node_id": node_id, "checklist": latest}
    except NodeNotFoundError:
        return not_found_error("node", node_id)
    except GraphError as e:
        return command_error(str(e))
