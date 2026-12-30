"""Write MCP tools: task creation, edits, and lifecycle transitions.

These correspond to chronix's "flagged" CLI paths, never the interactive
prompt/form paths -- there's no TTY on the other end of an MCP tool call. A
missing required field is returned as a structured `missing_fields_error`
(see chronix.mcp.errors) rather than prompted for, so the calling model can
ask the user and retry the call with the field filled in.

Each write here refreshes the affected project's source(s) in `_context`
immediately after writing (mirroring `chronix.cli.commands._resync_project_sources`),
so a `project`/`explain`/`today` call right after reflects the change
without a separate `sync`.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from chronix.cli.commands import (
    _configured_tz,
    _context,
    _ensure_all_sources_loaded_for_pr_check,
    _find_duplicate_pr_url_task,
    _find_duplicate_ref_task,
    _find_project_for_task,
    _find_task_in_context,
    _get_calendar_task_start,
    _get_task_writer,
    _resolve_edit_source,
    _resync_project_sources,
)
from chronix.core.delegation import validate_delegation_fields
from chronix.core.metadata import parse_deadline, parse_duration
from chronix.core.models import WorkSession, generate_task_id
from chronix.core.taxonomy import CATEGORY_NO_PROJECT, validate_task_category
from chronix.core.metadata import (
    KEY_ACTIVE_SINCE,
    KEY_SESSION_DISCARDED,
    KEY_ACTUAL_DURATION,
    KEY_ASSIGNED_AGENT,
    KEY_DEADLINE_COMPUTED,
    KEY_DELEGATION_MODE,
    KEY_DEPENDS,
    KEY_ORCHESTRATION_ID,
    KEY_ORCHESTRATION_PROVIDER,
    KEY_PR_URL,
    KEY_REF,
    KEY_SESSIONS,
    normalize_pr_url,
    serialize_active_since,
    serialize_deadline,
    serialize_duration,
    serialize_sessions,
)
from chronix.core.todo import TaskParser
from chronix.core.writer import DuplicateRefError, NewTask, TaskNotFoundError, TaskUpdate
from chronix.mcp.errors import (
    command_error,
    duplicate_ref_error,
    missing_fields_error,
    not_found_error,
    validation_error,
)
from chronix.mcp.serializers import serialize_task

_VALID_MODES = TaskParser.VALID_MODES
_VALID_TRACKS = TaskParser.VALID_TRACKS


def _load_config():
    from chronix.config import ChronixConfig
    return _context.config or ChronixConfig.load_or_default()


def _ensure_write_context(source_token: Optional[str] = None) -> Optional[dict[str, Any]]:
    from chronix.mcp.tools_read import _ensure_context

    if source_token is not None:
        return _ensure_context([source_token])
    return _ensure_context(require_all=True)


def _resolve_project_name(config, token: Optional[str]) -> Optional[str]:
    if token is not None and hasattr(config, "find_project"):
        project_config = config.find_project(token)
        if project_config is not None:
            return project_config.name
    if hasattr(config, "resolve_project_name"):
        resolved = config.resolve_project_name(token)
        if isinstance(resolved, str):
            return resolved
    return None


def _has_any_sources(config) -> bool:
    if hasattr(config, "effective_sources"):
        if config.effective_sources():
            return True
    return bool(config.all_sources())


def _resolve_write_source(
    source_token: Optional[str],
    config,
    *,
    task_category: Optional[str] = None,
):
    """Resolve the target source for `add`.

    Supports configured directory/non_directory projects, unconfigured
    non_directory projects from registry.yaml (local-file fallback), and
    unattached no_project tasks when source_token is omitted or matches a
    no_project alias (no_project, _no_project, none, "").
    """
    if source_token is not None:
        return config.resolve_source(source_token, task_category=task_category)
    taxonomy_cfg = getattr(config, "taxonomy", None)
    enable_no_project = getattr(taxonomy_cfg, "enable_no_project", True)
    if task_category == CATEGORY_NO_PROJECT or (task_category is None and enable_no_project):
        fallback = config.resolve_source(None, task_category=CATEGORY_NO_PROJECT)
        if fallback is not None:
            return fallback
    all_sources = config.all_sources()
    if len(all_sources) == 1:
        only_source = all_sources[0]
        if task_category is not None and only_source.task_category != task_category:
            raise ValueError(
                f"Source '{only_source.project_name}' is configured with category "
                f"'{only_source.task_category}', not '{task_category}'."
            )
        return only_source
    return None


def _check_duplicate_ref(
    ref_value: Optional[str],
    exclude_task_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Ensure ``ref_value`` is valid and unique across every configured project."""
    normalized = (ref_value or "").strip()
    if not normalized:
        return None
    if any(ch in normalized for ch in (";", "=", "\n", "\r")):
        return validation_error(
            f"Invalid ref '{normalized}': ref must not contain ';', '=', or newline characters.",
            field="ref",
        )

    config = _load_config()
    if not _has_any_sources(config):
        return None

    from chronix.cli.commands import _context
    from chronix.mcp.tools_read import sync as mcp_sync

    prev_projects = list(getattr(_context, "projects", []))
    prev_task_list = getattr(_context, "task_list", None)
    sync_res = mcp_sync()
    if not sync_res.get("ok") or sync_res.get("failures"):
        _context.projects = prev_projects
        if hasattr(_context, "task_list"):
            _context.task_list = prev_task_list
        return command_error(
            "Cannot verify ref uniqueness because noninteractive full project sync failed."
        )

    conflict = _find_duplicate_ref_task(normalized, exclude_task_id)
    if conflict is not None:
        project_name = _find_project_for_task(conflict.id) if conflict.id else None
        return duplicate_ref_error(
            normalized,
            conflict.id,
            conflict.title,
            existing_project=project_name,
        )
    return None


