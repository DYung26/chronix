"""Tests for OAuthAuth disk reload and stale-credential recovery."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from chronix.integrations.google_docs import auth as auth_module


class _FakeCreds:
    def __init__(self, *, valid: bool, expired: bool = False, refresh_token: str | None = "rt", fail_refresh: bool = False):
        self.valid = valid
        self.expired = expired
        self.refresh_token = refresh_token
        self._fail_refresh = fail_refresh
        self.refresh_calls = 0

    def refresh(self, _request):
        self.refresh_calls += 1
        if self._fail_refresh:
            raise RuntimeError("invalid_grant: Token has been expired or revoked.")
        self.valid = True
        self.expired = False

    def to_json(self) -> str:
        return '{"token": "refreshed"}'


def test_oauth_reloads_token_when_file_changes_on_disk(tmp_path: Path, monkeypatch):
    creds_path = tmp_path / "credentials.json"
    token_path = tmp_path / "token.json"
    creds_path.write_text("{}", encoding="utf-8")
    token_path.write_text('{"v": 1}', encoding="utf-8")

    stale = _FakeCreds(valid=False, expired=True, fail_refresh=True)
    fresh = _FakeCreds(valid=True, expired=False)
    loaded = iter([stale, fresh])

    monkeypatch.setattr(
        auth_module.Credentials,
        "from_authorized_user_file",
        lambda *_args, **_kwargs: next(loaded),
    )

    strategy = auth_module.OAuthAuth(creds_path, token_path)

    # First call sees stale token and fails refresh -> raises without keeping stale token cached
    with pytest.raises(RuntimeError, match="interactive authorization"):
        strategy.get_credentials(interactive=False)
    assert strategy._credentials is None

    # External CLI re-auth writes a newer token.json
    token_path.write_text('{"v": 2}', encoding="utf-8")
    stat = token_path.stat()
    os.utime(token_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    # Next non-interactive call (MCP/API/dashboard) automatically loads the fresh token
    result = strategy.get_credentials(interactive=False)
    assert result is fresh
