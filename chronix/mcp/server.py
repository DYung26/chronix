"""stdio MCP server exposing chronix as tools.

Sync model
----------
This server keeps `chronix.cli.commands._context` warm for its entire
process lifetime when the MCP client preserves the server session. `sync`
is still useful when starting a session and whenever Google Docs may have
changed outside this server (for example, direct edits or another client).
Read tools also tolerate cold/stateless MCP sessions: when their required
context is missing, they transparently sync the necessary project(s) before
reading. Warm sessions avoid that extra fetch. Every write tool (add_task,
update_task, mark_done, etc.) refreshes its own project's state in-context
immediately after writing, so results stay consistent without an explicit
`sync` after every edit.

Interactive-only behavior from the CLI (full-screen forms, prompts for a
missing task_id) does not apply here: every write tool requires its
arguments explicitly, and returns a structured `missing_required_fields`
error (see chronix.mcp.errors) when something needed is absent, so the
calling model can gather it and retry.
"""

from mcp.server.mcpserver import MCPServer

from chronix.mcp import tools_graph, tools_issues, tools_notify, tools_read, tools_write
from chronix.mcp.ui_task_progress import (
    MCP_APP_MIME_TYPE,
    TASK_PROGRESS_APP_HTML,
    TASK_PROGRESS_RESOURCE_URI,
)

_INSTRUCTIONS = """\
chronix manages tasks synced from Google Docs and schedules them against
configured work hours, breaks, sleep, and meetings.

The server keeps synced state in memory for the whole session when the MCP
client preserves it. `today`, `schedule`, and `explain` automatically sync
the full configured backlog when their context is cold; `project` syncs only
the requested project. `deadlines_preview` also establishes the full
backlog automatically. An explicit `sync` remains useful to refresh data
that may have changed outside this server. Write tools
(add_task, update_task, mark_done, pause_task, resume_task, mark_undone,
delete_task, rename_task, set_duration, set_deadline, set_mode, set_track,
set_metadata, deadlines_apply) refresh their own project automatically, so
no re-sync is needed immediately after using them.

All write tools require their fields explicitly; none of them prompt. A
missing required field comes back as a structured error describing what's
needed -- ask the user for it and retry rather than guessing.

Use `graph_progress_ui` right after task planning completes to render the
inline MCP App task/subtask progress card in supported hosts; the card
auto-refreshes live via `graph_progress_refresh`.

Issue Ledger tools (`issue_log`, `issue_list`, `issue_get`, `issue_update`,
`issue_triage`, `issue_promote`, `issue_stats`) track agent-reported friction
and defects with deduplication, triage notes, and promotion into Chronix tasks.
"""

mcp = MCPServer("chronix", instructions=_INSTRUCTIONS)

mcp.tool()(tools_read.sync)
mcp.tool()(tools_read.today)
mcp.tool()(tools_read.schedule)
mcp.tool()(tools_read.explain)
mcp.tool()(tools_read.projects)
mcp.tool()(tools_read.project)
mcp.tool()(tools_read.tabs)
mcp.tool()(tools_read.blocks)
mcp.tool()(tools_read.deadlines_preview)

mcp.tool()(tools_write.add_task)
mcp.tool()(tools_write.update_task)
mcp.tool()(tools_write.rename_task)
mcp.tool()(tools_write.set_duration)
mcp.tool()(tools_write.set_deadline)
mcp.tool()(tools_write.set_mode)
mcp.tool()(tools_write.set_track)
mcp.tool()(tools_write.set_metadata)
mcp.tool()(tools_write.mark_done)
mcp.tool()(tools_write.pause_task)
mcp.tool()(tools_write.resume_task)
mcp.tool()(tools_write.mark_undone)
mcp.tool()(tools_write.delete_task)
mcp.tool()(tools_write.deadlines_apply)
mcp.tool()(tools_write.pause_block)
mcp.tool()(tools_write.resume_block)

mcp.tool()(tools_graph.graph_add_node)
mcp.tool()(tools_graph.graph_update_node)
mcp.tool()(tools_graph.graph_checklist_template)
mcp.tool()(tools_graph.graph_submit_checklist)
mcp.tool()(tools_graph.graph_get_checklist)
mcp.tool()(tools_graph.graph_show)
mcp.tool()(tools_graph.graph_history)
mcp.tool()(tools_graph.graph_ready)
mcp.tool(
    meta={
        "ui": {"resourceUri": TASK_PROGRESS_RESOURCE_URI},
        "ui/resourceUri": TASK_PROGRESS_RESOURCE_URI,
    },
)(tools_graph.graph_progress_ui)
mcp.tool(
    meta={
        "ui": {
            "resourceUri": TASK_PROGRESS_RESOURCE_URI,
            "visibility": ["app"],
        },
        "ui/resourceUri": TASK_PROGRESS_RESOURCE_URI,
    },
)(tools_graph.graph_progress_refresh)


@mcp.resource(
    TASK_PROGRESS_RESOURCE_URI,
    name="chronix-task-progress-ui",
    title="Chronix Task Progress Card",
    description="Compact inline MCP App card showing Chronix top-level tasks, subtasks, and live progression.",
    mime_type=MCP_APP_MIME_TYPE,
    meta={"ui": {"prefersBorder": False}},
)
def task_progress_ui_resource() -> str:
    return TASK_PROGRESS_APP_HTML


mcp.tool()(tools_notify.notify_send)

mcp.tool()(tools_issues.issue_log)
mcp.tool()(tools_issues.issue_list)
mcp.tool()(tools_issues.issue_get)
mcp.tool()(tools_issues.issue_update)
mcp.tool()(tools_issues.issue_triage)
mcp.tool()(tools_issues.issue_promote)
mcp.tool()(tools_issues.issue_stats)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
