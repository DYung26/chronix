"""HTTP API tests for the Chronix Issue Ledger endpoints."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import Any, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.api.web_service import WebAppService
from chronix.core.issues import ISSUE_DB_ENV_VAR, IssueLedgerStore


@contextmanager
def _issue_api_server(tmp_path: Path):
    registry_path = tmp_path / "registry.yaml"
    registry_path.write_text(
        """version: 2
projects:
  chronix:
    layout: single_repo
    aliases:
      - chx
non_dir_projects:
  life:
    label: "Life"
    description: "Non-directory project"
no_project:
  sentinel: no_project
  aliases: ["_no_project", "none", ""]
""",
        encoding="utf-8",
    )
    store = IssueLedgerStore(
        db_path=tmp_path / "issues.db",
        registry_path=registry_path,
    )
    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(provider, issue_store=store),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", store
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request_json(
    method: str,
    url: str,
    payload: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    request = Request(url, data=data, headers=req_headers, method=method)
    try:
        with urlopen(request) as response:
            return (
                response.status,
                json.loads(response.read().decode("utf-8")),
                dict(response.headers),
            )
    except HTTPError as error:
        return (
            error.code,
            json.loads(error.read().decode("utf-8")),
            dict(error.headers),
        )


def test_create_get_and_deduplicate_issues(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, store):
        status, body, headers = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Slow sync endpoint",
                "summary": "Initial latency spike",
                "category": "slowness",
                "urgency": "high",
                "project": "chronix",
                "source_agent": "codex",
                "evidence_refs": ["log:1"],
                "tags": ["api", "perf"],
            },
            headers={"Origin": "http://localhost:1420"},
        )
        assert status == 201
        assert body["ok"] is True
        assert headers["Access-Control-Allow-Origin"] == "http://localhost:1420"
        assert headers["Access-Control-Allow-Methods"] == "GET, POST, PATCH, DELETE, OPTIONS"

        created = body["issue"]
        issue_id = created["id"]
        assert created["title"] == "Slow sync endpoint"
        assert created["category"] == "slowness"
        assert created["urgency"] == "high"
        assert created["status"] == "open"
        assert created["project"] == "chronix"
        assert created["task_category"] == "directory"
        assert created["occurrence_count"] == 1
        assert created["version"] == 1

        # Deduplicate via case-insensitive project + normalized whitespace title/category
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Slow   sync endpoint",
                "category": "slowness",
                "project": "CHRONIX",
                "evidence_refs": ["log:2"],
                "tags": ["perf", "p1"],
            },
        )
        assert status == 201
        bumped = body["issue"]
        assert bumped["id"] == issue_id
        assert bumped["occurrence_count"] == 2
        assert bumped["evidence_refs"] == ["log:1", "log:2"]
        assert bumped["tags"] == ["api", "perf", "p1"]
        assert bumped["version"] == 2

        # Opt out of deduplication
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Slow sync endpoint",
                "category": "slowness",
                "project": "chronix",
                "deduplicate": False,
            },
        )
        assert status == 201
        assert body["issue"]["id"] != issue_id

        # Fetch single issue
        status, body, _ = _request_json("GET", f"{base_url}/api/issues/{issue_id}")
        assert status == 200
        assert body["ok"] is True
        assert body["issue"]["id"] == issue_id
        assert len(store.get_history(issue_id)) == 2


def test_list_issues_filters_pagination_and_stats(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, _store):
        # Empty stats should not be treated as /api/issues/<id>
        status, stats, _ = _request_json("GET", f"{base_url}/api/issues/stats")
        assert status == 200
        assert stats["ok"] is True
        assert stats["total"] == 0
        assert stats["total_occurrences"] == 0

        _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Timeout in webhook",
                "category": "error",
                "urgency": "critical",
                "project": "chronix",
                "source_agent": "claude",
                "tags": ["webhook", "retry"],
            },
        )
        _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Timeout in webhook",
                "category": "error",
                "urgency": "critical",
                "project": "chronix",
                "source_agent": "claude",
            },
        )
        _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Outdated checklist wording",
                "summary": "Skill guide mentions old flag",
                "category": "stale_skill",
                "urgency": "low",
                "project": "life",
                "source_agent": "codex",
                "tags": ["docs"],
            },
        )
        _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Minor UI jitter",
                "category": "ux_friction",
                "urgency": "petty",
                "tags": ["ui"],
            },
        )

        status, body, _ = _request_json("GET", f"{base_url}/api/issues")
        assert status == 200
        assert body["ok"] is True
        assert body["count"] == 3
        assert len(body["issues"]) == 3

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?project=CHRONIX")
        assert status == 200
        assert body["count"] == 1
        assert body["issues"][0]["title"] == "Timeout in webhook"

        status, body, _ = _request_json(
            "GET", f"{base_url}/api/issues?category=stale_skill&source_agent=codex"
        )
        assert status == 200
        assert body["count"] == 1
        assert body["issues"][0]["task_category"] == "non_directory"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?tag=ui")
        assert status == 200
        assert body["count"] == 1
        assert body["issues"][0]["task_category"] == "no_project"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?search=old%20flag")
        assert status == 200
        assert body["count"] == 1
        assert body["issues"][0]["title"] == "Outdated checklist wording"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?q=webhook")
        assert status == 200
        assert body["count"] == 1
        assert body["issues"][0]["title"] == "Timeout in webhook"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?limit=1&offset=1")
        assert status == 200
        assert body["count"] == 1

        status, stats, _ = _request_json("GET", f"{base_url}/api/issues/stats")
        assert status == 200
        assert stats["ok"] is True
        assert stats["total"] == 3
        assert stats["total_occurrences"] == 4
        assert stats["by_status"]["open"] == 3
        assert stats["by_category"]["error"] == 1
        assert stats["by_category"]["stale_skill"] == 1
        assert stats["by_category"]["ux_friction"] == 1
        assert stats["by_urgency"]["critical"] == 1
        assert stats["by_task_category"] == {
            "directory": 1,
            "non_directory": 1,
            "no_project": 1,
        }
        assert stats["by_project"] == {"chronix": 1, "life": 1, "no_project": 1}


def test_patch_triage_and_promote_issue(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, store):
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Flaky test teardown",
                "category": "error",
                "urgency": "low",
                "project": "chronix",
            },
        )
        assert status == 201
        issue_id = body["issue"]["id"]

        # PATCH updates mutable fields and clears summary cleanly
        status, body, _ = _request_json(
            "PATCH",
            f"{base_url}/api/issues/{issue_id}",
            {
                "details": "Hangs on shutdown when thread is busy",
                "proposed_fix": "Join thread with timeout",
                "tags": ["tests", "flaky"],
                "actor": "tester",
                "reason": "added repro details",
            },
        )
        assert status == 200
        assert body["issue"]["details"] == "Hangs on shutdown when thread is busy"
        assert body["issue"]["proposed_fix"] == "Join thread with timeout"
        assert body["issue"]["tags"] == ["tests", "flaky"]
        assert body["issue"]["version"] == 2

        # POST /api/issues/<id>/triage
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/{issue_id}/triage",
            {
                "council_verdict": {"decision": "promote", "confidence": 0.9},
                "triage_notes": "Confirmed reproducible under load",
                "urgency": "high",
            },
        )
        assert status == 200
        triaged = body["issue"]
        assert triaged["status"] == "triaged"
        assert triaged["urgency"] == "high"
        assert triaged["council_verdict"] == {"decision": "promote", "confidence": 0.9}
        assert triaged["triage_notes"] == "Confirmed reproducible under load"
        assert triaged["version"] == 3

        # POST /api/issues/<id>/promote
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/{issue_id}/promote",
            {
                "task_id": "n_deadbeef",
                "triage_notes": "Promoted to Chronix subtask",
                "actor": "orchestrator",
            },
        )
        assert status == 200
        promoted = body["issue"]
        assert promoted["status"] == "promoted"
        assert promoted["promoted_task_id"] == "n_deadbeef"
        assert promoted["triage_notes"] == "Promoted to Chronix subtask"
        assert promoted["version"] == 4

        history = store.get_history(issue_id)
        assert [rev["version"] for rev in history] == [1, 2, 3, 4]
        assert history[2]["actor"] == "council"
        assert history[3]["actor"] == "orchestrator"


def test_issue_api_error_status_mapping_and_guards(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, _store):
        # 404 on unknown issue for GET/PATCH/triage/promote
        status, body, _ = _request_json("GET", f"{base_url}/api/issues/i_missing")
        assert status == 404
        assert body["error"] == "not_found"

        status, body, _ = _request_json(
            "PATCH", f"{base_url}/api/issues/i_missing", {"title": "Nope"}
        )
        assert status == 404
        assert body["error"] == "not_found"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues/i_missing/triage", {"triage_notes": "x"}
        )
        assert status == 404
        assert body["error"] == "not_found"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues/i_missing/promote", {"task_id": "t_1"}
        )
        assert status == 404
        assert body["error"] == "not_found"

        # 404 on unknown nested routes
        status, body, _ = _request_json("GET", f"{base_url}/api/issues/a/b")
        assert status == 404
        assert body["error"] == "not_found"

        status, body, _ = _request_json("POST", f"{base_url}/api/issues/a/unknown", {})
        assert status == 404
        assert body["error"] == "not_found"

        # 400 validation errors
        status, body, _ = _request_json("POST", f"{base_url}/api/issues", {"title": "   "})
        assert status == 400
        assert body["error"] == "validation_error"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues", {"title": "Bad", "category": "bogus"}
        )
        assert status == 400
        assert body["error"] == "validation_error"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues", {"title": "Bad", "deduplicate": "yes"}
        )
        assert status == 400
        assert body["error"] == "validation_error"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues", {"title": "Bad", "status": "promoted"}
        )
        assert status == 400
        assert body["error"] == "validation_error"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?limit=abc")
        assert status == 400
        assert body["error"] == "validation_error"

        status, body, _ = _request_json("GET", f"{base_url}/api/issues?offset=-1")
        assert status == 400
        assert body["error"] == "validation_error"

        # 409 already_exists on explicit duplicate issue_id
        status, _, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {"issue_id": "i_fixed001", "title": "First"},
        )
        assert status == 201
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {"issue_id": "i_fixed001", "title": "Second"},
        )
        assert status == 409
        assert body["error"] == "already_exists"

        # Promote missing task_id -> 400 missing_fields; blank -> 400 validation_error
        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues/i_fixed001/promote", {}
        )
        assert status == 400
        assert body["error"] == "missing_fields"

        status, body, _ = _request_json(
            "POST", f"{base_url}/api/issues/i_fixed001/promote", {"task_id": "  "}
        )
        assert status == 400
        assert body["error"] == "validation_error"

        # CSRF & content-type guards on mutations
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {"title": "Blocked"},
            headers={"Origin": "https://attacker.example"},
        )
        assert status == 403
        assert body["error"] == "forbidden"

        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {"title": "Wrong CT"},
            headers={"Content-Type": "text/plain"},
        )
        assert status == 415
        assert body["error"] == "unsupported_media_type"


def test_reject_reserved_and_invalid_explicit_issue_ids(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, _store):
        for bad_id in ("stats", "STATS", "  stats  ", "a/b", "bad\x00id", "bad\nid", 123):
            status, body, _ = _request_json(
                "POST",
                f"{base_url}/api/issues",
                {"title": "Colliding ID", "issue_id": bad_id},
            )
            assert status == 400
            assert body["ok"] is False
            assert body["error"] == "validation_error"

        # OPTIONS preflight reports exact supported issue methods
        req = Request(
            f"{base_url}/api/issues",
            headers={"Origin": "http://localhost:1420"},
            method="OPTIONS",
        )
        with urlopen(req) as resp:
            assert resp.status == 204
            assert resp.headers["Access-Control-Allow-Methods"] == "GET, POST, PATCH, DELETE, OPTIONS"

        # Aggregate stats route remains intact and empty
        status, stats, _ = _request_json("GET", f"{base_url}/api/issues/stats")
        assert status == 200
        assert stats["ok"] is True
        assert stats["total"] == 0


def test_issue_routes_return_json_500_on_storage_failure(tmp_path: Path):
    class _BrokenIssueStore:
        def get_stats(self):
            raise sqlite3.OperationalError("database is locked")

        def list_issues(self, **_kwargs):
            raise sqlite3.OperationalError("unable to open database file")

        def get_issue(self, _issue_id: str):
            raise sqlite3.OperationalError("disk I/O error")

        def log_issue(self, _title: str, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        def update_issue(self, _issue_id: str, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        def triage_issue(self, _issue_id: str, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        def promote_issue(self, _issue_id: str, _task_id: str, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(provider, issue_store=_BrokenIssueStore()),  # type: ignore[arg-type]
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        cases = [
            ("GET", "/api/issues/stats", None),
            ("GET", "/api/issues", None),
            ("GET", "/api/issues/i_12345678", None),
            ("POST", "/api/issues", {"title": "Broken write"}),
            ("PATCH", "/api/issues/i_12345678", {"summary": "Broken patch"}),
            ("POST", "/api/issues/i_12345678/triage", {"triage_notes": "Broken triage"}),
            ("POST", "/api/issues/i_12345678/promote", {"task_id": "n_1234"}),
        ]
        for method, path, payload in cases:
            status, body, headers = _request_json(
                method,
                f"{base_url}{path}",
                payload=payload,
                headers={"Origin": "http://localhost:1420"},
            )
            assert status == 500
            assert body["ok"] is False
            assert body["error"] == "internal_error"
            assert headers["Access-Control-Allow-Methods"] == "GET, POST, PATCH, DELETE, OPTIONS"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_demo_mode_isolates_issue_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    real_db = tmp_path / "real_issues.db"
    real_store = IssueLedgerStore(db_path=real_db)
    real_issue = real_store.log_issue("Real user issue", project="chronix")
    monkeypatch.setenv(ISSUE_DB_ENV_VAR, str(real_db))

    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    demo_service = WebAppService(demo_mode=True)
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(provider, web_service=demo_service),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        # Demo server must not expose real issues
        status, listed, _ = _request_json("GET", f"{base_url}/api/issues")
        assert status == 200
        assert listed["count"] == 0

        status, missing, _ = _request_json(
            "GET", f"{base_url}/api/issues/{real_issue['id']}"
        )
        assert status == 404
        assert missing["error"] == "not_found"

        # Writes in demo mode stay isolated from the real DB
        status, created, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {"title": "Demo-only issue", "project": "chronix"},
        )
        assert status == 201
        assert created["ok"] is True

        status, listed_after, _ = _request_json("GET", f"{base_url}/api/issues")
        assert status == 200
        assert listed_after["count"] == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    # Real store remains untouched with only the original issue
    real_issues = real_store.list_issues()
    assert len(real_issues) == 1
    assert real_issues[0]["id"] == real_issue["id"]
