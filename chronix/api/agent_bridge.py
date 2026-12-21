"""Decoupled bridge from Chronix Web UI to external Maestro orchestration.

Chronix has zero hard dependency on Maestro: this module talks to an installed
Maestro runtime out-of-process (via Maestro's own Python executable) and
gracefully degrades when Maestro is not installed on the host.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional


def _find_maestro_python() -> Optional[str]:
    """Locate the Python interpreter hosting the installed Maestro package."""
    override = os.environ.get("CHRONIX_MAESTRO_PYTHON")
    if override and Path(override).is_file():
        return override

    uv_tool_py = Path.home() / ".local" / "share" / "uv" / "tools" / "maestro" / "bin" / "python"
    if uv_tool_py.is_file():
        return str(uv_tool_py)

    maestro_bin = shutil.which("maestro")
    if maestro_bin:
        resolved = Path(maestro_bin).resolve()
        sibling_py = resolved.parent / "python"
        if sibling_py.is_file():
            return str(sibling_py)

    return None


def _run_maestro_bridge(action: str, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
    """Execute a bounded JSON-over-stdin/stdout bridge call against Maestro."""
    py = _find_maestro_python()
    if not py:
        return {
            "ok": False,
            "available": False,
            "error": "maestro_unavailable",
            "message": "Maestro runtime was not found on this host.",
        }

    script = r"""
import json, sys
from uuid import UUID

req = json.loads(sys.stdin.read() or "{}")
action = req.get("action")
payload = req.get("payload") or {}

try:
    from maestro.delegation.runtime import AgentRuntimeService
    from maestro.delegation.device_selection import DeviceSelectionService
    from maestro.delegation.contracts import TaskEnvelope
    runtime = AgentRuntimeService()
    device_selection = DeviceSelectionService(local_device_id=runtime.get_runtime_device().device_id)
except Exception as exc:
    print(json.dumps({"ok": False, "available": False, "error": "maestro_import_error", "message": str(exc)}))
    sys.exit(0)

try:
    if action == "capabilities":
        agents = runtime.list_agents()
        interfaces = device_selection.list_interfaces()
        print(json.dumps({
            "ok": True,
            "available": True,
            "agents": agents,
            "interfaces": interfaces,
        }, default=str))
    elif action == "runs":
        limit = max(1, int(payload.get("limit") or 20))
        task_id = payload.get("task_id")
        fetch_limit = max(limit * 20, 200) if task_id else limit
        runs = [r.model_dump(mode="json") for r in runtime.list_agent_runs(limit=fetch_limit)]
        if task_id:
            runs = [
                r for r in runs
                if str((r.get("metadata") or {}).get("chronix_task_id") or "") == str(task_id)
                or str(task_id) in str(r.get("objective") or "")
                or str(task_id) in str(r.get("prompt") or "")
            ]
        runs = runs[:limit]
        print(json.dumps({"ok": True, "available": True, "runs": runs}, default=str))
    elif action == "spawn":
        agent_id = payload["agent_id"]
        envelope = TaskEnvelope.model_validate(payload["task"])
        workspace_path = payload.get("workspace_path")
        run = runtime.spawn_agent(agent_id, envelope, workspace_path)
        print(json.dumps({"ok": True, "available": True, "run": run.model_dump(mode="json")}, default=str))
    else:
        print(json.dumps({"ok": False, "available": True, "error": "validation_error", "message": f"Unknown action: {action}"}))
except Exception as exc:
    print(json.dumps({"ok": False, "available": True, "error": "bridge_error", "message": str(exc)}))
