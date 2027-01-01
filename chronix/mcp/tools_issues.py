"""MCP tools for Chronix's SQLite Issue Ledger."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from chronix.core.issues import (
    InvalidIssueValueError,
    IssueAlreadyPromotedError,
    IssueError,
    IssueLedgerStore,
    IssueNotFoundError,
    IssuePromotionInProgressError,
)
from chronix.mcp.errors import command_error, not_found_error, validation_error

DEFAULT_PROMOTED_TASK_DURATION = "30m"


def _build_issue_store() -> tuple[Optional[IssueLedgerStore], Optional[dict[str, Any]]]:
    try:
        from chronix.config import ChronixConfig

        cfg = ChronixConfig.load_or_default()
        reg_path = cfg.taxonomy.registry_path
    except Exception as exc:
        return None, command_error(f"Failed to load Chronix configuration: {exc}")
    return IssueLedgerStore(registry_path=reg_path), None


def _validate_issue_id(issue_id: str) -> Optional[dict[str, Any]]:
    if not isinstance(issue_id, str) or not issue_id.strip():
        return validation_error("issue_id must not be empty.", field="issue_id")
    return None


def _build_promoted_task_description(issue: dict[str, Any]) -> str:
    parts: list[str] = []
    if issue.get("summary"):
        parts.append(issue["summary"])
    if issue.get("details"):
        parts.append(issue["details"])
    if issue.get("proposed_fix"):
        parts.append(f"Proposed fix: {issue['proposed_fix']}")
    if issue.get("why_it_matters"):
        parts.append(f"Why it matters: {issue['why_it_matters']}")
    parts.append(f"Source issue: {issue['id']}")
    return "\n\n".join(parts)


def issue_log(
    title: str,
    summary: str = "",
    details: str = "",
    proposed_fix: str = "",
    why_it_matters: str = "",
    category: str = "other",
    urgency: str = "medium",
    status: str = "open",
    project: str = "",
    source_agent: str = "",
    source_session_id: str = "",
    evidence_refs: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    dedup_key: Optional[str] = None,
    deduplicate: bool = True,
    council_verdict: Optional[Any] = None,
    triage_notes: str = "",
    promoted_task_id: str = "",
    actor: str = "agent",
    reason: str = "",
) -> dict[str, Any]:
    """Log an issue to the ledger or deduplicate against an existing active issue.

    `category` is one of `error`, `slowness`, `wrong_behavior`, `stale_skill`,
    `stale_agents_md`, `transient`, `ux_friction`, or `other`. `urgency` is one
    of `petty`, `low`, `medium`, `high`, or `critical`. `status` is one of
    `open`, `triaged`, `promoted`, `resolved`, `wont_fix`, or `duplicate`.
    """
    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    try:
        issue = store.log_issue(
            title,
            summary=summary,
            details=details,
            proposed_fix=proposed_fix,
            why_it_matters=why_it_matters,
            category=category,
            urgency=urgency,
            status=status,
            project=project,
            source_agent=source_agent,
            source_session_id=source_session_id,
            evidence_refs=evidence_refs,
            tags=tags,
            dedup_key=dedup_key,
            deduplicate=deduplicate,
            council_verdict="" if council_verdict is None else council_verdict,
            triage_notes=triage_notes,
            promoted_task_id=promoted_task_id,
            actor=actor,
            reason=reason,
        )
        return {
            "ok": True,
            "issue": issue,
            "deduplicated": issue["version"] > 1,
        }
    except InvalidIssueValueError as exc:
        return validation_error(str(exc))
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))


def issue_list(
    status: Optional[str] = None,
    category: Optional[str] = None,
    urgency: Optional[str] = None,
    project: Optional[str] = None,
    task_category: Optional[str] = None,
    source_agent: Optional[str] = None,
    tag: Optional[str] = None,
    search: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> dict[str, Any]:
    """List issues matching optional filters, ordered newest-updated first."""
    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    try:
        issues = store.list_issues(
            status=status,
            category=category,
            urgency=urgency,
            project=project,
            task_category=task_category,
            source_agent=source_agent,
            tag=tag,
            search=search,
            limit=limit,
            offset=offset,
        )
        return {"ok": True, "count": len(issues), "issues": issues}
    except InvalidIssueValueError as exc:
        return validation_error(str(exc))
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))


def issue_get(
    issue_id: str,
    include_history: bool = True,
) -> dict[str, Any]:
    """Fetch a single issue by ID along with its append-only revision history."""
    id_err = _validate_issue_id(issue_id)
    if id_err is not None:
        return id_err

    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    clean_id = issue_id.strip()
    try:
        issue = store.get_issue(clean_id)
        if issue is None:
            return not_found_error("issue", clean_id)
        result: dict[str, Any] = {"ok": True, "issue": issue}
        if include_history:
            result["revisions"] = store.get_history(clean_id)
        return result
    except IssueNotFoundError:
        return not_found_error("issue", clean_id)
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))


def issue_update(
    issue_id: str,
    title: Optional[str] = None,
    summary: Optional[str] = None,
    details: Optional[str] = None,
    proposed_fix: Optional[str] = None,
    why_it_matters: Optional[str] = None,
    category: Optional[str] = None,
    urgency: Optional[str] = None,
    status: Optional[str] = None,
    project: Optional[str] = None,
    source_agent: Optional[str] = None,
    source_session_id: Optional[str] = None,
    evidence_refs: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    occurrence_count: Optional[int] = None,
    council_verdict: Optional[Any] = None,
    triage_notes: Optional[str] = None,
    promoted_task_id: Optional[str] = None,
    actor: str = "agent",
    reason: str = "",
) -> dict[str, Any]:
    """Update mutable fields on an issue and record an append-only revision.

    Only arguments passed as non-None are updated.
    """
    id_err = _validate_issue_id(issue_id)
    if id_err is not None:
        return id_err

    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    optional_updates = {
        "title": title,
        "summary": summary,
        "details": details,
        "proposed_fix": proposed_fix,
        "why_it_matters": why_it_matters,
        "category": category,
        "urgency": urgency,
        "status": status,
        "project": project,
        "source_agent": source_agent,
        "source_session_id": source_session_id,
        "evidence_refs": evidence_refs,
        "tags": tags,
        "occurrence_count": occurrence_count,
        "council_verdict": council_verdict,
        "triage_notes": triage_notes,
        "promoted_task_id": promoted_task_id,
    }
    kwargs: dict[str, Any] = {"actor": actor, "reason": reason}
    for field_name, value in optional_updates.items():
        if value is not None:
            kwargs[field_name] = value

    clean_id = issue_id.strip()
    try:
        issue = store.update_issue(clean_id, **kwargs)
        return {"ok": True, "issue": issue}
    except IssueNotFoundError:
        return not_found_error("issue", clean_id)
    except IssuePromotionInProgressError as exc:
        return validation_error(str(exc), field="issue_id")
    except InvalidIssueValueError as exc:
        return validation_error(str(exc))
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))


def issue_triage(
    issue_id: str,
    council_verdict: Optional[Any] = None,
    triage_notes: Optional[str] = None,
    urgency: Optional[str] = None,
    category: Optional[str] = None,
    proposed_fix: Optional[str] = None,
    status: str = "triaged",
    actor: str = "council",
    reason: str = "triaged",
) -> dict[str, Any]:
    """Record a council triage verdict, notes, and optional reclassification."""
    id_err = _validate_issue_id(issue_id)
    if id_err is not None:
        return id_err

    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    optional_fields = {
        "council_verdict": council_verdict,
        "triage_notes": triage_notes,
        "urgency": urgency,
        "category": category,
        "proposed_fix": proposed_fix,
    }
    kwargs: dict[str, Any] = {
        "status": status,
        "actor": actor,
        "reason": reason,
    }
    for field_name, value in optional_fields.items():
        if value is not None:
            kwargs[field_name] = value

    clean_id = issue_id.strip()
    try:
        issue = store.triage_issue(clean_id, **kwargs)
        return {"ok": True, "issue": issue}
    except IssueNotFoundError:
        return not_found_error("issue", clean_id)
    except InvalidIssueValueError as exc:
        return validation_error(str(exc))
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))


def issue_promote(
    issue_id: str,
    task_id: Optional[str] = None,
    duration: Optional[str] = None,
    title: Optional[str] = None,
    source_token: Optional[str] = None,
    task_category: Optional[str] = None,
    tab: Optional[str] = None,
    description: Optional[str] = None,
    external_deadline: Optional[str] = None,
    user_deadline: Optional[str] = None,
    mode: Optional[str] = None,
    track: Optional[str] = None,
    ref: Optional[str] = None,
    depends: Optional[str] = None,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    pr_url: Optional[str] = None,
    triage_notes: Optional[str] = None,
    council_verdict: Optional[Any] = None,
    actor: str = "agent",
    reason: str = "promoted to task",
) -> dict[str, Any]:
    """Promote an issue to a new Chronix task via `add_task` or link an existing `task_id`.

    When `task_id` is provided, marks the issue `promoted` and links it directly
    to that task ID. When `task_id` is omitted, creates a new Chronix task via
    `add_task` (defaulting `title`, `source_token`, and `description` from the
    issue and `duration` to `"30m"`) and links the created `task_id`.
    """
    id_err = _validate_issue_id(issue_id)
    if id_err is not None:
        return id_err

    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    clean_id = issue_id.strip()
    promote_kwargs: dict[str, Any] = {"actor": actor, "reason": reason}
    if triage_notes is not None:
        if not isinstance(triage_notes, str):
            return validation_error("triage_notes must be a string.", field="triage_notes")
        promote_kwargs["triage_notes"] = triage_notes
    if council_verdict is not None:
        try:
            json.dumps(council_verdict, ensure_ascii=False)
        except (TypeError, ValueError):
            return validation_error(
                "council_verdict must be JSON-serializable.",
                field="council_verdict",
            )
        promote_kwargs["council_verdict"] = council_verdict

    if task_id is not None:
        if not isinstance(task_id, str) or not task_id.strip():
            return validation_error("task_id must not be empty.", field="task_id")
        try:
            promoted = store.promote_issue(clean_id, task_id, **promote_kwargs)
            return {
                "ok": True,
                "issue": promoted,
                "task_id": promoted["promoted_task_id"],
                "created_task": False,
            }
        except IssueNotFoundError:
            return not_found_error("issue", clean_id)
        except IssuePromotionInProgressError as exc:
            return validation_error(str(exc), field="issue_id")
        except InvalidIssueValueError as exc:
            return validation_error(str(exc))
        except (IssueError, sqlite3.Error, OSError) as exc:
            return command_error(str(exc))

    if title is not None and (not isinstance(title, str) or not title.strip()):
        return validation_error("Task title must not be empty.", field="title")

    try:
        issue, reservation_token = store.reserve_promotion(clean_id, actor=actor)
    except IssueNotFoundError:
        return not_found_error("issue", clean_id)
    except IssueAlreadyPromotedError as exc:
        return validation_error(str(exc), field="task_id")
    except IssuePromotionInProgressError as exc:
        return validation_error(str(exc), field="issue_id")
    except InvalidIssueValueError as exc:
        return validation_error(str(exc))
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))

    promoted_ok = False
    try:
        effective_title = (
            title.strip() if title is not None else issue["title"].strip()
        )
        if not effective_title:
            return validation_error("Task title must not be empty.", field="title")

        from chronix.mcp.tools_write import add_task, delete_task

        effective_duration = DEFAULT_PROMOTED_TASK_DURATION if duration is None else duration
        effective_source_token = (
            source_token if source_token is not None else (issue["project"] or None)
        )
        effective_description = (
            description if description is not None else _build_promoted_task_description(issue)
        )

        try:
            task_result = add_task(
                duration=effective_duration,
                title=effective_title,
                source_token=effective_source_token,
                task_category=task_category,
                tab=tab,
                description=effective_description,
                external_deadline=external_deadline,
                user_deadline=user_deadline,
                mode=mode,
                track=track,
                ref=ref,
                depends=depends,
                delegation_mode=delegation_mode,
                orchestration_provider=orchestration_provider,
                orchestration_id=orchestration_id,
                assigned_agent=assigned_agent,
                pr_url=pr_url,
            )
        except Exception as exc:
            return command_error(
                f"Failed to create task for issue '{clean_id}': {exc}"
            )
        if not task_result.get("ok"):
            return task_result

        created_task_id = task_result["task_id"]
        try:
            promoted = store.promote_issue(
                clean_id,
                created_task_id,
                reservation_token=reservation_token,
                **promote_kwargs,
            )
            promoted_ok = True
        except (IssueError, sqlite3.Error, OSError) as exc:
            rollback_note = ""
            try:
                rollback_source = (
                    task_result.get("project_name") or effective_source_token
                )
                rollback = delete_task(created_task_id, source_token=rollback_source)
                if rollback.get("ok"):
                    rollback_note = f" Rolled back orphaned task '{created_task_id}'."
                else:
                    rollback_note = (
                        f" Orphaned task '{created_task_id}' could not be deleted "
                        f"({rollback.get('message') or rollback.get('error', 'unknown error')})."
                    )
            except Exception as rollback_exc:
                rollback_note = (
                    f" Orphaned task '{created_task_id}' could not be deleted "
                    f"({rollback_exc})."
                )
            return command_error(
                f"Created task '{created_task_id}' but failed to update issue '{clean_id}': {exc}.{rollback_note}"
            )

        return {
            "ok": True,
            "issue": promoted,
            "task_id": created_task_id,
            "task": task_result,
            "created_task": True,
        }
    finally:
        if not promoted_ok:
            try:
                store.release_promotion(clean_id, reservation_token)
            except (IssueError, sqlite3.Error, OSError):
                pass


def issue_stats() -> dict[str, Any]:
    """Return aggregate issue ledger counts by status, category, urgency, and project."""
    store, cfg_err = _build_issue_store()
    if cfg_err is not None or store is None:
        return cfg_err or command_error("Failed to initialize issue ledger store")

    try:
        stats = store.get_stats()
        return {"ok": True, **stats}
    except (IssueError, sqlite3.Error, OSError) as exc:
        return command_error(str(exc))
