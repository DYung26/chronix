"""Tests for the decoupled Chronix -> Maestro agent bridge."""

from __future__ import annotations

from chronix.api import agent_bridge


def test_get_agent_capabilities_degrades_gracefully_when_maestro_missing(monkeypatch):
    monkeypatch.setattr(agent_bridge, "_find_maestro_python", lambda: None)
    res = agent_bridge.get_agent_capabilities()
    assert res["ok"] is True
    assert res["available"] is False
    assert res["agents"] == []
    assert res["interfaces"] == []


def test_delegate_chronix_task_builds_expected_envelopes(monkeypatch):
    captured: list[tuple[str, dict]] = []

    def fake_bridge(action, payload, timeout=20):
        captured.append((action, payload))
        return {"ok": True, "available": True, "run": {"run_id": "run-123", "status": "queued"}}

    monkeypatch.setattr(agent_bridge, "_run_maestro_bridge", fake_bridge)

    task = {
        "id": "abc12345",
        "title": "Implement dashboard composer",
        "project": "chronix",
        "ref": "dashboard-composer",
        "duration": "1h",
        "description": "Wire Maestro composer into TaskInspectorDrawer.",
    }

    res = agent_bridge.delegate_chronix_task(
        task=task,
        agent_id="skills-maintainer",
        interface_id="codex",
        instructions="Focus on clean UI",
        mode="delegate",
    )
    assert res["ok"] is True
    assert captured[0][0] == "spawn"
    env = captured[0][1]["task"]
    assert env["role"] == "orchestrator"
    assert env["interface_id"] == "codex"
    assert env["metadata"]["chronix_task_id"] == "abc12345"

    res_ask = agent_bridge.delegate_chronix_task(
        task=task,
        agent_id="skills-maintainer",
        interface_id="antigravity",
        instructions="What files are touched?",
        mode="ask",
    )
    assert res_ask["ok"] is True
    assert captured[1][1]["task"]["role"] == "specialist"
    assert "User question:" in captured[1][1]["task"]["instructions"]
