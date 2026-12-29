"""Shared progress-card snapshot builder and Rich terminal renderer for Chronix Task Graph.

Used by both the Chronix MCP App (`graph_progress_ui` / `graph_progress_refresh`)
and the CLI (`chronix graph card`) so both surfaces display the exact same
hierarchical top-level task & subtask progression.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from rich.console import Group
from rich.panel import Panel
from rich.text import Text

from chronix.core.graph import InvalidValueError, NodeNotFoundError, TaskGraphStore


def _find_root_node_for_task(
    store: TaskGraphStore,
    root_task_id: str,
) -> Optional[str]:
    """Resolve the top-level graph node linked to a Chronix root_task_id."""
    graph = store.get_graph()
    matches = [
        node
        for node in graph["nodes"]
        if node.get("root_task_id") == root_task_id
    ]
    if not matches:
        return None
    top = [n for n in matches if n.get("parent_id") is None]
    candidates = top if top else matches
    if len(candidates) > 1:
        ids = ", ".join(n["id"] for n in candidates)
        raise InvalidValueError(
            f"Ambiguous root_task_id '{root_task_id}': matches multiple graph nodes ({ids}). "
            "Pass an explicit root_id instead."
        )
    return candidates[0]["id"]


def build_progress_snapshot(
    store: TaskGraphStore,
    *,
    root_id: Optional[str] = None,
    root_task_id: Optional[str] = None,
    project: Optional[str] = None,
) -> dict[str, Any]:
    """Build an ordered, depth-annotated progress snapshot for the Task Graph."""
    resolved_root_id = root_id
    if resolved_root_id is None and root_task_id:
        resolved_root_id = _find_root_node_for_task(store, root_task_id)
        if resolved_root_id is None:
            raise NodeNotFoundError(
                f"No graph node found for root_task_id '{root_task_id}'."
            )

    graph = store.get_graph(project=project, root_id=resolved_root_id)
    nodes = graph["nodes"]
    nodes_by_id = {n["id"]: n for n in nodes}

    children_by_parent: dict[Optional[str], list[dict[str, Any]]] = {}
    for node in nodes:
        pid = node.get("parent_id")
        if pid not in nodes_by_id:
            pid = None
        children_by_parent.setdefault(pid, []).append(node)

    # Order tree depth-first preserving creation order at each level.
    ordered_items: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _walk(parent_id: Optional[str], depth: int) -> None:
        for node in children_by_parent.get(parent_id, []):
            nid = node["id"]
            if nid in visited:
                continue
            visited.add(nid)
            ordered_items.append(
                {
                    "id": nid,
                    "parent_id": node.get("parent_id"),
                    "root_task_id": node.get("root_task_id"),
                    "title": node["title"],
                    "status": node["status"],
                    "depth": depth,
                    "project": node.get("project") or "",
                    "done_count": node.get("done_count", 0),
                    "total_count": node.get("total_count", 1),
                    "percent_complete": node.get("percent_complete", 0.0),
                    "child_count": node.get("child_count", 0),
                    "is_ready": bool(node.get("is_ready", False)),
                    "is_blocked": bool(node.get("is_blocked", False)),
                    "blocked_by": list(node.get("blocked_by") or []),
                    "delegation_mode": node.get("delegation_mode"),
                    "assigned_agent": node.get("assigned_agent"),
                    "pr_url": node.get("pr_url"),
                }
            )
            _walk(nid, depth + 1)

    _walk(None, 0)

    root_node = nodes_by_id.get(resolved_root_id) if resolved_root_id else None
    header_title = (
        root_node["title"]
        if root_node is not None
        else (f"Chronix · {project}" if project else "Chronix Task Progress")
    )

    return {
        "ok": True,
        "title": header_title,
        "root_id": resolved_root_id,
        "root_task_id": (
            root_node.get("root_task_id") if root_node else root_task_id
        ),
        "project": project,
        "summary": graph["summary"],
        "items": ordered_items,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


_CLI_STATUS_STYLE: dict[str, tuple[str, str, str]] = {
    "done": ("✓", "dim green", "dim"),
    "in_progress": ("∷", "bold white", "bold white"),
    "pending": ("○", "dim white", "white"),
    "blocked": ("⊘", "bold red", "red"),
    "cancelled": ("✕", "dim", "dim strike"),
    "superseded": ("↷", "dim magenta", "dim"),
}


def render_progress_card_rich(
    snapshot: dict[str, Any],
    *,
    error_note: Optional[str] = None,
) -> Panel:
    """Render a compact dark rounded Rich Panel matching the MCP Apps card."""
    items = snapshot.get("items") or []
    summary = snapshot.get("summary") or {}
    lines: list[Text] = []

    if not items:
        lines.append(Text("No tasks in graph.", style="dim"))
    else:
        for item in items:
            depth = int(item.get("depth") or 0)
            status = str(item.get("status") or "pending")
            glyph, glyph_style, title_style = _CLI_STATUS_STYLE.get(
                status, ("○", "dim", "white")
            )
            line = Text()
            if depth > 0:
                line.append("  " * depth, style="dim")
            line.append(f"{glyph} ", style=glyph_style)
            line.append(str(item.get("title") or ""), style=title_style)

            child_count = int(item.get("child_count") or 0)
            if child_count > 0:
                line.append(
                    f"  ({item.get('done_count', 0)}/{item.get('total_count', 0)})",
                    style="dim",
                )
            proj = item.get("project")
            if proj and depth <= 1 and snapshot.get("project") != proj:
                line.append(f"  [{proj}]", style="dim cyan")
            if item.get("is_blocked") and status != "done":
                line.append("  blocked", style="dim red")
            lines.append(line)

    done = int(summary.get("done") or 0)
    total = int(summary.get("total") or len(items))
    in_prog = int(summary.get("in_progress") or 0)
    subtitle_parts = [f"{done}/{total} done"]
    if in_prog:
        subtitle_parts.append(f"{in_prog} active")
    if error_note:
        subtitle_parts.append(f"stale: {error_note}")
    subtitle = " · ".join(subtitle_parts)

    return Panel(
        Group(*lines),
        border_style="bright_black",
        padding=(0, 1),
        subtitle=f"[dim]{subtitle}[/dim]",
        subtitle_align="right",
    )
