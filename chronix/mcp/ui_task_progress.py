"""Self-contained MCP App HTML UI for Chronix Task & Subtask Progress Card.

Follows the MCP Apps specification (`ui://` resource with MIME type
`text/html;profile=mcp-app`) and communicates with the host over standard
JSON-RPC 2.0 `postMessage` (`ui/initialize`, `ui/notifications/tool-result`,
`ui/notifications/host-context-changed`, `ui/notifications/size-changed`,
and `tools/call` for live in-place refresh).
"""

from __future__ import annotations

TASK_PROGRESS_RESOURCE_URI = "ui://chronix/task-progress.html"
MCP_APP_MIME_TYPE = "text/html;profile=mcp-app"

TASK_PROGRESS_APP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Chronix Task Progress</title>
<style>
  :root {
    --bg: var(--color-background-secondary, #0d0e11);
    --border: var(--color-border-primary, rgba(255, 255, 255, 0.10));
    --text-active: var(--color-text-primary, #f3f4f6);
    --text-pending: var(--color-text-primary, #e5e7eb);
    --text-done: var(--color-text-tertiary, #787b84);
    --text-muted: var(--color-text-secondary, #8b909a);
    --icon-done: #9ca3af;
    --icon-pending: #8b909a;
    --icon-active-hi: #f3f4f6;
    --icon-active-lo: #6b7280;
    --icon-blocked: #f87171;
    --pill-bg: rgba(255, 255, 255, 0.06);
    --radius: var(--border-radius-lg, 12px);
    --font: var(--font-sans, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: transparent;
    color: var(--text-pending);
    font-family: var(--font);
    font-size: 13.5px;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
  }
  .card {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 10px 14px;
    max-height: 360px;
    overflow-y: auto;
    scrollbar-width: thin;
    scrollbar-color: rgba(255,255,255,0.16) transparent;
  }
  .card::-webkit-scrollbar { width: 6px; }
  .card::-webkit-scrollbar-thumb {
    background: rgba(255,255,255,0.16);
    border-radius: 999px;
  }
  .list {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 22px;
  }
  .icon {
    width: 16px;
    height: 16px;
    flex: 0 0 16px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .title {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 450;
  }
  .row.status-done .title {
    color: var(--text-done);
  }
  .row.status-in_progress .title {
    color: var(--text-active);
    font-weight: 550;
  }
  .row.status-pending .title {
    color: var(--text-pending);
  }
  .row.status-blocked .title {
    color: var(--icon-blocked);
  }
  .row.status-cancelled .title,
  .row.status-superseded .title {
    color: var(--text-done);
    text-decoration: line-through;
  }
  .meta {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex: 0 0 auto;
    font-size: 11px;
    color: var(--text-muted);
  }
  .pill {
    padding: 1px 6px;
    border-radius: 999px;
    background: var(--pill-bg);
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }
  .pill.blocked {
    color: var(--icon-blocked);
    background: rgba(248, 113, 113, 0.12);
  }
  .footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-top: 8px;
    padding-top: 6px;
    border-top: 1px solid rgba(255, 255, 255, 0.06);
    font-size: 11px;
    color: var(--text-muted);
  }
  .refresh-btn {
    appearance: none;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text-muted);
    font: inherit;
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 6px;
    cursor: pointer;
  }
  .refresh-btn:hover {
    color: var(--text-active);
    border-color: var(--border);
    background: var(--pill-bg);
  }
  .empty {
    color: var(--text-muted);
    font-size: 12.5px;
    padding: 4px 2px;
  }
  @keyframes dotPulse {
    0%, 100% { opacity: 0.35; }
    50% { opacity: 1; }
  }
  .dot-1 { animation: dotPulse 1.4s ease-in-out 0s infinite; }
  .dot-2 { animation: dotPulse 1.4s ease-in-out 0.35s infinite; }
  .dot-3 { animation: dotPulse 1.4s ease-in-out 0.7s infinite; }
  .dot-4 { animation: dotPulse 1.4s ease-in-out 1.05s infinite; }
</style>
</head>
<body>
  <div class="card" id="card">
    <div class="list" id="list">
      <div class="empty">Loading Chronix tasks…</div>
    </div>
    <div class="footer" id="footer" style="display:none;">
      <span id="summary"></span>
      <button type="button" class="refresh-btn" id="refresh-btn" title="Refresh from Chronix">↻ Refresh</button>
    </div>
  </div>

<script>
(() => {
  const LAUNCHER_TOOL = "graph_progress_ui";
  const REFRESH_TOOL = "graph_progress_refresh";
  const PROTOCOL_VERSION = "2026-01-26";
  const POLL_MS = 5000;
  const RPC_TIMEOUT_MS = 10000;

  let nextId = 1;
  const pending = new Map();
  let hostContext = null;
  let lastQuery = {};
  let currentData = null;
  let pollTimer = null;
  let refreshSeq = 0;
  let latestAppliedSeq = 0;
  let lastRefreshError = "";

  const listEl = document.getElementById("list");
  const footerEl = document.getElementById("footer");
  const summaryEl = document.getElementById("summary");
  const refreshBtn = document.getElementById("refresh-btn");
  const cardEl = document.getElementById("card");

  function post(msg) {
    window.parent.postMessage(msg, "*");
  }

  function sendRequest(method, params) {
    const id = nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (pending.has(id)) {
          pending.delete(id);
          reject(new Error("Request timed out: " + method));
        }
      }, RPC_TIMEOUT_MS);
      pending.set(id, {
        resolve: (val) => { clearTimeout(timer); resolve(val); },
        reject: (err) => { clearTimeout(timer); reject(err); },
      });
      post({ jsonrpc: "2.0", id, method, params });
    });
  }

  function sendNotification(method, params) {
    post({ jsonrpc: "2.0", method, params: params || {} });
  }

  function resolveAppToolName(action) {
    const toolName = hostContext && hostContext.toolInfo && hostContext.toolInfo.tool && hostContext.toolInfo.tool.name;
    if (typeof toolName === "string" && toolName.endsWith("__" + LAUNCHER_TOOL)) {
      return toolName.slice(0, -LAUNCHER_TOOL.length) + action;
    }
    return action;
  }

  function applyHostContext(ctx) {
    if (!ctx) return;
    hostContext = Object.assign({}, hostContext || {}, ctx);
    const vars = ctx.styles && ctx.styles.variables;
    if (vars && typeof vars === "object") {
      for (const [k, v] of Object.entries(vars)) {
        if (typeof v === "string") document.documentElement.style.setProperty(k, v);
      }
    }
  }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] || c
    ));
  }

  function statusIcon(status) {
    if (status === "done") {
      return '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-label="done">' +
        '<circle cx="8" cy="8" r="6.25" stroke="var(--icon-done)" stroke-width="1.2"/>' +
        '<path d="M5.3 8.1L7.1 9.9L10.8 6.2" stroke="var(--icon-done)" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>' +
        '</svg>';
    }
    if (status === "in_progress") {
      return '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-label="in progress">' +
        '<circle class="dot-1" cx="5.7" cy="5.7" r="1.55" fill="var(--icon-active-hi)"/>' +
        '<circle class="dot-2" cx="10.3" cy="5.7" r="1.55" fill="var(--icon-active-lo)"/>' +
        '<circle class="dot-3" cx="10.3" cy="10.3" r="1.55" fill="var(--icon-active-hi)"/>' +
        '<circle class="dot-4" cx="5.7" cy="10.3" r="1.55" fill="var(--icon-active-lo)"/>' +
        '</svg>';
    }
    if (status === "blocked") {
      return '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-label="blocked">' +
        '<circle cx="8" cy="8" r="6.25" stroke="var(--icon-blocked)" stroke-width="1.2"/>' +
        '<path d="M4.6 11.4L11.4 4.6" stroke="var(--icon-blocked)" stroke-width="1.2" stroke-linecap="round"/>' +
        '</svg>';
    }
    return '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-label="pending">' +
      '<circle cx="8" cy="8" r="6.25" stroke="var(--icon-pending)" stroke-width="1.2"/>' +
      '</svg>';
  }

  function extractPayload(result) {
    if (!result) return null;
    if (result.structuredContent && typeof result.structuredContent === "object") {
      return result.structuredContent;
    }
    if (Array.isArray(result.content)) {
      for (const block of result.content) {
        if (block && block.type === "text" && typeof block.text === "string") {
          try {
            const parsed = JSON.parse(block.text);
            if (parsed && typeof parsed === "object") return parsed;
          } catch (_) {}
        }
      }
    }
    if (Array.isArray(result.items)) return result;
    return null;
  }

  function reportSize() {
    const rect = cardEl.getBoundingClientRect();
    const height = Math.ceil(rect.height) + 2;
    const width = Math.ceil(rect.width);
    sendNotification("ui/notifications/size-changed", { width, height });
  }

  function schedulePoll(data) {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    const items = (data && Array.isArray(data.items)) ? data.items : [];
    const hasOpen = items.length === 0 || items.some(
      (it) => it.status === "in_progress" || it.status === "pending" || it.status === "blocked"
    );
    if (hasOpen && !document.hidden) {
      pollTimer = setTimeout(() => { void refresh(); }, POLL_MS);
    }
  }

  function updateSummaryFooter(data) {
    const items = (data && Array.isArray(data.items)) ? data.items : [];
    const summary = (data && data.summary) || {};
    const done = Number(summary.done || 0);
    const total = Number(summary.total || items.length);
    const active = Number(summary.in_progress || 0);
    let text = done + "/" + total + " done" + (active ? " · " + active + " in progress" : "");
    if (lastRefreshError) {
      text += " · refresh failed (stale)";
    }
    summaryEl.textContent = text;
    footerEl.style.display = "flex";
  }

  const VALID_STATUSES = new Set([
    "pending", "in_progress", "blocked", "done", "cancelled", "superseded"
  ]);

  function renderError(message) {
    listEl.textContent = "";
    const emptyEl = document.createElement("div");
    emptyEl.className = "empty";
    emptyEl.style.color = "var(--icon-blocked)";
    emptyEl.textContent = message || "Failed to load Chronix task progress.";
    listEl.appendChild(emptyEl);
    summaryEl.textContent = "Error loading tasks";
    footerEl.style.display = "flex";
    requestAnimationFrame(reportSize);
  }

  function render(data) {
    if (!data) return;
    currentData = data;
    lastRefreshError = "";
    const items = Array.isArray(data.items) ? data.items : [];
    listEl.textContent = "";
    if (!items.length) {
      const emptyEl = document.createElement("div");
      emptyEl.className = "empty";
      emptyEl.textContent = "No Chronix subtasks found.";
      listEl.appendChild(emptyEl);
      updateSummaryFooter(data);
      requestAnimationFrame(reportSize);
      schedulePoll(data);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const item of items) {
      const depth = Math.min(Math.max(Number(item.depth) || 0, 0), 5);
      const rawStatus = String(item.status || "pending");
      const status = VALID_STATUSES.has(rawStatus) ? rawStatus : "pending";

      const row = document.createElement("div");
      row.className = "row status-" + status;
      row.style.paddingLeft = (depth * 18) + "px";

      const iconSpan = document.createElement("span");
      iconSpan.className = "icon";
      iconSpan.innerHTML = statusIcon(status);
      row.appendChild(iconSpan);

      const titleText = String(item.title == null ? "" : item.title);
      const titleSpan = document.createElement("span");
      titleSpan.className = "title";
      titleSpan.title = titleText;
      titleSpan.textContent = titleText;
      row.appendChild(titleSpan);

      const metaSpan = document.createElement("span");
      metaSpan.className = "meta";
      let hasMeta = false;
      if ((Number(item.child_count) || 0) > 0) {
        const pill = document.createElement("span");
        pill.className = "pill";
        pill.textContent = String(item.done_count || 0) + "/" + String(item.total_count || 0);
        metaSpan.appendChild(pill);
        hasMeta = true;
      }
      if (item.project && depth <= 1 && item.project !== data.project) {
        const pill = document.createElement("span");
        pill.className = "pill";
        pill.textContent = String(item.project);
        metaSpan.appendChild(pill);
        hasMeta = true;
      }
      if (item.is_blocked && status !== "done") {
        const pill = document.createElement("span");
        pill.className = "pill blocked";
        pill.textContent = "blocked";
        metaSpan.appendChild(pill);
        hasMeta = true;
      }
      if (hasMeta) {
        row.appendChild(metaSpan);
      }
      frag.appendChild(row);
    }

    listEl.appendChild(frag);
    updateSummaryFooter(data);

    requestAnimationFrame(reportSize);
    schedulePoll(data);
  }

  async function refresh() {
    const seq = ++refreshSeq;
    refreshBtn.disabled = true;
    try {
      const args = {};
      if (lastQuery.root_id) args.root_id = lastQuery.root_id;
      else if (currentData && currentData.root_id) args.root_id = currentData.root_id;
      if (lastQuery.root_task_id) args.root_task_id = lastQuery.root_task_id;
      else if (currentData && currentData.root_task_id) args.root_task_id = currentData.root_task_id;
      if (lastQuery.project) args.project = lastQuery.project;
      else if (currentData && currentData.project) args.project = currentData.project;

      const res = await sendRequest("tools/call", {
        name: resolveAppToolName(REFRESH_TOOL),
        arguments: args,
      });
      if (seq < latestAppliedSeq) return;
      const payload = extractPayload(res);
      if (payload && payload.ok !== false && !res.isError) {
        latestAppliedSeq = seq;
        render(payload);
      } else {
        lastRefreshError = (payload && payload.error) || "refresh error";
        if (currentData) updateSummaryFooter(currentData);
        schedulePoll(currentData);
      }
    } catch (err) {
      if (seq >= latestAppliedSeq) {
        lastRefreshError = (err && err.message) || "refresh failed";
        if (currentData) updateSummaryFooter(currentData);
      }
      schedulePoll(currentData);
    } finally {
      if (seq === refreshSeq) {
        refreshBtn.disabled = false;
      }
    }
  }

  refreshBtn.addEventListener("click", () => { void refresh(); });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && currentData) schedulePoll(currentData);
  });

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0") return;

    if (msg.id != null && !msg.method) {
      const entry = pending.get(msg.id);
      if (entry) {
        pending.delete(msg.id);
        if (msg.error) entry.reject(new Error(msg.error.message || "RPC error"));
        else entry.resolve(msg.result);
      }
      return;
    }

    if (msg.method === "ui/notifications/tool-input" && msg.params && msg.params.arguments) {
      lastQuery = Object.assign({}, msg.params.arguments);
      return;
    }
    if (msg.method === "ui/notifications/tool-result") {
      if (msg.params && msg.params.isError) {
        renderError("Chronix task progress tool returned an error.");
        return;
      }
      const payload = extractPayload(msg.params);
      if (!payload) {
        renderError("Unable to parse Chronix task progress response.");
        return;
      }
      if (payload.ok === false) {
        const errMsg = payload.message || (typeof payload.error === "string" ? payload.error : "") || "Failed to load Chronix task progress.";
        renderError(errMsg);
        return;
      }
      render(payload);
      return;
    }
    if (msg.method === "ui/notifications/host-context-changed") {
      applyHostContext(msg.params);
      return;
    }
    if (msg.method === "ui/resource-teardown") {
      if (pollTimer) clearTimeout(pollTimer);
      if (msg.id != null) post({ jsonrpc: "2.0", id: msg.id, result: {} });
    }
  });

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => reportSize()).observe(cardEl);
  }

  sendRequest("ui/initialize", {
    protocolVersion: PROTOCOL_VERSION,
    appInfo: { name: "chronix-task-progress", version: "1.0.0" },
    appCapabilities: {},
  }).then((result) => {
    if (result && result.hostContext) applyHostContext(result.hostContext);
    sendNotification("ui/notifications/initialized", {});
    reportSize();
  }).catch(() => {});
})();
</script>
</body>
</html>
"""
