"""Configuration management commands for the Chronix CLI."""

from datetime import time

from rich import box
from rich.markup import escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from chronix.cli.formatting import (
    console,
    print_error,
    print_info,
    print_success,
    print_warning,
)
from chronix.config import ChronixConfig
from chronix.config.settings import (
    GoogleDocsSourceConfig,
    LocalFileSourceConfig,
    ProjectConfig,
    TimeBlockConfig,
)


def config_init_command(args: list[str]) -> int:
    """Initialize a default configuration file. Usage: config init [--force]"""
    force = "--force" in args or "-f" in args
    config_path = ChronixConfig.get_default_path()

    if config_path.exists() and not force:
        print_warning(f"Configuration file already exists: {config_path}")
        console.print("[muted]Use --force to overwrite.[/muted]")
        return 1

    try:
        config = ChronixConfig()
        config.scheduling.breaks.append(
            TimeBlockConfig(
                start_time=time(12, 0),
                end_time=time(13, 0),
                kind="break",
                label="Lunch",
                days=["monday", "tuesday", "wednesday", "thursday", "friday"],
            )
        )
        config.to_toml(config_path)

        print_success(f"Configuration initialized at {config_path}")
        console.print(
            f"[muted]Work hours:[/muted] [primary]{config.scheduling.work_start_time.strftime('%H:%M')}–"
            f"{config.scheduling.work_end_time.strftime('%H:%M')}[/primary]  "
            f"[subtle]·[/subtle]  [muted]Timezone:[/muted] {config.scheduling.timezone}  "
            f"[subtle]·[/subtle]  [muted]Default estimate:[/muted] {config.scheduling.default_task_duration_minutes}m"
        )
        console.print()
        return 0
    except Exception as e:
        print_error(f"Failed to initialize configuration: {e}")
        return 1


def config_show_command(args: list[str]) -> int:
    """Show current configuration. Usage: config show"""
    try:
        config_path = ChronixConfig.get_default_path()
        if not config_path.exists():
            print_warning(f"No configuration found at {config_path}")
            console.print("[muted]Run [primary]chronix config init[/primary] to create a default configuration.[/muted]")
            return 1

        config = ChronixConfig.from_toml(config_path)

        console.print()
        head = Text()
        head.append("◐ ", style="primary.bold")
        head.append("Configuration", style="ink.bold")
        head.append(f"   {config_path}", style="muted")
        console.print(head)
        console.print(Rule(style="subtle"))

        grid = Table.grid(padding=(0, 3))
        grid.add_column(style="muted", no_wrap=True)
        grid.add_column(style="ink")

        windows = config.scheduling.effective_work_windows()
        window_strs = ", ".join(
            f"{w.start_time.strftime('%H:%M')}–{w.end_time.strftime('%H:%M')}" for w in windows
        )
        grid.add_row("Work Windows", f"[primary]{window_strs}[/primary]")
        grid.add_row("Timezone", config.scheduling.timezone)
        grid.add_row("Default Est.", f"{config.scheduling.default_task_duration_minutes}m")
        grid.add_row("Google Auth", f"{config.google_docs.auth_method} [muted]({config.google_docs.credentials_path})[/muted]")
        grid.add_row(
            "Time Blocks",
            f"{len(config.scheduling.sleep_windows)} sleep · {len(config.scheduling.breaks)} break(s) · {len(config.scheduling.meetings)} meeting(s)",
        )
        grid.add_row(
            "Startup",
            " ; ".join(" ".join(tokens) for tokens in config.startup.commands) or "none",
        )
        console.print(grid)
        console.print()

        if config.projects:
            table = Table(box=box.SIMPLE_HEAVY, border_style="#4c515d", header_style="muted", padding=(0, 1))
            table.add_column("Pri", justify="center", no_wrap=True)
            table.add_column("Project", style="ink.bold")
            table.add_column("Sources", style="muted")
            ranked = sorted(
                config.projects,
                key=lambda p: p.priority if p.priority is not None else float("inf"),
            )
            for project in ranked:
                pri = f"[primary]P{project.priority}[/primary]" if project.priority is not None else "[subtle]—[/subtle]"
                srcs = ", ".join(s.type for s in project.sources)
                table.add_row(pri, escape(project.label()), srcs)
            console.print(table)
        else:
            print_info("No projects configured yet.")

        console.print()
        return 0
    except Exception as e:
        print_error(f"Failed to load configuration: {e}")
        return 1


def config_path_command(args: list[str]) -> int:
    """Show the configuration file path. Usage: config path"""
    print(ChronixConfig.get_default_path())
    return 0


