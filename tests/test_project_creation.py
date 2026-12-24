"""Unit tests for full Chronix project creation (Google Docs API, config persistence, CLI, and Web API)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chronix.api.server import make_handler
from chronix.api.web_service import WebAppService
from chronix.cli.app import ChronixShell
from chronix.cli.commands import _context, project_command
from chronix.cli.config_commands import config_add_project_command
from chronix.config.settings import ChronixConfig, GoogleDocsConfig, GoogleDocsSourceConfig, ProjectConfig
from chronix.core.project_creation import ProjectCreationError, create_project
from chronix.core.todo import TaskParser
from chronix.integrations.google_docs.client import GoogleDocsClient


def _make_mock_docs_service(
    *,
    created_doc_id: str = "doc-new-123",
    created_tab_id: str = "t.tab-456",
):
    """Build a mock Google Docs v1 discovery service."""
    service = MagicMock()
    docs_resource = service.documents.return_value

    docs_resource.create.return_value.execute.return_value = {
        "documentId": created_doc_id,
        "title": "Created Doc",
        "tabs": [{"tabProperties": {"tabId": "t.0", "title": "Tab 1"}}],
    }

    def _batch_update(documentId, body):
        call = MagicMock()
        requests = body.get("requests", [])
        if requests and "addDocumentTab" in requests[0]:
            title = requests[0]["addDocumentTab"]["tabProperties"]["title"]
            call.execute.return_value = {
                "documentId": documentId,
                "replies": [
                    {
                        "addDocumentTab": {
                            "tabProperties": {
                                "tabId": created_tab_id,
                                "title": title,
                            }
                        }
                    }
                ],
            }
        else:
            call.execute.return_value = {"documentId": documentId, "replies": []}
        return call

    docs_resource.batchUpdate.side_effect = _batch_update
    return service


def _make_mock_client(service=None) -> GoogleDocsClient:
    auth = MagicMock()
    auth.get_service.return_value = service or _make_mock_docs_service()
    return GoogleDocsClient(auth_strategy=auth)


@contextmanager
def _api_server(web_service: WebAppService):
    provider = SimpleNamespace(get_active_tasks=lambda now: [])
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(provider, web_service=web_service))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# GoogleDocsClient tests
# ---------------------------------------------------------------------------


def test_google_docs_client_create_tab_calls_add_document_tab_and_seeds_tasks():
    service = _make_mock_docs_service(created_tab_id="t.alpha")
    client = _make_mock_client(service)

    result = client.create_tab("shared-doc-1", "Alpha")

    assert result == {"document_id": "shared-doc-1", "tab_id": "t.alpha", "title": "Alpha"}
    calls = service.documents.return_value.batchUpdate.call_args_list
    assert len(calls) == 2

    add_req = calls[0].kwargs["body"]["requests"][0]
    assert calls[0].kwargs["documentId"] == "shared-doc-1"
    assert add_req == {"addDocumentTab": {"tabProperties": {"title": "Alpha"}}}

    seed_reqs = calls[1].kwargs["body"]["requests"]
    assert seed_reqs[0]["insertText"]["location"] == {"index": 1, "tabId": "t.alpha"}
    assert TaskParser.TASK_IDENTIFIER in seed_reqs[0]["insertText"]["text"]
    assert seed_reqs[1]["createParagraphBullets"]["bulletPreset"] == "BULLET_CHECKBOX"
    assert seed_reqs[1]["createParagraphBullets"]["range"]["tabId"] == "t.alpha"


def test_google_docs_client_create_document_calls_create_and_seeds_tasks():
    service = _make_mock_docs_service(created_doc_id="doc-brand-new")
    client = _make_mock_client(service)

    result = client.create_document("Beta")

    assert result["document_id"] == "doc-brand-new"
    service.documents.return_value.create.assert_called_once_with(body={"title": "Beta"})
    calls = service.documents.return_value.batchUpdate.call_args_list
    assert len(calls) == 1
    assert calls[0].kwargs["documentId"] == "doc-brand-new"
    seed_reqs = calls[0].kwargs["body"]["requests"]
    assert TaskParser.TASK_IDENTIFIER in seed_reqs[0]["insertText"]["text"]
    assert seed_reqs[1]["createParagraphBullets"]["bulletPreset"] == "BULLET_CHECKBOX"


# ---------------------------------------------------------------------------
# Core create_project service tests
# ---------------------------------------------------------------------------


def test_create_project_creates_tab_in_default_doc_and_persists_config(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    initial = ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-default")
    )
    initial.to_toml(cfg_path)

    service = _make_mock_docs_service(created_tab_id="t.proj1")
    client = _make_mock_client(service)

    result = create_project(
        "MyProject",
        priority=2,
        config_path=cfg_path,
        google_client=client,
    )

    assert result.mode == "tab"
    assert result.document_id == "shared-doc-default"
    assert result.tab_id == "t.proj1"
    assert result.project_tab == "MyProject"
    assert result.priority == 2

    reloaded = ChronixConfig.from_toml(cfg_path)
    proj = reloaded.find_project("MyProject")
    assert proj is not None
    assert proj.priority == 2
    assert len(proj.sources) == 1
    src = proj.sources[0]
    assert isinstance(src, GoogleDocsSourceConfig)
    assert src.document_id == "shared-doc-default"
    assert src.root_tab_id == "t.proj1"
    assert src.project_tab == "MyProject"


def test_create_project_with_new_doc_ignores_default_doc_and_creates_new_document(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    initial = ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-default")
    )
    initial.to_toml(cfg_path)

    service = _make_mock_docs_service(created_doc_id="doc-standalone-99")
    client = _make_mock_client(service)

    result = create_project(
        "StandaloneProj",
        new_doc=True,
        config_path=cfg_path,
        google_client=client,
    )

    assert result.mode == "new_doc"
    assert result.document_id == "doc-standalone-99"
    assert result.tab_id is None

    reloaded = ChronixConfig.from_toml(cfg_path)
    proj = reloaded.find_project("StandaloneProj")
    assert proj is not None
    src = proj.sources[0]
    assert isinstance(src, GoogleDocsSourceConfig)
    assert src.document_id == "doc-standalone-99"
    assert src.root_tab_id is None
    assert src.project_tab is None


def test_create_project_falls_back_to_new_doc_when_no_default_doc_configured(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    ChronixConfig().to_toml(cfg_path)

    service = _make_mock_docs_service(created_doc_id="doc-fallback-77")
    client = _make_mock_client(service)

    result = create_project(
        "FallbackProj",
        config_path=cfg_path,
        google_client=client,
    )

    assert result.mode == "new_doc"
    assert result.document_id == "doc-fallback-77"
    assert result.tab_id is None


def test_create_project_rejects_duplicate_before_calling_google_docs(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    initial = ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-default"),
        projects=[
            ProjectConfig(
                name="Existing",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-default", root_tab_id="t.old")],
            )
        ],
    )
    initial.to_toml(cfg_path)

    service = _make_mock_docs_service()
    client = _make_mock_client(service)

    with pytest.raises(ProjectCreationError) as exc_info:
        create_project("Existing", config_path=cfg_path, google_client=client)

    assert exc_info.value.error_code == "already_exists"
    service.documents.return_value.create.assert_not_called()
    service.documents.return_value.batchUpdate.assert_not_called()


def test_create_project_validation_errors(tmp_path: Path):
    cfg_path = tmp_path / "config.toml"
    ChronixConfig().to_toml(cfg_path)
    client = _make_mock_client()

    with pytest.raises(ProjectCreationError) as exc1:
        create_project("   ", config_path=cfg_path, google_client=client)
    assert exc1.value.error_code == "validation_error"

    with pytest.raises(ProjectCreationError) as exc2:
        create_project("X", new_doc=True, document_id="doc-1", config_path=cfg_path, google_client=client)
    assert exc2.value.error_code == "validation_error"

    with pytest.raises(ProjectCreationError) as exc3:
        create_project("X", require_tab=True, config_path=cfg_path, google_client=client)
    assert exc3.value.error_code == "validation_error"

    # Reserved excluded tab title ("todo" in any casing) rejected before API call
    ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-reserved")
    ).to_toml(cfg_path)
    service_reserved = _make_mock_docs_service()
    client_reserved = _make_mock_client(service_reserved)
    with pytest.raises(ProjectCreationError) as exc4:
        create_project("TODO", config_path=cfg_path, google_client=client_reserved)
    assert exc4.value.error_code == "validation_error"
    service_reserved.documents.return_value.batchUpdate.assert_not_called()


# ---------------------------------------------------------------------------
# CLI invocation tests
# ---------------------------------------------------------------------------


def test_cli_one_shot_project_create_tab_and_new_doc(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "config.toml"
    ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-cli")
    ).to_toml(cfg_path)

    service = _make_mock_docs_service(created_doc_id="doc-cli-new", created_tab_id="t.cli-1")
    client = _make_mock_client(service)

    monkeypatch.setattr(ChronixConfig, "get_default_path", classmethod(lambda cls: cfg_path))
    monkeypatch.setattr(_context, "google_client", client)
    monkeypatch.setattr(_context, "config", None)

    shell = ChronixShell()
    # One-shot `chronix project create Alpha` must NOT try to sync a project named "create"
    with patch("chronix.cli.app.sync_command") as mock_sync:
        rc = shell.execute_one_shot("project", ["create", "Alpha"])
        assert rc == 0
        mock_sync.assert_not_called()

    rc2 = project_command(["create", "Beta", "--new-doc", "--priority", "1"])
    assert rc2 == 0

    reloaded = ChronixConfig.from_toml(cfg_path)
    alpha = reloaded.find_project("Alpha")
    beta = reloaded.find_project("Beta")
    assert alpha is not None and alpha.sources[0].root_tab_id == "t.cli-1"
    assert beta is not None and beta.sources[0].document_id == "doc-cli-new" and beta.priority == 1


def test_cli_config_add_project_create_flags_and_backwards_compat(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "config.toml"
    ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-cfg")
    ).to_toml(cfg_path)

    service = _make_mock_docs_service(created_doc_id="doc-cfg-new", created_tab_id="t.cfg-tab")
    client = _make_mock_client(service)

    monkeypatch.setattr(ChronixConfig, "get_default_path", classmethod(lambda cls: cfg_path))
    monkeypatch.setattr(_context, "google_client", client)

    # New --create-tab flag
    assert config_add_project_command(["Gamma", "--create-tab"]) == 0
    # New --create-doc flag
    assert config_add_project_command(["Delta", "--create-doc"]) == 0
    # Backwards-compatible registration without API creation
    assert config_add_project_command(["Legacy", "--doc", "doc-existing", "--tab", "t.existing"]) == 0

    reloaded = ChronixConfig.from_toml(cfg_path)
    assert reloaded.find_project("Gamma").sources[0].root_tab_id == "t.cfg-tab"
    assert reloaded.find_project("Delta").sources[0].document_id == "doc-cfg-new"
    legacy = reloaded.find_project("Legacy")
    assert legacy.sources[0].document_id == "doc-existing"
    assert legacy.sources[0].root_tab_id == "t.existing"


# ---------------------------------------------------------------------------
# Dashboard API tests
# ---------------------------------------------------------------------------


def test_dashboard_api_post_projects_tab_and_new_doc(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "config.toml"
    ChronixConfig(
        google_docs=GoogleDocsConfig(default_project_document_id="shared-doc-web")
    ).to_toml(cfg_path)

    service = _make_mock_docs_service(created_doc_id="doc-web-new", created_tab_id="t.web-1")
    client = _make_mock_client(service)

    monkeypatch.setattr(ChronixConfig, "get_default_path", classmethod(lambda cls: cfg_path))
    monkeypatch.setattr(_context, "google_client", client)
    monkeypatch.setattr(_context, "config", ChronixConfig.from_toml(cfg_path))
    monkeypatch.setattr(_context, "projects", [])

    web_service = WebAppService(demo_mode=False)
    with _api_server(web_service) as base_url:
        # POST /api/projects (tab mode)
        status, body = _post_json(
            f"{base_url}/api/projects",
            {"name": "WebTabProj", "mode": "tab", "priority": 3},
        )
        assert status == 201
        assert body["ok"] is True
        assert body["project"]["name"] == "WebTabProj"
        assert body["project"]["mode"] == "tab"
        assert body["project"]["document_id"] == "shared-doc-web"
        assert body["project"]["tab_id"] == "t.web-1"
        assert body["project"]["priority"] == 3

        # POST /api/v1/projects (new_doc mode)
        status2, body2 = _post_json(
            f"{base_url}/api/v1/projects",
            {"name": "WebDocProj", "mode": "new_doc"},
        )
        assert status2 == 201
        assert body2["ok"] is True
        assert body2["project"]["mode"] == "new_doc"
        assert body2["project"]["document_id"] == "doc-web-new"
        assert body2["project"]["tab_id"] is None

        # Duplicate returns 409
        status_dup, body_dup = _post_json(
            f"{base_url}/api/projects",
            {"name": "WebTabProj", "mode": "tab"},
        )
        assert status_dup == 409
        assert body_dup["ok"] is False
        assert body_dup["error"] == "already_exists"

        # Empty name returns 400
        status_bad, body_bad = _post_json(
            f"{base_url}/api/projects",
            {"name": "   "},
        )
        assert status_bad == 400
        assert body_bad["ok"] is False

        # Fractional priority returns 400 instead of truncating
        status_frac, body_frac = _post_json(
            f"{base_url}/api/projects",
            {"name": "FracProj", "mode": "new_doc", "priority": 1.9},
        )
        assert status_frac == 400
        assert body_frac["ok"] is False
        assert body_frac["error"] == "validation_error"

        # GET /api/v1/projects exposes default_project_document_id
        with urlopen(f"{base_url}/api/v1/projects") as resp:
            proj_list = json.loads(resp.read().decode("utf-8"))
            assert proj_list["ok"] is True
            assert proj_list["default_project_document_id"] == "shared-doc-web"
            names = [p["name"] for p in proj_list["projects"]]
            assert "WebTabProj" in names
            assert "WebDocProj" in names


def test_dashboard_api_post_projects_rejected_in_demo_mode():
    web_service = WebAppService(demo_mode=True)
    with _api_server(web_service) as base_url:
        status, body = _post_json(f"{base_url}/api/projects", {"name": "DemoProj"})
        assert status == 409
        assert body["ok"] is False
        assert body["error"] == "demo_mode"
