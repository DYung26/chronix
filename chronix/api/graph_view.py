"""Self-contained HTML viewer for Chronix's Progressive Subtask Graph & Evolution UI."""

from __future__ import annotations

GRAPH_VIEW_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Chronix — Subtask Graph &amp; Task Evolution</title>
<style>
  :root {
    --bg: #0f172a;
    --panel: #1e293b;
    --panel-alt: #162033;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --pending: #94a3b8;
    --in-progress: #60a5fa;
    --blocked: #f87171;
    --done: #4ade80;
    --cancelled: #6b7280;
    --superseded: #a78bfa;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    padding: 12px 18px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  header h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 0.02em;
    color: var(--accent);
  }
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-left: auto;
  }
  input, select, textarea, button {
    font: inherit;
    font-size: 13px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--bg);
    color: var(--text);
    padding: 6px 10px;
  }
  button {
    cursor: pointer;
    background: #1d4ed8;
    border-color: #2563eb;
    font-weight: 600;
  }
  button:hover { background: #2563eb; }
  button.secondary {
    background: var(--panel-alt);
    border-color: var(--border);
    font-weight: 500;
  }
  button.secondary:hover { border-color: var(--accent); }
  .summary-bar {
    display: flex;
    gap: 14px;
    padding: 8px 18px;
    background: var(--panel-alt);
    border-bottom: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
    align-items: center;
  }
  .summary-bar strong { color: var(--text); }
  main {
    flex: 1;
    display: grid;
    grid-template-columns: minmax(360px, 1.3fr) minmax(360px, 1fr);
    min-height: 0;
  }
  @media (max-width: 900px) {
    main { grid-template-columns: 1fr; }
  }
  .tree-pane, .detail-pane {
    overflow-y: auto;
    padding: 16px 18px;
  }
  .tree-pane { border-right: 1px solid var(--border); }
  .node-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border: 1px solid transparent;
    border-radius: 8px;
    cursor: pointer;
    margin-bottom: 4px;
    background: var(--panel);
  }
  .node-row:hover { border-color: var(--border); }
  .node-row.selected { border-color: var(--accent); background: #172554; }
  .node-children {
    margin-left: 22px;
    padding-left: 10px;
    border-left: 1px dashed var(--border);
  }
  .status-dot {
    width: 10px;
    height: 10px;
    border-radius: 999px;
    flex-shrink: 0;
  }
  .status-pending { background: var(--pending); }
  .status-in_progress { background: var(--in-progress); }
  .status-blocked { background: var(--blocked); }
  .status-done { background: var(--done); }
  .status-cancelled { background: var(--cancelled); }
  .status-superseded { background: var(--superseded); }
  .node-id {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    color: var(--muted);
  }
  .node-title { font-weight: 600; flex: 1; }
  .badge {
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 999px;
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .badge.version { color: var(--accent); border-color: #0284c7; }
  .badge.ready { color: var(--done); border-color: #16a34a; }
  .progress-wrap {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 96px;
  }
  .progress-track {
    flex: 1;
    height: 6px;
    background: var(--bg);
    border-radius: 999px;
    overflow: hidden;
  }
  .progress-fill {
    height: 100%;
    background: var(--done);
  }
  .progress-label { font-size: 11px; color: var(--muted); }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
    margin-bottom: 14px;
  }
  .card h2, .card h3 {
    margin: 0 0 10px 0;
    font-size: 14px;
    color: var(--accent);
  }
  .plan-box {
    white-space: pre-wrap;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px;
    font-size: 13px;
    line-height: 1.45;
    min-height: 44px;
  }
  .meta-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px 12px;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 10px;
  }
  .meta-grid strong { color: var(--text); }
  .rev-item {
    border-left: 2px solid var(--accent);
    padding: 6px 0 10px 12px;
    margin-left: 4px;
    font-size: 12px;
  }
  .rev-header { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
  .rev-reason { color: #fde68a; margin-top: 2px; }
  .diff-line {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    color: var(--muted);
    margin-top: 3px;
  }
  .form-grid {
    display: grid;
    gap: 8px;
  }
  .form-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .error-banner {
    background: #7f1d1d;
    border: 1px solid #f87171;
    color: #fef2f2;
    padding: 8px 12px;
    border-radius: 6px;
    margin-bottom: 10px;
    font-size: 12px;
    display: none;
  }
  .empty { color: var(--muted); font-size: 13px; padding: 12px 0; }
</style>
</head>
<body>
  <header>
    <h1>Chronix — Subtask Graph &amp; Evolution</h1>
    <div class="controls">
      <input id="filter-project" type="text" placeholder="Filter project..." />
      <select id="filter-status">
        <option value="">All statuses</option>
        <option value="pending">pending</option>
        <option value="in_progress">in_progress</option>
        <option value="blocked">blocked</option>
        <option value="done">done</option>
        <option value="cancelled">cancelled</option>
        <option value="superseded">superseded</option>
      </select>
      <label style="font-size:12px;display:flex;align-items:center;gap:4px;color:var(--muted);">
        <input id="filter-ready" type="checkbox" /> Ready only
      </label>
      <button id="btn-refresh" class="secondary">Refresh</button>
    </div>
  </header>

  <div class="summary-bar" id="summary-bar">Loading graph...</div>

  <main>
    <section class="tree-pane">
      <div id="error-banner" class="error-banner"></div>
      <div id="tree-root"></div>

      <div class="card" style="margin-top:16px;">
        <h3>Add Task / Child Subtask</h3>
        <form id="add-node-form" class="form-grid">
          <input name="title" placeholder="Subtask title..." required />
          <div class="form-row">
            <input name="project" placeholder="Project (optional)" />
            <input name="parent_id" id="add-parent-id" placeholder="Parent ID (blank = root)" />
          </div>
          <div class="form-row">
            <input name="depends_on" placeholder="Depends on IDs (comma-separated)" />
            <input name="assignee" placeholder="Legacy Assignee (optional)" />
          </div>
          <div class="form-row">
            <select name="delegation_mode" id="add-delegation-mode">
              <option value="">Delegation mode (unset)</option>
              <option value="human">human</option>
              <option value="provider_agent">provider_agent</option>
              <option value="internal_subagent">internal_subagent</option>
            </select>
            <input name="orchestration_provider" placeholder="Provider (e.g. maestro, custom)" />
          </div>
          <div class="form-row">
            <input name="orchestration_id" placeholder="Orchestration ID (req for provider_agent)" />
            <input name="assigned_agent" placeholder="Assigned agent (e.g. task-planner-agent)" />
          </div>
          <textarea name="plan" rows="2" placeholder="Initial markdown plan..."></textarea>
          <textarea name="raw_prompt" rows="2" placeholder="Raw human prompt (optional)..."></textarea>
          <button type="submit">Add Node</button>
        </form>
      </div>
    </section>

    <section class="detail-pane">
      <div id="detail-empty" class="card">
        <div class="empty">Select a node on the left to inspect its plan, dependencies, and full evolution timeline (v1 &rarr; current).</div>
      </div>

      <div id="detail-content" style="display:none;">
        <div class="card">
          <h2 id="detail-title"></h2>
          <div class="meta-grid" id="detail-meta"></div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:4px;">Current Plan</div>
          <div class="plan-box" id="detail-plan"></div>
          <div class="plan-box" id="detail-raw-prompt" style="display:none;margin-top:8px;"></div>
        </div>

        <div class="card">
          <h3>Log Evolution Update</h3>
          <form id="update-node-form" class="form-grid">
            <div class="form-row">
              <select name="status" id="upd-status">
                <option value="pending">pending</option>
                <option value="in_progress">in_progress</option>
                <option value="blocked">blocked</option>
                <option value="done">done</option>
                <option value="cancelled">cancelled</option>
                <option value="superseded">superseded</option>
              </select>
              <input name="assignee" id="upd-assignee" placeholder="Legacy Assignee" />
            </div>
            <div class="form-row">
              <select name="delegation_mode" id="upd-delegation-mode">
                <option value="">Delegation mode (unset)</option>
                <option value="human">human</option>
                <option value="provider_agent">provider_agent</option>
                <option value="internal_subagent">internal_subagent</option>
              </select>
              <input name="orchestration_provider" id="upd-provider" placeholder="Provider (e.g. maestro)" />
            </div>
            <div class="form-row">
              <input name="orchestration_id" id="upd-orchestration-id" placeholder="Orchestration ID" />
              <input name="assigned_agent" id="upd-assigned-agent" placeholder="Assigned agent" />
            </div>
            <input name="title" id="upd-title" placeholder="Title" />
            <textarea name="plan" id="upd-plan" rows="3" placeholder="Updated plan..."></textarea>
            <textarea name="raw_prompt" id="upd-raw-prompt" rows="2" placeholder="Raw human prompt..."></textarea>
            <input name="reason" id="upd-reason" placeholder="Reason for evolution (e.g. split after spike)" />
            <div style="display:flex;gap:8px;">
              <button type="submit">Save Update</button>
              <button type="button" id="btn-set-parent" class="secondary">Add Child Under This</button>
            </div>
          </form>
        </div>

        <div class="card">
          <h3>Evolution Timeline</h3>
          <div id="detail-history"></div>
        </div>
      </div>
    </section>
  </main>

<script>
(() => {
  let state = { nodes: [], edges: [], readyIds: new Set(), selectedId: null };

  const el = (id) => document.getElementById(id);
  const showError = (msg) => {
    const b = el("error-banner");
    if (!msg) { b.style.display = "none"; b.textContent = ""; return; }
    b.textContent = msg;
    b.style.display = "block";
  };

  async function api(url, opts) {
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || data.message || ("HTTP " + res.status));
    }
    return data;
  }

  async function refresh() {
    showError("");
    const project = el("filter-project").value.trim();
    const qs = project ? ("?project=" + encodeURIComponent(project)) : "";
    try {
      const [graph, ready] = await Promise.all([
        api("/api/graph" + qs),
        api("/api/graph/ready" + qs),
      ]);
      state.nodes = graph.nodes || [];
      state.edges = graph.edges || [];
      state.readyIds = new Set((ready.nodes || []).map((n) => n.id));
      renderSummary(graph.summary || {});
      renderTree();
      if (state.selectedId && state.nodes.some((n) => n.id === state.selectedId)) {
        await selectNode(state.selectedId);
      } else if (state.nodes.length > 0 && !state.selectedId) {
        await selectNode(state.nodes[0].id);
      }
    } catch (err) {
      showError(err.message);
    }
  }

  function renderSummary(s) {
    el("summary-bar").innerHTML =
      `<span>Total: <strong>${s.total || 0}</strong></span>` +
      `<span>Done: <strong>${s.done || 0}</strong></span>` +
      `<span>In Progress: <strong>${s.in_progress || 0}</strong></span>` +
      `<span>Pending: <strong>${s.pending || 0}</strong></span>` +
      `<span>Blocked: <strong>${s.blocked || 0}</strong></span>` +
      `<span>Ready: <strong>${state.readyIds.size}</strong></span>` +
      `<span>Completion: <strong>${s.percent_complete || 0}%</strong></span>`;
  }

  function renderTree() {
    const statusFilter = el("filter-status").value;
    const readyOnly = el("filter-ready").checked;
    const container = el("tree-root");
    container.innerHTML = "";

    const byId = new Map(state.nodes.map((n) => [n.id, n]));
    const childrenMap = new Map();
    for (const n of state.nodes) {
      const p = (n.parent_id && byId.has(n.parent_id)) ? n.parent_id : null;
      if (!childrenMap.has(p)) childrenMap.set(p, []);
      childrenMap.get(p).push(n);
    }

    const matches = (n) => {
      if (statusFilter && n.status !== statusFilter) return false;
      if (readyOnly && !state.readyIds.has(n.id)) return false;
      return true;
    };

    const subtreeVisible = (n) => {
      if (matches(n)) return true;
      return (childrenMap.get(n.id) || []).some(subtreeVisible);
    };

    const roots = (childrenMap.get(null) || []).filter(subtreeVisible);
    if (!roots.length) {
      container.innerHTML = '<div class="empty">No graph nodes match the current filters.</div>';
      return;
    }

    function buildNode(node) {
      const wrapper = document.createElement("div");
      const row = document.createElement("div");
      row.className = "node-row" + (node.id === state.selectedId ? " selected" : "");
      row.onclick = () => selectNode(node.id);

      const dot = document.createElement("span");
      dot.className = "status-dot status-" + node.status;
      row.appendChild(dot);

      const idSpan = document.createElement("span");
      idSpan.className = "node-id";
      idSpan.textContent = node.id;
      row.appendChild(idSpan);

      const titleSpan = document.createElement("span");
      titleSpan.className = "node-title";
      titleSpan.textContent = node.title;
      row.appendChild(titleSpan);

      if (state.readyIds.has(node.id)) {
        const rb = document.createElement("span");
        rb.className = "badge ready";
        rb.textContent = "ready";
        row.appendChild(rb);
      }

      if (node.version > 1) {
        const vb = document.createElement("span");
        vb.className = "badge version";
        vb.textContent = "v" + node.version;
        row.appendChild(vb);
      }

      const pw = document.createElement("div");
      pw.className = "progress-wrap";
      pw.innerHTML =
        `<div class="progress-track"><div class="progress-fill" style="width:${node.percent_complete}%"></div></div>` +
        `<span class="progress-label">${node.done_count}/${node.total_count}</span>`;
      row.appendChild(pw);

      wrapper.appendChild(row);

      const kids = (childrenMap.get(node.id) || []).filter(subtreeVisible);
      if (kids.length) {
        const kidsDiv = document.createElement("div");
        kidsDiv.className = "node-children";
        for (const k of kids) kidsDiv.appendChild(buildNode(k));
        wrapper.appendChild(kidsDiv);
      }
      return wrapper;
    }

    for (const r of roots) container.appendChild(buildNode(r));
  }

  async function selectNode(nodeId) {
    state.selectedId = nodeId;
    renderTree();
    try {
      const data = await api("/api/graph/" + encodeURIComponent(nodeId) + "/history");
      const node = data.node;
      const graphNode = state.nodes.find((n) => n.id === nodeId) || node;

      el("detail-empty").style.display = "none";
      el("detail-content").style.display = "block";
      el("detail-title").textContent = `[${node.id}] ${node.title} (v${node.version})`;

      const deps = state.edges
        .filter((e) => e.from_id === nodeId && e.kind === "depends_on")
        .map((e) => e.to_id)
        .join(", ") || "none";

      el("detail-meta").innerHTML =
        `<div>Status: <strong>${node.status}</strong></div>` +
        `<div>Project: <strong>${node.project || "-"}</strong></div>` +
        `<div>Delegation: <strong>${node.delegation_mode || "-"}</strong></div>` +
        `<div>Provider: <strong>${node.orchestration_provider || "-"}</strong></div>` +
        `<div>Orchestration ID: <strong>${node.orchestration_id || "-"}</strong></div>` +
        `<div>Assigned Agent: <strong>${node.assigned_agent || "-"}</strong></div>` +
        `<div>Assignee: <strong>${node.assignee || "-"}</strong></div>` +
        `<div>Progress: <strong>${graphNode.done_count ?? 0}/${graphNode.total_count ?? 1} (${graphNode.percent_complete ?? 0}%)</strong></div>` +
        `<div>Parent: <strong>${node.parent_id || "root"}</strong></div>` +
        `<div>Depends on: <strong>${deps}</strong></div>` +
        `<div>Blocked by: <strong>${(graphNode.blocked_by || []).join(", ") || "none"}</strong></div>` +
        `<div>Root task: <strong>${node.root_task_id || "-"}</strong></div>`;

      el("detail-plan").textContent = node.plan || "(no plan yet)";
      const rpBox = el("detail-raw-prompt");
      if (node.raw_prompt) {
        rpBox.style.display = "block";
        rpBox.textContent = "Raw prompt:\\n" + node.raw_prompt;
      } else {
        rpBox.style.display = "none";
        rpBox.textContent = "";
      }
      el("upd-status").value = node.status;
      el("upd-title").value = node.title;
      el("upd-assignee").value = node.assignee || "";
      el("upd-delegation-mode").value = node.delegation_mode || "";
      el("upd-provider").value = node.orchestration_provider || "";
      el("upd-orchestration-id").value = node.orchestration_id || "";
      el("upd-assigned-agent").value = node.assigned_agent || "";
      el("upd-plan").value = node.plan || "";
      el("upd-raw-prompt").value = node.raw_prompt || "";
      el("upd-reason").value = "";

      const histEl = el("detail-history");
      histEl.innerHTML = "";
      for (const rev of data.revisions || []) {
        const item = document.createElement("div");
        item.className = "rev-item";
        let diffsHtml = "";
        for (const [field, diff] of Object.entries(rev.changes || {})) {
          diffsHtml += `<div class="diff-line">${field}: ${JSON.stringify(diff.from)} &rarr; ${JSON.stringify(diff.to)}</div>`;
        }
        item.innerHTML =
          `<div class="rev-header"><strong>v${rev.version}</strong><span class="node-id">${rev.changed_at}</span><span class="badge">${rev.actor}</span></div>` +
          (rev.reason ? `<div class="rev-reason">${rev.reason}</div>` : "") +
          diffsHtml;
        histEl.appendChild(item);
      }
    } catch (err) {
      showError(err.message);
    }
  }

  el("add-node-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    showError("");
    const fd = new FormData(ev.target);
    const depsRaw = (fd.get("depends_on") || "").toString().trim();
    const body = {
      title: fd.get("title").toString().trim(),
      project: fd.get("project").toString().trim(),
      parent_id: fd.get("parent_id").toString().trim() || null,
      depends_on: depsRaw ? depsRaw.split(",").map((s) => s.trim()).filter(Boolean) : [],
      assignee: fd.get("assignee").toString().trim() || null,
      delegation_mode: fd.get("delegation_mode").toString().trim() || null,
      orchestration_provider: fd.get("orchestration_provider").toString().trim() || null,
      orchestration_id: fd.get("orchestration_id").toString().trim() || null,
      assigned_agent: fd.get("assigned_agent").toString().trim() || null,
      plan: fd.get("plan").toString(),
      raw_prompt: fd.get("raw_prompt").toString(),
    };
    try {
      const res = await api("/api/graph/nodes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      ev.target.reset();
      state.selectedId = res.node.id;
      await refresh();
    } catch (err) {
      showError(err.message);
    }
  });

  el("update-node-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!state.selectedId) return;
    showError("");
    const body = {
      title: el("upd-title").value.trim(),
      status: el("upd-status").value,
      assignee: el("upd-assignee").value.trim() || null,
      delegation_mode: el("upd-delegation-mode").value.trim() || null,
      orchestration_provider: el("upd-provider").value.trim() || null,
      orchestration_id: el("upd-orchestration-id").value.trim() || null,
      assigned_agent: el("upd-assigned-agent").value.trim() || null,
      plan: el("upd-plan").value,
      raw_prompt: el("upd-raw-prompt").value,
      reason: el("upd-reason").value.trim(),
    };
    try {
      await api("/api/graph/nodes/" + encodeURIComponent(state.selectedId), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      await refresh();
    } catch (err) {
      showError(err.message);
    }
  });

  el("btn-set-parent").addEventListener("click", () => {
    if (state.selectedId) {
      el("add-parent-id").value = state.selectedId;
      el("add-parent-id").focus();
    }
  });

  el("btn-refresh").addEventListener("click", refresh);
  el("filter-project").addEventListener("change", refresh);
  el("filter-status").addEventListener("change", renderTree);
  el("filter-ready").addEventListener("change", renderTree);

  refresh();
})();
</script>
</body>
</html>
"""