"""
    try:
        proc = subprocess.run(
            [py, "-c", script],
            input=json.dumps({"action": action, "payload": payload}),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "available": True,
            "error": "timeout",
            "message": "Maestro bridge call timed out.",
        }
    except OSError as exc:
        return {
            "ok": False,
            "available": False,
            "error": "maestro_unavailable",
            "message": str(exc),
        }

    stdout = (proc.stdout or "").strip()
    if not stdout:
        err = (proc.stderr or "").strip() or f"Maestro exited with status {proc.returncode}"
        return {"ok": False, "available": False, "error": "bridge_error", "message": err}

    try:
        # Take the last JSON line in case Maestro logged anything to stdout
        last_line = stdout.splitlines()[-1]
        return json.loads(last_line)
    except Exception:
        return {
            "ok": False,
            "available": False,
            "error": "bridge_parse_error",
            "message": stdout[:300],
        }


def get_agent_capabilities() -> dict[str, Any]:
    """Return available Maestro agents and execution interfaces."""
    res = _run_maestro_bridge("capabilities", {})
    if not res.get("ok"):
        return {
            "ok": True,
            "available": False,
            "agents": [],
            "interfaces": [],
            "message": res.get("message") or "Maestro unavailable",
        }
    return res


def list_agent_runs(task_id: Optional[str] = None, limit: int = 20) -> dict[str, Any]:
    """List recent Maestro agent runs, optionally filtered to a Chronix task ID."""
    res = _run_maestro_bridge("runs", {"task_id": task_id, "limit": limit})
    if not res.get("ok"):
        return {
            "ok": True,
            "available": False,
            "runs": [],
            "message": res.get("message") or "Maestro unavailable",
        }
    return res


def delegate_chronix_task(
    *,
    task: dict[str, Any],
    agent_id: str,
    interface_id: Optional[str] = None,
    instructions: str = "",
    mode: str = "delegate",
    workspace_path: Optional[str] = None,
) -> dict[str, Any]:
    """Delegate a Chronix task (or ask/edit composer prompt) to a Maestro agent."""
    task_id = str(task.get("id") or "")
    title = str(task.get("title") or "")
    project = str(task.get("project") or "")
    description = str(task.get("description") or "")
    ref = str(task.get("ref") or "")

    context_block = (
        f"Chronix Task Context:\n"
        f"- ID: {task_id}\n"
        f"- Title: {title}\n"
        f"- Project: {project}\n"
        f"- Ref: {ref or '(none)'}\n"
        f"- Duration: {task.get('duration') or ''}\n"
        f"- Description: {description or '(none)'}\n"
    )

    if mode == "ask":
        objective = f"Answer question about Chronix task {task_id}: {title}"
        full_prompt = (
            f"{context_block}\n"
            f"User question:\n{instructions.strip()}\n\n"
            f"Provide a clear, concise answer grounded in the task and project context. Do not mutate files unless explicitly asked."
        )
    elif mode == "edit":
        objective = f"Update Chronix task {task_id}: {title}"
        full_prompt = (
            f"{context_block}\n"
            f"Requested task change:\n{instructions.strip()}\n\n"
            f"Apply the requested update to Chronix task '{task_id}' (project '{project}') using Chronix MCP or CLI (`chronix update`), then confirm what changed."
        )
    else:
        objective = f"Execute Chronix task {task_id}: {title}"
        extra = f"\nAdditional instructions:\n{instructions.strip()}\n" if instructions.strip() else ""
        full_prompt = (
            f"{context_block}{extra}\n"
            f"Carry out this Chronix task following the repository operating discipline and use Chronix Task Graph subtasks (`chronix graph` / `graph_add_node`) for sub-steps."
        )

    envelope: dict[str, Any] = {
        "role": "orchestrator" if mode == "delegate" else "specialist",
        "objective": objective,
        "instructions": full_prompt,
        "metadata": {
            "source": "chronix-dashboard",
            "mode": mode,
            "chronix_task_id": task_id,
            "chronix_project": project,
            "chronix_ref": ref,
        },
    }
    if interface_id:
        envelope["interface_id"] = interface_id

    return _run_maestro_bridge(
        "spawn",
        {
            "agent_id": agent_id,
            "task": envelope,
            "workspace_path": workspace_path,
        },
        timeout=30,
    )


def create_chronix_task_via_agent(
    *,
    prompt: str,
    agent_id: str,
    project: Optional[str] = None,
    interface_id: Optional[str] = None,
    workspace_path: Optional[str] = None,
) -> dict[str, Any]:
    """Dispatch a natural-language task creation request to a Maestro agent."""
    project_hint = f"Target Chronix project: {project}\n" if project else ""
    full_prompt = (
        f"Create a new Chronix task from the user's request below.\n"
        f"{project_hint}"
        f"User request:\n{prompt.strip()}\n\n"
        f"Instructions:\n"
        f"- Use Chronix MCP (`add_task`) or CLI (`chronix add`) to create a well-structured top-level task with a clear title, realistic duration estimate, stable `ref`, and concise description.\n"
        f"- If the request naturally breaks into multiple sub-steps, attach them as Chronix Task Graph subtasks (`graph_add_node` / `chronix graph add`) under the newly created task rather than creating multiple top-level tasks.\n"
        f"- Report the created task's title, ref, ID, and project clearly."
    )
    envelope: dict[str, Any] = {
        "role": "specialist",
        "objective": f"Create Chronix task{f' in {project}' if project else ''}: {prompt.strip()[:80]}",
        "instructions": full_prompt,
        "metadata": {
            "source": "chronix-dashboard",
            "mode": "create_task",
            "chronix_project": project or "",
        },
    }
    if interface_id:
        envelope["interface_id"] = interface_id

    return _run_maestro_bridge(
        "spawn",
        {
            "agent_id": agent_id,
            "task": envelope,
            "workspace_path": workspace_path,
        },
        timeout=30,
    )
