"""Tests for Chronix's Notify (WhatsApp) HTTP gateway integration."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from chronix.cli.app import ChronixShell
from chronix.cli.commands import graph_command, notify_command
from chronix.config import ChronixConfig, NotifyConfig
from chronix.config.settings import NOTIFY_ENV_FILE_ENV_VAR, _load_notify_env_file
from chronix.core.graph import GRAPH_DB_ENV_VAR, TaskGraphStore
from chronix.integrations.notify import NotifyClient, NotifyError
from chronix.mcp import tools_notify


class _FakeHTTPResponse:
    """Minimal context-manager mock for urllib.request.urlopen responses."""

    def __init__(self, body: dict | str, status: int = 200) -> None:
        self._raw = (
            json.dumps(body).encode("utf-8")
            if isinstance(body, dict)
            else body.encode("utf-8")
        )
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _capture_urlopen(response_body: dict | None = None):
    """Return a fake urlopen and a list capturing (url, headers, payload, timeout)."""
    captured: list[dict] = []

    def fake_urlopen(req, timeout=None):
        headers = {k.lower(): v for k, v in req.header_items()}
        payload = json.loads(req.data.decode("utf-8")) if req.data else None
        captured.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "headers": headers,
                "payload": payload,
                "timeout": timeout,
            }
        )
        return _FakeHTTPResponse(response_body if response_body is not None else {"id": "notif-1", "status": "queued"})

    return fake_urlopen, captured


# ---------------------------------------------------------------------------
# 1. Config parsing, env var fallback, and TOML roundtrip
# ---------------------------------------------------------------------------


def test_notify_config_defaults_and_backwards_compatible_toml(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NOTIFY_API_URL", raising=False)
    monkeypatch.delenv("NOTIFY_API_KEY", raising=False)
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(tmp_path / "missing-notify.env"))

    legacy_toml = tmp_path / "legacy.toml"
    legacy_toml.write_text("[scheduling]\ntimezone = 'UTC'\n", encoding="utf-8")

    cfg = ChronixConfig.from_toml(legacy_toml)
    assert cfg.notify.enabled is False
    assert cfg.notify.api_url == "http://127.0.0.1:3000"
    assert cfg.notify.api_key is None
    assert cfg.notify.source == "chronix"
    assert cfg.notify.recipient is None
    assert cfg.notify.timeout_seconds == 10.0
    assert cfg.notify.notify_on_blocked is True
    assert cfg.notify.effective_api_url() == "http://127.0.0.1:3000"
    assert cfg.notify.effective_api_key() is None


def test_notify_config_env_var_fallbacks_and_precedence(monkeypatch):
    monkeypatch.setenv("NOTIFY_API_URL", "https://notify.private.internal/")
    monkeypatch.setenv("NOTIFY_API_KEY", "env-secret-token")

    unset_cfg = NotifyConfig(enabled=True)
    assert unset_cfg.effective_api_url() == "https://notify.private.internal"
    assert unset_cfg.effective_api_key() == "env-secret-token"
    assert NotifyClient(unset_cfg).is_configured() is True

    explicit_cfg = NotifyConfig(
        enabled=True,
        api_url="http://127.0.0.1:4100/",
        api_key="config-secret-token",
    )
    assert explicit_cfg.effective_api_url() == "http://127.0.0.1:4100"
    assert explicit_cfg.effective_api_key() == "config-secret-token"


def test_notify_config_toml_roundtrip_without_leaking_env_secret(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NOTIFY_API_KEY", "super-secret-env-key")
    monkeypatch.setenv("NOTIFY_API_URL", "https://notify.env.local")

    cfg = ChronixConfig(
        notify=NotifyConfig(
            enabled=True,
            source="chronix-prod",
            recipient="+15551234567",
            timeout_seconds=15.0,
            notify_on_blocked=False,
        )
    )
    out = tmp_path / "config.toml"
    cfg.to_toml(out)

    raw_toml = out.read_text(encoding="utf-8")
    assert "super-secret-env-key" not in raw_toml

    reloaded = ChronixConfig.from_toml(out)
    assert reloaded.notify.enabled is True
    assert reloaded.notify.source == "chronix-prod"
    assert reloaded.notify.recipient == "+15551234567"
    assert reloaded.notify.timeout_seconds == 15.0
    assert reloaded.notify.notify_on_blocked is False
    assert reloaded.notify.api_key is None
    assert reloaded.notify.effective_api_key() == "super-secret-env-key"


def test_notify_config_loads_from_notify_env_file_and_keeps_secrets_out_of_toml(
    tmp_path: Path, monkeypatch
):
    monkeypatch.delenv("NOTIFY_API_URL", raising=False)
    monkeypatch.delenv("NOTIFY_API_KEY", raising=False)

    env_file = tmp_path / "notify.env"
    env_file.write_text(
        "NOTIFY_API_URL=https://notify.stowed.internal/\n"
        "NOTIFY_API_KEY=stowed-secret-token\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(env_file))

    cfg = ChronixConfig(notify=NotifyConfig(enabled=True))
    assert cfg.notify.effective_api_url() == "https://notify.stowed.internal"
    assert cfg.notify.effective_api_key() == "stowed-secret-token"
    assert NotifyClient(cfg.notify).is_configured() is True

    out = tmp_path / "config.toml"
    cfg.to_toml(out)
    raw_toml = out.read_text(encoding="utf-8")
    assert "stowed-secret-token" not in raw_toml
    assert "notify.stowed.internal" not in raw_toml

    reloaded = ChronixConfig.from_toml(out)
    assert reloaded.notify.api_key is None
    assert reloaded.notify.effective_api_key() == "stowed-secret-token"


def test_notify_config_precedence_config_env_file_default(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NOTIFY_API_URL", raising=False)
    monkeypatch.delenv("NOTIFY_API_KEY", raising=False)

    # 1. Missing notify.env -> defaults
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(tmp_path / "does-not-exist.env"))
    default_cfg = NotifyConfig(enabled=True)
    assert default_cfg.effective_api_url() == "http://127.0.0.1:3000"
    assert default_cfg.effective_api_key() is None

    # 2. notify.env overrides defaults
    env_file = tmp_path / "notify.env"
    env_file.write_text(
        "NOTIFY_API_URL=https://from-file.example/\n"
        "NOTIFY_API_KEY=file-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(env_file))
    file_cfg = NotifyConfig(enabled=True)
    assert file_cfg.effective_api_url() == "https://from-file.example"
    assert file_cfg.effective_api_key() == "file-key"

    # 3. Process env overrides notify.env
    monkeypatch.setenv("NOTIFY_API_URL", "https://from-env.example/")
    monkeypatch.setenv("NOTIFY_API_KEY", "env-key")
    env_cfg = NotifyConfig(enabled=True)
    assert env_cfg.effective_api_url() == "https://from-env.example"
    assert env_cfg.effective_api_key() == "env-key"

    # 4. Explicit config.toml overrides process env and notify.env
    explicit_cfg = NotifyConfig(
        enabled=True,
        api_url="https://from-config.example/",
        api_key="config-key",
    )
    assert explicit_cfg.effective_api_url() == "https://from-config.example"
    assert explicit_cfg.effective_api_key() == "config-key"


def test_load_notify_env_file_parses_quotes_comments_and_missing_file(tmp_path: Path, monkeypatch):
    # Missing file returns {}
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(tmp_path / "missing.env"))
    assert _load_notify_env_file() == {}

    env_file = tmp_path / "notify.env"
    env_file.write_text(
        "\n"
        "# Full line comment\n"
        "   # Indented comment\n"
        'NOTIFY_API_URL = "https://quoted.example:8443/"\n'
        "NOTIFY_API_KEY='single-quoted-key=with=equals'\n"
        "export EXTRA_KEY=plain_value\n"
        "MALFORMED_LINE_NO_EQUALS\n"
        "=orphan_value\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(env_file))

    parsed = _load_notify_env_file()
    assert parsed == {
        "NOTIFY_API_URL": "https://quoted.example:8443/",
        "NOTIFY_API_KEY": "single-quoted-key=with=equals",
        "EXTRA_KEY": "plain_value",
    }

    monkeypatch.delenv("NOTIFY_API_URL", raising=False)
    monkeypatch.delenv("NOTIFY_API_KEY", raising=False)
    cfg = NotifyConfig(enabled=True)
    assert cfg.effective_api_url() == "https://quoted.example:8443"
    assert cfg.effective_api_key() == "single-quoted-key=with=equals"


# ---------------------------------------------------------------------------
# 2. NotifyClient payload formatting, headers, helpers, no-op, and errors
# ---------------------------------------------------------------------------


def test_notify_client_templates_exact_payloads_and_headers():
    cfg = NotifyConfig(
        enabled=True,
        api_url="http://127.0.0.1:3000/",
        api_key="caller-secret-123",
        source="chronix",
        recipient="+15550001111",
        timeout_seconds=7.5,
    )
    client = NotifyClient(cfg)
    ts = datetime(2026, 10, 30, 11, 0, 0, tzinfo=timezone.utc)
    fake_urlopen, captured = _capture_urlopen({"id": "n-100", "status": "sent"})

    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen):
        # 1. alert
        res_alert = client.send(
            "alert",
            "CPU alert",
            "CPU usage reached 95%",
            idempotency_key="key-alert-1",
            occurred_at=ts,
        )
        # 2. event
        client.send(
            "event",
            "Deploy finished",
            "Build 42 deployed",
            idempotency_key="key-event-1",
            source="chronix-ci",
            occurred_at=ts,
        )
        # 3. message (must omit occurredAt and checkedAt)
        client.send(
            "message",
            "Daily digest",
            "3 tasks completed today",
            recipient="+15559998888",
        )
        # 4. health (must use checkedAt and omit occurredAt and source)
        client.send(
            "health",
            "Gateway health",
            "All checks green",
            occurred_at=ts,
        )

    assert res_alert == {"id": "n-100", "status": "sent"}
    assert len(captured) == 4

    # Common HTTP contract checks
    for call in captured:
        assert call["url"] == "http://127.0.0.1:3000/v1/notifications"
        assert call["method"] == "POST"
        assert call["headers"]["authorization"] == "Bearer caller-secret-123"
        assert call["headers"]["content-type"] == "application/json"
        assert call["timeout"] == 7.5

    assert captured[0]["payload"] == {
        "template": "alert",
        "title": "CPU alert",
        "body": "CPU usage reached 95%",
        "source": "chronix",
        "occurredAt": "2026-10-30T11:00:00.000Z",
        "idempotencyKey": "key-alert-1",
        "recipient": "+15550001111",
    }

    assert captured[1]["payload"] == {
        "template": "event",
        "title": "Deploy finished",
        "body": "Build 42 deployed",
        "source": "chronix-ci",
        "occurredAt": "2026-10-30T11:00:00.000Z",
        "idempotencyKey": "key-event-1",
        "recipient": "+15550001111",
    }

    assert captured[2]["payload"] == {
        "template": "message",
        "title": "Daily digest",
        "body": "3 tasks completed today",
        "source": "chronix",
        "recipient": "+15559998888",
    }
    assert "occurredAt" not in captured[2]["payload"]
    assert "checkedAt" not in captured[2]["payload"]
    assert "idempotencyKey" not in captured[2]["payload"]

    assert captured[3]["payload"] == {
        "template": "health",
        "title": "Gateway health",
        "body": "All checks green",
        "checkedAt": "2026-10-30T11:00:00.000Z",
        "recipient": "+15550001111",
    }
    assert "occurredAt" not in captured[3]["payload"]
    assert "source" not in captured[3]["payload"]


def test_notify_client_helper_methods_and_deterministic_idempotency():
    cfg = NotifyConfig(enabled=True, api_key="secret-abc")
    client = NotifyClient(cfg)
    fake_urlopen, captured = _capture_urlopen()

    dict_node = {"id": "n_deadbeef", "title": "Wire OAuth callback", "version": 3, "project": "chronix"}
    obj_node = SimpleNamespace(id="n_11223344", title="Ship release", version=2, project="")

    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen):
        client.send_alert("Heads up", "Deadline in 1h", idempotency_key="dl-1")
        client.send_task_blocked(dict_node, reason="waiting on Meta template approval")
        client.send_task_blocked(obj_node)
        client.send_approval_needed(
            "Approval waiting",
            "Please review PR #45",
            thread_url="https://plannotator.local/threads/45",
            idempotency_key="approval-45",
        )

    assert captured[0]["payload"]["template"] == "alert"
    assert captured[0]["payload"]["idempotencyKey"] == "dl-1"

    assert captured[1]["payload"]["template"] == "alert"
    assert captured[1]["payload"]["idempotencyKey"] == "chronix-blocked-n_deadbeef-v3"
    assert "chronix" in captured[1]["payload"]["title"]
    assert "waiting on Meta template approval" in captured[1]["payload"]["body"]

    assert captured[2]["payload"]["idempotencyKey"] == "chronix-blocked-n_11223344-v2"
    assert "Ship release" in captured[2]["payload"]["title"]

    assert captured[3]["payload"]["template"] == "alert"
    assert captured[3]["payload"]["idempotencyKey"] == "approval-45"
    assert "https://plannotator.local/threads/45" in captured[3]["payload"]["body"]


def test_notify_client_disabled_noop_and_error_handling(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NOTIFY_API_KEY", raising=False)
    monkeypatch.setenv(NOTIFY_ENV_FILE_ENV_VAR, str(tmp_path / "missing-notify.env"))

    disabled_client = NotifyClient(NotifyConfig(enabled=False))
    assert disabled_client.is_configured() is False
    with patch("chronix.integrations.notify.client.urlopen") as mock_open:
        res = disabled_client.send("alert", "Test", "Body")
    assert res == {"skipped": True, "reason": "disabled"}
    mock_open.assert_not_called()

    # Enabled without API key -> NotifyError
    missing_key_client = NotifyClient(NotifyConfig(enabled=True))
    assert missing_key_client.is_configured() is False
    with pytest.raises(NotifyError, match="API key"):
        missing_key_client.send("alert", "Test", "Body")

    # Invalid template -> NotifyError
    valid_client = NotifyClient(NotifyConfig(enabled=True, api_key="secret"))
    with pytest.raises(NotifyError, match="Invalid template"):
        valid_client.send("unknown", "Test", "Body")

    # HTTP error -> NotifyError with status_code
    http_err = HTTPError(
        url="http://127.0.0.1:3000/v1/notifications",
        code=401,
        msg="Unauthorized",
        hdrs=None,
        fp=BytesIO(b'{"error":"invalid token"}'),
    )
    with patch("chronix.integrations.notify.client.urlopen", side_effect=http_err):
        with pytest.raises(NotifyError) as exc_info:
            valid_client.send_alert("Test", "Body")
    assert exc_info.value.status_code == 401
    assert "401" in str(exc_info.value)

    # Network error -> NotifyError
    with patch("chronix.integrations.notify.client.urlopen", side_effect=URLError("connection refused")):
        with pytest.raises(NotifyError, match="Failed to reach Notify API"):
            valid_client.send_alert("Test", "Body")


# ---------------------------------------------------------------------------
# 3. CLI: notify status / notify send / graph update --status blocked
# ---------------------------------------------------------------------------


def test_cli_notify_status_and_send(monkeypatch, capsys):
    secret = "super-sensitive-bearer-token-9999"
    cfg = ChronixConfig(
        notify=NotifyConfig(
            enabled=True,
            api_url="http://127.0.0.1:3000",
            api_key=secret,
            source="chronix",
        )
    )
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: cfg))

    shell = ChronixShell()
    assert "notify" in shell.commands

    assert notify_command(["status"]) == 0
    out = capsys.readouterr().out
    assert "Enabled:" in out
    assert "True" in out
    assert "configured" in out
    assert secret not in out  # Never leak API key!

    fake_urlopen, captured = _capture_urlopen({"id": "msg-77"})
    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen):
        rc = notify_command(
            ["send", "Test ping", "Hello from Chronix", "--template", "message", "--key", "ping-1"]
        )
    assert rc == 0
    assert len(captured) == 1
    assert captured[0]["payload"]["template"] == "message"
    assert captured[0]["payload"]["title"] == "Test ping"
    assert captured[0]["payload"]["body"] == "Hello from Chronix"
    assert captured[0]["payload"]["idempotencyKey"] == "ping-1"
    assert "occurredAt" not in captured[0]["payload"]


def test_cli_graph_update_blocked_auto_notify_and_graceful_degradation(tmp_path: Path, monkeypatch, capsys):
    db_path = tmp_path / "graph.db"
    monkeypatch.setenv(GRAPH_DB_ENV_VAR, str(db_path))

    store = TaskGraphStore(db_path)
    node = store.create_node("Verify WhatsApp webhook", project="chronix")

    cfg = ChronixConfig(
        notify=NotifyConfig(
            enabled=True,
            api_url="http://127.0.0.1:3000",
            api_key="test-key",
            notify_on_blocked=True,
        )
    )
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: cfg))

    # Case 1: status becomes blocked -> auto-fires WhatsApp alert
    fake_urlopen, captured = _capture_urlopen({"id": "blk-1"})
    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen):
        rc = graph_command(
            ["update", node["id"], "--status", "blocked", "--reason", "waiting on DNS"]
        )
    assert rc == 0
    assert len(captured) == 1
    assert captured[0]["payload"]["template"] == "alert"
    assert captured[0]["payload"]["idempotencyKey"] == f"chronix-blocked-{node['id']}-v2"
    assert "waiting on DNS" in captured[0]["payload"]["body"]

    # Case 2: Notify gateway unreachable -> graph update STILL succeeds (graceful degradation)
    node2 = store.create_node("Configure reverse proxy", project="chronix")
    with patch(
        "chronix.integrations.notify.client.urlopen",
        side_effect=URLError("connection refused"),
    ):
        rc2 = graph_command(
            ["update", node2["id"], "--status", "blocked", "--reason", "port 443 closed"]
        )
    assert rc2 == 0
    updated_node2 = store.get_node(node2["id"])
    assert updated_node2 is not None
    assert updated_node2["status"] == "blocked"
    out = capsys.readouterr().out
    assert "Failed to send blocked-task WhatsApp alert" in out

    # Case 3: notify_on_blocked=False, explicit --notify flag still triggers alert
    cfg_manual = ChronixConfig(
        notify=NotifyConfig(
            enabled=True,
            api_url="http://127.0.0.1:3000",
            api_key="test-key",
            notify_on_blocked=False,
        )
    )
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: cfg_manual))
    node3 = store.create_node("Manual notify node", project="chronix")
    fake_urlopen3, captured3 = _capture_urlopen({"id": "blk-3"})
    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen3):
        rc3 = graph_command(["update", node3["id"], "--status", "blocked", "--notify"])
    assert rc3 == 0
    assert len(captured3) == 1
    assert captured3[0]["payload"]["idempotencyKey"] == f"chronix-blocked-{node3['id']}-v2"


# ---------------------------------------------------------------------------
# 4. MCP tool: notify_send
# ---------------------------------------------------------------------------


def test_mcp_notify_send_tool(monkeypatch):
    cfg = ChronixConfig(
        notify=NotifyConfig(
            enabled=True,
            api_url="http://127.0.0.1:3000",
            api_key="mcp-secret",
            source="chronix",
        )
    )
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: cfg))

    fake_urlopen, captured = _capture_urlopen({"id": "mcp-1", "status": "queued"})
    with patch("chronix.integrations.notify.client.urlopen", side_effect=fake_urlopen):
        res = tools_notify.notify_send(
            title="Approval needed",
            body="Plannotator thread #12 needs review",
            template="alert",
            idempotency_key="plannotator-12",
        )
    assert res == {"ok": True, "result": {"id": "mcp-1", "status": "queued"}}
    assert captured[0]["payload"]["idempotencyKey"] == "plannotator-12"

    # Validation errors
    bad_tmpl = tools_notify.notify_send(title="Hi", body="Body", template="bogus")
    assert bad_tmpl["ok"] is False
    assert bad_tmpl["error"] == "validation_error"
    assert bad_tmpl["field"] == "template"

    empty_title = tools_notify.notify_send(title="  ", body="Body")
    assert empty_title["ok"] is False
    assert empty_title["error"] == "validation_error"

    # Network failure -> structured command_failed
    with patch("chronix.integrations.notify.client.urlopen", side_effect=URLError("down")):
        failed = tools_notify.notify_send(title="Hi", body="Body")
    assert failed["ok"] is False
    assert failed["error"] == "command_failed"

    # Disabled -> ok + skipped
    disabled_cfg = ChronixConfig(notify=NotifyConfig(enabled=False))
    monkeypatch.setattr(ChronixConfig, "load_or_default", classmethod(lambda cls: disabled_cfg))
    skipped = tools_notify.notify_send(title="Hi", body="Body")
    assert skipped == {"ok": True, "skipped": True, "reason": "disabled"}