def add_task(
    duration: str,
    title: str,
    source_token: Optional[str] = None,
    task_category: Optional[str] = None,
    tab: Optional[str] = None,
    description: Optional[str] = None,
    external_deadline: Optional[str] = None,
    user_deadline: Optional[str] = None,
    mode: Optional[str] = None,
    track: Optional[str] = None,
    ref: Optional[str] = None,
    depends: Optional[str] = None,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    pr_url: Optional[str] = None,
) -> dict[str, Any]:
    """Create a new task in a project's source or in the canonical no_project source.

    `duration` accepts forms like "2h", "30m", "2hours", "30minutes".
    `source_token` accepts a configured project name, a non-directory project
    from registry.yaml (e.g. "os", "workflow", "mte", "agentic-ai"), or a
    no_project alias ("no_project", "_no_project", "none", ""). Omitting
    `source_token` creates a `no_project` task backed by the configured
    canonical local file. `task_category` may optionally be set to
    `directory`, `non_directory`, or `no_project` (auto-resolved otherwise).
    `tab` selects the tab by title or ID and only applies to a google_docs
    source; without it, the task goes into the first tab with a TASKS section.
    `external_deadline` and `user_deadline` are ISO-8601. `mode` is one of
    atomic/flex/contiguous_preferred; `track` is one of auto/primary/secondary.
    `delegation_mode` is one of human/provider_agent/internal_subagent; when
    `provider_agent` (or when `orchestration_provider` is given), both
    `orchestration_id` and `assigned_agent` are required by default.
    """
    try:
        parsed_duration = parse_duration(duration)
    except Exception:
        parsed_duration = None
    if parsed_duration is None:
        return validation_error(f"Invalid duration '{duration}'. Use forms like 2h, 30m, 2hours, 30minutes.", field="duration")

    if mode is not None and mode not in _VALID_MODES:
        return validation_error(f"Invalid mode '{mode}'. Valid: {', '.join(_VALID_MODES)}.", field="mode")
    if track is not None and track not in _VALID_TRACKS:
        return validation_error(f"Invalid track '{track}'. Valid: {', '.join(_VALID_TRACKS)}.", field="track")
    try:
        clean_category = validate_task_category(task_category)
    except ValueError as e:
        return validation_error(str(e), field="task_category")

    try:
        config = _load_config()
    except Exception as e:
        return command_error(f"Failed to load configuration: {e}")

    providers = tuple(config.get_orchestration_providers())
    try:
        clean_del_mode, clean_provider, clean_orch_id, clean_agent = validate_delegation_fields(
            delegation_mode=delegation_mode,
            orchestration_provider=orchestration_provider,
            orchestration_id=orchestration_id,
            assigned_agent=assigned_agent,
            providers=providers,
        )
    except ValueError as e:
        return validation_error(str(e), field="delegation_mode")

    try:
        clean_pr_url = normalize_pr_url(pr_url)
    except ValueError as e:
        return validation_error(str(e), field="pr_url")

    if clean_pr_url and _has_any_sources(config):
        context_error = _ensure_write_context()
        if context_error is not None:
            return context_error
        source_err = _ensure_all_sources_loaded_for_pr_check(config)
        if source_err is not None:
            return command_error(source_err)
        conflict = _find_duplicate_pr_url_task(clean_pr_url)
        if conflict is not None:
            return validation_error(
                f"PR URL '{clean_pr_url}' is already linked to task '{conflict.title}' "
                f"(id={conflict.id}); each feature must have its own PR.",
                field="pr_url",
            )

    tz = _configured_tz(config)
    try:
        parsed_external_deadline = parse_deadline(external_deadline, tz) if external_deadline else None
        parsed_user_deadline = parse_deadline(user_deadline, tz) if user_deadline else None
    except ValueError as e:
        return validation_error(str(e))

    try:
        source = _resolve_write_source(source_token, config, task_category=clean_category)
    except ValueError as e:
        return validation_error(str(e), field="task_category")
    if source is None:
        if source_token is not None:
            return not_found_error("source", source_token)
        if not _has_any_sources(config):
            return validation_error("No sources configured. Run 'chronix config init' to set up.")
        return missing_fields_error(
            "add_task",
            [{
                "field": "source_token",
                "description": "Multiple sources are configured; specify which one by project name.",
            }],
        )

    normalized_ref = ref.strip() or None if ref is not None else None
    if normalized_ref:
        dup_error = _check_duplicate_ref(normalized_ref, None)
        if dup_error is not None:
            return dup_error

    try:
        if hasattr(config, "ensure_source_file"):
            config.ensure_source_file(source)
        writer = _get_task_writer(tz, source_type=source.type, source=source)
        task_id = generate_task_id()
        writer.create_task(
            source.source_id,
            NewTask(
                title=title,
                duration=parsed_duration,
                id=task_id,
                tab=tab,
                description=description,
                external_deadline=parsed_external_deadline,
                user_deadline=parsed_user_deadline,
                mode=mode,
                track=track,
                ref=normalized_ref,
                depends=depends,
                delegation_mode=clean_del_mode,
                orchestration_provider=clean_provider,
                orchestration_id=clean_orch_id,
                assigned_agent=clean_agent,
                pr_url=clean_pr_url,
                delegation_providers=providers,
            ),
        )
        _resync_project_sources(source.project_name, config)
    except DuplicateRefError as e:
        return duplicate_ref_error(
            e.ref,
            e.existing_task_id,
            e.existing_title,
            existing_project=e.existing_project or source.project_name,
        )
    except Exception as e:
        return command_error(f"Failed to add task: {e}")

    return {
        "ok": True,
        "task_id": task_id,
        "title": title,
        "source_id": source.source_id,
        "project_name": source.project_name,
        "task_category": source.task_category,
        "delegation_mode": clean_del_mode,
        "orchestration_provider": clean_provider,
        "orchestration_id": clean_orch_id,
        "assigned_agent": clean_agent,
        "pr_url": clean_pr_url,
    }