def config_reload_command(args: list[str]) -> int:
    """Reload configuration from disk into the current session. Usage: config reload"""
    from chronix.cli.commands import _context

    config_path = ChronixConfig.get_default_path()
    if not config_path.exists():
        print_error(f"No configuration found at {config_path}")
        return 1

    try:
        config = ChronixConfig.from_toml(config_path)
    except Exception as e:
        print_error(f"Failed to reload configuration: {e}")
        console.print("[muted]Your existing in-memory configuration is unchanged.[/muted]")
        return 1

    _context.config = config
    refreshed_projects = 0
    refreshed_tasks = 0
    for project in _context.projects:
        project_config = config.find_project(project.project_context.project_id)
        if project_config is None:
            continue
        project.project_context.priority = project_config.priority
        refreshed_projects += 1
        for task in project.tasks:
            task.priority = None
            refreshed_tasks += 1

    print_success(f"Reloaded configuration from {config_path}")
    if refreshed_projects:
        console.print(
            f"[muted]Refreshed priorities for {refreshed_projects} synced project(s) ({refreshed_tasks} task(s)).[/muted]"
        )
    return 0


def config_validate_command(args: list[str]) -> int:
    """Validate the current configuration file. Usage: config validate"""
    try:
        config_path = ChronixConfig.get_default_path()
        if not config_path.exists():
            print_error(f"No configuration found at {config_path}")
            return 1

        config = ChronixConfig.from_toml(config_path)
        windows = config.scheduling.effective_work_windows()
        window_strs = ", ".join(
            f"{w.start_time.strftime('%H:%M')}–{w.end_time.strftime('%H:%M')}" for w in windows
        )
        print_success(f"Valid configuration: {config_path}")
        console.print(
            f"[muted]Windows:[/muted] [primary]{window_strs}[/primary]  "
            f"[subtle]·[/subtle]  [muted]Projects:[/muted] {len(config.projects)}  "
            f"[subtle]·[/subtle]  [muted]Blocks:[/muted] "
            f"{len(config.scheduling.sleep_windows) + len(config.scheduling.breaks) + len(config.scheduling.meetings)}  "
            f"[subtle]·[/subtle]  [muted]Startup:[/muted] {len(config.startup.commands)}"
        )
        return 0
    except Exception as e:
        print_error(f"Configuration is invalid: {e}")
        return 1


