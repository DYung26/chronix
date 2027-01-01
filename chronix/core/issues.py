"""SQLite-backed Issue Ledger with deduplication, triage, and append-only history."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Literal, Optional

from chronix.core.taxonomy import (
    CATEGORY_NO_PROJECT,
    classify_project,
    load_taxonomy,
    validate_task_category,
)

DEFAULT_ISSUE_DB_PATH = Path.home() / ".local" / "share" / "chronix" / "issue_ledger.db"
ISSUE_DB_ENV_VAR = "CHRONIX_ISSUE_DB"
DEFAULT_PROMOTION_RESERVATION_TTL_SECONDS = 300.0

IssueCategory = Literal[
    "error",
    "slowness",
    "wrong_behavior",
    "stale_skill",
    "stale_agents_md",
    "transient",
    "ux_friction",
    "other",
]
IssueUrgency = Literal["petty", "low", "medium", "high", "critical"]
IssueStatus = Literal["open", "triaged", "promoted", "resolved", "wont_fix", "duplicate"]

VALID_CATEGORIES: tuple[IssueCategory, ...] = (
    "error",
    "slowness",
    "wrong_behavior",
    "stale_skill",
    "stale_agents_md",
    "transient",
    "ux_friction",
    "other",
)
VALID_URGENCIES: tuple[IssueUrgency, ...] = (
    "petty",
    "low",
    "medium",
    "high",
    "critical",
)
VALID_STATUSES: tuple[IssueStatus, ...] = (
    "open",
    "triaged",
    "promoted",
    "resolved",
    "wont_fix",
    "duplicate",
)

DEDUPE_ACTIVE_STATUSES: tuple[IssueStatus, ...] = ("open", "triaged", "promoted")

JSON_FIELDS = frozenset({"evidence_refs", "tags", "council_verdict"})

PUBLIC_FIELDS: tuple[str, ...] = (
    "id",
    "title",
    "summary",
    "details",
    "proposed_fix",
    "why_it_matters",
    "category",
    "urgency",
    "status",
    "project",
    "task_category",
    "source_agent",
    "source_session_id",
    "evidence_refs",
    "tags",
    "occurrence_count",
    "council_verdict",
    "triage_notes",
    "promoted_task_id",
    "version",
    "created_at",
    "updated_at",
)

MUTABLE_FIELDS: tuple[str, ...] = (
    "title",
    "summary",
    "details",
    "proposed_fix",
    "why_it_matters",
    "category",
    "urgency",
    "status",
    "project",
    "task_category",
    "source_agent",
    "source_session_id",
    "evidence_refs",
    "tags",
    "occurrence_count",
    "council_verdict",
    "triage_notes",
    "promoted_task_id",
)

_WHITESPACE_RE = re.compile(r"\s+")
_DERIVED_DEDUP_PREFIX = "fp:"
_EXPLICIT_DEDUP_PREFIX = "key:"


class IssueError(Exception):
    """Base error for issue ledger operations."""


class IssueNotFoundError(IssueError):
    """Raised when a referenced issue ID does not exist."""


class InvalidIssueValueError(IssueError, ValueError):
    """Raised when an issue field has an invalid value."""


class IssueAlreadyPromotedError(InvalidIssueValueError):
    """Raised when attempting to reserve/auto-promote an already promoted issue."""


class IssuePromotionInProgressError(InvalidIssueValueError):
    """Raised when another caller currently holds the promotion reservation."""


class _UnsetType:
    """Sentinel distinguishing omitted optional update arguments from None."""


_UNSET = _UnsetType()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_issue_db_path(db_path: Optional[str | Path] = None) -> Path | str:
    """Resolve the SQLite database path from argument, env var, or default."""
    if db_path is not None:
        raw = str(db_path)
    else:
        raw = os.environ.get(ISSUE_DB_ENV_VAR, "").strip() or str(DEFAULT_ISSUE_DB_PATH)
    if raw == ":memory:":
        return ":memory:"
    return Path(raw).expanduser()


def _generate_issue_id() -> str:
    return f"i_{uuid.uuid4().hex[:8]}"


def _normalize_text(value: Any, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidIssueValueError(f"{field_name} must be a string.")
    return value.strip()


def _normalize_required_text(value: Any, field_name: str) -> str:
    text = _normalize_text(value, field_name)
    if not text:
        raise InvalidIssueValueError(f"{field_name} must not be empty.")
    return text


def _normalize_choice(
    value: Any,
    valid_values: tuple[str, ...],
    field_name: str,
    *,
    default: Optional[str] = None,
) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is not None:
            return default
        raise InvalidIssueValueError(f"{field_name} must not be empty.")
    if not isinstance(value, str):
        raise InvalidIssueValueError(f"{field_name} must be a string.")
    normalized = value.strip().lower()
    if normalized not in valid_values:
        raise InvalidIssueValueError(
            f"Invalid {field_name} '{value}'. Valid {field_name}s: {', '.join(valid_values)}."
        )
    return normalized


def _normalize_string_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items: list[Any] = value.split(",")
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    elif isinstance(value, (set, frozenset)):
        raw_items = sorted(value)
    else:
        raise InvalidIssueValueError(f"{field_name} must be a list of strings.")

    items: list[str] = []
    seen: set[str] = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, str):
            raise InvalidIssueValueError(f"{field_name} items must be strings.")
        item = raw_item.strip()
        if not item or item in seen:
            continue
        seen.add(item)
        items.append(item)
    return items


def _normalize_occurrence_count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidIssueValueError("occurrence_count must be an integer >= 1.")
    return value


def _encode_json_value(value: Any, field_name: str) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise InvalidIssueValueError(f"{field_name} must be JSON-serializable.") from exc


def _decode_json_value(raw: str, field_name: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise InvalidIssueValueError(
            f"Stored {field_name} value is not valid JSON."
        ) from exc


def _normalize_verdict(value: Any) -> Any:
    if value is None:
        return ""
    encoded = _encode_json_value(value, "council_verdict")
    return json.loads(encoded)


def _dedupe_fingerprint(
    *,
    title: str,
    category: str,
    project: str,
    dedup_key: Optional[str],
) -> str:
    if isinstance(dedup_key, str) and dedup_key.strip():
        return f"{_EXPLICIT_DEDUP_PREFIX}{dedup_key.strip().lower()}"
    normalized_title = _WHITESPACE_RE.sub(" ", title.strip().lower())
    basis = f"{category}|{project.strip().lower()}|{normalized_title}"
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()
    return f"{_DERIVED_DEDUP_PREFIX}{digest}"


def _merge_lists(existing: list[str], additions: list[str]) -> list[str]:
    merged = list(existing)
    seen = set(existing)
    for item in additions:
        if item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


class IssueLedgerStore:
    """SQLite store for durable agent-reported issues and append-only revisions."""

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        *,
        registry_path: Optional[str | Path] = None,
    ) -> None:
        resolved = resolve_issue_db_path(db_path)
        self.db_path = resolved
        self._registry_path = registry_path
        self._memory_conn: Optional[sqlite3.Connection] = None
        if resolved != ":memory:":
            assert isinstance(resolved, Path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self.db_path == ":memory:":
            if self._memory_conn is None:
                conn = sqlite3.connect(":memory:", check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                self._memory_conn = conn
            try:
                yield self._memory_conn
                self._memory_conn.commit()
            except Exception:
                self._memory_conn.rollback()
                raise
            return

        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            os.chmod(str(self.db_path), 0o600)
        except OSError:
            pass
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        for suffix in ("-wal", "-shm"):
            sidecar = f"{self.db_path}{suffix}"
            if os.path.exists(sidecar):
                try:
                    os.chmod(sidecar, 0o600)
                except OSError:
                    pass
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS issues (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    details TEXT NOT NULL DEFAULT '',
                    proposed_fix TEXT NOT NULL DEFAULT '',
                    why_it_matters TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'other',
                    urgency TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'open',
                    project TEXT NOT NULL DEFAULT '',
                    task_category TEXT NOT NULL DEFAULT 'no_project',
                    source_agent TEXT NOT NULL DEFAULT '',
                    source_session_id TEXT NOT NULL DEFAULT '',
                    evidence_refs TEXT NOT NULL DEFAULT '[]',
                    tags TEXT NOT NULL DEFAULT '[]',
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    council_verdict TEXT NOT NULL DEFAULT '""',
                    triage_notes TEXT NOT NULL DEFAULT '',
                    promoted_task_id TEXT NOT NULL DEFAULT '',
                    dedup_key TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status);
                CREATE INDEX IF NOT EXISTS idx_issues_category ON issues(category);
                CREATE INDEX IF NOT EXISTS idx_issues_urgency ON issues(urgency);
                CREATE INDEX IF NOT EXISTS idx_issues_project ON issues(project);
                CREATE INDEX IF NOT EXISTS idx_issues_task_category ON issues(task_category);
                CREATE INDEX IF NOT EXISTS idx_issues_dedup_key ON issues(dedup_key);

                CREATE TABLE IF NOT EXISTS issue_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_id TEXT NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    changed_at TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'user',
                    reason TEXT NOT NULL DEFAULT '',
                    changes_json TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_issue_revisions_issue
                    ON issue_revisions(issue_id, version);

                CREATE TRIGGER IF NOT EXISTS issue_revisions_no_update
                BEFORE UPDATE ON issue_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'issue_revisions is append-only');
                END;

                CREATE TRIGGER IF NOT EXISTS issue_revisions_no_delete
                BEFORE DELETE ON issue_revisions
                BEGIN
                    SELECT RAISE(ABORT, 'issue_revisions is append-only');
                END;

                CREATE TABLE IF NOT EXISTS issue_promotion_reservations (
                    issue_id TEXT PRIMARY KEY REFERENCES issues(id) ON DELETE CASCADE,
                    token TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'agent',
                    reserved_at TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_issue(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "summary": row["summary"],
            "details": row["details"],
            "proposed_fix": row["proposed_fix"],
            "why_it_matters": row["why_it_matters"],
            "category": row["category"],
            "urgency": row["urgency"],
            "status": row["status"],
            "project": row["project"],
            "task_category": row["task_category"],
            "source_agent": row["source_agent"],
            "source_session_id": row["source_session_id"],
            "evidence_refs": _decode_json_value(row["evidence_refs"], "evidence_refs"),
            "tags": _decode_json_value(row["tags"], "tags"),
            "occurrence_count": int(row["occurrence_count"]),
            "council_verdict": _decode_json_value(row["council_verdict"], "council_verdict"),
            "triage_notes": row["triage_notes"],
            "promoted_task_id": row["promoted_task_id"],
            "version": int(row["version"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_revision(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "issue_id": row["issue_id"],
            "version": int(row["version"]),
            "changed_at": row["changed_at"],
            "actor": row["actor"],
            "reason": row["reason"],
            "changes": json.loads(row["changes_json"]),
            "snapshot": json.loads(row["snapshot_json"]),
        }

    @staticmethod
    def _fetch_row_or_raise(conn: sqlite3.Connection, issue_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
        if row is None:
            raise IssueNotFoundError(f"Issue '{issue_id}' not found.")
        return row

    @staticmethod
    def _fetch_issue_or_raise(conn: sqlite3.Connection, issue_id: str) -> dict[str, Any]:
        return IssueLedgerStore._row_to_issue(
            IssueLedgerStore._fetch_row_or_raise(conn, issue_id)
        )

    @staticmethod
    def _db_value(field_name: str, value: Any) -> Any:
        if field_name in JSON_FIELDS:
            return _encode_json_value(value, field_name)
        return value

    def _resolve_project_and_category(self, project: Any) -> tuple[str, str]:
        raw_project = _normalize_text(project, "project")
        taxonomy = load_taxonomy(self._registry_path)
        if raw_project:
            effective_project = (
                taxonomy.no_project.sentinel
                if taxonomy.is_no_project(raw_project)
                else raw_project
            )
        else:
            effective_project = ""
        task_category = classify_project(
            effective_project, registry_path=self._registry_path
        )
        return effective_project, task_category

    def _dedupe_project_component(self, project: str) -> str:
        return load_taxonomy(self._registry_path).canonicalize_project(project)

    @staticmethod
    def _append_revision(
        conn: sqlite3.Connection,
        issue_id: str,
        version: int,
        changed_at: str,
        actor: str,
        reason: str,
        changes: dict[str, Any],
        snapshot: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO issue_revisions (
                issue_id, version, changed_at, actor, reason, changes_json, snapshot_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                issue_id,
                version,
                changed_at,
                actor or "user",
                reason or "",
                json.dumps(changes, sort_keys=True),
                json.dumps(snapshot, sort_keys=True),
            ),
        )

    @staticmethod
    def _initial_changes(issue: dict[str, Any]) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        for field_name in MUTABLE_FIELDS:
            value = issue[field_name]
            if value not in (None, "", []):
                changes[field_name] = {"from": None, "to": value}
        return changes

    def log_issue(
        self,
        title: str,
        *,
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
        evidence_refs: Optional[Iterable[str] | str] = None,
        tags: Optional[Iterable[str] | str] = None,
        dedup_key: Optional[str] = None,
        deduplicate: bool = True,
        council_verdict: Any = "",
        triage_notes: str = "",
        promoted_task_id: str = "",
        issue_id: Optional[str] = None,
        actor: str = "user",
        reason: str = "",
    ) -> dict[str, Any]:
        """Log a new issue or bump an existing active issue with the same fingerprint."""
        clean_title = _normalize_required_text(title, "title")
        clean_category = _normalize_choice(category, VALID_CATEGORIES, "category", default="other")
        clean_urgency = _normalize_choice(urgency, VALID_URGENCIES, "urgency", default="medium")
        clean_status = _normalize_choice(status, VALID_STATUSES, "status", default="open")
        clean_summary = _normalize_text(summary, "summary")
        clean_details = _normalize_text(details, "details")
        clean_proposed_fix = _normalize_text(proposed_fix, "proposed_fix")
        clean_why_it_matters = _normalize_text(why_it_matters, "why_it_matters")
        clean_source_agent = _normalize_text(source_agent, "source_agent")
        clean_source_session_id = _normalize_text(source_session_id, "source_session_id")
        clean_evidence_refs = _normalize_string_list(evidence_refs, "evidence_refs")
        clean_tags = _normalize_string_list(tags, "tags")
        clean_council_verdict = _normalize_verdict(council_verdict)
        clean_triage_notes = _normalize_text(triage_notes, "triage_notes")
        clean_promoted_task_id = _normalize_text(promoted_task_id, "promoted_task_id")
        if clean_status == "promoted" and not clean_promoted_task_id:
            raise InvalidIssueValueError(
                "promoted_task_id is required when status is 'promoted'."
            )
        effective_project, task_category = self._resolve_project_and_category(project)

        if issue_id is not None:
            clean_issue_id = _normalize_required_text(issue_id, "issue_id")
        else:
            clean_issue_id = None

        fingerprint = _dedupe_fingerprint(
            title=clean_title,
            category=clean_category,
            project=self._dedupe_project_component(effective_project),
            dedup_key=dedup_key,
        )

        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")

            if clean_issue_id is None and deduplicate:
                existing_row = conn.execute(
                    """
                    SELECT * FROM issues
                    WHERE dedup_key = ?
                      AND status IN (?, ?, ?)
                    ORDER BY created_at ASC, id ASC
                    LIMIT 1
                    """,
                    (fingerprint, *DEDUPE_ACTIVE_STATUSES),
                ).fetchone()
                if existing_row is not None:
                    return self._bump_existing_issue(
                        conn,
                        existing_row,
                        now=now,
                        summary=clean_summary,
                        details=clean_details,
                        proposed_fix=clean_proposed_fix,
                        why_it_matters=clean_why_it_matters,
                        source_agent=clean_source_agent,
                        source_session_id=clean_source_session_id,
                        evidence_refs=clean_evidence_refs,
                        tags=clean_tags,
                        council_verdict=clean_council_verdict,
                        triage_notes=clean_triage_notes,
                        actor=actor,
                        reason=reason,
                    )

            if clean_issue_id is not None:
                if conn.execute(
                    "SELECT 1 FROM issues WHERE id = ?", (clean_issue_id,)
                ).fetchone():
                    raise InvalidIssueValueError(
                        f"Issue '{clean_issue_id}' already exists."
                    )
                new_id = clean_issue_id
            else:
                new_id = _generate_issue_id()
                while conn.execute(
                    "SELECT 1 FROM issues WHERE id = ?", (new_id,)
                ).fetchone():
                    new_id = _generate_issue_id()

            conn.execute(
                """
                INSERT INTO issues (
                    id, title, summary, details, proposed_fix, why_it_matters,
                    category, urgency, status, project, task_category,
                    source_agent, source_session_id, evidence_refs, tags,
                    occurrence_count, council_verdict, triage_notes, promoted_task_id,
                    dedup_key, version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    new_id,
                    clean_title,
                    clean_summary,
                    clean_details,
                    clean_proposed_fix,
                    clean_why_it_matters,
                    clean_category,
                    clean_urgency,
                    clean_status,
                    effective_project,
                    task_category,
                    clean_source_agent,
                    clean_source_session_id,
                    _encode_json_value(clean_evidence_refs, "evidence_refs"),
                    _encode_json_value(clean_tags, "tags"),
                    _encode_json_value(clean_council_verdict, "council_verdict"),
                    clean_triage_notes,
                    clean_promoted_task_id,
                    fingerprint,
                    now,
                    now,
                ),
            )
            issue = self._fetch_issue_or_raise(conn, new_id)
            self._append_revision(
                conn,
                new_id,
                issue["version"],
                now,
                actor,
                reason or "created",
                self._initial_changes(issue),
                issue,
            )
            return issue

    create_issue = log_issue

    def _bump_existing_issue(
        self,
        conn: sqlite3.Connection,
        existing_row: sqlite3.Row,
        *,
        now: str,
        summary: str,
        details: str,
        proposed_fix: str,
        why_it_matters: str,
        source_agent: str,
        source_session_id: str,
        evidence_refs: list[str],
        tags: list[str],
        council_verdict: Any,
        triage_notes: str,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        current = self._row_to_issue(existing_row)
        updated = dict(current)
        updated["occurrence_count"] = current["occurrence_count"] + 1
        updated["evidence_refs"] = _merge_lists(current["evidence_refs"], evidence_refs)
        updated["tags"] = _merge_lists(current["tags"], tags)

        for field_name, new_value in (
            ("summary", summary),
            ("details", details),
            ("proposed_fix", proposed_fix),
            ("why_it_matters", why_it_matters),
            ("source_agent", source_agent),
            ("source_session_id", source_session_id),
            ("council_verdict", council_verdict),
            ("triage_notes", triage_notes),
        ):
            if not current[field_name] and new_value not in ("", [], {}):
                updated[field_name] = new_value

        changes = {
            field_name: {"from": current[field_name], "to": updated[field_name]}
            for field_name in MUTABLE_FIELDS
            if current[field_name] != updated[field_name]
        }
        next_version = current["version"] + 1
        updated["version"] = next_version
        updated["updated_at"] = now

        assign_clause = ", ".join(f"{field_name} = ?" for field_name in changes)
        params = [self._db_value(field_name, updated[field_name]) for field_name in changes]
        params.extend([next_version, now, current["id"]])
        conn.execute(
            f"UPDATE issues SET {assign_clause}, version = ?, updated_at = ? WHERE id = ?",
            params,
        )
        issue = self._fetch_issue_or_raise(conn, current["id"])
        self._append_revision(
            conn,
            issue["id"],
            issue["version"],
            now,
            actor,
            reason or "occurred again",
            changes,
            issue,
        )
        return issue

    def get_issue(self, issue_id: str) -> Optional[dict[str, Any]]:
        """Return a single issue dict by ID, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM issues WHERE id = ?", (issue_id,)
            ).fetchone()
            return self._row_to_issue(row) if row is not None else None

    def _update_issue_in_txn(
        self,
        conn: sqlite3.Connection,
        issue_id: str,
        *,
        now: str,
        title: str | _UnsetType = _UNSET,
        summary: str | _UnsetType = _UNSET,
        details: str | _UnsetType = _UNSET,
        proposed_fix: str | _UnsetType = _UNSET,
        why_it_matters: str | _UnsetType = _UNSET,
        category: str | _UnsetType = _UNSET,
        urgency: str | _UnsetType = _UNSET,
        status: str | _UnsetType = _UNSET,
        project: str | _UnsetType = _UNSET,
        source_agent: str | _UnsetType = _UNSET,
        source_session_id: str | _UnsetType = _UNSET,
        evidence_refs: Iterable[str] | str | _UnsetType = _UNSET,
        tags: Iterable[str] | str | _UnsetType = _UNSET,
        occurrence_count: int | _UnsetType = _UNSET,
        council_verdict: Any = _UNSET,
        triage_notes: str | _UnsetType = _UNSET,
        promoted_task_id: str | _UnsetType = _UNSET,
        actor: str = "user",
        reason: str = "",
    ) -> dict[str, Any]:
        row = self._fetch_row_or_raise(conn, issue_id)
        current = self._row_to_issue(row)
        stored_dedup_key = row["dedup_key"]
        proposed = dict(current)

        if not isinstance(title, _UnsetType):
            proposed["title"] = _normalize_required_text(title, "title")
        if not isinstance(summary, _UnsetType):
            proposed["summary"] = _normalize_text(summary, "summary")
        if not isinstance(details, _UnsetType):
            proposed["details"] = _normalize_text(details, "details")
        if not isinstance(proposed_fix, _UnsetType):
            proposed["proposed_fix"] = _normalize_text(proposed_fix, "proposed_fix")
        if not isinstance(why_it_matters, _UnsetType):
            proposed["why_it_matters"] = _normalize_text(
                why_it_matters, "why_it_matters"
            )
        if not isinstance(category, _UnsetType):
            proposed["category"] = _normalize_choice(
                category, VALID_CATEGORIES, "category"
            )
        if not isinstance(urgency, _UnsetType):
            proposed["urgency"] = _normalize_choice(
                urgency, VALID_URGENCIES, "urgency"
            )
        if not isinstance(status, _UnsetType):
            proposed["status"] = _normalize_choice(
                status, VALID_STATUSES, "status"
            )
        if not isinstance(project, _UnsetType):
            effective_project, task_category = self._resolve_project_and_category(
                project
            )
            proposed["project"] = effective_project
            proposed["task_category"] = task_category
        if not isinstance(source_agent, _UnsetType):
            proposed["source_agent"] = _normalize_text(source_agent, "source_agent")
        if not isinstance(source_session_id, _UnsetType):
            proposed["source_session_id"] = _normalize_text(
                source_session_id, "source_session_id"
            )
        if not isinstance(evidence_refs, _UnsetType):
            proposed["evidence_refs"] = _normalize_string_list(
                evidence_refs, "evidence_refs"
            )
        if not isinstance(tags, _UnsetType):
            proposed["tags"] = _normalize_string_list(tags, "tags")
        if not isinstance(occurrence_count, _UnsetType):
            proposed["occurrence_count"] = _normalize_occurrence_count(
                occurrence_count
            )
        if not isinstance(council_verdict, _UnsetType):
            proposed["council_verdict"] = _normalize_verdict(council_verdict)
        if not isinstance(triage_notes, _UnsetType):
            proposed["triage_notes"] = _normalize_text(triage_notes, "triage_notes")
        if not isinstance(promoted_task_id, _UnsetType):
            proposed["promoted_task_id"] = _normalize_text(
                promoted_task_id, "promoted_task_id"
            )

        if proposed["status"] == "promoted" and not proposed["promoted_task_id"]:
            raise InvalidIssueValueError(
                "promoted_task_id is required when status is 'promoted'."
            )

        changes = {
            field_name: {
                "from": current[field_name],
                "to": proposed[field_name],
            }
            for field_name in MUTABLE_FIELDS
            if current[field_name] != proposed[field_name]
        }
        if not changes:
            return current

        values_to_update = {
            field_name: proposed[field_name] for field_name in changes
        }
        dedup_inputs_changed = any(
            field_name in changes for field_name in ("title", "category", "project")
        )
        if dedup_inputs_changed and stored_dedup_key.startswith(
            _DERIVED_DEDUP_PREFIX
        ):
            derived_dedup_key = _dedupe_fingerprint(
                title=proposed["title"],
                category=proposed["category"],
                project=self._dedupe_project_component(proposed["project"]),
                dedup_key=None,
            )
            if derived_dedup_key != stored_dedup_key:
                values_to_update["dedup_key"] = derived_dedup_key

        next_version = current["version"] + 1
        assign_clause = ", ".join(
            f"{field_name} = ?" for field_name in values_to_update
        )
        params = [
            self._db_value(field_name, value)
            for field_name, value in values_to_update.items()
        ]
        params.extend([next_version, now, issue_id])
        conn.execute(
            f"UPDATE issues SET {assign_clause}, version = ?, updated_at = ? WHERE id = ?",
            params,
        )
        issue = self._fetch_issue_or_raise(conn, issue_id)
        self._append_revision(
            conn,
            issue_id,
            issue["version"],
            now,
            actor,
            reason or "updated",
            changes,
            issue,
        )
        return issue

    def update_issue(
        self,
        issue_id: str,
        *,
        title: str | _UnsetType = _UNSET,
        summary: str | _UnsetType = _UNSET,
        details: str | _UnsetType = _UNSET,
        proposed_fix: str | _UnsetType = _UNSET,
        why_it_matters: str | _UnsetType = _UNSET,
        category: str | _UnsetType = _UNSET,
        urgency: str | _UnsetType = _UNSET,
        status: str | _UnsetType = _UNSET,
        project: str | _UnsetType = _UNSET,
        source_agent: str | _UnsetType = _UNSET,
        source_session_id: str | _UnsetType = _UNSET,
        evidence_refs: Iterable[str] | str | _UnsetType = _UNSET,
        tags: Iterable[str] | str | _UnsetType = _UNSET,
        occurrence_count: int | _UnsetType = _UNSET,
        council_verdict: Any = _UNSET,
        triage_notes: str | _UnsetType = _UNSET,
        promoted_task_id: str | _UnsetType = _UNSET,
        actor: str = "user",
        reason: str = "",
    ) -> dict[str, Any]:
        """Update mutable issue fields and append a revision when values change."""
        now = _utc_now_iso()
        now_epoch = time.time()
        touches_promotion = (
            not isinstance(status, _UnsetType)
            or not isinstance(promoted_task_id, _UnsetType)
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if touches_promotion:
                conn.execute(
                    "DELETE FROM issue_promotion_reservations WHERE expires_at <= ?",
                    (now_epoch,),
                )
                res_row = conn.execute(
                    "SELECT token, actor FROM issue_promotion_reservations WHERE issue_id = ?",
                    (issue_id,),
                ).fetchone()
                if res_row is not None:
                    raise IssuePromotionInProgressError(
                        f"Issue '{issue_id}' already has a promotion in progress "
                        f"(actor='{res_row['actor']}')."
                    )
            return self._update_issue_in_txn(
                conn,
                issue_id,
                now=now,
                title=title,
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
                occurrence_count=occurrence_count,
                council_verdict=council_verdict,
                triage_notes=triage_notes,
                promoted_task_id=promoted_task_id,
                actor=actor,
                reason=reason,
            )

    def triage_issue(
        self,
        issue_id: str,
        *,
        council_verdict: Any = _UNSET,
        triage_notes: str | _UnsetType = _UNSET,
        urgency: str | _UnsetType = _UNSET,
        category: str | _UnsetType = _UNSET,
        proposed_fix: str | _UnsetType = _UNSET,
        status: str | _UnsetType = "triaged",
        actor: str = "council",
        reason: str = "triaged",
    ) -> dict[str, Any]:
        """Record council triage verdict, notes, and optional reclassification."""
        kwargs: dict[str, Any] = {
            "status": status,
            "actor": actor,
            "reason": reason,
        }
        optional_fields = {
            "council_verdict": council_verdict,
            "triage_notes": triage_notes,
            "urgency": urgency,
            "category": category,
            "proposed_fix": proposed_fix,
        }
        for field_name, value in optional_fields.items():
            if not isinstance(value, _UnsetType):
                kwargs[field_name] = value
        return self.update_issue(issue_id, **kwargs)

    def reserve_promotion(
        self,
        issue_id: str,
        *,
        actor: str = "agent",
        ttl_seconds: float = DEFAULT_PROMOTION_RESERVATION_TTL_SECONDS,
    ) -> tuple[dict[str, Any], str]:
        """Atomically reserve an unpromoted issue before creating a promoted task."""
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, (int, float))
            or not math.isfinite(ttl_seconds)
            or ttl_seconds <= 0
        ):
            raise InvalidIssueValueError("ttl_seconds must be a finite positive number.")

        now_iso = _utc_now_iso()
        now_epoch = time.time()
        expires_epoch = now_epoch + float(ttl_seconds)
        token = uuid.uuid4().hex
        clean_actor = _normalize_text(actor, "actor") or "agent"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            issue = self._fetch_issue_or_raise(conn, issue_id)
            if issue["status"] == "promoted" and issue["promoted_task_id"]:
                raise IssueAlreadyPromotedError(
                    f"Issue '{issue_id}' is already promoted to task "
                    f"'{issue['promoted_task_id']}'. Pass task_id explicitly to relink."
                )

            conn.execute(
                "DELETE FROM issue_promotion_reservations WHERE expires_at <= ?",
                (now_epoch,),
            )
            existing = conn.execute(
                "SELECT token, actor FROM issue_promotion_reservations WHERE issue_id = ?",
                (issue_id,),
            ).fetchone()
            if existing is not None:
                raise IssuePromotionInProgressError(
                    f"Issue '{issue_id}' already has a promotion in progress "
                    f"(actor='{existing['actor']}')."
                )

            try:
                conn.execute(
                    """
                    INSERT INTO issue_promotion_reservations (
                        issue_id, token, actor, reserved_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (issue_id, token, clean_actor, now_iso, expires_epoch),
                )
            except sqlite3.IntegrityError as exc:
                raise IssuePromotionInProgressError(
                    f"Issue '{issue_id}' already has a promotion in progress."
                ) from exc
            return issue, token

    def release_promotion(self, issue_id: str, reservation_token: str) -> bool:
        """Release a promotion reservation owned by `reservation_token`."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "DELETE FROM issue_promotion_reservations WHERE issue_id = ? AND token = ?",
                (issue_id, reservation_token),
            )
            return cursor.rowcount > 0

    def promote_issue(
        self,
        issue_id: str,
        task_id: str,
        *,
        triage_notes: str | _UnsetType = _UNSET,
        council_verdict: Any = _UNSET,
        actor: str = "user",
        reason: str = "promoted to task",
        reservation_token: Optional[str] = None,
    ) -> dict[str, Any]:
        """Link the issue to a Chronix task and mark it promoted."""
        clean_task_id = _normalize_required_text(task_id, "task_id")
        now = _utc_now_iso()
        now_epoch = time.time()
        kwargs: dict[str, Any] = {
            "status": "promoted",
            "promoted_task_id": clean_task_id,
            "actor": actor,
            "reason": reason,
        }
        if not isinstance(triage_notes, _UnsetType):
            kwargs["triage_notes"] = triage_notes
        if not isinstance(council_verdict, _UnsetType):
            kwargs["council_verdict"] = council_verdict

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._fetch_issue_or_raise(conn, issue_id)
            conn.execute(
                "DELETE FROM issue_promotion_reservations WHERE expires_at <= ?",
                (now_epoch,),
            )
            res_row = conn.execute(
                "SELECT token, actor FROM issue_promotion_reservations WHERE issue_id = ?",
                (issue_id,),
            ).fetchone()

            if reservation_token is not None:
                if res_row is not None and res_row["token"] != reservation_token:
                    raise IssuePromotionInProgressError(
                        f"Issue '{issue_id}' promotion reservation is held by another caller "
                        f"(actor='{res_row['actor']}')."
                    )
                if (
                    res_row is None
                    and current["status"] == "promoted"
                    and current["promoted_task_id"]
                ):
                    raise IssueAlreadyPromotedError(
                        f"Issue '{issue_id}' was already promoted to task "
                        f"'{current['promoted_task_id']}'."
                    )
            elif res_row is not None:
                raise IssuePromotionInProgressError(
                    f"Issue '{issue_id}' already has a promotion in progress "
                    f"(actor='{res_row['actor']}')."
                )

            promoted = self._update_issue_in_txn(conn, issue_id, now=now, **kwargs)
            if reservation_token is not None:
                conn.execute(
                    "DELETE FROM issue_promotion_reservations WHERE issue_id = ? AND token = ?",
                    (issue_id, reservation_token),
                )
            return promoted

    def _project_matches_filter(self, issue: dict[str, Any], project_filter: str) -> bool:
        taxonomy = load_taxonomy(self._registry_path)
        if taxonomy.is_no_project(project_filter):
            return (
                issue["task_category"] == CATEGORY_NO_PROJECT
                or taxonomy.is_no_project(issue["project"])
            )
        issue_project = issue["project"]
        if not issue_project:
            return False
        return (
            taxonomy.canonicalize_project(issue_project).lower()
            == taxonomy.canonicalize_project(project_filter).lower()
        )

    def list_issues(
        self,
        *,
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
    ) -> list[dict[str, Any]]:
        """Return issues matching filters, newest-updated first."""
        where_clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            where_clauses.append("status = ?")
            params.append(_normalize_choice(status, VALID_STATUSES, "status"))
        if category is not None:
            where_clauses.append("category = ?")
            params.append(_normalize_choice(category, VALID_CATEGORIES, "category"))
        if urgency is not None:
            where_clauses.append("urgency = ?")
            params.append(_normalize_choice(urgency, VALID_URGENCIES, "urgency"))
        clean_task_category: Optional[str] = None
        if task_category is not None:
            try:
                clean_task_category = validate_task_category(task_category)
            except ValueError as exc:
                raise InvalidIssueValueError(str(exc)) from exc
            if clean_task_category is not None:
                where_clauses.append("task_category = ?")
                params.append(clean_task_category)
        if source_agent is not None:
            clean_agent = _normalize_text(source_agent, "source_agent")
            if clean_agent:
                where_clauses.append("source_agent = ?")
                params.append(clean_agent)
        if offset < 0:
            raise InvalidIssueValueError("offset must be >= 0.")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise InvalidIssueValueError("limit must be an integer >= 0.")

        sql = "SELECT * FROM issues"
        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)
        sql += " ORDER BY updated_at DESC, created_at DESC, id ASC"

        with self._connect() as conn:
            issues = [
                self._row_to_issue(row)
                for row in conn.execute(sql, params).fetchall()
            ]

        clean_project = (
            _normalize_text(project, "project") if project is not None else ""
        )
        clean_tag = _normalize_text(tag, "tag").lower() if tag is not None else ""
        clean_search = (
            _normalize_text(search, "search").lower() if search is not None else ""
        )

        filtered: list[dict[str, Any]] = []
        for issue in issues:
            if clean_project and not self._project_matches_filter(
                issue, clean_project
            ):
                continue
            if clean_tag and clean_tag not in {
                existing_tag.lower() for existing_tag in issue["tags"]
            }:
                continue
            if clean_search:
                searchable = " ".join(
                    [
                        issue["title"],
                        issue["summary"],
                        issue["details"],
                        issue["proposed_fix"],
                        issue["why_it_matters"],
                        issue["triage_notes"],
                        issue["source_agent"],
                        " ".join(issue["tags"]),
                        " ".join(
                            ref
                            for ref in issue["evidence_refs"]
                            if isinstance(ref, str)
                        ),
                    ]
                ).lower()
                if clean_search not in searchable:
                    continue
            filtered.append(issue)

        if offset:
            filtered = filtered[offset:]
        if limit is not None:
            filtered = filtered[:limit]
        return filtered

    def get_history(self, issue_id: str) -> list[dict[str, Any]]:
        """Return ordered revision history (v1 -> current) for an issue."""
        with self._connect() as conn:
            self._fetch_issue_or_raise(conn, issue_id)
            rows = conn.execute(
                """
                SELECT * FROM issue_revisions
                WHERE issue_id = ?
                ORDER BY version ASC, id ASC
                """,
                (issue_id,),
            ).fetchall()
            return [self._row_to_revision(row) for row in rows]

    def get_stats(self) -> dict[str, Any]:
        """Return aggregate issue counts by status, classification, and project."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM issues").fetchall()
        issues = [self._row_to_issue(row) for row in rows]

        by_status = {value: 0 for value in VALID_STATUSES}
        by_category = {value: 0 for value in VALID_CATEGORIES}
        by_urgency = {value: 0 for value in VALID_URGENCIES}
        by_task_category: dict[str, int] = {
            "directory": 0,
            "non_directory": 0,
            "no_project": 0,
        }
        by_project: dict[str, int] = {}
        total_occurrences = 0
        for issue in issues:
            by_status[issue["status"]] += 1
            by_category[issue["category"]] += 1
            by_urgency[issue["urgency"]] += 1
            by_task_category[issue["task_category"]] = (
                by_task_category.get(issue["task_category"], 0) + 1
            )
            project_key = issue["project"] or "no_project"
            by_project[project_key] = by_project.get(project_key, 0) + 1
            total_occurrences += issue["occurrence_count"]

        return {
            "total": len(issues),
            "total_occurrences": total_occurrences,
            "by_status": by_status,
            "by_category": by_category,
            "by_urgency": by_urgency,
            "by_task_category": by_task_category,
            "by_project": by_project,
        }
