"""SQLite-backed Progressive Subtask Graph & Task Evolution engine.

Models hierarchical tasks (task -> subtask -> sub-subtask), DAG dependency and
discovery edges (`depends_on`, `blocks`, `discovered_from`, `supersedes`), and
an append-only revision log tracking how each node's plan, status, and
structure evolve over time (v1 -> v2 -> ...).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional
from urllib.parse import urlsplit

from chronix.core.delegation import (
    classify_legacy_assignee,
    format_delegation_badge,
    validate_delegation_fields,
    validate_subtask_done_actor,
)
from chronix.core.metadata import normalize_pr_url
from chronix.core.taxonomy import (
    CATEGORY_DIRECTORY,
    CATEGORY_NO_PROJECT,
    CATEGORY_NON_DIRECTORY,
    ProjectTaxonomy,
    VALID_TASK_CATEGORIES,
    classify_project,
    load_taxonomy,
    validate_task_category,
)

DEFAULT_GRAPH_DB_PATH = Path.home() / ".local" / "share" / "chronix" / "task_graph.db"
GRAPH_DB_ENV_VAR = "CHRONIX_GRAPH_DB"

VALID_STATUSES = (
    "pending",
    "in_progress",
    "blocked",
    "done",
    "cancelled",
    "superseded",
)

VALID_EDGE_KINDS = (
    "depends_on",
    "blocks",
    "discovered_from",
    "supersedes",
)

TRACKED_FIELDS = (
    "title",
    "plan",
    "status",
    "parent_id",
    "assignee",
    "delegation_mode",
    "orchestration_provider",
    "orchestration_id",
    "assigned_agent",
    "pr_url",
    "provider_id",
    "provider_session_id",
    "conversation_url",
    "identity_discovery_method",
    "identity_match_score",
    "identity_verified_at",
    "project",
    "task_category",
    "root_task_id",
)

STATUS_ICONS = {
    "pending": "○",
    "in_progress": "◐",
    "blocked": "⊘",
    "done": "●",
    "cancelled": "✕",
    "superseded": "↷",
}


class _UnsetType:
    """Sentinel distinguishing omitted optional update arguments from None."""


_UNSET = _UnsetType()


class GraphError(Exception):
    """Base error for task graph operations."""


class NodeNotFoundError(GraphError):
    """Raised when a referenced node ID does not exist."""


class CycleError(GraphError):
    """Raised when an operation would introduce a cycle in the DAG or parent tree."""


class InvalidValueError(GraphError, ValueError):
    """Raised when a field or edge kind has an invalid value."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_graph_db_path(db_path: Optional[str | Path] = None) -> Path | str:
    """Resolve the SQLite database path from argument, env var, or default."""
    if db_path is not None:
        raw = str(db_path)
    else:
        raw = os.environ.get(GRAPH_DB_ENV_VAR, str(DEFAULT_GRAPH_DB_PATH))
    if raw == ":memory:":
        return ":memory:"
    return Path(raw).expanduser()


def _generate_node_id() -> str:
    return f"n_{uuid.uuid4().hex[:8]}"


