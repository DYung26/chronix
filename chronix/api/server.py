"""Loopback-only HTTP server for the Chronix Web UI, desktop widgets, graph API, and local integrations."""

from __future__ import annotations

import argparse
import atexit
import base64
import binascii
import json
import logging
import mimetypes
import os
import shutil
import tempfile
import threading
import webbrowser
from email.parser import BytesParser
from email.policy import default as email_default_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import Request as UrlRequest, urlopen

from chronix.api.graph_view import GRAPH_VIEW_HTML
from chronix.api.service import ActiveTaskProvider, create_payload
from chronix.api.web_service import WebAppService
from chronix.core.graph import (
    _UNSET,
    CycleError,
    GraphError,
    InvalidValueError,
    NodeNotFoundError,
    TaskGraphStore,
)
from chronix.core.issues import (
    _UNSET as _ISSUE_UNSET,
    AttachmentNotFoundError,
    AttachmentTooLargeError,
    InvalidIssueValueError,
    IssueError,
    IssueLedgerStore,
    IssueNotFoundError,
    MAX_ATTACHMENT_BYTES,
    SAFE_INLINE_IMAGE_MIME_TYPES,
)

logger = logging.getLogger("chronix.api")

ALLOWED_ORIGINS = frozenset(
    {
        "http://tauri.localhost",
        "tauri://localhost",
        "http://localhost:1420",
        "http://127.0.0.1:1420",
    }
)


def _lookup_allowed_origin(origin: Optional[str]) -> Optional[str]:
    if not origin:
        return None
    for allowed in ALLOWED_ORIGINS:
        if origin == allowed:
            return allowed
    return None

DEFAULT_STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"


def _status_for_result(result: dict[str, Any], default_ok: int = 200) -> int:
    if result.get("ok"):
        return default_ok
    err = result.get("error", "")
    if err == "not_found":
        return 404
    if err in ("validation_error", "missing_fields"):
        return 400
    if err == "payload_too_large":
        return 413
    if err in ("would_exceed_estimate", "demo_mode", "already_exists", "duplicate_ref"):
        return 409
    if err == "auth_error":
        return 401
    return 500


