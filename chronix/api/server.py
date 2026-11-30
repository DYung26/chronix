"""Loopback-only HTTP server for desktop widgets, graph API, and local integrations."""

from __future__ import annotations

import argparse
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from chronix.api.graph_view import GRAPH_VIEW_HTML
from chronix.api.service import ActiveTaskProvider, create_payload
from chronix.core.graph import (
    CycleError,
    GraphError,
    InvalidValueError,
    NodeNotFoundError,
    TaskGraphStore,
    _UNSET,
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


def make_handler(
    provider: ActiveTaskProvider,
    graph_store: Optional[TaskGraphStore] = None,
):
    store_holder: dict[str, Optional[TaskGraphStore]] = {"store": graph_store}

    def _get_graph_store() -> TaskGraphStore:
        if store_holder["store"] is None:
            store_holder["store"] = TaskGraphStore()
        return store_holder["store"]

    class ChronixAPIHandler(BaseHTTPRequestHandler):
        def _send_cors_headers(self, *, methods: str = "GET, OPTIONS") -> bool:
            origin = self.headers.get("Origin")
            if origin not in ALLOWED_ORIGINS:
                return False

            self.send_header("Access-Control-Allow-Origin", origin)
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

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise InvalidValueError("Invalid Content-Length header") from exc
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise InvalidValueError("Request body must be valid JSON") from exc
            if not isinstance(data, dict):
                raise InvalidValueError("Request JSON body must be an object")
            return data

        def do_OPTIONS(self) -> None:
            origin = self.headers.get("Origin")
            if origin is not None and origin not in ALLOWED_ORIGINS:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            path = urlsplit(self.path).path
            methods = (
                "GET, POST, PATCH, OPTIONS"
                if path.startswith("/api/graph")
                else "GET, OPTIONS"
            )
            self.send_response(204)
            self._send_cors_headers(methods=methods)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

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
                project = query.get("project", [None])[0] or None
                root_id = query.get("root_id", [None])[0] or None
                try:
                    graph = _get_graph_store().get_graph(project=project, root_id=root_id)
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
                project = query.get("project", [None])[0] or None
                try:
                    ready = _get_graph_store().get_ready_nodes(project=project)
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

            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if path != "/api/graph/nodes":
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            try:
                body = self._read_json_body()
                title = body.get("title", "")
                if not isinstance(title, str):
                    raise InvalidValueError("title must be a string")
                depends_on = body.get("depends_on")
                if depends_on is not None and not isinstance(depends_on, list):
                    raise InvalidValueError("depends_on must be a list of node IDs")

                node = _get_graph_store().create_node(
                    title,
                    project=body.get("project") or "",
                    parent_id=body.get("parent_id") or None,
                    discovered_from=body.get("discovered_from") or None,
                    depends_on=depends_on,
                    root_task_id=body.get("root_task_id") or None,
                    plan=body.get("plan") or "",
                    status=body.get("status") or "pending",
                    assignee=body.get("assignee") or None,
                    actor=body.get("actor") or "user",
                    reason=body.get("reason") or "created",
                )
                self._send_json(
                    201,
                    {"ok": True, "node": node},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except NodeNotFoundError as exc:
                self._send_json(
                    404,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except CycleError as exc:
                self._send_json(
                    409,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except (InvalidValueError, GraphError) as exc:
                self._send_json(
                    400,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )

        def do_PATCH(self) -> None:
            path = urlsplit(self.path).path
            prefix = "/api/graph/nodes/"
            if not path.startswith(prefix):
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            node_id = unquote(path[len(prefix) :]).strip("/")
            if not node_id or "/" in node_id:
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            try:
                body = self._read_json_body()
                node = _get_graph_store().update_node(
                    node_id,
                    title=body["title"] if "title" in body else _UNSET,
                    plan=body["plan"] if "plan" in body else _UNSET,
                    status=body["status"] if "status" in body else _UNSET,
                    parent_id=body["parent_id"] if "parent_id" in body else _UNSET,
                    assignee=body["assignee"] if "assignee" in body else _UNSET,
                    project=body["project"] if "project" in body else _UNSET,
                    root_task_id=body["root_task_id"] if "root_task_id" in body else _UNSET,
                    reason=body.get("reason") or "",
                    actor=body.get("actor") or "user",
                )
                self._send_json(
                    200,
                    {"ok": True, "node": node},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except NodeNotFoundError as exc:
                self._send_json(
                    404,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except CycleError as exc:
                self._send_json(
                    409,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )
            except (InvalidValueError, GraphError) as exc:
                self._send_json(
                    400,
                    {"ok": False, "error": str(exc)},
                    methods="GET, POST, PATCH, OPTIONS",
                )

        def log_message(self, format: str, *args) -> None:
            logger.info("%s - %s", self.address_string(), format % args)

    return ChronixAPIHandler


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve Chronix's desktop widget and subtask graph HTTP API."
    )
    parser.add_argument(
        "--host", default=os.environ.get("CHRONIX_API_HOST", "127.0.0.1")
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("CHRONIX_API_PORT", "8766"))
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=os.environ.get("CHRONIX_API_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    server = ThreadingHTTPServer(
        (args.host, args.port), make_handler(ActiveTaskProvider())
    )
    server.daemon_threads = True
    logger.info("Chronix API listening on %s:%s", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping Chronix API")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
