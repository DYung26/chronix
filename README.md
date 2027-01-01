# Chronix

A task management CLI tool that syncs tasks from Google Docs and schedules them intelligently based on deadlines, duration, and blocked time.

## Overview

**Chronix** consolidates tasks from Google Docs into a unified, time-aware schedule. It features an interactive REPL with command history and a clean, readable interface for managing your daily workflow.

## Features

- **Google Docs Integration**: Automatically syncs tasks from Google Docs with tab-aware parsing
- **Interactive REPL**: Command history, clear screen, and auto-sync on startup
- **Smart Scheduling**: Time-aware task placement considering deadlines, duration, and blocked periods
- **Complete Timeline View**: See your full day including tasks, breaks, sleep, and empty time slots
- **Task Management**: Track incomplete and completed tasks with detailed metadata
- **Issue Ledger**: SQLite-backed durable issue intelligence ledger with deduplication, append-only revision history, council triage, and task promotion across CLI, MCP, and HTTP API

## Provider conversation identity

Chronix Task Graph nodes can persist a verified provider session reference alongside the task: `provider_id`, `provider_session_id`, `conversation_url`, `identity_discovery_method`, `identity_match_score`, and `identity_verified_at`. The graph validates supported ChatGPT and Claude conversation URLs, derives the provider/session ID from the URL, and rejects mismatches. Native CLI sessions can store the provider ID and native session ID without inventing a web URL.

For prompt-based matching, record the similarity score only; never put the initiating prompt, transcript text, cookies, or auth headers in graph metadata. `identity_match_score` is valid only with `prompt_similarity`.

Example:

```bash
chronix graph add "Resume provider conversation" \
  --project maestro \
  --conversation-url "https://chatgpt.com/c/CONVERSATION_ID" \
  --identity-discovery-method prompt_similarity \
  --identity-match-score 1.0
```

## Desktop Widget

Chronix includes a cross-platform desktop widget in [apps/widget](apps/widget). It provides the Tauri desktop application and native GNOME Shell and Quickshell integrations. See [apps/widget/README.md](apps/widget/README.md) for setup and development.

## Installation

Install Chronix from source:

```bash
pip install -e .
```

## Quick Start

### 1. Initialize Configuration

Create the default configuration file:

```bash
chronix config init
```

This creates a configuration file at:

```
~/.config/chronix/config.toml
```

### 2. Set Up Google Authentication

Chronix supports two authentication methods: **OAuth** (recommended for personal use) and **Service Account** (for automated/service environments).

#### Authentication Precedence

**Important**: Service account credentials take priority over OAuth. If both exist, the service account will be used. To use OAuth, do not provide service account credentials.

#### Option A: OAuth (Recommended)

Place your Google Cloud OAuth credentials in:

```
~/.config/chronix/google/credentials.json
```

On first use, Chronix will open a browser for authentication and store the token at:

```
~/.config/chronix/google/token.json
```

If no browser can launch (for example, on a headless VPS), Chronix prints an authorization URL. Open it on a device with a browser, approve access, then paste the full localhost redirect URL from that browser's address bar back into the waiting terminal. This fallback requires an installed-app OAuth client; web OAuth clients require a configured, reachable HTTPS callback.

#### Option B: Service Account

Place your service account key file at:

```
~/.config/chronix/google/service_account.json
```