def config_add_project_command(args: list[str]) -> int:
    """Add a project to config.toml. Usage: config add-project <name> [--category <directory|non_directory|no_project>] [--doc <id>] [--tab <root_tab_id>] [--project-tab <name>] [--file <path>] [--create-doc | --create-tab]"""
    if not args or args[0].startswith("-"):
        print_error(
            "Usage: config add-project <name> [--category <directory|non_directory|no_project>] "
            "[--doc <id>] [--tab <root_tab_id>] [--project-tab <name>] [--file <path>] [--create-doc | --create-tab]"
        )
        return 1

    name = args[0].strip()
    doc_id = None
    tab_id = None
    project_tab = None
    file_path = None
    category_raw = None
    create_doc = False
    create_tab = False
    i = 1
    while i < len(args):
        flag = args[i]
        if flag == "--create-doc":
            create_doc = True
            i += 1
        elif flag == "--create-tab":
            create_tab = True
            i += 1
        elif flag in ("--doc", "--document-id", "--tab", "--project-tab", "--file", "--category", "--task-category") and i + 1 < len(args):
            val = args[i + 1]
            if flag in ("--doc", "--document-id"):
                doc_id = val
            elif flag == "--tab":
                tab_id = val
            elif flag == "--project-tab":
                project_tab = val
            elif flag == "--file":
                file_path = val
            elif flag in ("--category", "--task-category"):
                category_raw = val
            i += 2
        else:
            print_error(f"Unknown or incomplete flag: {flag}")
            return 1

    if create_doc and create_tab:
        print_error("Cannot specify both --create-doc and --create-tab.")
        return 1

    if (create_doc or create_tab) and file_path:
        print_error("Cannot combine --file with --create-doc or --create-tab.")
        return 1

    config_path = ChronixConfig.get_default_path()

    if create_doc or create_tab:
        from chronix.cli.commands import _context
        from chronix.core.project_creation import ProjectCreationError, create_project
        from chronix.core.taxonomy import validate_task_category

        try:
            explicit_category = validate_task_category(category_raw)
        except ValueError as e:
            print_error(str(e))
            return 1

        try:
            result = create_project(
                name,
                new_doc=create_doc,
                require_tab=create_tab,
                document_id=doc_id,
                config_path=config_path,
                google_client=_context.google_client if _context.google_client is not None else None,
                interactive_auth=True,
            )
        except ProjectCreationError as e:
            print_error(str(e))
            return 1

        if explicit_category is not None:
            for proj in result.config.projects:
                if proj.name == name:
                    proj.category = explicit_category
                    result.config.to_toml(config_path)
                    break

        _context.config = result.config
        if result.mode == "tab":
            print_success(
                f"Created tab '{result.tab_id}' in document '{result.document_id}' and added project '{name}' to {config_path}"
            )
        else:
            print_success(
                f"Created Google Doc '{result.document_id}' and added project '{name}' to {config_path}"
            )
        return 0

    if not config_path.exists():
        print_error(f"Configuration file not found: {config_path}")
        return 1

    try:
        from chronix.core.taxonomy import CATEGORY_NON_DIRECTORY, CATEGORY_NO_PROJECT, validate_task_category

        explicit_category = validate_task_category(category_raw)
        config = ChronixConfig.from_toml(config_path)
        if any(p.name == name for p in config.projects):
            print_error(f"Project '{name}' already exists in {config_path}")
            return 1

        effective_category = explicit_category or config.get_taxonomy().classify(name)
        auto_provisioned_fallback = False
        if file_path:
            source = LocalFileSourceConfig(file_path=file_path)
        elif not doc_id and effective_category == CATEGORY_NO_PROJECT:
            canonical_no_proj = config.no_project_file_path().resolve()
            for existing in config.projects:
                for existing_source in existing.sources:
                    if existing_source.type == "local_files":
                        try:
                            existing_resolved = Path(existing_source.file_path).expanduser().resolve()
                        except OSError:
                            existing_resolved = Path(existing_source.file_path)
                        if existing_resolved == canonical_no_proj:
                            print_error(
                                f"Canonical no_project file '{canonical_no_proj}' is already owned by project '{existing.name}'."
                            )
                            return 1
            source = LocalFileSourceConfig(file_path=str(canonical_no_proj))
            auto_provisioned_fallback = True
        elif not doc_id and not config.google_docs.default_project_document_id and effective_category == CATEGORY_NON_DIRECTORY:
            canonical_non_dir = config.non_dir_file_path(name).resolve()
            taxonomy = config.get_taxonomy()
            target_canon = taxonomy.canonicalize_project(name).lower()
            for existing in config.projects:
                if taxonomy.canonicalize_project(existing.name).lower() == target_canon:
                    print_error(
                        f"Project '{name}' aliases existing configured project '{existing.name}'."
                    )
                    return 1
                for existing_source in existing.sources:
                    if existing_source.type == "local_files":
                        try:
                            existing_resolved = Path(existing_source.file_path).expanduser().resolve()
                        except OSError:
                            existing_resolved = Path(existing_source.file_path)
                        if existing_resolved == canonical_non_dir:
                            print_error(
                                f"Fallback file '{canonical_non_dir}' is already owned by project '{existing.name}'."
                            )
                            return 1
            source = LocalFileSourceConfig(file_path=str(canonical_non_dir))
            auto_provisioned_fallback = True
        else:
            effective_doc = doc_id or config.google_docs.default_project_document_id
            if not effective_doc:
                print_error(
                    "No --doc provided and google_docs.default_project_document_id is not set in config.toml."
                )
                return 1
            effective_project_tab = project_tab or (name if (tab_id or not doc_id) else None)
            source = GoogleDocsSourceConfig(
                document_id=effective_doc,
                root_tab_id=tab_id,
                project_tab=effective_project_tab,
            )

        config.projects.append(ProjectConfig(name=name, category=explicit_category, sources=[source]))
        if auto_provisioned_fallback and isinstance(source, LocalFileSourceConfig):
            from chronix.config.settings import SourceRef

            config.ensure_source_file(
                SourceRef(
                    type="local_files",
                    source_id=source.file_path,
                    project_name=name,
                    priority=1,
                    task_category=effective_category,
                )
            )
        config.to_toml(config_path)
        print_success(f"Added project '{name}' ({effective_category}) to {config_path}")
        return 0
    except Exception as e:
        print_error(f"Failed to add project '{name}': {e}")
        return 1


def config_command(args: list[str]) -> int:
    """Configuration management command dispatcher. Usage: config <init|show|path|validate|reload|add-project>"""
    subcommands = {
        "init": config_init_command,
        "show": config_show_command,
        "path": config_path_command,
        "validate": config_validate_command,
        "reload": config_reload_command,
        "add-project": config_add_project_command,
    }

    if not args:
        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_column("Sub", style="primary")
        table.add_column("Desc", style="muted")
        table.add_row("init [--force]", "Initialize default ~/.config/chronix/config.toml")
        table.add_row("show", "Display current configuration")
        table.add_row("path", "Print configuration file path")
        table.add_row("validate", "Validate configuration syntax and schema")
        table.add_row("reload", "Reload config.toml into the live session")
        table.add_row("add-project <name>", "Register a new project in config.toml (uses default_project_document_id if --doc omitted)")
        console.print(Panel(table, title="[ink.bold]config <subcommand>[/ink.bold]", title_align="left", border_style="#4c515d", box=box.ROUNDED))
        return 1

    subcommand = args[0]
    subargs = args[1:]
    if subcommand not in subcommands:
        print_error(f"Unknown config subcommand: '{subcommand}'")
        console.print("[muted]Valid subcommands: init, show, path, validate, reload, add-project[/muted]")
        return 1

    return subcommands[subcommand](subargs)
