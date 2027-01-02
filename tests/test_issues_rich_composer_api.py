"""Tests for issue attachments, quotes/session_refs, session catalog proxy, and supervisor dispatch."""

from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import Any, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import MAESTRO_DASHBOARD_URL_ENV_VAR, make_handler
from chronix.core.issues import (
    ISSUE_ATTACHMENTS_DIR_ENV_VAR,
    MAX_ATTACHMENT_BYTES,
    IssueLedgerStore,
)


@contextmanager
def _issue_api_server(tmp_path: Path):
    registry_path = tmp_path / "registry.yaml"
    registry_path.write_text(
        """version: 2
projects:
  chronix:
    layout: single_repo
non_dir_projects:
  life:
    label: "Life"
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


@contextmanager
def _mock_maestro_server(
    *,
    sessions_payload: Any = None,
    sessions_status: int = 200,
    dispatch_status: int = 200,
    dispatch_response: Optional[dict[str, Any]] = None,
):
    received_messages: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/api/supervisor/sessions":
                if isinstance(sessions_payload, dict):
                    self._send(sessions_status, sessions_payload)
                else:
                    self._send(sessions_status, {"sessions": sessions_payload or []})
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path == "/api/supervisor/message":
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                data = json.loads(raw.decode("utf-8"))
                received_messages.append(data)
                resp = (
                    dispatch_response
                    if dispatch_response is not None
                    else {"ok": True, "deduped": True, "run_id": "sup-123"}
                )
                self._send(dispatch_status, resp)
                return
            self._send(404, {"error": "not_found"})

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received_messages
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


def _request_raw(
    method: str,
    url: str,
    data: Optional[bytes] = None,
    headers: Optional[dict[str, str]] = None,
) -> tuple[int, bytes, dict[str, str]]:
    request = Request(url, data=data, headers=dict(headers or {}), method=method)
    try:
        with urlopen(request) as response:
            return response.status, response.read(), dict(response.headers)
    except HTTPError as error:
        return error.code, error.read(), dict(error.headers)


def _build_multipart(
    boundary: str,
    *,
    filename: str,
    content: bytes,
    content_type: str,
    issue_id: Optional[str] = None,
) -> bytes:
    parts: list[bytes] = []
    if issue_id is not None:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="issue_id"\r\n\r\n'
            f"{issue_id}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts)


_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_attachment_json_multipart_get_headers_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    custom_att_dir = tmp_path / "custom-attachments"
    monkeypatch.setenv(ISSUE_ATTACHMENTS_DIR_ENV_VAR, str(custom_att_dir))

    with _issue_api_server(tmp_path) as (base_url, store):
        # 1. JSON base64 upload of safe raster PNG (with traversal attempt in filename)
        status, body, headers = _request_json(
            "POST",
            f"{base_url}/api/issues/attachments",
            {
                "filename": "../../evil/shot.png",
                "content_base64": base64.b64encode(_TINY_PNG).decode("ascii"),
                "mime_type": "image/png",
            },
            headers={"Origin": "http://localhost:1420"},
        )
        assert status == 201
        assert body["ok"] is True
        assert "DELETE" in headers["Access-Control-Allow-Methods"]
        png_att = body["attachment"]
        assert png_att["filename"] == "shot.png"
        assert png_att["mime_type"] == "image/png"
        assert png_att["size_bytes"] == len(_TINY_PNG)
        assert png_att["is_image"] is True
        assert png_att["issue_id"] is None
        assert png_att["url"] == f"/api/issues/attachments/{png_att['id']}"

        # File stored strictly inside custom attachments dir
        stored_files = list(custom_att_dir.iterdir())
        assert len(stored_files) == 1
        assert stored_files[0].parent == custom_att_dir.resolve()

        # GET serves safe PNG inline with nosniff
        status, raw, get_headers = _request_raw("GET", f"{base_url}{png_att['url']}")
        assert status == 200
        assert raw == _TINY_PNG
        assert get_headers["X-Content-Type-Options"] == "nosniff"
        assert get_headers["Content-Disposition"].startswith("inline;")

        # 2. Multipart upload of SVG -> MUST be Content-Disposition: attachment (XSS guard)
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        boundary = "----ChronixTestBoundary"
        mp_body = _build_multipart(
            boundary,
            filename="poc.svg",
            content=svg_bytes,
            content_type="image/svg+xml",
        )
        status, raw_resp, _ = _request_raw(
            "POST",
            f"{base_url}/api/issues/attachments",
            data=mp_body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        assert status == 201
        svg_att = json.loads(raw_resp.decode("utf-8"))["attachment"]
        assert svg_att["is_image"] is False

        status, raw, svg_headers = _request_raw("GET", f"{base_url}{svg_att['url']}")
        assert status == 200
        assert raw == svg_bytes
        assert svg_headers["X-Content-Type-Options"] == "nosniff"
        assert svg_headers["Content-Disposition"].startswith("attachment;")

        # 3. HTML upload -> MUST also be attachment + nosniff
        html_bytes = b"<h1>hi</h1>"
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/attachments",
            {
                "filename": "note.html",
                "content_base64": base64.b64encode(html_bytes).decode("ascii"),
                "mime_type": "text/html",
            },
        )
        assert status == 201
        html_att = body["attachment"]
        status, _, html_headers = _request_raw("GET", f"{base_url}{html_att['url']}")
        assert status == 200
        assert html_headers["X-Content-Type-Options"] == "nosniff"
        assert html_headers["Content-Disposition"].startswith("attachment;")

        # 4. Path-traversal rejection on GET and DELETE
        for bad_id in ("..%2Fissues.db", "..", "a%2Fb", "a%5Cb"):
            st_get, _, _ = _request_raw("GET", f"{base_url}/api/issues/attachments/{bad_id}")
            assert st_get in (400, 404)
            st_del, _, _ = _request_raw("DELETE", f"{base_url}/api/issues/attachments/{bad_id}")
            assert st_del in (400, 404)

        # 5. DELETE removes DB row and file on disk
        status, del_body, _ = _request_json("DELETE", f"{base_url}{png_att['url']}")
        assert status == 200
        assert del_body["ok"] is True
        assert del_body["deleted"] is True
        assert store.get_attachment(png_att["id"]) is None
        assert not stored_files[0].exists()

        status, _, _ = _request_json("DELETE", f"{base_url}{png_att['url']}")
        assert status == 404


def test_attachment_size_limit_rejected(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, _store):
        oversized = b"x" * (MAX_ATTACHMENT_BYTES + 1)
        status, body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/attachments",
            {
                "filename": "too-big.bin",
                "content_base64": base64.b64encode(oversized).decode("ascii"),
                "mime_type": "application/octet-stream",
            },
        )
        assert status == 413
        assert body["ok"] is False
        assert body["error"] == "payload_too_large"


def test_draft_attachment_linking_quotes_and_session_refs(tmp_path: Path):
    with _issue_api_server(tmp_path) as (base_url, store):
        # Upload draft attachment
        status, att_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/attachments",
            {
                "filename": "trace.log",
                "content_base64": base64.b64encode(b"traceback here").decode("ascii"),
                "mime_type": "text/plain",
            },
        )
        assert status == 201
        att_id = att_body["attachment"]["id"]

        # Linking nonexistent attachment fails atomically without creating issue
        status, err_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Should roll back",
                "attachment_ids": ["a_doesnotexist"],
            },
        )
        assert status == 404
        assert err_body["error"] == "not_found"
        assert store.list_issues() == []

        # Create issue with draft attachment + quotes + mixed session_refs
        quotes = [
            {"text": "Timeout after 4s", "note": "Observed twice", "source_ref": "sess-1"},
        ]
        session_refs = [
            "cli:codex-1",
            {
                "ref_id": "web:chatgpt-99",
                "channel": "web",
                "provider": "chatgpt_web",
                "lifecycle": "live",
                "title": "Debug session",
                "url": "https://chatgpt.com/c/99",
            },
        ]
        status, created_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Rich composer issue",
                "summary": "Has quotes, refs, and attachment",
                "category": "ux_friction",
                "urgency": "high",
                "project": "chronix",
                "attachment_ids": [att_id],
                "quotes": quotes,
                "session_refs": session_refs,
            },
        )
        assert status == 201
        issue = created_body["issue"]
        assert issue["quotes"] == quotes
        assert issue["session_refs"] == session_refs
        assert len(issue["attachments"]) == 1
        assert issue["attachments"][0]["id"] == att_id
        assert issue["attachments"][0]["issue_id"] == issue["id"]

        # Verify GET and list_issues include attachments
        status, fetched_body, _ = _request_json("GET", f"{base_url}/api/issues/{issue['id']}")
        assert status == 200
        assert len(fetched_body["issue"]["attachments"]) == 1
        assert fetched_body["issue"]["quotes"] == quotes
        assert fetched_body["issue"]["session_refs"] == session_refs

        status, list_body, _ = _request_json("GET", f"{base_url}/api/issues")
        assert status == 200
        assert len(list_body["issues"][0]["attachments"]) == 1

        # Issue without attachments omits `attachments` key for backward compatibility
        status, plain_body, _ = _request_json("POST", f"{base_url}/api/issues", {"title": "Plain"})
        assert status == 201
        assert "attachments" not in plain_body["issue"]


def test_idempotent_schema_migration_on_legacy_db(tmp_path: Path):
    db_path = tmp_path / "legacy_issues.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE issues (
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
        INSERT INTO issues (id, title, created_at, updated_at)
        VALUES ('i_legacy01', 'Legacy issue', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    store = IssueLedgerStore(db_path=db_path)
    issue = store.get_issue("i_legacy01")
    assert issue is not None
    assert issue["quotes"] == []
    assert issue["session_refs"] == []
    att = store.save_attachment("legacy.txt", b"ok", issue_id="i_legacy01")
    assert att["issue_id"] == "i_legacy01"


def test_sessions_catalog_proxy_filtering_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    grouped_payload = {
        "groups": {
            "web": {
                "live": [
                    {
                        "id": "web-1",
                        "provider": "chatgpt_web",
                        "title": "Composer UX brainstorming",
                        "url": "https://chatgpt.com/c/1",
                    }
                ],
                "historical": [
                    {
                        "id": "web-2",
                        "provider": "claude_web",
                        "title": "Old design review",
                    }
                ],
            },
            "cli": {
                "live": [
                    {
                        "id": "cli-1",
                        "provider": "antigravity",
                        "title": "Chronix backend impl",
                    }
                ]
            },
        }
    }

    with _issue_api_server(tmp_path) as (base_url, _store):
        with _mock_maestro_server(sessions_payload=grouped_payload) as (maestro_url, _):
            monkeypatch.setenv(MAESTRO_DASHBOARD_URL_ENV_VAR, maestro_url)

            status, body, _ = _request_json("GET", f"{base_url}/api/sessions/catalog")
            assert status == 200
            assert body["ok"] is True
            assert body["source"] == "maestro"
            assert body["count"] == 3

            status, body, _ = _request_json(
                "GET", f"{base_url}/api/sessions/catalog?channel=web&lifecycle=live"
            )
            assert status == 200
            assert body["count"] == 1
            assert body["sessions"][0]["ref_id"] == "web-1"
            assert body["sessions"][0]["provider"] == "chatgpt_web"

            status, body, _ = _request_json(
                "GET", f"{base_url}/api/sessions/catalog?provider=antigravity&q=backend"
            )
            assert status == 200
            assert body["count"] == 1
            assert body["sessions"][0]["ref_id"] == "cli-1"

            status, body, _ = _request_json(
                "GET", f"{base_url}/api/sessions/catalog?limit=1"
            )
            assert status == 200
            assert body["count"] == 1

        # Graceful fallback when Maestro returns HTTP 500
        with _mock_maestro_server(sessions_status=500) as (maestro_url, _):
            monkeypatch.setenv(MAESTRO_DASHBOARD_URL_ENV_VAR, maestro_url)
            status, body, _ = _request_json("GET", f"{base_url}/api/sessions/catalog")
            assert status == 200
            assert body["ok"] is True
            assert body["source"] == "unavailable"
            assert body["count"] == 0
            assert body["sessions"] == []
            assert "warning" in body

        # Graceful fallback when Maestro is unreachable
        monkeypatch.setenv(MAESTRO_DASHBOARD_URL_ENV_VAR, "http://127.0.0.1:1")
        status, body, _ = _request_json("GET", f"{base_url}/api/sessions/catalog")
        assert status == 200
        assert body["ok"] is True
        assert body["source"] == "unavailable"
        assert body["count"] == 0
        assert body["sessions"] == []
        assert "warning" in body


def test_dispatch_endpoint_and_create_with_dispatch_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _issue_api_server(tmp_path) as (base_url, store):
        # 1. Create draft attachment + issue with dispatch_now=True (Maestro online)
        status, att_resp, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/attachments",
            {
                "filename": "err.png",
                "content_base64": base64.b64encode(_TINY_PNG).decode("ascii"),
                "mime_type": "image/png",
            },
        )
        assert status == 201
        att_id = att_resp["attachment"]["id"]

        with _mock_maestro_server(
            dispatch_response={"ok": True, "deduped": True, "supervisor_id": "s_1"}
        ) as (maestro_url, received):
            monkeypatch.setenv(MAESTRO_DASHBOARD_URL_ENV_VAR, maestro_url)

            status, body, _ = _request_json(
                "POST",
                f"{base_url}/api/issues",
                {
                    "title": "Button misaligned",
                    "summary": "Composer footer wraps",
                    "category": "ux_friction",
                    "urgency": "low",
                    "project": "chronix",
                    "attachment_ids": [att_id],
                    "quotes": [{"text": "Footer overlaps input"}],
                    "session_refs": ["cli-1"],
                    "dispatch_now": True,
                },
            )
            assert status == 201
            assert body["ok"] is True
            issue_id = body["issue"]["id"]
            assert body["dispatch"]["ok"] is True
            assert body["dispatch"]["dispatched"] is True
            assert len(received) == 1
            sent = received[0]
            assert sent["issue_id"] == issue_id
            assert sent["dispatch_now"] is True
            assert sent["project"] == "chronix"
            assert len(sent["attachments"]) == 1
            assert sent["quotes"] == [{"text": "Footer overlaps input"}]

            # Explicit POST /api/issues/<id>/dispatch with overrides
            status, d_body, _ = _request_json(
                "POST",
                f"{base_url}/api/issues/{issue_id}/dispatch",
                {
                    "note": "Please prioritize",
                    "session_refs": ["web-2"],
                    "urgency": "high",
                },
            )
            assert status == 200
            assert d_body["ok"] is True
            assert d_body["issue_id"] == issue_id
            assert d_body["dispatched"] is True
            assert len(received) == 2
            assert received[1]["issue_id"] == issue_id
            assert received[1]["urgency"] == "high"
            assert "Please prioritize" in received[1]["message"]
            assert received[1]["session_refs"] == ["cli-1", "web-2"]

        # 2. Maestro offline during POST /api/issues?dispatch_now=true -> issue MUST stay saved!
        monkeypatch.setenv(MAESTRO_DASHBOARD_URL_ENV_VAR, "http://127.0.0.1:1")
        status, offline_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues",
            {
                "title": "Saved despite offline Maestro",
                "dispatch_now": True,
            },
        )
        assert status == 201
        assert offline_body["ok"] is True
        saved_id = offline_body["issue"]["id"]
        assert store.get_issue(saved_id) is not None
        assert offline_body["dispatch"]["ok"] is False
        assert "error" in offline_body["dispatch"]

        # 3. Direct POST /api/issues/<id>/dispatch when Maestro is offline -> 502
        status, fail_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/{saved_id}/dispatch",
            {},
        )
        assert status == 502
        assert fail_body["ok"] is False
        assert fail_body["dispatched"] is False

        # 4. Dispatch unknown issue -> 404
        status, missing_body, _ = _request_json(
            "POST",
            f"{base_url}/api/issues/i_missing/dispatch",
            {},
        )
        assert status == 404
        assert missing_body["error"] == "not_found"