def _apply_update(command: str, task_id: str, update: TaskUpdate, source_token: Optional[str], config) -> dict[str, Any]:
    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    source = _resolve_edit_source(task_id, source_token, config)
    if source is None:
        if not _has_any_sources(config):
            return validation_error("No sources configured.")
        return missing_fields_error(
            command,
            [{
                "field": "source_token",
                "description": "Multiple sources are configured for this task's project and the source could not be inferred; specify one by project name.",
            }],
        )

    try:
        writer = _get_task_writer(_configured_tz(config), source_type=source.type, source=source)
        writer.update_task(source.source_id, task_id, update)
        _resync_project_sources(source.project_name, config)
    except DuplicateRefError as e:
        return duplicate_ref_error(
            e.ref,
            e.existing_task_id,
            e.existing_title,
            existing_project=e.existing_project or source.project_name,
        )
    except TaskNotFoundError:
        return not_found_error("task", task_id)
    except Exception as e:
        return command_error(f"Update failed: {e}")

    return {
        "ok": True,
        "task_id": task_id,
        "source_id": source.source_id,
        "project_name": source.project_name,
        "task_category": source.task_category,
    }


def _validate_and_normalize_pr_url_metadata(
    update: TaskUpdate,
    config,
    *,
    exclude_task_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Normalize any pr_url entry in ``update.metadata`` and reject duplicates across all sources."""
    pr_keys = [k for k in list(update.metadata.keys()) if k.strip().lower() == KEY_PR_URL]
    if not pr_keys:
        return None
    raw_value = update.metadata[pr_keys[-1]]
    for k in pr_keys:
        del update.metadata[k]

    try:
        clean_pr_url = normalize_pr_url(raw_value)
    except ValueError as e:
        return validation_error(str(e), field="pr_url")

    if clean_pr_url is None:
        if KEY_PR_URL not in update.metadata_remove:
            update.metadata_remove.append(KEY_PR_URL)
        return None

    context_error = _ensure_write_context()
    if context_error is not None:
        return context_error
    source_err = _ensure_all_sources_loaded_for_pr_check(config)
    if source_err is not None:
        return command_error(source_err)
    conflict = _find_duplicate_pr_url_task(clean_pr_url, exclude_task_id=exclude_task_id)
    if conflict is not None:
        return validation_error(
            f"PR URL '{clean_pr_url}' is already linked to task '{conflict.title}' "
            f"(id={conflict.id}); each feature must have its own PR.",
            field="pr_url",
        )
    update.metadata[KEY_PR_URL] = clean_pr_url
    return None


def update_task(
    task_id: str,
    source_token: Optional[str] = None,
    title: Optional[str] = None,
    duration: Optional[str] = None,
    description: Optional[str] = None,
    external_deadline: Optional[str] = None,
    user_deadline: Optional[str] = None,
    mode: Optional[str] = None,
    track: Optional[str] = None,
    ref: Optional[str] = None,
    depends: Optional[str] = None,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    pr_url: Optional[str] = None,
    metadata: Optional[dict[str, str]] = None,
    metadata_remove: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Update one or more fields of an existing task.

    Only fields explicitly passed are changed. For `description`,
    `external_deadline`, `user_deadline`, `ref`, and `depends`, pass "-" to
    clear that field rather than leave it unchanged. At least one field must
    be provided beyond `task_id`/`source_token`.
    """
    try:
        config = _load_config()
    except Exception as e:
        return command_error(f"Failed to load configuration: {e}")
    tz = _configured_tz(config)

    update = TaskUpdate()
    if title is not None:
        update.title = title
    if duration is not None:
        parsed = parse_duration(duration)
        if parsed is None:
            return validation_error(f"Invalid duration '{duration}'. Use forms like 2h, 30m.", field="duration")
        update.duration = parsed
    if description is not None:
        update.description = None if description == "-" else description
    if external_deadline is not None:
        try:
            update.external_deadline = None if external_deadline == "-" else parse_deadline(external_deadline, tz)
        except ValueError as e:
            return validation_error(str(e), field="external_deadline")
    if user_deadline is not None:
        try:
            update.user_deadline = None if user_deadline == "-" else parse_deadline(user_deadline, tz)
        except ValueError as e:
            return validation_error(str(e), field="user_deadline")
    if mode is not None:
        if mode not in _VALID_MODES:
            return validation_error(f"Invalid mode '{mode}'. Valid: {', '.join(_VALID_MODES)}.", field="mode")
        update.mode = mode
    if track is not None:
        if track not in _VALID_TRACKS:
            return validation_error(f"Invalid track '{track}'. Valid: {', '.join(_VALID_TRACKS)}.", field="track")
        update.track = track
    if ref is not None:
        update.metadata[KEY_REF] = "" if ref == "-" else ref.strip()
    if depends is not None:
        update.metadata[KEY_DEPENDS] = "" if depends == "-" else depends
    if pr_url is not None:
        update.metadata[KEY_PR_URL] = pr_url

    delegation_touched = any(
        v is not None
        for v in (delegation_mode, orchestration_provider, orchestration_id, assigned_agent)
    )
    if delegation_touched:
        context_error = _ensure_write_context(source_token)
        if context_error is not None:
            return context_error

        existing = _find_task_in_context(task_id)
        cur_mode = existing.delegation_mode if existing else None
        cur_provider = existing.orchestration_provider if existing else None
        cur_orch_id = existing.orchestration_id if existing else None
        cur_agent = existing.assigned_agent if existing else None

        next_mode = (None if delegation_mode in ("-", "") else delegation_mode) if delegation_mode is not None else cur_mode
        next_provider = (None if orchestration_provider in ("-", "") else orchestration_provider) if orchestration_provider is not None else cur_provider
        next_orch_id = (None if orchestration_id in ("-", "") else orchestration_id) if orchestration_id is not None else cur_orch_id
        next_agent = (None if assigned_agent in ("-", "") else assigned_agent) if assigned_agent is not None else cur_agent

        if delegation_mode is not None and next_mode in ("human", "internal_subagent", None):
            if orchestration_provider is None:
                next_provider = None
            if orchestration_id is None:
                next_orch_id = None

        try:
            clean_mode, clean_provider, clean_orch_id, clean_agent = validate_delegation_fields(
                delegation_mode=next_mode,
                orchestration_provider=next_provider,
                orchestration_id=next_orch_id,
                assigned_agent=next_agent,
                providers=config.get_orchestration_providers(),
            )
        except ValueError as e:
            return validation_error(str(e), field="delegation_mode")

        for key, val in (
            (KEY_DELEGATION_MODE, clean_mode),
            (KEY_ORCHESTRATION_PROVIDER, clean_provider),
            (KEY_ORCHESTRATION_ID, clean_orch_id),
            (KEY_ASSIGNED_AGENT, clean_agent),
        ):
            if val is None:
                update.metadata_remove.append(key)
            else:
                update.metadata[key] = val

    if metadata:
        update.metadata.update(metadata)
    if metadata_remove:
        update.metadata_remove.extend(metadata_remove)

    pr_err = _validate_and_normalize_pr_url_metadata(update, config, exclude_task_id=task_id)
    if pr_err is not None:
        return pr_err

    ref_keys = [k for k in list(update.metadata.keys()) if k.strip().lower() == KEY_REF]
    if ref_keys:
        raw_ref = update.metadata[ref_keys[-1]]
        for k in ref_keys:
            del update.metadata[k]
        update.metadata[KEY_REF] = raw_ref
    if KEY_REF in update.metadata:
        raw_ref = update.metadata[KEY_REF]
        normalized_ref = str(raw_ref).strip() if raw_ref is not None else ""
        update.metadata[KEY_REF] = normalized_ref
        if normalized_ref:
            dup_error = _check_duplicate_ref(normalized_ref, task_id)
            if dup_error is not None:
                return dup_error

    if not any([
        update.title, update.duration, update.has_description_change(),
        update.has_external_deadline_change(), update.has_user_deadline_change(),
        update.mode, update.track, update.metadata, update.metadata_remove,
    ]):
        return missing_fields_error(
            "update_task",
            [{
                "field": "any field",
                "description": "At least one of title/duration/description/external_deadline/user_deadline/mode/track/ref/depends/metadata must be provided.",
            }],
        )

    return _apply_update("update_task", task_id, update, source_token, config)


def rename_task(task_id: str, title: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Change a task's title."""
    config = _load_config()
    return _apply_update("rename_task", task_id, TaskUpdate(title=title), source_token, config)


def set_duration(task_id: str, duration: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Change a task's estimated duration (e.g. "2h", "30m"). Must exceed any already-logged work time."""
    parsed = parse_duration(duration)
    if parsed is None:
        return validation_error(f"Invalid duration '{duration}'. Use forms like 2h, 30m.", field="duration")

    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    task = _find_task_in_context(task_id)
    if task is not None and not task.completed:
        actual = task.compute_actual_duration()
        if parsed <= actual:
            return validation_error(
                f"New duration ({duration}) must exceed already-logged time ({serialize_duration(actual)}).",
                field="duration",
            )

    config = _load_config()
    return _apply_update("set_duration", task_id, TaskUpdate(duration=parsed), source_token, config)


def set_deadline(
    task_id: str,
    deadline: str,
    use_user_deadline: bool = False,
    source_token: Optional[str] = None,
) -> dict[str, Any]:
    """Set a task's external (default) or user deadline. Pass "-" to clear it."""
    config = _load_config()
    tz = _configured_tz(config)
    try:
        parsed = None if deadline == "-" else parse_deadline(deadline, tz)
    except ValueError as e:
        return validation_error(str(e), field="deadline")

    update = TaskUpdate()
    if use_user_deadline:
        update.user_deadline = parsed
    else:
        update.external_deadline = parsed

    return _apply_update("set_deadline", task_id, update, source_token, config)


def set_mode(task_id: str, mode: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Set a task's execution mode: atomic, flex, or contiguous_preferred."""
    if mode not in _VALID_MODES:
        return validation_error(f"Invalid mode '{mode}'. Valid: {', '.join(_VALID_MODES)}.", field="mode")
    config = _load_config()
    return _apply_update("set_mode", task_id, TaskUpdate(mode=mode), source_token, config)


def set_track(task_id: str, track: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Set which independently-scheduled timeline a task belongs to: auto, primary, or secondary."""
    if track not in _VALID_TRACKS:
        return validation_error(f"Invalid track '{track}'. Valid: {', '.join(_VALID_TRACKS)}.", field="track")
    config = _load_config()
    return _apply_update("set_track", task_id, TaskUpdate(track=track), source_token, config)


def set_metadata(
    task_id: str,
    metadata: Optional[dict[str, str]] = None,
    remove_keys: Optional[list[str]] = None,
    source_token: Optional[str] = None,
) -> dict[str, Any]:
    """Set or remove arbitrary key=value metadata fields on a task."""
    if not metadata and not remove_keys:
        return missing_fields_error(
            "set_metadata",
            [{"field": "metadata or remove_keys", "description": "Provide at least one metadata key=value pair to set, or a key to remove."}],
        )
    metadata_copy: dict[str, str] = {}
    for k, v in (metadata or {}).items():
        norm_key = k.strip().lower() if isinstance(k, str) else k
        metadata_copy[norm_key] = v
    if KEY_REF in metadata_copy:
        raw_ref = metadata_copy[KEY_REF]
        normalized_ref = str(raw_ref).strip() if raw_ref is not None else ""
        metadata_copy[KEY_REF] = normalized_ref
        if normalized_ref:
            dup_error = _check_duplicate_ref(normalized_ref, task_id)
            if dup_error is not None:
                return dup_error

    config = _load_config()
    update = TaskUpdate(metadata=metadata_copy, metadata_remove=list(remove_keys or []))
    pr_err = _validate_and_normalize_pr_url_metadata(update, config, exclude_task_id=task_id)
    if pr_err is not None:
        return pr_err
    return _apply_update("set_metadata", task_id, update, source_token, config)


def _mark_done_impl(
    task_id: str,
    source_token: Optional[str] = None,
    *,
    graph_store: Optional[Any] = None,
) -> dict[str, Any]:
    from chronix.core.graph import TaskGraphStore

    if graph_store is not None:
        store = graph_store
    else:
        try:
            reg_path = _load_config().taxonomy.registry_path
        except Exception as e:
            return command_error(f"Failed to load Chronix configuration: {e}")
        store = TaskGraphStore(registry_path=reg_path)
    subtask_err = store.format_incomplete_subtasks_error(task_id)
    if subtask_err:
        return validation_error(subtask_err, field="task_id")

    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    config = _load_config()
    tz = _configured_tz(config)
    now = datetime.now(timezone.utc)

    update = TaskUpdate(completed=True)
    task = _find_task_in_context(task_id)
    warning = None

    if task is not None:
        sessions = list(task.sessions)
        session_discarded = bool(getattr(task, "session_discarded", False))
        if task.active_since is not None:
            sessions.append(WorkSession(start=task.active_since, end=now))
            update.metadata_remove.append(KEY_ACTIVE_SINCE)
        elif not sessions and not session_discarded:
            calendar_start = _get_calendar_task_start(task_id, created=task.created)
            if calendar_start is not None:
                sessions.append(WorkSession(start=calendar_start, end=now))
            else:
                warning = (
                    "No work sessions recorded and no scheduled calendar event found. "
                    "actual_duration was not set."
                )
        if session_discarded:
            update.metadata_remove.append(KEY_SESSION_DISCARDED)

        if sessions:
            actual = sum((s.duration for s in sessions), timedelta())
            update.metadata[KEY_SESSIONS] = serialize_sessions(sessions, tz)
            update.metadata[KEY_ACTUAL_DURATION] = serialize_duration(actual)

    result = _apply_update("mark_done", task_id, update, source_token, config)
    if result.get("ok") and warning:
        result["warning"] = warning
    return result


def mark_done(task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Mark a task complete, closing any active session and recording actual work duration.

    If no work sessions exist and a scheduled calendar event is found, a
    session from the calendar start to now is recorded automatically.
    Refuses to complete the task if it has incomplete subtasks in TaskGraphStore.
    """
    return _mark_done_impl(task_id, source_token=source_token)


def pause_task(
    task_id: str,
    source_token: Optional[str] = None,
    discard_session: bool = False,
) -> dict[str, Any]:
    """Close the currently active work session on a task.

    The first pause uses the task's scheduled calendar start as the session
    start time; subsequent pauses use the `resume` timestamp (`active_since`).
    When `discard_session=True`, clears `active_since` without appending a work
    session (useful when a timer was left running accidentally). Pausing never
    fails if logged time meets or exceeds the estimate; instead it succeeds and
    includes `over_estimate=True` and a `warning` message.
    """
    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    task = _find_task_in_context(task_id)
    if task is None:
        return not_found_error("task", task_id)
    if (task.is_paused or task.session_discarded) and task.active_since is None:
        return validation_error(f"Task '{task_id}' is already paused.")

    config = _load_config()
    tz = _configured_tz(config)

    if discard_session:
        if task.active_since is None:
            return validation_error(f"Task '{task_id}' has no active session to discard.")
        update = TaskUpdate(
            metadata={KEY_SESSION_DISCARDED: "true"},
            metadata_remove=[KEY_ACTIVE_SINCE],
        )
        result = _apply_update("pause_task", task_id, update, source_token, config)
        if result.get("ok"):
            result["discarded"] = True
        return result

    now = datetime.now(timezone.utc)

    if task.active_since is not None:
        session_start = task.active_since
    else:
        session_start = _get_calendar_task_start(task_id, created=task.created)
        if session_start is None:
            return validation_error(
                f"Task '{task_id}' has no scheduled calendar event. Sync a calendar schedule for it first."
            )

    new_session = WorkSession(start=session_start, end=now)
    sessions = task.sessions + [new_session]
    prospective_actual = sum((s.duration for s in sessions), timedelta())

    update = TaskUpdate(
        metadata={KEY_SESSIONS: serialize_sessions(sessions, tz)},
        metadata_remove=[KEY_ACTIVE_SINCE, KEY_SESSION_DISCARDED],
    )
    result = _apply_update("pause_task", task_id, update, source_token, config)
    if result.get("ok"):
        result["session_duration"] = serialize_duration(new_session.duration)
        if prospective_actual >= task.estimated_duration:
            result["over_estimate"] = True
            result["logged_duration"] = serialize_duration(prospective_actual)
            result["estimated_duration"] = serialize_duration(task.estimated_duration)
            result["warning"] = (
                f"Logged time ({serialize_duration(prospective_actual)}) has reached or exceeded "
                f"the {serialize_duration(task.estimated_duration)} estimate. "
                "Extend the estimate if more work remains, or mark the task done."
            )
    return result


def resume_task(task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Begin a new work session on a task, starting now."""
    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    task = _find_task_in_context(task_id)
    if task is None:
        return not_found_error("task", task_id)
    if task.active_since is not None:
        return validation_error(f"Task '{task_id}' is already active.")

    config = _load_config()
    tz = _configured_tz(config)
    now = datetime.now(timezone.utc)

    update = TaskUpdate(
        metadata={KEY_ACTIVE_SINCE: serialize_active_since(now, tz)},
        metadata_remove=[KEY_SESSION_DISCARDED],
    )
    return _apply_update("resume_task", task_id, update, source_token, config)


def mark_undone(task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Mark a completed task as incomplete again."""
    config = _load_config()
    return _apply_update("mark_undone", task_id, TaskUpdate(completed=False), source_token, config)


def delete_task(task_id: str, source_token: Optional[str] = None) -> dict[str, Any]:
    """Permanently remove a task from its source. This cannot be undone."""
    try:
        config = _load_config()
    except Exception as e:
        return command_error(f"Failed to load configuration: {e}")

    context_error = _ensure_write_context(source_token)
    if context_error is not None:
        return context_error

    source = _resolve_edit_source(task_id, source_token, config)
    if source is None:
        if not _has_any_sources(config):
            return validation_error("No sources configured.")
        return missing_fields_error(
            "delete_task",
            [{
                "field": "source_token",
                "description": "Multiple sources are configured for this task's project and the source could not be inferred; specify one by project name.",
            }],
        )

    try:
        writer = _get_task_writer(_configured_tz(config), source_type=source.type, source=source)
        writer.delete_task(source.source_id, task_id)
        _resync_project_sources(source.project_name, config)
    except TaskNotFoundError:
        return not_found_error("task", task_id)
    except Exception as e:
        return command_error(f"Delete failed: {e}")

    return {
        "ok": True,
        "task_id": task_id,
        "source_id": source.source_id,
        "project_name": source.project_name,
        "task_category": source.task_category,
    }


def deadlines_apply(
    task_id: Optional[str] = None,
    project_token: Optional[str] = None,
    all_projects: bool = False,
) -> dict[str, Any]:
    """Backfill and write `deadline_computed` for eligible tasks in scope.

    Exactly one scope must be given: `task_id`, `project_token`, or
    `all_projects=True`. Use `deadlines_preview` first with the same scope to
    see what would be written without committing it.
    """
    from chronix.core.aggregation import TaskAggregator
    from chronix.core.deadline_backfill import compute_backlog_deadlines

    scopes_given = sum([task_id is not None, project_token is not None, all_projects])
    if scopes_given == 0:
        return validation_error("Specify exactly one of task_id, project_token, or all_projects=True.")
    if scopes_given > 1:
        return validation_error("Specify only one of task_id, project_token, or all_projects.")
    # Deadline backfill is global even when writes are restricted to one project.
    context_error = _ensure_write_context()
    if context_error is not None:
        return context_error

    config = _load_config()
    project_name = None
    if project_token is not None:
        project_name = _resolve_project_name(config, project_token)
        if project_name is None:
            return not_found_error("project", project_token)

    aggregator = TaskAggregator()
    aggregated_tasks = aggregator.aggregate(_context.projects)
    all_tasks = [agg.task for agg in aggregated_tasks]

    if task_id is not None and not any(t.id == task_id for t in all_tasks):
        return not_found_error("task", task_id)

    now = datetime.now(timezone.utc)
    results = compute_backlog_deadlines(all_tasks, now)

    if task_id is not None:
        results = [r for r in results if r.task.id == task_id]
    elif project_name is not None:
        project_task_ids = {
            t.id for p in _context.projects
            if p.project_context.project_id == project_name
            for t in p.tasks
        }
        results = [r for r in results if r.task.id in project_task_ids]

    if not results:
        return {"ok": True, "updated": 0, "message": "No eligible tasks in scope."}

    tz = _configured_tz(config)
    updated_ids: list[str] = []
    failures: list[dict[str, str]] = []
    for r in results:
        if r.task.id is None:
            failures.append({"title": r.task.title, "reason": "task has no id yet; call sync first"})
            continue
        update = TaskUpdate(metadata={KEY_DEADLINE_COMPUTED: serialize_deadline(r.deadline, tz)})
        outcome = _apply_update("deadlines_apply", r.task.id, update, None, config)
        if outcome.get("ok"):
            updated_ids.append(r.task.id)
        else:
            failures.append({"task_id": r.task.id, "reason": str(outcome.get("message") or outcome.get("error"))})

    return {"ok": len(failures) == 0, "updated": len(updated_ids), "updated_task_ids": updated_ids, "failures": failures}


def pause_block(label_or_kind: str) -> dict[str, Any]:
    """Pause a recurring config time block (sleep/break/meeting) for this server session only.

    The block stops counting as blocked time in `today`/`schedule` until
    resumed or the server restarts. config.toml itself is never modified.
    """
    from chronix.cli.commands import _block_config_key

    config = _load_config()
    all_blocks = config.scheduling.sleep_windows + config.scheduling.breaks + config.scheduling.meetings
    target = label_or_kind.strip().lower()

    if not any(_block_config_key(b) == target for b in all_blocks):
        return not_found_error("block", label_or_kind)

    _context.disabled_blocks.add(target)
    return {"ok": True, "paused": label_or_kind}


def resume_block(label_or_kind: str) -> dict[str, Any]:
    """Resume a previously paused recurring config time block, or pass "all" to resume every paused block."""
    if label_or_kind.strip().lower() == "all":
        count = len(_context.disabled_blocks)
        _context.disabled_blocks.clear()
        return {"ok": True, "resumed_count": count}

    from chronix.cli.commands import _block_config_key

    config = _load_config()
    all_blocks = config.scheduling.sleep_windows + config.scheduling.breaks + config.scheduling.meetings
    target = label_or_kind.strip().lower()

    if not any(_block_config_key(b) == target for b in all_blocks):
        return not_found_error("block", label_or_kind)

    _context.disabled_blocks.discard(target)
    return {"ok": True, "resumed": label_or_kind}