class TaskGraphStore:
    """SQLite store for progressive subtask DAGs and append-only revision history."""

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        *,
        providers: Optional[Iterable[Any]] = None,
        registry_path: Optional[str | Path] = None,
    ) -> None:
        resolved = resolve_graph_db_path(db_path)
        self.db_path = resolved
        self._providers = tuple(providers) if providers is not None else None
        self._registry_path = registry_path
        self._memory_conn: Optional[sqlite3.Connection] = None
        if resolved != ":memory:":
            assert isinstance(resolved, Path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _taxonomy(self) -> ProjectTaxonomy:
        return load_taxonomy(self._registry_path)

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

        import os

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
                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY,
                    project TEXT NOT NULL DEFAULT '',
                    task_category TEXT NOT NULL DEFAULT 'directory',
                    root_task_id TEXT,
                    parent_id TEXT REFERENCES nodes(id) ON DELETE SET NULL,
                    discovered_from TEXT REFERENCES nodes(id) ON DELETE SET NULL,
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
                    provider_id TEXT,
                    provider_session_id TEXT,
                    conversation_url TEXT,
                    identity_discovery_method TEXT,
                    identity_match_score REAL,
                    identity_verified_at TEXT,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_nodes_project ON nodes(project);
                CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_id);
                CREATE INDEX IF NOT EXISTS idx_nodes_status ON nodes(status);

                CREATE TABLE IF NOT EXISTS edges (
                    from_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                    to_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (from_id, to_id, kind)
                );

                CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_id);
                CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_id);

                CREATE TABLE IF NOT EXISTS revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    changed_at TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'user',
                    reason TEXT NOT NULL DEFAULT '',
                    changes_json TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_revisions_node ON revisions(node_id, version);

                CREATE TABLE IF NOT EXISTS schema_migrations (
                    name TEXT PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS checklist_submissions (
                    id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                    submitted_by TEXT NOT NULL DEFAULT 'agent',
                    schema_version TEXT NOT NULL,
                    submission_json TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_checklist_submissions_node
                ON checklist_submissions(node_id, created_at DESC);
                """
            )
            if conn.in_transaction:
                conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(nodes)").fetchall()}
            if "raw_prompt" not in cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN raw_prompt TEXT NOT NULL DEFAULT ''")
            if "task_category" not in cols:
                conn.execute(
                    "ALTER TABLE nodes ADD COLUMN task_category TEXT NOT NULL DEFAULT 'directory'"
                )
            if "task_category_inferred" not in cols:
                conn.execute(
                    "ALTER TABLE nodes ADD COLUMN task_category_inferred INTEGER NOT NULL DEFAULT 0"
                )
            for col_name in (
                "delegation_mode",
                "orchestration_provider",
                "orchestration_id",
                "assigned_agent",
                "pr_url",
                "provider_id",
                "provider_session_id",
                "conversation_url",
                "identity_discovery_method",
                "identity_verified_at",
            ):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE nodes ADD COLUMN {col_name} TEXT")
            if "identity_match_score" not in cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN identity_match_score REAL")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_nodes_task_category ON nodes(task_category)"
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_nodes_pr_url_unique
                ON nodes(LOWER(pr_url))
                WHERE pr_url IS NOT NULL AND TRIM(pr_url) != ''
                """
            )
            self._run_legacy_assignee_migration_once(conn)
            self._run_task_category_backfill_once(conn)

    LEGACY_ASSIGNEE_MIGRATION_NAME = "migrate_legacy_assignees_v1"
    TASK_CATEGORY_MIGRATION_NAME = "backfill_task_category_v1"
    TASK_CATEGORY_FALLBACK_MIGRATION_NAME = "backfill_task_category_v1_fallback"

    def _run_task_category_backfill_once(self, conn: sqlite3.Connection) -> int:
        """Backfill task_category for pre-upgrade nodes, allowing fallback-derived rows to reclassify once the registry is loaded."""
        already_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name = ?",
            (self.TASK_CATEGORY_MIGRATION_NAME,),
        ).fetchone()
        if already_applied is not None:
            return 0
        fallback_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name = ?",
            (self.TASK_CATEGORY_FALLBACK_MIGRATION_NAME,),
        ).fetchone()
        taxonomy = self._taxonomy()
        if not taxonomy.loaded_from_file:
            if fallback_applied is not None:
                return 0
            rows = conn.execute("SELECT id, project, task_category FROM nodes").fetchall()
            updated = 0
            for row in rows:
                resolved = taxonomy.classify(row["project"])
                conn.execute(
                    "UPDATE nodes SET task_category = ?, task_category_inferred = 1 WHERE id = ?",
                    (resolved, row["id"]),
                )
                if row["task_category"] != resolved:
                    updated += 1
            conn.execute(
                "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                (self.TASK_CATEGORY_FALLBACK_MIGRATION_NAME, _utc_now_iso()),
            )
            return updated

        if fallback_applied is not None:
            rows = conn.execute(
                "SELECT id, project, task_category FROM nodes WHERE task_category_inferred = 1"
            ).fetchall()
        else:
            rows = conn.execute("SELECT id, project, task_category FROM nodes").fetchall()
        updated = 0
        for row in rows:
            resolved = taxonomy.classify(row["project"])
            conn.execute(
                "UPDATE nodes SET task_category = ?, task_category_inferred = 0 WHERE id = ?",
                (resolved, row["id"]),
            )
            if row["task_category"] != resolved:
                updated += 1
        conn.execute(
            "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
            (self.TASK_CATEGORY_MIGRATION_NAME, _utc_now_iso()),
        )
        return updated

    def _run_legacy_assignee_migration_once(self, conn: sqlite3.Connection) -> int:
        """Run the legacy assignee backfill at most once per database.

        Must be called inside an active write transaction (``BEGIN IMMEDIATE``)
        so concurrent store initializations serialize cleanly without duplicate
        migration work or UNIQUE constraint failures.
        """
        already_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name = ?",
            (self.LEGACY_ASSIGNEE_MIGRATION_NAME,),
        ).fetchone()
        if already_applied is not None:
            return 0
        migrated = self._migrate_legacy_assignees(conn)
        conn.execute(
            "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
            (self.LEGACY_ASSIGNEE_MIGRATION_NAME, _utc_now_iso()),
        )
        return migrated

    def _migrate_legacy_assignees(self, conn: sqlite3.Connection) -> int:
        """Backfill delegation fields for pre-upgrade rows with legacy assignee values."""
        rows = conn.execute(
            """
            SELECT *
            FROM nodes
            WHERE delegation_mode IS NULL
              AND assignee IS NOT NULL
              AND TRIM(assignee) != ''
            """
        ).fetchall()
        migrated = 0
        for row in rows:
            current = self._row_to_node(row)
            classified = classify_legacy_assignee(current["assignee"])
            if classified is None:
                continue
            mode, provider, orch_id, agent = classified
            if mode == "provider_agent":
                provider = current["orchestration_provider"] or provider
                orch_id = current["orchestration_id"] or orch_id
                agent = current["assigned_agent"] or agent
            elif mode == "internal_subagent":
                provider = None
                orch_id = None
                agent = current["assigned_agent"] or agent
            else:
                provider = None
                orch_id = None
                agent = None

            proposed = {
                "delegation_mode": mode,
                "orchestration_provider": provider,
                "orchestration_id": orch_id,
                "assigned_agent": agent,
            }
            changes = {
                field: {"from": current[field], "to": new_val}
                for field, new_val in proposed.items()
                if current[field] != new_val
            }
            if not changes:
                continue

            now = _utc_now_iso()
            next_version = current["version"] + 1
            conn.execute(
                """
                UPDATE nodes
                SET delegation_mode = ?,
                    orchestration_provider = ?,
                    orchestration_id = ?,
                    assigned_agent = ?,
                    version = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (mode, provider, orch_id, agent, next_version, now, current["id"]),
            )
            updated_node = self._fetch_node_or_raise(conn, current["id"])
            conn.execute(
                """
                INSERT INTO revisions (
                    node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    current["id"],
                    next_version,
                    now,
                    "system:migration",
                    "migrated legacy assignee to delegation_mode",
                    json.dumps(changes, sort_keys=True),
                    json.dumps(updated_node, sort_keys=True),
                ),
            )
            migrated += 1
        return migrated

    @staticmethod
    def _normalize_conversation_identity(
        *,
        provider_id: Optional[str],
        provider_session_id: Optional[str],
        conversation_url: Optional[str],
        identity_discovery_method: Optional[str],
        identity_match_score: Optional[float],
        identity_verified_at: Optional[str],
    ) -> dict[str, Any]:
        for field_name, field_value in (
            ("conversation_url", conversation_url),
            ("provider_id", provider_id),
            ("provider_session_id", provider_session_id),
            ("identity_discovery_method", identity_discovery_method),
            ("identity_verified_at", identity_verified_at),
        ):
            if field_value is not None and not isinstance(field_value, str):
                raise InvalidValueError(f"{field_name} must be a string or null.")
        clean_url = conversation_url.strip() if conversation_url else None
        clean_provider = provider_id.strip().lower() if provider_id else None
        clean_session_id = provider_session_id.strip() if provider_session_id else None
        clean_method = identity_discovery_method.strip() if identity_discovery_method else None
        clean_verified_at = identity_verified_at.strip() if identity_verified_at else None
        allowed_methods = {
            None,
            "prompt_similarity",
            "provider_native",
            "active_browser_url",
            "manual_verified",
        }
        if clean_method not in allowed_methods:
            raise InvalidValueError("identity_discovery_method is not supported.")

        if clean_url:
            if len(clean_url) > 2048:
                raise InvalidValueError("conversation_url must not exceed 2048 characters.")
            try:
                parsed = urlsplit(clean_url)
                port = parsed.port
            except ValueError as exc:
                raise InvalidValueError("conversation_url is malformed.") from exc
            if (
                len(clean_url) > 2048
                or parsed.scheme != "https"
                or port not in {None, 443}
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
            ):
                raise InvalidValueError("conversation_url must be a clean HTTPS provider conversation URL.")

            path_parts = [part for part in parsed.path.split("/") if part]
            if parsed.hostname in {"chatgpt.com", "www.chatgpt.com"}:
                if len(path_parts) == 2 and path_parts[0] == "c":
                    derived_provider, derived_session_id = "chatgpt", path_parts[1]
                elif len(path_parts) == 4 and path_parts[0] == "g" and path_parts[2] == "c":
                    derived_provider, derived_session_id = "chatgpt", path_parts[3]
                else:
                    raise InvalidValueError("conversation_url does not identify a ChatGPT conversation.")
            elif parsed.hostname in {"claude.ai", "www.claude.ai"} and len(path_parts) == 2 and path_parts[0] == "chat":
                derived_provider, derived_session_id = "claude", path_parts[1]
            else:
                raise InvalidValueError("conversation_url must identify a ChatGPT or Claude conversation.")

            if clean_provider and clean_provider != derived_provider:
                raise InvalidValueError("provider_id does not match conversation_url.")
            if clean_session_id and clean_session_id != derived_session_id:
                raise InvalidValueError("provider_session_id does not match conversation_url.")
            if (
                len(derived_session_id) > 256
                or re.search(r"[\x00-\x1f\x7f]", derived_session_id)
            ):
                raise InvalidValueError("conversation_url contains an invalid provider session ID.")
            clean_provider = derived_provider
            clean_session_id = derived_session_id
        elif clean_provider or clean_session_id:
            if not clean_provider or not clean_session_id:
                raise InvalidValueError("provider_id and provider_session_id must be supplied together without a URL.")
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", clean_provider):
                raise InvalidValueError("provider_id must be a lowercase provider slug.")
            if len(clean_session_id) > 256:
                raise InvalidValueError("provider_session_id must not exceed 256 characters.")
            if len(clean_session_id) > 256 or re.search(r"[\x00-\x1f\x7f]", clean_session_id):
                raise InvalidValueError("provider_session_id must be at most 256 characters and contain no control characters.")
            if clean_method == "prompt_similarity" or clean_method == "active_browser_url":
                raise InvalidValueError(f"{clean_method} identity requires a conversation_url.")
            if clean_method is None:
                clean_method = "provider_native"
        elif any((clean_method, clean_verified_at)) or identity_match_score is not None:
            raise InvalidValueError("Provider identity verification metadata requires a provider session identity.")
        else:
            return {
                "provider_id": None,
                "provider_session_id": None,
                "conversation_url": None,
                "identity_discovery_method": None,
                "identity_match_score": None,
                "identity_verified_at": None,
            }

        if identity_match_score is not None:
            import math

            try:
                if isinstance(identity_match_score, bool):
                    raise ValueError
                identity_match_score = float(identity_match_score)
            except (TypeError, ValueError, OverflowError) as exc:
                raise InvalidValueError("identity_match_score must be a number between 0 and 1.") from exc
            if not math.isfinite(identity_match_score) or not 0.0 <= identity_match_score <= 1.0:
                raise InvalidValueError("identity_match_score must be between 0 and 1.")
        if clean_method == "prompt_similarity" and (not clean_url or identity_match_score is None):
            raise InvalidValueError("prompt_similarity identity requires a conversation URL and score.")
        if identity_match_score is not None and clean_method != "prompt_similarity":
            raise InvalidValueError("identity_match_score is only valid with prompt_similarity.")
        if clean_verified_at:
            try:
                parsed_verified_at = datetime.fromisoformat(clean_verified_at.replace("Z", "+00:00"))
                if parsed_verified_at.tzinfo is None:
                    raise ValueError("timezone is required")
            except ValueError as exc:
                raise InvalidValueError("identity_verified_at must be a timezone-aware ISO-8601 timestamp.") from exc
        else:
            clean_verified_at = _utc_now_iso()

        return {
            "provider_id": clean_provider,
            "provider_session_id": clean_session_id,
            "conversation_url": clean_url,
            "identity_discovery_method": clean_method or ("manual_verified" if clean_url else "provider_native"),
            "identity_match_score": identity_match_score,
            "identity_verified_at": clean_verified_at,
        }

    @staticmethod
    def _row_to_node(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        return {
            "id": row["id"],
            "project": row["project"],
            "task_category": (
                row["task_category"]
                if "task_category" in keys and row["task_category"]
                else classify_project(row["project"])
            ),
            "root_task_id": row["root_task_id"],
            "parent_id": row["parent_id"],
            "discovered_from": row["discovered_from"],
            "title": row["title"],
            "plan": row["plan"],
            "status": row["status"],
            "assignee": row["assignee"],
            "delegation_mode": row["delegation_mode"] if "delegation_mode" in keys else None,
            "orchestration_provider": (
                row["orchestration_provider"] if "orchestration_provider" in keys else None
            ),
            "orchestration_id": row["orchestration_id"] if "orchestration_id" in keys else None,
            "assigned_agent": row["assigned_agent"] if "assigned_agent" in keys else None,
            "pr_url": row["pr_url"] if "pr_url" in keys else None,
            "provider_id": row["provider_id"] if "provider_id" in keys else None,
            "provider_session_id": row["provider_session_id"] if "provider_session_id" in keys else None,
            "conversation_url": row["conversation_url"] if "conversation_url" in keys else None,
            "identity_discovery_method": row["identity_discovery_method"] if "identity_discovery_method" in keys else None,
            "identity_match_score": row["identity_match_score"] if "identity_match_score" in keys else None,
            "identity_verified_at": row["identity_verified_at"] if "identity_verified_at" in keys else None,
            "version": int(row["version"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_edge(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "from_id": row["from_id"],
            "to_id": row["to_id"],
            "kind": row["kind"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_revision(row: sqlite3.Row) -> dict[str, Any]:
        changes = json.loads(row["changes_json"])
        if isinstance(changes, dict):
            changes.pop("raw_prompt", None)
        snapshot = json.loads(row["snapshot_json"])
        if isinstance(snapshot, dict):
            snapshot.pop("raw_prompt", None)
        return {
            "id": int(row["id"]),
            "node_id": row["node_id"],
            "version": int(row["version"]),
            "changed_at": row["changed_at"],
            "actor": row["actor"],
            "reason": row["reason"],
            "changes": changes,
            "snapshot": snapshot,
        }

    def _fetch_node_or_raise(self, conn: sqlite3.Connection, node_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if row is None:
            raise NodeNotFoundError(f"Node '{node_id}' not found.")
        return self._row_to_node(row)

    def _validate_status(self, status: str) -> None:
        if status not in VALID_STATUSES:
            raise InvalidValueError(
                f"Invalid status '{status}'. Valid statuses: {', '.join(VALID_STATUSES)}"
            )

    def _validate_unique_pr_url(
        self,
        conn: sqlite3.Connection,
        normalized_pr_url: Optional[str],
        *,
        exclude_node_id: Optional[str] = None,
    ) -> None:
        if not normalized_pr_url:
            return
        rows = conn.execute(
            "SELECT id, pr_url FROM nodes WHERE pr_url IS NOT NULL AND TRIM(pr_url) != ''"
        ).fetchall()
        for row in rows:
            if exclude_node_id is not None and row["id"] == exclude_node_id:
                continue
            try:
                existing_norm = normalize_pr_url(row["pr_url"])
            except ValueError:
                existing_norm = row["pr_url"].strip().lower()
            if existing_norm == normalized_pr_url:
                raise InvalidValueError(
                    f"PR URL '{normalized_pr_url}' is already linked to subtask {row['id']}; "
                    f"each feature must have its own PR."
                )

    def _validate_parent_acyclic(
        self, conn: sqlite3.Connection, node_id: str, new_parent_id: Optional[str]
    ) -> None:
        if new_parent_id is None:
            return
        if new_parent_id == node_id:
            raise CycleError(f"Node '{node_id}' cannot be its own parent.")
        self._fetch_node_or_raise(conn, new_parent_id)

        visited: set[str] = {node_id}
        cursor: Optional[str] = new_parent_id
        while cursor is not None:
            if cursor in visited:
                raise CycleError(
                    f"Setting parent of '{node_id}' to '{new_parent_id}' would create a cycle."
                )
            visited.add(cursor)
            row = conn.execute(
                "SELECT parent_id FROM nodes WHERE id = ?", (cursor,)
            ).fetchone()
            cursor = row["parent_id"] if row is not None else None

    def _validate_edge_acyclic(
        self, conn: sqlite3.Connection, from_id: str, to_id: str, kind: str
    ) -> None:
        if from_id == to_id:
            raise CycleError(f"Self-loop '{from_id} --{kind}--> {to_id}' is not allowed.")

        if kind not in ("depends_on", "blocks"):
            return

        # Build unified wait-graph: X -> Y means X waits for Y to finish.
        # - `a depends_on b` => a waits for b (a -> b)
        # - `a blocks b`     => b waits for a (b -> a)
        wait_graph: dict[str, set[str]] = {}
        for row in conn.execute(
            "SELECT from_id, to_id, kind FROM edges WHERE kind IN ('depends_on', 'blocks')"
        ):
            if row["kind"] == "depends_on":
                wait_graph.setdefault(row["from_id"], set()).add(row["to_id"])
            else:
                wait_graph.setdefault(row["to_id"], set()).add(row["from_id"])

        new_waiter, new_prereq = (from_id, to_id) if kind == "depends_on" else (to_id, from_id)

        # Adding new_waiter -> new_prereq creates a cycle iff new_waiter is reachable from new_prereq.
        stack = [new_prereq]
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current == new_waiter:
                raise CycleError(
                    f"Adding edge '{from_id} --{kind}--> {to_id}' would create a dependency cycle."
                )
            if current in seen:
                continue
            seen.add(current)
            stack.extend(wait_graph.get(current, ()))

    def ensure_root_node(
        self,
        root_task_id: str,
        title: str,
        *,
        project: str = "",
        raw_prompt: str,
        actor: str = "maestro",
    ) -> dict[str, Any]:
        """Ensure a Chronix root graph node exists and capture its original prompt once."""
        clean_root_task_id = root_task_id.strip()
        clean_title = title.strip()
        clean_prompt = raw_prompt
        if not clean_root_task_id:
            raise InvalidValueError("root_task_id must not be empty.")
        if not clean_title:
            raise InvalidValueError("Root task title must not be empty.")
        if not clean_prompt.strip():
            raise InvalidValueError("raw_prompt must not be empty.")
        if len(clean_prompt) > 200_000:
            raise InvalidValueError("raw_prompt must not exceed 200000 characters.")

        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, raw_prompt FROM nodes WHERE root_task_id = ? AND parent_id IS NULL ORDER BY created_at",
                (clean_root_task_id,),
            ).fetchall()
            if len(rows) > 1:
                raise InvalidValueError(
                    f"Root task '{clean_root_task_id}' has multiple root graph nodes; refusing to choose one."
                )
            if rows:
                node_id = rows[0]["id"]
                existing_prompt = rows[0]["raw_prompt"] or ""
                if existing_prompt and existing_prompt != clean_prompt:
                    raise InvalidValueError(
                        f"Root task '{clean_root_task_id}' already has a different raw prompt; refusing to overwrite it."
                    )
                if not existing_prompt:
                    cursor = conn.execute(
                        "UPDATE nodes SET raw_prompt = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                        (clean_prompt, now, node_id),
                    )
                    if cursor.rowcount != 1:
                        raise NodeNotFoundError(f"Graph node '{node_id}' was not found.")
                    updated_node = self._fetch_node_or_raise(conn, node_id)
                    conn.execute(
                        """
                        INSERT INTO revisions (
                            node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            node_id,
                            updated_node["version"],
                            now,
                            actor or "maestro",
                            "orchestration prompt intake",
                            json.dumps({"raw_prompt_recorded": {"from": False, "to": True}}, sort_keys=True),
                            json.dumps(updated_node, sort_keys=True),
                        ),
                    )
                    return updated_node
                return self._fetch_node_or_raise(conn, node_id)

            nid = _generate_node_id()
            while conn.execute("SELECT 1 FROM nodes WHERE id = ?", (nid,)).fetchone():
                nid = _generate_node_id()
            effective_project = project.strip() if project else ""
            effective_category = self._taxonomy().classify(effective_project)
            conn.execute(
                """
                INSERT INTO nodes (
                    id, project, task_category, root_task_id, parent_id, discovered_from,
                    title, plan, raw_prompt, status, assignee,
                    delegation_mode, orchestration_provider, orchestration_id, assigned_agent,
                    pr_url, provider_id, provider_session_id, conversation_url,
                    identity_discovery_method, identity_match_score, identity_verified_at,
                    version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, NULL, NULL, ?, '', ?, 'pending', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, 1, ?, ?)
                """,
                (
                    nid,
                    effective_project,
                    effective_category,
                    clean_root_task_id,
                    clean_title,
                    clean_prompt,
                    now,
                    now,
                ),
            )
            node = self._fetch_node_or_raise(conn, nid)
            initial_changes = {
                field: {"from": None, "to": node[field]}
                for field in TRACKED_FIELDS
                if node[field] not in (None, "")
            }
            conn.execute(
                """
                INSERT INTO revisions (
                    node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                ) VALUES (?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    nid,
                    now,
                    actor or "maestro",
                    "orchestration prompt intake",
                    json.dumps(initial_changes, sort_keys=True),
                    json.dumps(node, sort_keys=True),
                ),
            )
            return node

    def get_raw_prompt_for_root_task(self, root_task_id: str) -> str:
        clean_root_task_id = root_task_id.strip()
        if not clean_root_task_id:
            raise InvalidValueError("root_task_id must not be empty.")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT raw_prompt FROM nodes WHERE root_task_id = ? AND parent_id IS NULL ORDER BY created_at",
                (clean_root_task_id,),
            ).fetchall()
        if len(rows) != 1:
            if not rows:
                raise NodeNotFoundError(f"No root graph node found for task '{clean_root_task_id}'.")
            raise InvalidValueError(f"Root task '{clean_root_task_id}' has multiple root graph nodes.")
        return rows[0]["raw_prompt"] or ""

    def _set_raw_prompt(self, node_id: str, raw_prompt: str) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "UPDATE nodes SET raw_prompt = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                (raw_prompt, now, node_id),
            )
            if cursor.rowcount != 1:
                raise NodeNotFoundError(f"Graph node '{node_id}' was not found.")
            updated_node = self._fetch_node_or_raise(conn, node_id)
            conn.execute(
                """
                INSERT INTO revisions (
                    node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node_id,
                    updated_node["version"],
                    now,
                    "system",
                    "raw prompt updated",
                    json.dumps({"raw_prompt_recorded": {"from": None, "to": bool(raw_prompt)}}, sort_keys=True),
                    json.dumps(updated_node, sort_keys=True),
                ),
            )

    def create_node(
        self,
        title: str,
        *,
        project: str = "",
        task_category: Optional[str] = None,
        parent_id: Optional[str] = None,
        discovered_from: Optional[str] = None,
        depends_on: Optional[list[str]] = None,
        root_task_id: Optional[str] = None,
        plan: str = "",
        raw_prompt: str = "",
        status: str = "pending",
        assignee: Optional[str] = None,
        delegation_mode: Optional[str] = None,
        orchestration_provider: Optional[str] = None,
        orchestration_id: Optional[str] = None,
        assigned_agent: Optional[str] = None,
        pr_url: Optional[str] = None,
        provider_id: str | None = None,
        provider_session_id: str | None = None,
        conversation_url: str | None = None,
        identity_discovery_method: str | None = None,
        identity_match_score: float | None = None,
        identity_verified_at: str | None = None,
        actor: str = "user",
        reason: str = "created",
        node_id: Optional[str] = None,
        providers: Optional[Iterable[Any]] = None,
    ) -> dict[str, Any]:
        """Create a new task graph node, optional edges, and its v1 revision."""
        clean_title = title.strip()
        if not clean_title:
            raise InvalidValueError("Node title must not be empty.")
        self._validate_status(status)

        try:
            explicit_category = validate_task_category(task_category)
        except ValueError as exc:
            raise InvalidValueError(str(exc)) from exc

        effective_providers = providers if providers is not None else self._providers
        try:
            if status == "done":
                (
                    clean_mode,
                    clean_provider,
                    clean_orch_id,
                    clean_agent,
                ) = validate_subtask_done_actor(
                    delegation_mode=delegation_mode,
                    orchestration_provider=orchestration_provider,
                    orchestration_id=orchestration_id,
                    assigned_agent=assigned_agent,
                    providers=effective_providers,
                )
            else:
                (
                    clean_mode,
                    clean_provider,
                    clean_orch_id,
                    clean_agent,
                ) = validate_delegation_fields(
                    delegation_mode=delegation_mode,
                    orchestration_provider=orchestration_provider,
                    orchestration_id=orchestration_id,
                    assigned_agent=assigned_agent,
                    providers=effective_providers,
                )
        except ValueError as exc:
            raise InvalidValueError(str(exc)) from exc

        try:
            clean_pr_url = normalize_pr_url(pr_url)
        except ValueError as exc:
            raise InvalidValueError(str(exc)) from exc
        identity_fields = self._normalize_conversation_identity(
            provider_id=provider_id,
            provider_session_id=provider_session_id,
            conversation_url=conversation_url,
            identity_discovery_method=identity_discovery_method,
            identity_match_score=identity_match_score,
            identity_verified_at=identity_verified_at,
        )

        if raw_prompt and (parent_id is not None or not (root_task_id and root_task_id.strip())):
            raise InvalidValueError("raw_prompt may only be stored on root task nodes.")

        now = _utc_now_iso()
        deps = [d.strip() for d in (depends_on or []) if d and d.strip()]

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent_node: Optional[dict[str, Any]] = None
            if parent_id is not None:
                parent_node = self._fetch_node_or_raise(conn, parent_id)
            elif root_task_id and root_task_id.strip():
                existing_root = conn.execute(
                    "SELECT id FROM nodes WHERE root_task_id = ? AND parent_id IS NULL",
                    (root_task_id.strip(),),
                ).fetchone()
                if existing_root is not None:
                    raise InvalidValueError(
                        f"Root task '{root_task_id.strip()}' already has root graph node '{existing_root['id']}'."
                    )
            if discovered_from is not None:
                self._fetch_node_or_raise(conn, discovered_from)
            for dep_id in deps:
                self._fetch_node_or_raise(conn, dep_id)

            taxonomy = self._taxonomy()
            raw_project = project.strip() if project else ""
            if raw_project:
                effective_project = (
                    taxonomy.no_project.sentinel
                    if taxonomy.is_no_project(raw_project)
                    else raw_project
                )
            elif parent_node is not None and explicit_category != CATEGORY_NO_PROJECT:
                effective_project = parent_node["project"]
            else:
                effective_project = ""

            if explicit_category is not None:
                effective_category = explicit_category
            elif not raw_project and parent_node is not None:
                effective_category = parent_node["task_category"]
            else:
                effective_category = taxonomy.classify(effective_project)

            effective_root_task_id = root_task_id
            if effective_root_task_id is None and parent_node is not None:
                effective_root_task_id = parent_node["root_task_id"]

            if node_id is not None:
                nid = node_id.strip()
                if not nid:
                    raise InvalidValueError("node_id must not be empty when provided.")
                if conn.execute("SELECT 1 FROM nodes WHERE id = ?", (nid,)).fetchone():
                    raise InvalidValueError(f"Node '{nid}' already exists.")
            else:
                nid = _generate_node_id()
                while conn.execute("SELECT 1 FROM nodes WHERE id = ?", (nid,)).fetchone():
                    nid = _generate_node_id()

            self._validate_unique_pr_url(conn, clean_pr_url)

            try:
                conn.execute(
                    """
                    INSERT INTO nodes (
                        id, project, task_category, root_task_id, parent_id, discovered_from,
                        title, plan, raw_prompt, status, assignee,
                        delegation_mode, orchestration_provider, orchestration_id, assigned_agent,
                        pr_url, provider_id, provider_session_id, conversation_url,
                        identity_discovery_method, identity_match_score, identity_verified_at,
                        version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        nid,
                        effective_project,
                        effective_category,
                        effective_root_task_id,
                        parent_id,
                        discovered_from,
                        clean_title,
                        plan or "",
                        raw_prompt or "",
                        status,
                        assignee,
                        clean_mode,
                        clean_provider,
                        clean_orch_id,
                        clean_agent,
                        clean_pr_url,
                        identity_fields["provider_id"],
                        identity_fields["provider_session_id"],
                        identity_fields["conversation_url"],
                        identity_fields["identity_discovery_method"],
                        identity_fields["identity_match_score"],
                        identity_fields["identity_verified_at"],
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if clean_pr_url:
                    self._validate_unique_pr_url(conn, clean_pr_url)
                raise InvalidValueError(str(exc)) from exc

            for dep_id in deps:
                self._validate_edge_acyclic(conn, nid, dep_id, "depends_on")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO edges (from_id, to_id, kind, created_at)
                    VALUES (?, ?, 'depends_on', ?)
                    """,
                    (nid, dep_id, now),
                )

            if discovered_from is not None:
                self._validate_edge_acyclic(conn, nid, discovered_from, "discovered_from")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO edges (from_id, to_id, kind, created_at)
                    VALUES (?, ?, 'discovered_from', ?)
                    """,
                    (nid, discovered_from, now),
                )

            node = self._fetch_node_or_raise(conn, nid)
            initial_changes = {
                field: {"from": None, "to": node[field]}
                for field in TRACKED_FIELDS
                if node[field] not in (None, "")
            }
            conn.execute(
                """
                INSERT INTO revisions (
                    node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                ) VALUES (?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    nid,
                    now,
                    actor or "user",
                    reason or "created",
                    json.dumps(initial_changes, sort_keys=True),
                    json.dumps(node, sort_keys=True),
                ),
            )
            return node

    def update_node(
        self,
        node_id: str,
        *,
        title: str | _UnsetType = _UNSET,
        plan: str | _UnsetType = _UNSET,
        status: str | _UnsetType = _UNSET,
        parent_id: Optional[str] | _UnsetType = _UNSET,
        assignee: Optional[str] | _UnsetType = _UNSET,
        delegation_mode: Optional[str] | _UnsetType = _UNSET,
        orchestration_provider: Optional[str] | _UnsetType = _UNSET,
        orchestration_id: Optional[str] | _UnsetType = _UNSET,
        assigned_agent: Optional[str] | _UnsetType = _UNSET,
        pr_url: Optional[str] | _UnsetType = _UNSET,
        provider_id: str | None | _UnsetType = _UNSET,
        provider_session_id: str | None | _UnsetType = _UNSET,
        conversation_url: str | None | _UnsetType = _UNSET,
        identity_discovery_method: str | None | _UnsetType = _UNSET,
        identity_match_score: float | None | _UnsetType = _UNSET,
        identity_verified_at: str | None | _UnsetType = _UNSET,
        project: str | _UnsetType = _UNSET,
        task_category: Optional[str] | _UnsetType = _UNSET,
        root_task_id: Optional[str] | _UnsetType = _UNSET,
        checklist: Optional[dict[str, Any]] = None,
        reason: str = "",
        actor: str = "user",
        providers: Optional[Iterable[Any]] = None,
    ) -> dict[str, Any]:
        """Update tracked fields on a node, bump version, and append a revision diff."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._fetch_node_or_raise(conn, node_id)

            proposed: dict[str, Any] = {}
            if not isinstance(title, _UnsetType):
                clean_title = title.strip()
                if not clean_title:
                    raise InvalidValueError("Node title must not be empty.")
                proposed["title"] = clean_title
            if not isinstance(plan, _UnsetType):
                proposed["plan"] = plan if plan is not None else ""
            if not isinstance(status, _UnsetType):
                self._validate_status(status)
                proposed["status"] = status
            if not isinstance(parent_id, _UnsetType):
                self._validate_parent_acyclic(conn, node_id, parent_id)
                proposed["parent_id"] = parent_id
            if not isinstance(assignee, _UnsetType):
                proposed["assignee"] = assignee
            taxonomy = self._taxonomy()
            if not isinstance(project, _UnsetType):
                raw_proj = project.strip() if project else ""
                proposed["project"] = (
                    taxonomy.no_project.sentinel
                    if raw_proj and taxonomy.is_no_project(raw_proj)
                    else raw_proj
                )
            if not isinstance(task_category, _UnsetType):
                if task_category is None or (isinstance(task_category, str) and not task_category.strip()):
                    proposed["task_category"] = taxonomy.classify(
                        proposed.get("project", current["project"])
                    )
                else:
                    try:
                        clean_cat = validate_task_category(task_category)
                    except ValueError as exc:
                        raise InvalidValueError(str(exc)) from exc
                    assert clean_cat is not None
                    proposed["task_category"] = clean_cat
            elif "project" in proposed and proposed["project"] != current["project"]:
                proposed["task_category"] = taxonomy.classify(proposed["project"])
            if not isinstance(root_task_id, _UnsetType):
                proposed["root_task_id"] = root_task_id
            if not isinstance(pr_url, _UnsetType):
                try:
                    clean_pr_url = normalize_pr_url(pr_url)
                except ValueError as exc:
                    raise InvalidValueError(str(exc)) from exc
                self._validate_unique_pr_url(conn, clean_pr_url, exclude_node_id=node_id)
                proposed["pr_url"] = clean_pr_url

            identity_arguments = {
                "provider_id": provider_id,
                "provider_session_id": provider_session_id,
                "conversation_url": conversation_url,
                "identity_discovery_method": identity_discovery_method,
                "identity_match_score": identity_match_score,
                "identity_verified_at": identity_verified_at,
            }
            if any(not isinstance(value, _UnsetType) for value in identity_arguments.values()):
                current_identity = {
                    key: current[key]
                    for key in identity_arguments
                }
                current_identity.update(
                    {
                        key: value
                        for key, value in identity_arguments.items()
                        if not isinstance(value, _UnsetType)
                    }
                )
                if not isinstance(conversation_url, _UnsetType):
                    if isinstance(provider_id, _UnsetType):
                        current_identity["provider_id"] = None
                    if isinstance(provider_session_id, _UnsetType):
                        current_identity["provider_session_id"] = None
                    new_clean_url = (
                        conversation_url.strip()
                        if isinstance(conversation_url, str) and conversation_url.strip()
                        else None
                    )
                    url_changed = new_clean_url != current["conversation_url"]
                    if not new_clean_url or url_changed:
                        if isinstance(identity_discovery_method, _UnsetType):
                            current_identity["identity_discovery_method"] = None
                        if isinstance(identity_match_score, _UnsetType):
                            current_identity["identity_match_score"] = None
                        if isinstance(identity_verified_at, _UnsetType):
                            current_identity["identity_verified_at"] = None
                if (
                    not isinstance(identity_discovery_method, _UnsetType)
                    and identity_discovery_method != "prompt_similarity"
                    and isinstance(identity_match_score, _UnsetType)
                ):
                    current_identity["identity_match_score"] = None
                proposed.update(self._normalize_conversation_identity(**current_identity))

            # Compute resulting delegation fields (clearing provider/orch_id if
            # explicitly switching away from provider_agent to human/internal_subagent
            # unless caller explicitly supplied them).
            raw_mode = (
                current["delegation_mode"]
                if isinstance(delegation_mode, _UnsetType)
                else delegation_mode
            )
            raw_provider = (
                current["orchestration_provider"]
                if isinstance(orchestration_provider, _UnsetType)
                else orchestration_provider
            )
            raw_orch_id = (
                current["orchestration_id"]
                if isinstance(orchestration_id, _UnsetType)
                else orchestration_id
            )
            raw_agent = (
                current["assigned_agent"]
                if isinstance(assigned_agent, _UnsetType)
                else assigned_agent
            )

            if (
                not isinstance(delegation_mode, _UnsetType)
                and raw_mode in ("human", "internal_subagent", None)
            ):
                if isinstance(orchestration_provider, _UnsetType):
                    raw_provider = None
                if isinstance(orchestration_id, _UnsetType):
                    raw_orch_id = None

            resulting_status = proposed.get("status", current["status"])
            effective_providers = providers if providers is not None else self._providers

            delegation_touched = any(
                not isinstance(v, _UnsetType)
                for v in (delegation_mode, orchestration_provider, orchestration_id, assigned_agent)
            )
            transitioning_to_done = current["status"] != "done" and resulting_status == "done"

            try:
                if transitioning_to_done or (
                    resulting_status == "done" and delegation_touched
                ):
                    (
                        clean_mode,
                        clean_provider,
                        clean_orch_id,
                        clean_agent,
                    ) = validate_subtask_done_actor(
                        delegation_mode=raw_mode,
                        orchestration_provider=raw_provider,
                        orchestration_id=raw_orch_id,
                        assigned_agent=raw_agent,
                        providers=effective_providers,
                    )
                elif delegation_touched:
                    (
                        clean_mode,
                        clean_provider,
                        clean_orch_id,
                        clean_agent,
                    ) = validate_delegation_fields(
                        delegation_mode=raw_mode,
                        orchestration_provider=raw_provider,
                        orchestration_id=raw_orch_id,
                        assigned_agent=raw_agent,
                        providers=effective_providers,
                    )
                else:
                    clean_mode = current["delegation_mode"]
                    clean_provider = current["orchestration_provider"]
                    clean_orch_id = current["orchestration_id"]
                    clean_agent = current["assigned_agent"]
            except ValueError as exc:
                raise InvalidValueError(str(exc)) from exc

            if delegation_touched or clean_mode != current["delegation_mode"]:
                proposed["delegation_mode"] = clean_mode
                proposed["orchestration_provider"] = clean_provider
                proposed["orchestration_id"] = clean_orch_id
                proposed["assigned_agent"] = clean_agent

            # Checklist submission & conditional verification gate before agent done
            checklist_to_store: tuple[dict[str, Any], dict[str, Any]] | None = None
            if transitioning_to_done or checklist is not None:
                from chronix.core.checklist import (
                    ChecklistValidationError,
                    validate_checklist_submission,
                )

                effective_node = {
                    **current,
                    **proposed,
                    "delegation_mode": clean_mode,
                    "orchestration_provider": clean_provider,
                    "orchestration_id": clean_orch_id,
                    "assigned_agent": clean_agent,
                }
                child_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM nodes WHERE parent_id = ?",
                    (node_id,),
                ).fetchone()["c"]
                has_children = bool(child_count > 0)

                if checklist is not None:
                    try:
                        report = validate_checklist_submission(
                            checklist,
                            node=effective_node,
                            has_children=has_children,
                        )
                    except ChecklistValidationError as exc:
                        raise InvalidValueError(str(exc)) from exc
                    checklist_to_store = (checklist, report)
                elif transitioning_to_done and clean_mode in (
                    "provider_agent",
                    "internal_subagent",
                ):
                    latest_row = conn.execute(
                        """
                        SELECT submission_json
                        FROM checklist_submissions
                        WHERE node_id = ?
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (node_id,),
                    ).fetchone()
                    if latest_row is None:
                        raise InvalidValueError(
                            f"Cannot mark agent-completed node '{node_id}' done without a "
                            f"validated checklist submission. Submit via `graph_submit_checklist` "
                            f"/ `chronix graph checklist submit {node_id}` or pass `checklist` inline."
                        )
                    try:
                        stored_sub = json.loads(latest_row["submission_json"])
                        validate_checklist_submission(
                            stored_sub,
                            node=effective_node,
                            has_children=has_children,
                        )
                    except (ValueError, ChecklistValidationError) as exc:
                        raise InvalidValueError(
                            f"Stored checklist for node '{node_id}' is no longer valid "
                            f"against current node state: {exc}"
                        ) from exc

            changes: dict[str, dict[str, Any]] = {}
            for field, new_val in proposed.items():
                old_val = current[field]
                if old_val != new_val:
                    changes[field] = {"from": old_val, "to": new_val}

            if not changes:
                if not isinstance(task_category, _UnsetType):
                    conn.execute(
                        "UPDATE nodes SET task_category_inferred = 0 WHERE id = ?",
                        (node_id,),
                    )
                return current

            now = _utc_now_iso()
            if checklist_to_store is not None:
                sub_payload, rep_payload = checklist_to_store
                sub_id = f"chk_{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO checklist_submissions (
                        id, node_id, submitted_by, schema_version,
                        submission_json, report_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sub_id,
                        node_id,
                        actor or "agent",
                        rep_payload.get("schema_version", "1.0"),
                        json.dumps(sub_payload, sort_keys=True),
                        json.dumps(rep_payload, sort_keys=True),
                        now,
                    ),
                )
            next_version = current["version"] + 1
            updated_values = {**current, **proposed, "version": next_version, "updated_at": now}

            try:
                conn.execute(
                    """
                    UPDATE nodes
                    SET title = ?,
                        plan = ?,
                        status = ?,
                        parent_id = ?,
                        assignee = ?,
                        delegation_mode = ?,
                        orchestration_provider = ?,
                        orchestration_id = ?,
                        assigned_agent = ?,
                        pr_url = ?,
                        provider_id = ?,
                        provider_session_id = ?,
                        conversation_url = ?,
                        identity_discovery_method = ?,
                        identity_match_score = ?,
                        identity_verified_at = ?,
                        project = ?,
                        task_category = ?,
                        task_category_inferred = CASE WHEN ? THEN 0 ELSE task_category_inferred END,
                        root_task_id = ?,
                        version = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        updated_values["title"],
                        updated_values["plan"],
                        updated_values["status"],
                        updated_values["parent_id"],
                        updated_values["assignee"],
                        updated_values["delegation_mode"],
                        updated_values["orchestration_provider"],
                        updated_values["orchestration_id"],
                        updated_values["assigned_agent"],
                        updated_values["pr_url"],
                        updated_values["provider_id"],
                        updated_values["provider_session_id"],
                        updated_values["conversation_url"],
                        updated_values["identity_discovery_method"],
                        updated_values["identity_match_score"],
                        updated_values["identity_verified_at"],
                        updated_values["project"],
                        updated_values["task_category"],
                        1 if not isinstance(task_category, _UnsetType) else 0,
                        updated_values["root_task_id"],
                        next_version,
                        now,
                        node_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if updated_values.get("pr_url"):
                    self._validate_unique_pr_url(
                        conn, updated_values["pr_url"], exclude_node_id=node_id
                    )
                raise InvalidValueError(str(exc)) from exc

            updated_node = self._fetch_node_or_raise(conn, node_id)
            conn.execute(
                """
                INSERT INTO revisions (
                    node_id, version, changed_at, actor, reason, changes_json, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node_id,
                    next_version,
                    now,
                    actor or "user",
                    reason or "",
                    json.dumps(changes, sort_keys=True),
                    json.dumps(updated_node, sort_keys=True),
                ),
            )
            return updated_node

    def add_edge(self, from_id: str, to_id: str, kind: str) -> dict[str, Any]:
        """Add a directed edge between two nodes, enforcing DAG acyclicity."""
        if kind not in VALID_EDGE_KINDS:
            raise InvalidValueError(
                f"Invalid edge kind '{kind}'. Valid kinds: {', '.join(VALID_EDGE_KINDS)}"
            )

        now = _utc_now_iso()
        with self._connect() as conn:
            self._fetch_node_or_raise(conn, from_id)
            self._fetch_node_or_raise(conn, to_id)
            self._validate_edge_acyclic(conn, from_id, to_id, kind)

            existing = conn.execute(
                "SELECT * FROM edges WHERE from_id = ? AND to_id = ? AND kind = ?",
                (from_id, to_id, kind),
            ).fetchone()
            if existing is not None:
                return self._row_to_edge(existing)

            conn.execute(
                """
                INSERT INTO edges (from_id, to_id, kind, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (from_id, to_id, kind, now),
            )
            row = conn.execute(
                "SELECT * FROM edges WHERE from_id = ? AND to_id = ? AND kind = ?",
                (from_id, to_id, kind),
            ).fetchone()
            assert row is not None
            return self._row_to_edge(row)

    def get_node(self, node_id: str) -> Optional[dict[str, Any]]:
        """Return a single node dict by ID, or None if not found."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
            return self._row_to_node(row) if row is not None else None

    def get_subtasks(self, root_task_id: str) -> list[dict[str, Any]]:
        """Return all graph subtasks linked to ``root_task_id``."""
        clean_id = (root_task_id or "").strip()
        if not clean_id:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM nodes WHERE root_task_id = ? ORDER BY created_at ASC, id ASC",
                (clean_id,),
            ).fetchall()
            return [self._row_to_node(row) for row in rows]

    def get_incomplete_subtasks(self, root_task_id: str) -> list[dict[str, Any]]:
        """Return graph subtasks linked to ``root_task_id`` whose status is not 'done'."""
        clean_id = (root_task_id or "").strip()
        if not clean_id:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM nodes
                WHERE root_task_id = ? AND status != 'done'
                ORDER BY created_at ASC, id ASC
                """,
                (clean_id,),
            ).fetchall()
            return [self._row_to_node(row) for row in rows]

    def format_incomplete_subtasks_error(self, root_task_id: str) -> Optional[str]:
        """Return a clear error message if ``root_task_id`` has incomplete subtasks, else None."""
        all_subtasks = self.get_subtasks(root_task_id)
        if not all_subtasks:
            return None
        incomplete = [n for n in all_subtasks if n["status"] != "done"]
        if not incomplete:
            return None
        preview_items = [f"{n['id']} [{n['status']}]" for n in incomplete[:3]]
        if len(incomplete) > 3:
            preview_items.append(f"+{len(incomplete) - 3} more")
        preview = ", ".join(preview_items)
        return (
            f"Cannot mark task '{root_task_id}' done: "
            f"{len(incomplete)} of {len(all_subtasks)} subtasks are not done yet ({preview})."
        )

    @staticmethod
    def _node_matches_project(
        node: dict[str, Any],
        project_filter: str,
        taxonomy: ProjectTaxonomy,
    ) -> bool:
        if taxonomy.is_no_project(project_filter):
            return node.get("task_category") == CATEGORY_NO_PROJECT or taxonomy.is_no_project(
                node.get("project")
            )
        non_dir = taxonomy.find_non_dir_project(project_filter)
        if non_dir is not None:
            node_proj = (node.get("project") or "").strip().lower()
            candidates = {non_dir.name.lower(), non_dir.label.lower(), project_filter.strip().lower()}
            if non_dir.google_docs_tab:
                candidates.add(non_dir.google_docs_tab.strip().lower())
            return node_proj in candidates
        return node.get("project") == project_filter

    def get_graph(
        self,
        *,
        project: Optional[str] = None,
        root_id: Optional[str] = None,
        task_category: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return nodes (with recursive progress rollups), edges, and summary counts."""
        try:
            clean_category = validate_task_category(task_category)
        except ValueError as exc:
            raise InvalidValueError(str(exc)) from exc

        with self._connect() as conn:
            all_nodes = [
                self._row_to_node(row)
                for row in conn.execute("SELECT * FROM nodes ORDER BY created_at ASC, id ASC")
            ]
            all_edges = [
                self._row_to_edge(row)
                for row in conn.execute("SELECT * FROM edges ORDER BY created_at ASC")
            ]

        taxonomy = self._taxonomy()
        nodes_by_id = {n["id"]: n for n in all_nodes}
        children_by_parent: dict[Optional[str], list[str]] = {}
        for n in all_nodes:
            children_by_parent.setdefault(n["parent_id"], []).append(n["id"])

        # Compute recursive leaf-unit progress rollups for every node in the full tree.
        rollup_cache: dict[str, tuple[int, int]] = {}

        def _compute_rollup(nid: str, visiting: set[str]) -> tuple[int, int]:
            if nid in rollup_cache:
                return rollup_cache[nid]
            if nid in visiting:
                return (0, 0)
            visiting.add(nid)
            children = children_by_parent.get(nid, [])
            if not children:
                done = 1 if nodes_by_id[nid]["status"] == "done" else 0
                result = (done, 1)
            else:
                done_sum = 0
                total_sum = 0
                for child_id in children:
                    c_done, c_total = _compute_rollup(child_id, visiting)
                    done_sum += c_done
                    total_sum += c_total
                result = (done_sum, total_sum)
            visiting.remove(nid)
            rollup_cache[nid] = result
            return result

        for nid in nodes_by_id:
            _compute_rollup(nid, set())

        # Determine selected node IDs based on root_id, project, and task_category filters.
        selected_ids: set[str]
        if root_id is not None:
            if root_id not in nodes_by_id:
                raise NodeNotFoundError(f"Node '{root_id}' not found.")
            selected_ids = set()
            stack = [root_id]
            while stack:
                curr = stack.pop()
                if curr in selected_ids:
                    continue
                selected_ids.add(curr)
                stack.extend(children_by_parent.get(curr, []))
        else:
            selected_ids = set(nodes_by_id.keys())

        if project is not None and project != "":
            selected_ids = {
                nid
                for nid in selected_ids
                if self._node_matches_project(nodes_by_id[nid], project, taxonomy)
            }

        if clean_category is not None:
            selected_ids = {
                nid
                for nid in selected_ids
                if nodes_by_id[nid]["task_category"] == clean_category
            }

        # Build dependency / blocking maps across the full graph so every node
        # clearly exposes whether it is ready to run in parallel vs blocked.
        status_by_id = {n["id"]: n["status"] for n in all_nodes}
        prereqs_by_node: dict[str, set[str]] = {}
        blocks_by_node: dict[str, set[str]] = {}
        for edge in all_edges:
            if edge["kind"] == "depends_on":
                prereqs_by_node.setdefault(edge["from_id"], set()).add(edge["to_id"])
                blocks_by_node.setdefault(edge["to_id"], set()).add(edge["from_id"])
            elif edge["kind"] == "blocks":
                prereqs_by_node.setdefault(edge["to_id"], set()).add(edge["from_id"])
                blocks_by_node.setdefault(edge["from_id"], set()).add(edge["to_id"])

        enriched_nodes: list[dict[str, Any]] = []
        status_counts = {s: 0 for s in VALID_STATUSES}
        category_counts = {c: 0 for c in VALID_TASK_CATEGORIES}
        ready_count = 0
        for n in all_nodes:
            if n["id"] not in selected_ids:
                continue
            done_count, total_count = rollup_cache[n["id"]]
            pct = round((done_count / total_count) * 100.0, 1) if total_count > 0 else 0.0
            prereqs = sorted(prereqs_by_node.get(n["id"], set()))
            blocking = sorted(blocks_by_node.get(n["id"], set()))
            blocked_by = [pid for pid in prereqs if status_by_id.get(pid) != "done"]
            is_ready = n["status"] == "pending" and len(blocked_by) == 0
            is_blocked = n["status"] == "blocked" or (
                n["status"] in ("pending", "in_progress") and len(blocked_by) > 0
            )
            if is_ready:
                ready_count += 1
            enriched = {
                **n,
                "done_count": done_count,
                "total_count": total_count,
                "percent_complete": pct,
                "child_count": len(children_by_parent.get(n["id"], [])),
                "depends_on": prereqs,
                "blocks": blocking,
                "blocked_by": blocked_by,
                "is_ready": is_ready,
                "is_blocked": is_blocked,
            }
            enriched_nodes.append(enriched)
            status_counts[n["status"]] = status_counts.get(n["status"], 0) + 1
            cat = n["task_category"]
            category_counts[cat] = category_counts.get(cat, 0) + 1

        filtered_edges = [
            e
            for e in all_edges
            if e["from_id"] in selected_ids and e["to_id"] in selected_ids
        ]

        total_nodes = len(enriched_nodes)
        done_nodes = status_counts["done"]
        summary_pct = round((done_nodes / total_nodes) * 100.0, 1) if total_nodes > 0 else 0.0
        summary = {
            "total": total_nodes,
            **status_counts,
            "by_category": category_counts,
            "ready": ready_count,
            "percent_complete": summary_pct,
        }

        return {
            "nodes": enriched_nodes,
            "edges": filtered_edges,
            "summary": summary,
        }

    def get_ready_nodes(
        self,
        *,
        project: Optional[str] = None,
        task_category: Optional[str] = None,
        root_task_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Return pending executable nodes whose prerequisites are all done and not blocked."""
        try:
            clean_category = validate_task_category(task_category)
        except ValueError as exc:
            raise InvalidValueError(str(exc)) from exc

        with self._connect() as conn:
            all_nodes = [
                self._row_to_node(row)
                for row in conn.execute("SELECT * FROM nodes ORDER BY created_at ASC, id ASC")
            ]
            all_edges = [
                self._row_to_edge(row)
                for row in conn.execute("SELECT * FROM edges")
            ]

        taxonomy = self._taxonomy()
        status_by_id = {n["id"]: n["status"] for n in all_nodes}
        children_by_parent: dict[str, list[dict[str, Any]]] = {}
        for n in all_nodes:
            pid = n.get("parent_id")
            if pid:
                children_by_parent.setdefault(pid, []).append(n)
        prereqs_by_node: dict[str, set[str]] = {}
        for edge in all_edges:
            if edge["kind"] == "depends_on":
                prereqs_by_node.setdefault(edge["from_id"], set()).add(edge["to_id"])
            elif edge["kind"] == "blocks":
                prereqs_by_node.setdefault(edge["to_id"], set()).add(edge["from_id"])

        clean_root_task_id = root_task_id.strip() if isinstance(root_task_id, str) and root_task_id.strip() else None

        ready: list[dict[str, Any]] = []
        for node in all_nodes:
            if node["status"] != "pending":
                continue
            # Exclude top-level goal container nodes that have incomplete children not depending on the container itself
            if node.get("parent_id") is None and node.get("root_task_id"):
                node_children = children_by_parent.get(node["id"], [])
                if any(
                    child["status"] not in ("done", "cancelled", "superseded")
                    and node["id"] not in prereqs_by_node.get(child["id"], set())
                    for child in node_children
                ):
                    continue
            if clean_root_task_id is not None and node.get("root_task_id") != clean_root_task_id:
                continue
            if project is not None and project != "":
                if not self._node_matches_project(node, project, taxonomy):
                    continue
            if clean_category is not None and node["task_category"] != clean_category:
                continue
            prereqs = prereqs_by_node.get(node["id"], set())
            if all(status_by_id.get(pid) == "done" for pid in prereqs):
                ready.append(node)
        return ready

    def get_history(self, node_id: str) -> list[dict[str, Any]]:
        """Return ordered revision history (v1 -> current) for a node."""
        with self._connect() as conn:
            self._fetch_node_or_raise(conn, node_id)
            rows = conn.execute(
                "SELECT * FROM revisions WHERE node_id = ? ORDER BY version ASC, id ASC",
                (node_id,),
            ).fetchall()
            return [self._row_to_revision(row) for row in rows]

    def render_tree_text(
        self,
        *,
        root_id: Optional[str] = None,
        project: Optional[str] = None,
        task_category: Optional[str] = None,
    ) -> str:
        """Render an indented Unicode tree with status icons, progress, and version badges."""
        graph = self.get_graph(project=project, root_id=root_id, task_category=task_category)
        nodes = graph["nodes"]
        if not nodes:
            return "(empty graph)"

        nodes_by_id = {n["id"]: n for n in nodes}
        children_by_parent: dict[Optional[str], list[dict[str, Any]]] = {}
        for n in nodes:
            parent_key = n["parent_id"] if n["parent_id"] in nodes_by_id else None
            children_by_parent.setdefault(parent_key, []).append(n)

        roots = children_by_parent.get(None, [])
        if root_id and root_id in nodes_by_id:
            requested_root = nodes_by_id[root_id]
            roots = [requested_root] + [r for r in roots if r["id"] != root_id]

        def _format_node(node: dict[str, Any], parent_node: Optional[dict[str, Any]] = None) -> str:
            icon = STATUS_ICONS.get(node["status"], "?")
            parts = [f"{icon} [{node['id']}]"]
            if node.get("project") and (parent_node is None or node["project"] != parent_node.get("project")):
                parts.append(f"<{node['project']}>")
            elif (
                not node.get("project")
                and node.get("task_category") == CATEGORY_NO_PROJECT
                and parent_node is None
            ):
                parts.append("<no_project>")
            if node.get("root_task_id") and (
                parent_node is None or node["root_task_id"] != parent_node.get("root_task_id")
            ):
                parts.append(f"(task:{node['root_task_id']})")
            parts.append(node["title"])
            if node["child_count"] > 0:
                parts.append(f"({node['done_count']}/{node['total_count']})")
            if node["version"] > 1:
                parts.append(f"v{node['version']}")
            if node.get("task_category") in (CATEGORY_NON_DIRECTORY, CATEGORY_NO_PROJECT) and (
                parent_node is None or node.get("task_category") != parent_node.get("task_category")
            ):
                parts.append(f"[{node['task_category']}]")
            badge = format_delegation_badge(
                delegation_mode=node.get("delegation_mode"),
                orchestration_provider=node.get("orchestration_provider"),
                orchestration_id=node.get("orchestration_id"),
                assigned_agent=node.get("assigned_agent"),
            )
            if badge:
                parts.append(f"[{badge}]")
            if node.get("assignee"):
                parts.append(f"@{node['assignee']}")
            if node.get("blocked_by"):
                parts.append(f"(blocked by {', '.join(node['blocked_by'])})")
            elif node.get("is_ready"):
                parts.append("[ready]")
            return " ".join(parts)

        lines: list[str] = []

        def _walk(
            node: dict[str, Any],
            prefix: str,
            is_last: bool,
            is_root: bool,
            parent_node: Optional[dict[str, Any]] = None,
        ) -> None:
            if is_root:
                lines.append(_format_node(node, parent_node))
                child_prefix = ""
            else:
                connector = "└── " if is_last else "├── "
                lines.append(f"{prefix}{connector}{_format_node(node, parent_node)}")
                child_prefix = prefix + ("    " if is_last else "│   ")

            children = children_by_parent.get(node["id"], [])
            for idx, child in enumerate(children):
                _walk(child, child_prefix, idx == len(children) - 1, is_root=False, parent_node=node)

        for idx, root in enumerate(roots):
            _walk(root, "", idx == len(roots) - 1, is_root=True)

        return "\n".join(lines)

    def export_mermaid(
        self,
        *,
        root_id: Optional[str] = None,
        project: Optional[str] = None,
        task_category: Optional[str] = None,
    ) -> str:
        """Export the graph as a Mermaid `flowchart TD` diagram."""
        graph = self.get_graph(project=project, root_id=root_id, task_category=task_category)
        nodes = graph["nodes"]
        edges = graph["edges"]
        nodes_by_id = {n["id"]: n for n in nodes}

        lines: list[str] = ["flowchart TD"]

        for n in nodes:
            safe_title = n["title"].replace('"', "'").replace("\n", " ")
            extras: list[str] = []
            if n["child_count"] > 0:
                extras.append(f"{n['done_count']}/{n['total_count']}")
            if n["version"] > 1:
                extras.append(f"v{n['version']}")
            suffix = f" ({', '.join(extras)})" if extras else ""
            label = f"{n['id']}: {safe_title}{suffix}"
            lines.append(f'    {n["id"]}["{label}"]')

        # Hierarchy edges
        for n in nodes:
            if n["parent_id"] and n["parent_id"] in nodes_by_id:
                lines.append(f"    {n['parent_id']} --> {n['id']}")

        # Dependency / discovery / supersedes edges
        for e in edges:
            lines.append(f"    {e['from_id']} -.->|{e['kind']}| {e['to_id']}")

        lines.extend(
            [
                "    classDef pending fill:#1e293b,stroke:#94a3b8,color:#f8fafc",
                "    classDef in_progress fill:#1e3a8a,stroke:#60a5fa,color:#eff6ff",
                "    classDef blocked fill:#7f1d1d,stroke:#f87171,color:#fef2f2",
                "    classDef done fill:#14532d,stroke:#4ade80,color:#f0fdf4",
                "    classDef cancelled fill:#374151,stroke:#6b7280,color:#9ca3af",
                "    classDef superseded fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff",
            ]
        )

        for n in nodes:
            lines.append(f"    class {n['id']} {n['status']}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Checklist submission & conditional verification
    # ------------------------------------------------------------------

    def get_checklist_template(self, node_id: str) -> dict[str, Any]:
        """Return a pre-populated checklist submission template for a node."""
        from chronix.core.checklist import build_checklist_template

        with self._connect() as conn:
            node = self._fetch_node_or_raise(conn, node_id)
            child_count = conn.execute(
                "SELECT COUNT(*) AS c FROM nodes WHERE parent_id = ?",
                (node_id,),
            ).fetchone()["c"]
        return build_checklist_template(node, has_children=bool(child_count > 0))

    def submit_checklist(
        self,
        node_id: str,
        submission: dict[str, Any],
        *,
        actor: str = "agent",
    ) -> dict[str, Any]:
        """Validate and persist a checklist submission for a node."""
        from chronix.core.checklist import (
            ChecklistValidationError,
            validate_checklist_submission,
        )

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            node = self._fetch_node_or_raise(conn, node_id)
            child_count = conn.execute(
                "SELECT COUNT(*) AS c FROM nodes WHERE parent_id = ?",
                (node_id,),
            ).fetchone()["c"]
            try:
                report = validate_checklist_submission(
                    submission,
                    node=node,
                    has_children=bool(child_count > 0),
                )
            except ChecklistValidationError as exc:
                raise InvalidValueError(str(exc)) from exc

            sub_id = f"chk_{uuid.uuid4().hex[:8]}"
            now = _utc_now_iso()
            conn.execute(
                """
                INSERT INTO checklist_submissions (
                    id, node_id, submitted_by, schema_version,
                    submission_json, report_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub_id,
                    node_id,
                    actor or "agent",
                    report.get("schema_version", "1.0"),
                    json.dumps(submission, sort_keys=True),
                    json.dumps(report, sort_keys=True),
                    now,
                ),
            )
            conn.commit()
        return {
            "submission_id": sub_id,
            "node_id": node_id,
            "submitted_by": actor or "agent",
            "created_at": now,
            "report": report,
        }

    def get_latest_checklist(self, node_id: str) -> Optional[dict[str, Any]]:
        """Return the most recent validated checklist submission for a node."""
        with self._connect() as conn:
            self._fetch_node_or_raise(conn, node_id)
            row = conn.execute(
                """
                SELECT id, node_id, submitted_by, schema_version,
                       submission_json, report_json, created_at
                FROM checklist_submissions
                WHERE node_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (node_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "submission_id": row["id"],
            "node_id": row["node_id"],
            "submitted_by": row["submitted_by"],
            "schema_version": row["schema_version"],
            "submission": json.loads(row["submission_json"]),
            "report": json.loads(row["report_json"]),
            "created_at": row["created_at"],
        }