def _parse_int(value: Optional[str], default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


_ISSUE_METHODS = "GET, POST, PATCH, DELETE, OPTIONS"
_RESERVED_ISSUE_IDS = frozenset({"stats", "attachments"})
_DEFAULT_MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
_ATTACHMENT_UPLOAD_MAX_BODY_BYTES = 15 * 1024 * 1024
MAESTRO_DASHBOARD_URL_ENV_VAR = "MAESTRO_DASHBOARD_URL"
DEFAULT_MAESTRO_DASHBOARD_URL = "http://127.0.0.1:8768"
_SESSION_CATALOG_TIMEOUT_SECONDS = 4.0
_SUPERVISOR_DISPATCH_TIMEOUT_SECONDS = 8.0


def _maestro_dashboard_url() -> str:
    raw = os.environ.get(MAESTRO_DASHBOARD_URL_ENV_VAR, "").strip()
    return (raw or DEFAULT_MAESTRO_DASHBOARD_URL).rstrip("/")


def _normalize_catalog_session(
    raw: dict[str, Any],
    *,
    default_channel: str = "",
    default_lifecycle: str = "",
) -> dict[str, Any]:
    ref_id = str(
        raw.get("ref_id")
        or raw.get("id")
        or raw.get("session_id")
        or raw.get("conversation_id")
        or ""
    ).strip()
    channel = str(raw.get("channel") or raw.get("kind") or default_channel or "").strip().lower()
    if channel not in ("web", "cli"):
        if "browser" in channel:
            channel = "web"
        elif channel:
            channel = "cli" if channel in ("terminal", "local", "shell") else channel
    lifecycle = str(
        raw.get("lifecycle") or raw.get("status") or default_lifecycle or ""
    ).strip().lower()
    if lifecycle in ("active", "running", "open"):
        lifecycle = "live"
    elif lifecycle in ("archived", "closed", "ended", "past", "history", "saved"):
        lifecycle = "historical"
    provider = str(
        raw.get("provider") or raw.get("interface") or raw.get("provider_id") or ""
    ).strip().lower()
    title = str(raw.get("title") or raw.get("name") or raw.get("label") or ref_id).strip()
    entry: dict[str, Any] = {
        "ref_id": ref_id,
        "channel": channel,
        "provider": provider,
        "lifecycle": lifecycle,
        "title": title,
    }
    url = raw.get("url") or raw.get("conversation_url")
    if isinstance(url, str) and url.strip():
        entry["url"] = url.strip()
    for extra_key in ("session_id", "project", "updated_at", "created_at", "device"):
        val = raw.get(extra_key)
        if isinstance(val, str) and val.strip():
            entry[extra_key] = val.strip()
    return entry


def _extract_catalog_sessions(payload: Any) -> list[dict[str, Any]]:
    sessions: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                sessions.append(_normalize_catalog_session(item))
        return sessions
    if not isinstance(payload, dict):
        return sessions

    if isinstance(payload.get("sessions"), list):
        for item in payload["sessions"]:
            if isinstance(item, dict):
                sessions.append(_normalize_catalog_session(item))
        return sessions

    if isinstance(payload.get("data"), dict):
        nested = _extract_catalog_sessions(payload["data"])
        if nested:
            return nested

    # Handle grouped structures such as {"groups": {"web": {"live": [...]}}}
    # or {"web": [...], "cli": [...]} or {"live": [...], "historical": [...]}
    groups_container = payload.get("groups") if isinstance(payload.get("groups"), dict) else payload
    for key, value in groups_container.items():
        key_l = str(key).lower()
        def_channel = key_l if key_l in ("web", "cli") else ""
        def_lifecycle = key_l if key_l in ("live", "historical") else ""
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    sessions.append(
                        _normalize_catalog_session(
                            item,
                            default_channel=def_channel,
                            default_lifecycle=def_lifecycle,
                        )
                    )
        elif isinstance(value, dict):
            for sub_key, sub_val in value.items():
                sub_l = str(sub_key).lower()
                sub_channel = def_channel or (sub_l if sub_l in ("web", "cli") else "")
                sub_lifecycle = def_lifecycle or (
                    sub_l if sub_l in ("live", "historical") else ""
                )
                if isinstance(sub_val, list):
                    for item in sub_val:
                        if isinstance(item, dict):
                            sessions.append(
                                _normalize_catalog_session(
                                    item,
                                    default_channel=sub_channel,
                                    default_lifecycle=sub_lifecycle,
                                )
                            )
    return sessions


def _fetch_maestro_sessions_catalog(
    *,
    q: Optional[str] = None,
    channel: Optional[str] = None,
    lifecycle: Optional[str] = None,
    provider: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    url = f"{_maestro_dashboard_url()}/api/supervisor/sessions"
    req = UrlRequest(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urlopen(req, timeout=_SESSION_CATALOG_TIMEOUT_SECONDS) as resp:
            status = getattr(resp, "status", 200)
            raw_body = resp.read().decode("utf-8")
            if status != 200:
                return {
                    "ok": True,
                    "source": "unavailable",
                    "count": 0,
                    "sessions": [],
                    "warning": f"Maestro returned HTTP {status} from {url}.",
                }
            data = json.loads(raw_body)
    except HTTPError as exc:
        return {
            "ok": True,
            "source": "unavailable",
            "count": 0,
            "sessions": [],
            "warning": f"Maestro returned HTTP {exc.code} from {url}.",
        }
    except (URLError, TimeoutError, OSError) as exc:
        return {
            "ok": True,
            "source": "unavailable",
            "count": 0,
            "sessions": [],
            "warning": f"Maestro unreachable at {url}: {exc}",
        }
    except (ValueError, UnicodeDecodeError) as exc:
        return {
            "ok": True,
            "source": "unavailable",
            "count": 0,
            "sessions": [],
            "warning": f"Invalid response from Maestro at {url}: {exc}",
        }

    sessions = _extract_catalog_sessions(data)
    clean_q = (q or "").strip().lower()
    clean_channel = (channel or "").strip().lower()
    clean_lifecycle = (lifecycle or "").strip().lower()
    clean_provider = (provider or "").strip().lower()

    filtered: list[dict[str, Any]] = []
    for item in sessions:
        if clean_channel and item.get("channel", "").lower() != clean_channel:
            continue
        if clean_lifecycle and item.get("lifecycle", "").lower() != clean_lifecycle:
            continue
        if clean_provider and item.get("provider", "").lower() != clean_provider:
            continue
        if clean_q:
            haystack = " ".join(
                str(item.get(k, ""))
                for k in ("ref_id", "title", "provider", "channel", "lifecycle", "project")
            ).lower()
            if clean_q not in haystack:
                continue
        filtered.append(item)

    if limit is not None:
        filtered = filtered[:limit]

    return {
        "ok": True,
        "source": "maestro",
        "count": len(filtered),
        "sessions": filtered,
    }


def _dispatch_issue_to_maestro(
    issue: dict[str, Any],
    *,
    note: str = "",
    extra_session_refs: Optional[list[Any]] = None,
    urgency_override: Optional[str] = None,
) -> tuple[int, dict[str, Any]]:
    url = f"{_maestro_dashboard_url()}/api/supervisor/message"
    clean_note = note.strip() if isinstance(note, str) else ""
    parts = [p for p in (clean_note, issue.get("title", ""), issue.get("summary", ""), issue.get("details", "")) if p]
    message = "\n\n".join(parts) if parts else str(issue.get("title") or issue.get("id") or "")

    merged_session_refs = list(issue.get("session_refs") or [])
    if extra_session_refs:
        seen = {
            json.dumps(r, sort_keys=True) if isinstance(r, dict) else str(r)
            for r in merged_session_refs
        }
        for ref in extra_session_refs:
            key = json.dumps(ref, sort_keys=True) if isinstance(ref, dict) else str(ref)
            if key not in seen:
                seen.add(key)
                merged_session_refs.append(ref)

    payload = {
        "issue_id": issue["id"],
        "title": issue.get("title", ""),
        "message": message,
        "project": issue.get("project", ""),
        "category": issue.get("category", "other"),
        "urgency": (urgency_override or "").strip().lower() or issue.get("urgency", "medium"),
        "session_refs": merged_session_refs,
        "quotes": issue.get("quotes") or [],
        "attachments": issue.get("attachments") or [],
        "dispatch_now": True,
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    req = UrlRequest(
        url,
        data=body_bytes,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=_SUPERVISOR_DISPATCH_TIMEOUT_SECONDS) as resp:
            status = getattr(resp, "status", 200)
            raw_text = resp.read().decode("utf-8")
            try:
                parsed = json.loads(raw_text) if raw_text else {}
            except ValueError:
                parsed = {"raw": raw_text}
            if 200 <= status < 300:
                return (
                    200,
                    {
                        "ok": True,
                        "issue_id": issue["id"],
                        "dispatched": True,
                        "dispatch": parsed,
                    },
                )
            return (
                502,
                {
                    "ok": False,
                    "issue_id": issue["id"],
                    "dispatched": False,
                    "error": f"Maestro returned HTTP {status}.",
                    "dispatch": parsed,
                },
            )
    except HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        try:
            err_body = json.loads(err_text) if err_text else {}
        except ValueError:
            err_body = {"raw": err_text}
        return (
            exc.code if 400 <= exc.code < 600 else 502,
            {
                "ok": False,
                "issue_id": issue["id"],
                "dispatched": False,
                "error": f"Maestro rejected dispatch with HTTP {exc.code}.",
                "dispatch": err_body,
            },
        )
    except (URLError, TimeoutError, OSError) as exc:
        return (
            502,
            {
                "ok": False,
                "issue_id": issue["id"],
                "dispatched": False,
                "error": f"Maestro unreachable at {url}: {exc}",
            },
        )


def _parse_multipart_upload(
    content_type: str, raw_body: bytes
) -> tuple[str, bytes, Optional[str], Optional[str]]:
    """Parse a multipart/form-data attachment upload without using removed cgi."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
    if not msg.is_multipart():
        raise InvalidIssueValueError("Invalid multipart/form-data payload.")

    file_bytes: Optional[bytes] = None
    file_name: Optional[str] = None
    file_mime: Optional[str] = None
    override_filename: Optional[str] = None
    override_mime: Optional[str] = None
    issue_id: Optional[str] = None

    for part in msg.iter_parts():
        field_name = part.get_param("name", header="content-disposition")
        if field_name == "file":
            payload = part.get_payload(decode=True)
            file_bytes = payload if isinstance(payload, (bytes, bytearray)) else b""
            file_name = part.get_filename()
            part_ct = part.get_content_type()
            if part_ct:
                file_mime = part_ct
        elif field_name == "filename":
            payload = part.get_payload(decode=True) or b""
            override_filename = payload.decode("utf-8", errors="replace").strip()
        elif field_name == "mime_type":
            payload = part.get_payload(decode=True) or b""
            override_mime = payload.decode("utf-8", errors="replace").strip()
        elif field_name == "issue_id":
            payload = part.get_payload(decode=True) or b""
            val = payload.decode("utf-8", errors="replace").strip()
            issue_id = val or None

    if file_bytes is None:
        raise InvalidIssueValueError("Multipart upload must include a 'file' field.")
    resolved_filename = override_filename or file_name or ""
    if not resolved_filename:
        raise InvalidIssueValueError("Uploaded file must have a filename.")
    resolved_mime = override_mime or file_mime
    return resolved_filename, bytes(file_bytes), resolved_mime, issue_id


def _content_disposition_for_attachment(filename: str, mime_type: str) -> str:
    safe_name = "".join(
        ch for ch in filename if 32 <= ord(ch) < 127 and ch not in ('"', "\\", ";")
    ).strip() or "attachment"
    if mime_type.lower() in SAFE_INLINE_IMAGE_MIME_TYPES:
        return f'inline; filename="{safe_name}"'
    return f'attachment; filename="{safe_name}"'


def _validate_explicit_issue_id(raw_id: Any) -> str:
    if not isinstance(raw_id, str):
        raise InvalidIssueValueError("issue_id must be a string.")
    clean = raw_id.strip()
    if not clean:
        raise InvalidIssueValueError("issue_id must be a non-empty string.")
    if clean.lower() in _RESERVED_ISSUE_IDS:
        raise InvalidIssueValueError(
            f"issue_id '{clean}' is reserved and cannot be used."
        )
    if "/" in clean:
        raise InvalidIssueValueError("issue_id must not contain '/'.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in clean):
        raise InvalidIssueValueError(
            "issue_id must not contain control characters."
        )
    return clean


def _issue_error_result(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, AttachmentTooLargeError):
        return {"ok": False, "error": "payload_too_large", "message": str(exc)}
    if isinstance(exc, (AttachmentNotFoundError, IssueNotFoundError)):
        return {"ok": False, "error": "not_found", "message": str(exc)}
    if isinstance(exc, InvalidIssueValueError):
        msg = str(exc)
        err = "already_exists" if "already exists" in msg else "validation_error"
        return {"ok": False, "error": err, "message": msg}
    if isinstance(exc, IssueError):
        return {"ok": False, "error": "validation_error", "message": str(exc)}
    return {"ok": False, "error": "internal_error", "message": str(exc)}


def _parse_strict_int(value: Optional[str], field_name: str) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise InvalidIssueValueError(f"{field_name} must be an integer >= 0.") from exc
    if parsed < 0:
        raise InvalidIssueValueError(f"{field_name} must be an integer >= 0.")
    return parsed


def _get_qs_param(qs: dict[str, list[str]], key: str) -> Optional[str]:
    vals = qs.get(key)
    if not vals:
        return None
    val = vals[0]
    return val if val else None


def make_handler(
    provider: ActiveTaskProvider,
    web_service: Optional[WebAppService] = None,
    static_dir: Optional[Path] = None,
    graph_store: Optional[TaskGraphStore] = None,
    issue_store: Optional[IssueLedgerStore] = None,
):
    service = web_service if web_service is not None else WebAppService()
    ui_dir = (static_dir if static_dir is not None else DEFAULT_STATIC_DIR).resolve()
    store_holder: dict[str, Optional[TaskGraphStore]] = {"store": graph_store}
    issue_store_holder: dict[str, Optional[IssueLedgerStore]] = {"store": issue_store}
    issue_store_lock = threading.Lock()

    def _get_graph_providers():
        try:
            return service._config().get_orchestration_providers()
        except Exception:
            return None

    def _get_graph_store() -> TaskGraphStore:
        if store_holder["store"] is None:
            try:
                registry_path = service._config().taxonomy.registry_path
            except Exception:
                registry_path = None
            store_holder["store"] = TaskGraphStore(registry_path=registry_path)
        return store_holder["store"]

    def _get_issue_store() -> IssueLedgerStore:
        with issue_store_lock:
            if issue_store_holder["store"] is not None:
                return issue_store_holder["store"]
            try:
                registry_path = service._config().taxonomy.registry_path
            except Exception:
                registry_path = None
            if getattr(service, "demo_mode", False):
                demo_issue_dir = Path(
                    tempfile.mkdtemp(prefix="chronix-demo-issues-")
                )
                atexit.register(
                    lambda d=demo_issue_dir: shutil.rmtree(d, ignore_errors=True)
                )
                issue_store_holder["store"] = IssueLedgerStore(
                    db_path=demo_issue_dir / "issues.db",
                    registry_path=registry_path,
                )
            else:
                issue_store_holder["store"] = IssueLedgerStore(
                    registry_path=registry_path
                )
            return issue_store_holder["store"]

    class ChronixAPIHandler(BaseHTTPRequestHandler):
        def _send_cors_headers(self, *, methods: str = "GET, OPTIONS") -> bool:
            allowed_origin = _lookup_allowed_origin(self.headers.get("Origin"))
            if allowed_origin is None:
                return False

            self.send_header("Access-Control-Allow-Origin", allowed_origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", methods)
            self.send_header("Access-Control-Allow-Headers", "Accept, Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            return True

        def _send_json(
            self, status: int, payload: dict[str, Any], *, methods: str = "GET, OPTIONS"
        ) -> None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._send_cors_headers(methods=methods)
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status: int, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(
            self, *, max_bytes: int = _DEFAULT_MAX_JSON_BODY_BYTES
        ) -> tuple[Optional[dict[str, Any]], Optional[str]]:
            length_header = self.headers.get("Content-Length")
            if not length_header:
                return {}, None
            try:
                length = int(length_header)
            except ValueError:
                return None, "Invalid Content-Length header"
            if length <= 0:
                return {}, None
            if length > max_bytes:
                return None, "Request body too large"
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception as e:
                return None, f"Invalid JSON body: {e}"
            if not isinstance(data, dict):
                return None, "JSON body must be an object"
            return data, None

        def _serve_static(self, req_path: str) -> None:
            if not ui_dir.is_dir():
                self._send_json(
                    404,
                    {
                        "ok": False,
                        "error": "web_ui_not_built",
                        "message": "Chronix Web UI bundle not found. Build it in web/ with `pnpm build`.",
                    },
                )
                return

            # Resolve requested static file strictly within ui_dir (prevents traversal)
            clean_rel = req_path.lstrip("/")
            if not clean_rel:
                clean_rel = "index.html"
            if "\x00" in clean_rel or "\\" in clean_rel:
                self._send_json(403, {"ok": False, "error": "forbidden"})
                return

            rel_parts = [p for p in clean_rel.split("/") if p]
            if any(p in (".", "..") for p in rel_parts):
                self._send_json(403, {"ok": False, "error": "forbidden"})
                return

            # Build an index of real files inside ui_dir so we never pass raw user paths to open/stat
            ui_files: dict[str, Path] = {}
            for root_dir, _dirs, filenames in os.walk(ui_dir):
                for fname in filenames:
                    fpath = (Path(root_dir) / fname).resolve()
                    try:
                        rel_key = fpath.relative_to(ui_dir).as_posix()
                    except ValueError:
                        continue
                    ui_files[rel_key] = fpath

            rel_key = "/".join(rel_parts) if rel_parts else "index.html"
            candidate = ui_files.get(rel_key)
            if candidate is None:
                # SPA fallback for client-side routes (only when not requesting a specific file extension)
                if "." not in Path(rel_key).name:
                    candidate = ui_files.get("index.html")
                if candidate is None:
                    self._send_json(404, {"ok": False, "error": "not found"})
                    return

            data = candidate.read_bytes()
            ext_mime_map = {
                ".html": "text/html; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".mjs": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".svg": "image/svg+xml; charset=utf-8",
                ".png": "image/png",
                ".ico": "image/x-icon",
                ".woff2": "font/woff2",
                ".woff": "font/woff",
                ".txt": "text/plain; charset=utf-8",
            }
            content_type = ext_mime_map.get(candidate.suffix.lower(), "application/octet-stream")

            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if rel_key.startswith("assets/"):
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            else:
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _is_trusted_origin(self, origin: str) -> bool:
            if origin in ALLOWED_ORIGINS:
                return True
            host = (self.headers.get("Host") or "").strip().lower()
            if not host:
                return False
            parsed_origin = urlsplit(origin)
            if parsed_origin.scheme not in ("http", "https"):
                return False
            return parsed_origin.netloc.lower() == host

        def _check_mutation_csrf(self, *, require_json_if_body: bool = True) -> bool:
            origin = self.headers.get("Origin")
            if origin is not None and not self._is_trusted_origin(origin):
                self._send_json(403, {"ok": False, "error": "forbidden", "message": "Untrusted Origin"})
                return False
            if require_json_if_body:
                length_header = self.headers.get("Content-Length")
                try:
                    length = int(length_header) if length_header else 0
                except ValueError:
                    length = 0
                if length > 0:
                    ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                    if ct != "application/json":
                        self._send_json(
                            415,
                            {
                                "ok": False,
                                "error": "unsupported_media_type",
                                "message": "Content-Type must be application/json",
                            },
                        )
                        return False
            return True

        def do_OPTIONS(self) -> None:
            origin = self.headers.get("Origin")
            if origin is not None and origin not in ALLOWED_ORIGINS:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            path = urlsplit(self.path).path
            if path == "/api/v1/active-tasks":
                methods = "GET, OPTIONS"
            elif path == "/api/issues" or path.startswith("/api/issues/"):
                methods = _ISSUE_METHODS
            else:
                methods = "GET, POST, PATCH, DELETE, OPTIONS"
            self.send_response(204)
            self._send_cors_headers(methods=methods)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/healthz":
                self._send_json(200, {"ok": True, "service": "chronix-api"})
                return

            if path == "/api/v1/active-tasks":
                try:
                    self._send_json(200, create_payload(provider))
                except Exception:
                    logger.exception("Unable to resolve scheduled task intervals")
                    self._send_json(503, {"ok": False, "error": "task data unavailable"})
                return

            if path == "/api/graph/view":
                self._send_html(200, GRAPH_VIEW_HTML)
                return

            if path == "/api/graph":
                project = qs.get("project", [None])[0] or None
                root_id = qs.get("root_id", [None])[0] or None
                task_category = qs.get("task_category", [None])[0] or qs.get("category", [None])[0] or None
                try:
                    graph = _get_graph_store().get_graph(
                        project=project,
                        root_id=root_id,
                        task_category=task_category,
                    )
                    self._send_json(
                        200,
                        {"ok": True, **graph},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                except NodeNotFoundError as exc:
                    self._send_json(
                        404,
                        {"ok": False, "error": str(exc)},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                except GraphError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": str(exc)},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                return

            if path == "/api/graph/ready":
                project = qs.get("project", [None])[0] or None
                task_category = qs.get("task_category", [None])[0] or qs.get("category", [None])[0] or None
                root_task_id = qs.get("root_task_id", [None])[0] or None
                try:
                    ready = _get_graph_store().get_ready_nodes(
                        project=project,
                        task_category=task_category,
                        root_task_id=root_task_id,
                    )
                    self._send_json(
                        200,
                        {"ok": True, "count": len(ready), "nodes": ready},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                except GraphError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": str(exc)},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                return

            if path.startswith("/api/graph/") and path.endswith("/history"):
                node_id = unquote(path[len("/api/graph/") : -len("/history")]).strip("/")
                if not node_id or "/" in node_id:
                    self._send_json(
                        404,
                        {"ok": False, "error": "not found"},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                    return
                try:
                    store = _get_graph_store()
                    node = store.get_node(node_id)
                    if node is None:
                        raise NodeNotFoundError(f"Node '{node_id}' not found.")
                    revisions = store.get_history(node_id)
                    self._send_json(
                        200,
                        {"ok": True, "node": node, "revisions": revisions},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                except NodeNotFoundError as exc:
                    self._send_json(
                        404,
                        {"ok": False, "error": str(exc)},
                        methods="GET, POST, PATCH, OPTIONS",
                    )
                return

            if path == "/api/sessions/catalog":
                try:
                    limit = _parse_strict_int(_get_qs_param(qs, "limit"), "limit")
                    res = _fetch_maestro_sessions_catalog(
                        q=_get_qs_param(qs, "q"),
                        channel=_get_qs_param(qs, "channel"),
                        lifecycle=_get_qs_param(qs, "lifecycle"),
                        provider=_get_qs_param(qs, "provider"),
                        limit=limit,
                    )
                except IssueError as exc:
                    res = _issue_error_result(exc)
                self._send_json(_status_for_result(res), res, methods="GET, OPTIONS")
                return

            if path == "/api/issues/stats":
                try:
                    stats = _get_issue_store().get_stats()
                    res = {"ok": True, **stats}
                except IssueError as exc:
                    res = _issue_error_result(exc)
                except Exception as exc:
                    logger.exception("GET %s failed", path)
                    res = _issue_error_result(exc)
                self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                return

            if path == "/api/issues":
                try:
                    limit = _parse_strict_int(_get_qs_param(qs, "limit"), "limit")
                    offset = _parse_strict_int(_get_qs_param(qs, "offset"), "offset")
                    issues = _get_issue_store().list_issues(
                        status=_get_qs_param(qs, "status"),
                        category=_get_qs_param(qs, "category"),
                        urgency=_get_qs_param(qs, "urgency"),
                        project=_get_qs_param(qs, "project"),
                        task_category=_get_qs_param(qs, "task_category"),
                        source_agent=_get_qs_param(qs, "source_agent"),
                        tag=_get_qs_param(qs, "tag"),
                        search=_get_qs_param(qs, "search") or _get_qs_param(qs, "q"),
                        limit=limit,
                        offset=0 if offset is None else offset,
                    )
                    res = {"ok": True, "count": len(issues), "issues": issues}
                except IssueError as exc:
                    res = _issue_error_result(exc)
                except Exception as exc:
                    logger.exception("GET %s failed", path)
                    res = _issue_error_result(exc)
                self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                return

            if path.startswith("/api/issues/attachments/"):
                raw_tail = path[len("/api/issues/attachments/") :]
                decoded_id = unquote(raw_tail)
                if not decoded_id or "/" in decoded_id or "\\" in decoded_id:
                    res = {
                        "ok": False,
                        "error": "validation_error",
                        "message": "Invalid attachment_id.",
                    }
                    self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                    return
                try:
                    loaded = _get_issue_store().read_attachment_bytes(decoded_id)
                    if loaded is None:
                        raise AttachmentNotFoundError(
                            f"Attachment '{decoded_id}' not found."
                        )
                    meta, raw_bytes = loaded
                    raw_mime = str(meta.get("mime_type") or "application/octet-stream")
                    mime_type = "".join(
                        ch for ch in raw_mime if 32 < ord(ch) < 127 and ch != ";"
                    ).lower() or "application/octet-stream"
                    disposition = _content_disposition_for_attachment(
                        str(meta.get("filename") or decoded_id),
                        mime_type,
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", mime_type)
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Disposition", disposition)
                    self.send_header("Cache-Control", "private, max-age=3600")
                    self._send_cors_headers(methods=_ISSUE_METHODS)
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                except IssueError as exc:
                    res = _issue_error_result(exc)
                except Exception as exc:
                    logger.exception("GET %s failed", path)
                    res = _issue_error_result(exc)
                self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                return

            if path.startswith("/api/issues/"):
                parts = [unquote(p) for p in path[len("/api/issues/") :].split("/") if p]
                if len(parts) != 1:
                    res = {"ok": False, "error": "not_found", "message": "not found"}
                    self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                    return
                try:
                    issue = _get_issue_store().get_issue(parts[0])
                    if issue is None:
                        raise IssueNotFoundError(f"Issue '{parts[0]}' not found.")
                    res = {"ok": True, "issue": issue}
                except IssueError as exc:
                    res = _issue_error_result(exc)
                except Exception as exc:
                    logger.exception("GET %s failed", path)
                    res = _issue_error_result(exc)
                self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                return

            if not path.startswith("/api/"):
                self._serve_static(path)
                return

            try:
                if path == "/api/v1/status":
                    self._send_json(200, service.get_status())
                    return

                if path == "/api/v1/today":
                    time_override = (qs.get("time") or [None])[0] or None
                    split_param = (qs.get("split") or ["true"])[0].lower()
                    split = split_param not in ("0", "false", "no")
                    res = service.get_today(time_override=time_override, split=split)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/schedule":
                    days = _parse_int((qs.get("days") or [None])[0], 7) or 7
                    start = _parse_int((qs.get("start") or [None])[0])
                    end = _parse_int((qs.get("end") or [None])[0])
                    from_day = _parse_int((qs.get("from_day") or [None])[0])
                    count = _parse_int((qs.get("count") or [None])[0])
                    res = service.get_schedule(
                        days=days,
                        day_range_start=start,
                        day_range_end=end,
                        forecast_from_day=from_day,
                        forecast_count=count,
                    )
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/tasks":
                    res = service.list_tasks(
                        project=(qs.get("project") or [None])[0] or None,
                        task_category=(qs.get("task_category") or qs.get("category") or [None])[0] or None,
                        status=(qs.get("status") or ["incomplete"])[0],
                        track=(qs.get("track") or [None])[0] or None,
                        mode=(qs.get("mode") or [None])[0] or None,
                        q=(qs.get("q") or [None])[0] or None,
                        sort=(qs.get("sort") or [None])[0] or None,
                        graph_store=_get_graph_store(),
                    )
                    self._send_json(_status_for_result(res), res)
                    return

                if path.startswith("/api/v1/tasks/"):
                    parts = [unquote(p) for p in path[len("/api/v1/tasks/") :].split("/") if p]
                    if len(parts) == 1:
                        res = service.get_task(parts[0])
                        self._send_json(_status_for_result(res), res)
                        return

                if path == "/api/v1/projects":
                    res = service.list_projects()
                    self._send_json(_status_for_result(res), res)
                    return

                if path.startswith("/api/v1/projects/") and path.endswith("/tabs"):
                    project_name = unquote(path[len("/api/v1/projects/") : -len("/tabs")].strip("/"))
                    res = service.list_project_tabs(project_name)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/blocks":
                    res = service.list_blocks()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/conflicts":
                    res = service.list_conflicts()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/deadlines/preview":
                    scope = (qs.get("scope") or ["all"])[0]
                    target = (qs.get("target") or [None])[0]
                    res = service.preview_deadlines(
                        task_id=target if scope == "task" else None,
                        project_token=target if scope == "project" else None,
                        all_projects=(scope == "all"),
                    )
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/config":
                    res = service.get_config()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/auth/google/status":
                    res = service.get_google_auth_status()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/orchestration/providers":
                    res = service.list_orchestration_providers()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/agents/capabilities":
                    from chronix.api.agent_bridge import get_agent_capabilities

                    res = get_agent_capabilities()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/agents/runs":
                    from chronix.api.agent_bridge import list_agent_runs

                    task_id = (qs.get("task_id") or [None])[0] or None
                    limit = _parse_int((qs.get("limit") or [None])[0], 20) or 20
                    res = list_agent_runs(task_id=task_id, limit=limit)
                    self._send_json(_status_for_result(res), res)
                    return

                self._send_json(404, {"ok": False, "error": "not found"})
            except Exception as e:
                logger.exception("GET %s failed", path)
                self._send_json(500, {"ok": False, "error": "internal_error", "message": str(e)})

        def _handle_attachment_upload(self) -> None:
            if not self._check_mutation_csrf(require_json_if_body=False):
                return
            length_header = self.headers.get("Content-Length")
            try:
                length = int(length_header) if length_header else 0
            except ValueError:
                self._send_json(
                    400,
                    {"ok": False, "error": "validation_error", "message": "Invalid Content-Length header"},
                    methods=_ISSUE_METHODS,
                )
                return
            if length > _ATTACHMENT_UPLOAD_MAX_BODY_BYTES:
                self._send_json(
                    413,
                    {
                        "ok": False,
                        "error": "payload_too_large",
                        "message": f"Upload body exceeds limit of {_ATTACHMENT_UPLOAD_MAX_BODY_BYTES} bytes.",
                    },
                    methods=_ISSUE_METHODS,
                )
                return

            content_type_header = self.headers.get("Content-Type") or ""
            media_type = content_type_header.split(";")[0].strip().lower()
            raw_body = self.rfile.read(length) if length > 0 else b""

            try:
                if media_type == "application/json":
                    try:
                        data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                    except Exception as exc:
                        raise InvalidIssueValueError(f"Invalid JSON body: {exc}") from exc
                    if not isinstance(data, dict):
                        raise InvalidIssueValueError("JSON body must be an object.")
                    filename = data.get("filename")
                    content_b64 = data.get("content_base64")
                    mime_type = data.get("mime_type")
                    issue_id = data.get("issue_id")
                    if not isinstance(filename, str) or not filename.strip():
                        raise InvalidIssueValueError("filename is required.")
                    if not isinstance(content_b64, str):
                        raise InvalidIssueValueError("content_base64 is required.")
                    try:
                        file_bytes = base64.b64decode(content_b64, validate=True)
                    except (binascii.Error, ValueError) as exc:
                        raise InvalidIssueValueError(
                            f"content_base64 is not valid base64: {exc}"
                        ) from exc
                elif media_type == "multipart/form-data":
                    filename, file_bytes, mime_type, issue_id = _parse_multipart_upload(
                        content_type_header, raw_body
                    )
                else:
                    self._send_json(
                        415,
                        {
                            "ok": False,
                            "error": "unsupported_media_type",
                            "message": "Content-Type must be application/json or multipart/form-data",
                        },
                        methods=_ISSUE_METHODS,
                    )
                    return

                attachment = _get_issue_store().save_attachment(
                    filename,
                    file_bytes,
                    mime_type=mime_type,
                    issue_id=issue_id,
                )
                res = {"ok": True, "attachment": attachment}
            except IssueError as exc:
                res = _issue_error_result(exc)
            except Exception as exc:
                logger.exception("POST /api/issues/attachments failed")
                res = _issue_error_result(exc)
            self._send_json(_status_for_result(res, default_ok=201), res, methods=_ISSUE_METHODS)

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if path == "/api/issues/attachments":
                self._handle_attachment_upload()
                return
            if not self._check_mutation_csrf(require_json_if_body=True):
                return
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(400, {"ok": False, "error": "validation_error", "message": err or "Bad request"})
                return

            try:
                if path == "/api/graph/nodes":
                    try:
                        title = body.get("title", "")
                        if not isinstance(title, str):
                            raise InvalidValueError("title must be a string")
                        depends_on = body.get("depends_on")
                        if depends_on is not None and not isinstance(depends_on, list):
                            raise InvalidValueError("depends_on must be a list of node IDs")
                        raw_task_category = body.get("task_category")
                        if raw_task_category is not None and not isinstance(raw_task_category, str):
                            raise InvalidValueError("task_category must be a string or null")
                        node = _get_graph_store().create_node(
                            title,
                            project=body.get("project") or "",
                            task_category=raw_task_category or None,
                            parent_id=body.get("parent_id") or None,
                            discovered_from=body.get("discovered_from") or None,
                            depends_on=depends_on,
                            root_task_id=body.get("root_task_id") or None,
                            plan=body.get("plan") or "",
                            status=body.get("status") or "pending",
                            assignee=body.get("assignee") or None,
                            delegation_mode=body.get("delegation_mode") or None,
                            orchestration_provider=body.get("orchestration_provider") or None,
                            orchestration_id=body.get("orchestration_id") or None,
                            assigned_agent=body.get("assigned_agent") or None,
                            pr_url=body.get("pr_url") or None,
                            provider_id=body.get("provider_id"),
                            provider_session_id=body.get("provider_session_id"),
                            conversation_url=body.get("conversation_url"),
                            identity_discovery_method=body.get("identity_discovery_method"),
                            identity_match_score=body.get("identity_match_score"),
                            identity_verified_at=body.get("identity_verified_at"),
                            actor=body.get("actor") or "user",
                            reason=body.get("reason") or "created",
                            providers=_get_graph_providers(),
                        )
                        self._send_json(
                            201,
                            {"ok": True, "node": node},
                            methods="GET, POST, PATCH, OPTIONS",
                        )
                    except NodeNotFoundError as exc:
                        self._send_json(404, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    except CycleError as exc:
                        self._send_json(409, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    except (InvalidValueError, GraphError) as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    return

                if path == "/api/issues":
                    try:
                        deduplicate = body.get("deduplicate", True)
                        if not isinstance(deduplicate, bool):
                            raise InvalidIssueValueError("deduplicate must be a boolean.")
                        dispatch_now = body.get("dispatch_now", False)
                        if not isinstance(dispatch_now, bool):
                            raise InvalidIssueValueError("dispatch_now must be a boolean.")
                        kwargs: dict[str, Any] = {"deduplicate": deduplicate}
                        for key in (
                            "summary",
                            "details",
                            "proposed_fix",
                            "why_it_matters",
                            "category",
                            "urgency",
                            "status",
                            "project",
                            "source_agent",
                            "source_session_id",
                            "evidence_refs",
                            "tags",
                            "quotes",
                            "session_refs",
                            "attachment_ids",
                            "dedup_key",
                            "council_verdict",
                            "triage_notes",
                            "promoted_task_id",
                            "issue_id",
                            "actor",
                            "reason",
                        ):
                            if key in body and body[key] is not None:
                                kwargs[key] = body[key]
                        if "issue_id" in kwargs:
                            kwargs["issue_id"] = _validate_explicit_issue_id(
                                kwargs["issue_id"]
                            )
                        issue = _get_issue_store().log_issue(body.get("title", ""), **kwargs)
                        res = {"ok": True, "issue": issue}
                        if dispatch_now:
                            _d_status, d_res = _dispatch_issue_to_maestro(issue)
                            if d_res.get("ok"):
                                res["dispatch"] = {
                                    "ok": True,
                                    "dispatched": True,
                                    **(
                                        d_res["dispatch"]
                                        if isinstance(d_res.get("dispatch"), dict)
                                        else {"result": d_res.get("dispatch")}
                                    ),
                                }
                            else:
                                res["dispatch"] = {
                                    "ok": False,
                                    "error": d_res.get("error", "Dispatch failed."),
                                }
                    except IssueError as exc:
                        res = _issue_error_result(exc)
                    except Exception as exc:
                        logger.exception("POST %s failed", path)
                        res = _issue_error_result(exc)
                    self._send_json(_status_for_result(res, default_ok=201), res, methods=_ISSUE_METHODS)
                    return

                if path.startswith("/api/issues/"):
                    parts = [unquote(p) for p in path[len("/api/issues/") :].split("/") if p]
                    if len(parts) == 2 and parts[1] == "triage":
                        try:
                            kwargs = {
                                "council_verdict": body["council_verdict"] if "council_verdict" in body else _ISSUE_UNSET,
                                "triage_notes": body["triage_notes"] if "triage_notes" in body else _ISSUE_UNSET,
                                "urgency": body["urgency"] if "urgency" in body else _ISSUE_UNSET,
                                "category": body["category"] if "category" in body else _ISSUE_UNSET,
                                "proposed_fix": body["proposed_fix"] if "proposed_fix" in body else _ISSUE_UNSET,
                                "status": body["status"] if "status" in body else "triaged",
                                "actor": body.get("actor") or "council",
                                "reason": body.get("reason") or "triaged",
                            }
                            issue = _get_issue_store().triage_issue(parts[0], **kwargs)
                            res = {"ok": True, "issue": issue}
                        except IssueError as exc:
                            res = _issue_error_result(exc)
                        except Exception as exc:
                            logger.exception("POST %s failed", path)
                            res = _issue_error_result(exc)
                        self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                        return

                    if len(parts) == 2 and parts[1] == "promote":
                        try:
                            if "task_id" not in body or body["task_id"] is None:
                                res = {
                                    "ok": False,
                                    "error": "missing_fields",
                                    "message": "task_id is required.",
                                }
                            else:
                                kwargs = {
                                    "triage_notes": body["triage_notes"] if "triage_notes" in body else _ISSUE_UNSET,
                                    "council_verdict": body["council_verdict"] if "council_verdict" in body else _ISSUE_UNSET,
                                    "actor": body.get("actor") or "user",
                                    "reason": body.get("reason") or "promoted to task",
                                }
                                issue = _get_issue_store().promote_issue(
                                    parts[0],
                                    body["task_id"],
                                    **kwargs,
                                )
                                res = {"ok": True, "issue": issue}
                        except IssueError as exc:
                            res = _issue_error_result(exc)
                        except Exception as exc:
                            logger.exception("POST %s failed", path)
                            res = _issue_error_result(exc)
                        self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                        return

                    if len(parts) == 2 and parts[1] == "dispatch":
                        try:
                            issue = _get_issue_store().get_issue(parts[0])
                            if issue is None:
                                raise IssueNotFoundError(f"Issue '{parts[0]}' not found.")
                            note = body.get("note") or ""
                            if not isinstance(note, str):
                                raise InvalidIssueValueError("note must be a string.")
                            extra_refs = body.get("session_refs")
                            if extra_refs is not None and not isinstance(extra_refs, list):
                                raise InvalidIssueValueError("session_refs must be a list.")
                            urgency_override = body.get("urgency")
                            if urgency_override is not None and not isinstance(urgency_override, str):
                                raise InvalidIssueValueError("urgency must be a string.")
                            status_code, res = _dispatch_issue_to_maestro(
                                issue,
                                note=note,
                                extra_session_refs=extra_refs,
                                urgency_override=urgency_override,
                            )
                            self._send_json(status_code, res, methods=_ISSUE_METHODS)
                            return
                        except IssueError as exc:
                            res = _issue_error_result(exc)
                            self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                            return
                        except Exception as exc:
                            logger.exception("POST %s failed", path)
                            res = _issue_error_result(exc)
                            self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                            return

                    res = {"ok": False, "error": "not_found", "message": "not found"}
                    self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                    return

                if path == "/api/v1/sync":
                    projects = body.get("projects")
                    res = service.sync(project_tokens=projects if projects else None)
                    self._send_json(_status_for_result(res), res)
                    return

                if path in ("/api/projects", "/api/v1/projects"):
                    res = service.create_project(body)
                    self._send_json(_status_for_result(res, default_ok=201), res)
                    return

                if path == "/api/v1/tasks/pause-all":
                    discard_session = bool(body.get("discard_session", False))
                    res = service.pause_all_tasks(discard_session=discard_session)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/tasks":
                    res = service.create_task(body)
                    self._send_json(_status_for_result(res, default_ok=201), res)
                    return

                if path.startswith("/api/v1/tasks/"):
                    parts = [unquote(p) for p in path[len("/api/v1/tasks/") :].split("/") if p]
                    if len(parts) == 2:
                        task_id, action = parts
                        source_token = body.get("source_token")
                        if action == "done":
                            res = service.mark_done(
                                task_id,
                                source_token=source_token,
                                graph_store=store_holder["store"],
                            )
                        elif action == "undone":
                            res = service.mark_undone(task_id, source_token=source_token)
                        elif action == "pause":
                            discard_session = bool(body.get("discard_session", False))
                            res = service.pause_task(
                                task_id,
                                source_token=source_token,
                                discard_session=discard_session,
                            )
                        elif action == "resume":
                            res = service.resume_task(task_id, source_token=source_token)
                        else:
                            self._send_json(404, {"ok": False, "error": "not found"})
                            return
                        self._send_json(_status_for_result(res), res)
                        return

                if path == "/api/v1/blocks/pause":
                    target = (body.get("target") or "").strip()
                    if not target:
                        self._send_json(400, {"ok": False, "error": "validation_error", "message": "target is required"})
                        return
                    res = service.pause_block(target)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/blocks/resume":
                    target = (body.get("target") or "").strip()
                    if not target:
                        self._send_json(400, {"ok": False, "error": "validation_error", "message": "target is required"})
                        return
                    res = service.resume_block(target)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/deadlines/apply":
                    scope = body.get("scope", "all")
                    target = body.get("target")
                    res = service.apply_deadlines(
                        task_id=target if scope == "task" else None,
                        project_token=target if scope == "project" else None,
                        all_projects=(scope == "all"),
                    )
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/calendar/sync":
                    res = service.sync_calendar(
                        time_override=body.get("time") or None,
                        force=bool(body.get("force", False)),
                        split=bool(body.get("split", True)),
                    )
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/config/reload":
                    res = service.reload_config()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/auth/google/start":
                    res = service.start_google_auth()
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/auth/google/complete":
                    state = str(body.get("state") or "").strip()
                    callback_url = str(body.get("callback_url") or "").strip()
                    res = service.complete_google_auth(state=state, callback_url=callback_url)
                    self._send_json(_status_for_result(res), res)
                    return

                if path == "/api/v1/agents/create-task":
                    from chronix.api.agent_bridge import create_chronix_task_via_agent

                    prompt = str(body.get("prompt") or "").strip()
                    agent_id = str(body.get("agent_id") or "").strip()
                    project = str(body.get("project") or "").strip() or None
                    interface_id = str(body.get("interface_id") or "").strip() or None
                    workspace_path = str(body.get("workspace_path") or "").strip() or None
                    if not prompt or not agent_id:
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "validation_error",
                                "message": "prompt and agent_id are required.",
                            },
                        )
                        return
                    res = create_chronix_task_via_agent(
                        prompt=prompt,
                        agent_id=agent_id,
                        project=project,
                        interface_id=interface_id,
                        workspace_path=workspace_path,
                    )
                    self._send_json(_status_for_result(res, default_ok=201), res)
                    return

                if path in ("/api/v1/agents/delegate", "/api/v1/agents/compose"):
                    from chronix.api.agent_bridge import delegate_chronix_task

                    task_id = str(body.get("task_id") or "").strip()
                    agent_id = str(body.get("agent_id") or "").strip()
                    interface_id = str(body.get("interface_id") or "").strip() or None
                    instructions = str(body.get("instructions") or body.get("prompt") or "")
                    mode = str(body.get("mode") or ("delegate" if path.endswith("/delegate") else "ask")).strip()
                    workspace_path = str(body.get("workspace_path") or "").strip() or None
                    if not task_id or not agent_id:
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "validation_error",
                                "message": "task_id and agent_id are required.",
                            },
                        )
                        return
                    if mode not in ("delegate", "ask", "edit"):
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "validation_error",
                                "message": "mode must be one of: delegate, ask, edit.",
                            },
                        )
                        return
                    if mode in ("ask", "edit") and not instructions.strip():
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "validation_error",
                                "message": "prompt is required for ask/edit mode.",
                            },
                        )
                        return
                    task_res = service.get_task(task_id)
                    if not task_res.get("ok"):
                        self._send_json(_status_for_result(task_res), task_res)
                        return
                    res = delegate_chronix_task(
                        task=task_res["task"],
                        agent_id=agent_id,
                        interface_id=interface_id,
                        instructions=instructions,
                        mode=mode,
                        workspace_path=workspace_path,
                    )
                    self._send_json(_status_for_result(res, default_ok=201), res)
                    return

                self._send_json(404, {"ok": False, "error": "not found"})
            except Exception as e:
                logger.exception("POST %s failed", path)
                self._send_json(500, {"ok": False, "error": "internal_error", "message": str(e)})

        def do_PATCH(self) -> None:
            if not self._check_mutation_csrf(require_json_if_body=True):
                return
            path = urlsplit(self.path).path
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(400, {"ok": False, "error": "validation_error", "message": err or "Bad request"})
                return

            try:
                if path.startswith("/api/graph/nodes/"):
                    node_id = unquote(path[len("/api/graph/nodes/") :]).strip("/")
                    if not node_id or "/" in node_id:
                        self._send_json(404, {"ok": False, "error": "not found"})
                        return
                    try:
                        node = _get_graph_store().update_node(
                            node_id,
                            title=body["title"] if "title" in body else _UNSET,
                            plan=body["plan"] if "plan" in body else _UNSET,
                            status=body["status"] if "status" in body else _UNSET,
                            parent_id=body["parent_id"] if "parent_id" in body else _UNSET,
                            assignee=body["assignee"] if "assignee" in body else _UNSET,
                            delegation_mode=body["delegation_mode"] if "delegation_mode" in body else _UNSET,
                            orchestration_provider=(
                                body["orchestration_provider"]
                                if "orchestration_provider" in body
                                else _UNSET
                            ),
                            orchestration_id=(
                                body["orchestration_id"]
                                if "orchestration_id" in body
                                else _UNSET
                            ),
                            assigned_agent=(
                                body["assigned_agent"]
                                if "assigned_agent" in body
                                else _UNSET
                            ),
                            pr_url=body["pr_url"] if "pr_url" in body else _UNSET,
                            provider_id=body["provider_id"] if "provider_id" in body else _UNSET,
                            provider_session_id=body["provider_session_id"] if "provider_session_id" in body else _UNSET,
                            conversation_url=body["conversation_url"] if "conversation_url" in body else _UNSET,
                            identity_discovery_method=body["identity_discovery_method"] if "identity_discovery_method" in body else _UNSET,
                            identity_match_score=body["identity_match_score"] if "identity_match_score" in body else _UNSET,
                            identity_verified_at=body["identity_verified_at"] if "identity_verified_at" in body else _UNSET,
                            project=body["project"] if "project" in body else _UNSET,
                            task_category=(
                                (
                                    (_ for _ in ()).throw(
                                        InvalidValueError("task_category must be a string or null")
                                    )
                                    if body["task_category"] is not None
                                    and not isinstance(body["task_category"], str)
                                    else body["task_category"]
                                )
                                if "task_category" in body
                                else _UNSET
                            ),
                            root_task_id=body["root_task_id"] if "root_task_id" in body else _UNSET,
                            checklist=body.get("checklist"),
                            reason=body.get("reason") or "",
                            actor=body.get("actor") or "user",
                            providers=_get_graph_providers(),
                        )
                        self._send_json(200, {"ok": True, "node": node}, methods="GET, POST, PATCH, OPTIONS")
                    except NodeNotFoundError as exc:
                        self._send_json(404, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    except CycleError as exc:
                        self._send_json(409, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    except (InvalidValueError, GraphError) as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)}, methods="GET, POST, PATCH, OPTIONS")
                    return

                if path.startswith("/api/issues/"):
                    parts = [unquote(p) for p in path[len("/api/issues/") :].split("/") if p]
                    if len(parts) != 1:
                        res = {"ok": False, "error": "not_found", "message": "not found"}
                        self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                        return
                    try:
                        kwargs = {
                            "title": body["title"] if "title" in body else _ISSUE_UNSET,
                            "summary": body["summary"] if "summary" in body else _ISSUE_UNSET,
                            "details": body["details"] if "details" in body else _ISSUE_UNSET,
                            "proposed_fix": body["proposed_fix"] if "proposed_fix" in body else _ISSUE_UNSET,
                            "why_it_matters": body["why_it_matters"] if "why_it_matters" in body else _ISSUE_UNSET,
                            "category": body["category"] if "category" in body else _ISSUE_UNSET,
                            "urgency": body["urgency"] if "urgency" in body else _ISSUE_UNSET,
                            "status": body["status"] if "status" in body else _ISSUE_UNSET,
                            "project": body["project"] if "project" in body else _ISSUE_UNSET,
                            "source_agent": body["source_agent"] if "source_agent" in body else _ISSUE_UNSET,
                            "source_session_id": body["source_session_id"] if "source_session_id" in body else _ISSUE_UNSET,
                            "evidence_refs": body["evidence_refs"] if "evidence_refs" in body else _ISSUE_UNSET,
                            "tags": body["tags"] if "tags" in body else _ISSUE_UNSET,
                            "quotes": body["quotes"] if "quotes" in body else _ISSUE_UNSET,
                            "session_refs": body["session_refs"] if "session_refs" in body else _ISSUE_UNSET,
                            "occurrence_count": body["occurrence_count"] if "occurrence_count" in body else _ISSUE_UNSET,
                            "council_verdict": body["council_verdict"] if "council_verdict" in body else _ISSUE_UNSET,
                            "triage_notes": body["triage_notes"] if "triage_notes" in body else _ISSUE_UNSET,
                            "promoted_task_id": body["promoted_task_id"] if "promoted_task_id" in body else _ISSUE_UNSET,
                            "actor": body.get("actor") or "user",
                            "reason": body.get("reason") or "",
                        }
                        issue = _get_issue_store().update_issue(parts[0], **kwargs)
                        res = {"ok": True, "issue": issue}
                    except IssueError as exc:
                        res = _issue_error_result(exc)
                    except Exception as exc:
                        logger.exception("PATCH %s failed", path)
                        res = _issue_error_result(exc)
                    self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                    return

                if path.startswith("/api/v1/tasks/"):
                    parts = [unquote(p) for p in path[len("/api/v1/tasks/") :].split("/") if p]
                    if len(parts) == 1:
                        res = service.update_task(parts[0], body)
                        self._send_json(_status_for_result(res), res)
                        return
                self._send_json(404, {"ok": False, "error": "not found"})
            except Exception as e:
                logger.exception("PATCH %s failed", path)
                self._send_json(500, {"ok": False, "error": "internal_error", "message": str(e)})

        def do_DELETE(self) -> None:
            if not self._check_mutation_csrf(require_json_if_body=False):
                return
            parsed = urlsplit(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path.startswith("/api/issues/attachments/"):
                    raw_tail = path[len("/api/issues/attachments/") :]
                    decoded_id = unquote(raw_tail)
                    if not decoded_id or "/" in decoded_id or "\\" in decoded_id:
                        res = {
                            "ok": False,
                            "error": "validation_error",
                            "message": "Invalid attachment_id.",
                        }
                        self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                        return
                    try:
                        deleted = _get_issue_store().delete_attachment(decoded_id)
                        if not deleted:
                            raise AttachmentNotFoundError(
                                f"Attachment '{decoded_id}' not found."
                            )
                        res = {"ok": True, "deleted": True, "id": decoded_id}
                    except IssueError as exc:
                        res = _issue_error_result(exc)
                    except Exception as exc:
                        logger.exception("DELETE %s failed", path)
                        res = _issue_error_result(exc)
                    self._send_json(_status_for_result(res), res, methods=_ISSUE_METHODS)
                    return

                if path.startswith("/api/v1/tasks/"):
                    parts = [unquote(p) for p in path[len("/api/v1/tasks/") :].split("/") if p]
                    if len(parts) == 1:
                        source_token = (qs.get("source") or [None])[0]
                        res = service.delete_task(parts[0], source_token=source_token)
                        self._send_json(_status_for_result(res), res)
                        return
                self._send_json(404, {"ok": False, "error": "not found"})
            except Exception as e:
                logger.exception("DELETE %s failed", path)
                self._send_json(500, {"ok": False, "error": "internal_error", "message": str(e)})

        def log_message(self, format: str, *args) -> None:
            logger.info("%s - %s", self.address_string(), format % args)

    return ChronixAPIHandler


def run_server(
    host: str = "127.0.0.1",
    port: int = 8766,
    *,
    demo: bool = False,
    open_browser: bool = False,
    static_dir: Optional[Path] = None,
) -> None:
    """Start the Chronix Web UI & API server."""
    demo_issue_store: Optional[IssueLedgerStore] = None
    if demo:
        from chronix.api.demo import setup_demo_workspace

        demo_config, demo_config_path = setup_demo_workspace()
        demo_issue_store = IssueLedgerStore(
            db_path=demo_config_path.parent / "issues.db",
            registry_path=demo_config.taxonomy.registry_path,
        )
        logger.info("Loaded isolated Chronix demo workspace")

    provider = ActiveTaskProvider()
    web_service = WebAppService(demo_mode=demo)
    server = ThreadingHTTPServer(
        (host, port),
        make_handler(
            provider,
            web_service=web_service,
            static_dir=static_dir,
            issue_store=demo_issue_store,
        ),
    )
    server.daemon_threads = True
    url = f"http://{host}:{port}"
    logger.info("Chronix Web UI & API listening on %s", url)

    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping Chronix API")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve the Chronix Web UI and local HTTP API."
    )
    parser.add_argument(
        "--host", default=os.environ.get("CHRONIX_API_HOST", "127.0.0.1")
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("CHRONIX_API_PORT", "8766"))
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run with a self-contained local demo workspace instead of ~/.config/chronix/config.toml.",
    )
    parser.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        help="Open the Chronix Web UI in your default browser.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=os.environ.get("CHRONIX_API_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run_server(
        host=args.host,
        port=args.port,
        demo=args.demo,
        open_browser=args.open_browser,
    )


if __name__ == "__main__":
    main()
