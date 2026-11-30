"""Tab-tree traversal and project-tab scoping helpers for Google Docs."""

from typing import Any


class RootTabNotFoundError(ValueError):
    """Raised when a configured project root tab cannot be found in a Google Doc.

    Failing closed prevents a misconfigured or deleted project tab from silently
    falling back to scanning or mutating the entire shared document.
    """


def flatten_tabs(tabs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Return all tabs in pre-order depth-first traversal, including recursive childTabs."""
    result: list[dict[str, Any]] = []
    for tab in tabs or []:
        result.append(tab)
        child_tabs = tab.get("childTabs") or []
        if child_tabs:
            result.extend(flatten_tabs(child_tabs))
    return result


def format_tab_titles(tabs: list[dict[str, Any]]) -> str:
    """Format a flat or nested tab list as a human-readable comma-separated summary."""
    titles = [
        tab_data.get("tabProperties", {}).get("title") or "(untitled)"
        for tab_data in tabs
    ]
    return ", ".join(titles) if titles else "(none)"


def find_tab_in_tree(
    tabs: list[dict[str, Any]] | None,
    *,
    root_tab_id: str | None = None,
    project_tab: str | None = None,
) -> dict[str, Any] | None:
    """Locate a tab anywhere in a Google Docs tab tree.

    - If ``root_tab_id`` is set, matches exact ``tabProperties.tabId`` only.
    - Otherwise, if ``project_tab`` is set, tries exact ``tabProperties.tabId``
      first, then case-insensitive stripped ``tabProperties.title``.
    """
    all_tabs = flatten_tabs(tabs)

    if root_tab_id is not None:
        for tab_data in all_tabs:
            if tab_data.get("tabProperties", {}).get("tabId") == root_tab_id:
                return tab_data
        return None

    if project_tab is not None:
        for tab_data in all_tabs:
            if tab_data.get("tabProperties", {}).get("tabId") == project_tab:
                return tab_data
        target_lower = project_tab.strip().lower()
        for tab_data in all_tabs:
            title = tab_data.get("tabProperties", {}).get("title", "")
            if title.strip().lower() == target_lower:
                return tab_data
        return None

    return None


def resolve_scoped_tabs(
    doc: dict[str, Any],
    *,
    root_tab_id: str | None = None,
    project_tab: str | None = None,
) -> list[dict[str, Any]]:
    """Return the flattened list of tabs in scope for a Google Docs document.

    - When both ``root_tab_id`` and ``project_tab`` are None: returns all tabs
      in the document (including nested ``childTabs``). Returns ``[]`` for a
      legacy tabless document so callers can fall back to ``doc["body"]``.
    - When ``root_tab_id`` or ``project_tab`` is configured: locates the
      matching root tab anywhere in the tree and returns that tab plus all of
      its descendant ``childTabs``. Raises ``RootTabNotFoundError`` if the
      configured tab is not found (fail closed).
    """
    tabs = doc.get("tabs") or []
    if root_tab_id is None and project_tab is None:
        return flatten_tabs(tabs)

    selector_label = (
        f"root_tab_id='{root_tab_id}'"
        if root_tab_id is not None
        else f"project_tab='{project_tab}'"
    )
    doc_id = doc.get("documentId", "")
    doc_suffix = f" in document '{doc_id}'" if doc_id else ""

    if not tabs:
        raise RootTabNotFoundError(
            f"Configured project root tab ({selector_label}) not found{doc_suffix}: "
            f"document has no tabs."
        )

    root = find_tab_in_tree(tabs, root_tab_id=root_tab_id, project_tab=project_tab)
    if root is None:
        available = format_tab_titles(flatten_tabs(tabs))
        raise RootTabNotFoundError(
            f"Configured project root tab ({selector_label}) not found{doc_suffix}. "
            f"Available tabs: {available}"
        )

    return flatten_tabs([root])