**Note**: To obtain credentials, visit the [Google Cloud Console](https://console.cloud.google.com/apis/credentials) and enable the Google Docs API.

### 3. Configure Projects

Edit `~/.config/chronix/config.toml` and add your projects and their sources:

```toml
[[projects]]
name = "My Project"

[[projects.sources]]
type = "google_docs"
document_id = "1JiPapSKWzs775Kl7h_MlkK-aLjRMEMN-uvjntNBLAB8"
```

A project is the scheduling identity and can have a Google Docs source, a local file source, or both. Google Docs sources use the document ID to identify the underlying document.

## Usage

### Interactive Mode (REPL)

Start the interactive shell:

```bash
chronix
```

The REPL automatically runs `sync` on startup to fetch the latest tasks.

Available commands:
- `projects` - List all configured projects and their sources
- `project <name>` - Show a project's task list
- `sync` - Fetch and parse all configured projects
- `sync <name> [name ...]` - Sync one or more specific projects
- `today` - Display today's complete schedule
- `explain <task_id>` - Show detailed information about a specific task
- `clear` or `cls` - Clear the terminal screen
- `help` - Show available commands
- `exit` or `quit` - Exit the REPL

**REPL Features**:
- Command history: Use UP/DOWN arrows to navigate previous commands
- Auto-sync: Tasks are synced automatically when entering the REPL
- Command chaining with `&&`: Execute multiple commands in sequence (stops on failure)
  - Example: `sync && today`
  - Example: `sync && invalid_command && today` (stops at invalid_command)
- Line continuation with `\`: Continue input across multiple lines
  - Example:
    ```
    chronix> sync \
    ... && today
    ```

### One-Shot Commands

Run commands directly without entering the REPL:

```bash
chronix projects                  # List configured projects
chronix project "My Project"       # Show a project
chronix sync                      # Sync all projects
chronix sync <name> [name ...]     # Sync specific projects
chronix today         # View today's schedule
chronix explain xyz   # Get details about task with ID xyz
```

### Configuration Commands

Manage your configuration:

```bash
chronix config init      # Create default config file
chronix config show      # Display current configuration
chronix config path      # Show config file location
chronix config validate  # Validate configuration
```

## Google Docs Task Format

### Tab Structure

Each Google Docs document must contain a special identifier line in each tab that has tasks. This line identifies the checkbox list used for tasks:

```
TASKS ::: duration; external_deadline; user_deadline; ref; depends; mode
```

**Important**: This identifier line must be a checkbox item, but is NOT treated as a task itself.

### Task Format

A line is considered a task if:

1. It is a checkbox in the same list as the identifier line
2. It contains valid task metadata with the `:::` separator
3. It is NOT the identifier line itself

Task format:

```
<task title> ::: <duration>; <external_deadline>; <user_deadline>
```

Example:

```
Implement TUI ::: 3hours; 2026-01-19T12:00; 2026-01-18T18:00
```

### Metadata Fields

- **Duration**: Specify time in `<number>hours` or `<number>minutes` (e.g., `3hours`, `30minutes`)
- **External Deadline**: ISO-8601 datetime (e.g., `2026-01-19T12:00` or `2026-01-19T12:00+00:00`), or `-` for none
- **User Deadline**: ISO-8601 datetime or `-` for none

Both datetime formats are supported:
- Without timezone: `2026-01-09T12:00`
- With timezone: `2026-01-09T12:00+00:00`

### Completed Tasks

A task is marked as completed if either:
- Any text in the task has `strikethrough` formatting
- The checkbox bullet has `strikethrough` formatting

### Tab Behavior

- The `todo` tab is treated specially and excluded from task derivation
- Each tab can have its own checkbox list
- Tasks are parsed per-tab, respecting tab-specific list IDs

## Output

### Sync Summary

After syncing, Chronix displays:

```
Sync complete!
  Projects: 1
  Total tasks: 7
  Incomplete tasks: 5
  Completed tasks: 2
```

### Today's Schedule

The `today` command shows a complete timeline including:
- Scheduled tasks with full metadata (project, tab, duration, ID, deadline)
- Blocked time (breaks, sleep, static meetings)
- Empty time slots where no task is assigned

Example output:

```
Schedule for Today
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. 13:10 – 13:25  📋 Implement TUI
   [chronix] • Tab 2
   Duration: 15m | ID: 8mNX9CEB
   Deadline: 2026-01-19 00:00

2. 13:25 – 14:00  (empty)

3. 14:00 – 14:15  ☕ Break
```

## Issue Ledger

Chronix includes a SQLite-backed **Issue Ledger** (`chronix/core/issues.py`) for capturing agent-reported friction, errors, stale instructions, and UX issues with automatic deduplication, append-only revision history, council triage, and promotion into Chronix tasks.

### Storage & Schema

- **Default database path:** `~/.local/share/chronix/issue_ledger.db` (override with the `CHRONIX_ISSUE_DB` environment variable, or `:memory:` for tests).
- **Tables:**
  - `issues`: Primary ledger records (`id`, `title`, `summary`, `details`, `proposed_fix`, `why_it_matters`, `category`, `urgency`, `status`, `project`, `task_category`, `source_agent`, `source_session_id`, `evidence_refs`, `tags`, `occurrence_count`, `council_verdict`, `triage_notes`, `promoted_task_id`, `dedup_key`, `version`, `created_at`, `updated_at`).
  - `issue_revisions`: Append-only audit log (`issue_id`, `version`, `changed_at`, `actor`, `reason`, `changes_json`, `snapshot_json`) enforced by SQLite `BEFORE UPDATE` / `BEFORE DELETE` triggers.
  - `issue_promotion_reservations`: Short-lived TTL reservation locks preventing duplicate task creation during concurrent MCP `issue_promote` calls.
- **Controlled values:**
  - **Categories:** `error`, `slowness`, `wrong_behavior`, `stale_skill`, `stale_agents_md`, `transient`, `ux_friction`, `other`
  - **Urgencies:** `petty`, `low`, `medium`, `high`, `critical`
  - **Statuses:** `open`, `triaged`, `promoted`, `resolved`, `wont_fix`, `duplicate`
  - **Task categories:** Resolved via Chronix taxonomy (`directory`, `non_directory`, `no_project`).
- **Deduplication:** Active issues (`open`, `triaged`, `promoted`) deduplicate by explicit `dedup_key` (`key:...`) or a derived normalized fingerprint (`fp:...`) over title, category, and canonicalized project. Matching logs bump `occurrence_count`, merge `evidence_refs`/`tags`, and append a revision.

### CLI (`chronix issue`)

```bash
# Log a new issue (or deduplicate into an active match)
chronix issue log "MCP timeout on cold sync" \
  --category slowness --urgency low --project chronix \
  --summary "First MCP call exceeds 5s" --proposed-fix "Warm cache on start" \
  --tag mcp --evidence-ref "log:2027-01-01" --json

# List and filter issues
chronix issue list --status open --project chronix --urgency low --json

# Show an issue with append-only revision history
chronix issue show i_abcd1234 --history --json

# Update mutable fields
chronix issue update i_abcd1234 --urgency medium --triage-notes "Reproduced twice" --json

# Record a council triage verdict
chronix issue triage i_abcd1234 --council-verdict "accept" \
  --triage-notes "Valid friction item" --urgency medium --json

# Promote an issue by linking an existing Chronix task ID
chronix issue promote i_abcd1234 <task_id> --triage-notes "Tracked for next sprint" --json

# Aggregate counts by status, category, urgency, task_category, and project
chronix issue stats --project chronix --json
```

### MCP Tools (`chronix-mcp`)

The MCP server exposes seven Issue Ledger tools (prefixed `chronix__` when routed through MetaMCP/VPS):

- `issue_log`: Log an issue or deduplicate against an active match (returns `deduplicated: true` when an existing issue is bumped).
- `issue_list`: Filter issues by `status`, `category`, `urgency`, `project`, `task_category`, `source_agent`, `tag`, `search`, `limit`, `offset`.
- `issue_get`: Fetch an issue by `issue_id` with optional append-only `revisions` (`include_history=True`).
- `issue_update`: Update mutable fields and append a revision (guarded against conflicting edits while a promotion reservation is active).
- `issue_triage`: Record a council triage verdict, notes, and optional reclassification (default `status="triaged"`, `actor="council"`).
- `issue_promote`: Link an existing `task_id`, or omit `task_id` to atomically reserve the issue, create a Chronix task via `add_task`, and link it (rolling back orphaned tasks on failure).
- `issue_stats`: Return aggregate counts across status, category, urgency, task category, and project.

### HTTP API (`chronix-api`)

- `GET /api/issues` — List/filter issues (query params: `status`, `category`, `urgency`, `project`, `task_category`, `source_agent`, `tag`, `search`, `limit`, `offset`).
- `GET /api/issues/stats` — Aggregate issue counts.
- `GET /api/issues/{id}` — Fetch a single issue.
- `POST /api/issues` — Log/deduplicate an issue (`201 Created`).
- `PATCH /api/issues/{id}` — Update mutable fields.
- `POST /api/issues/{id}/triage` — Record council triage verdict and notes.
- `POST /api/issues/{id}/promote` — Link an issue to an existing `task_id` (`task_id` required).

### Council-Triage Workflow

1. **Capture:** Agents log friction immediately via `chronix__issue_log` (or `chronix issue log`) with `category`, `urgency`, `project`, `evidence_refs`, and optional `proposed_fix` / `why_it_matters`. Repeated occurrences automatically deduplicate and bump `occurrence_count`.
2. **Review & Triage:** Periodically list open items (`issue_list(status="open")`), inspect history (`issue_get`), and record a verdict via `issue_triage` (`status="triaged"`, `council_verdict`, `triage_notes`, adjusted `urgency`/`category`).
3. **Promote or Close:** Actionable issues are promoted to Chronix tasks via `issue_promote` (creating a task or linking an existing `task_id`). Non-actionable or resolved items transition to `wont_fix`, `duplicate`, or `resolved` with an explicit `reason` and `actor` recorded in `issue_revisions`.

## Desktop widget API

Chronix can expose a small read-only HTTP API for desktop widgets:

```bash
chronix-api --host 127.0.0.1 --port 8766
```

- `GET /healthz` reports whether the API process is running.
- `GET /api/v1/active-tasks` returns current and upcoming Chronix-managed task intervals as `id`, `title`, `startAt`, `endAt`, and `track`.
- Current intervals use the original Google Calendar event timestamps written by Chronix calendar sync, so ring progress remains stable while a task is underway.
- Upcoming intervals come from the current Chronix `today` schedule for both primary and secondary tracks. They are computed in memory; the widget API never writes or changes calendar events.
- Task context, active calendar intervals, and upcoming schedule intervals are each refreshed at most once every 30 seconds. Completed or removed tasks are filtered out.
- The endpoint is read-only and does not enforce a concurrency limit or cap the number of returned tasks.

Keep the server bound to `127.0.0.1` and expose it only through a private Tailscale Serve route. Browser CORS is limited to Tauri production and local Vite origins; native desktop clients use ordinary HTTP.

## Architecture

Chronix maintains clear separation between components:

- **Core domain logic** (`chronix/core/`): Task models, scheduling engine, aggregation
- **Integrations** (`chronix/integrations/`): Platform-specific adapters (Google Docs)
- **CLI interface** (`chronix/cli/`): REPL, command routing, formatted output
- **Configuration** (`chronix/config/`): TOML-based settings with Pydantic validation
- **Utilities** (`chronix/utils/`): Shared helper functions

## License

TBD
