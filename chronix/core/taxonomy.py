"""Explicit 3-category project/task taxonomy backed by mes-projets/registry.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any, Literal, Optional

TaskCategory = Literal["directory", "non_directory", "no_project"]

CATEGORY_DIRECTORY: TaskCategory = "directory"
CATEGORY_NON_DIRECTORY: TaskCategory = "non_directory"
CATEGORY_NO_PROJECT: TaskCategory = "no_project"

VALID_TASK_CATEGORIES: tuple[TaskCategory, ...] = (
    CATEGORY_DIRECTORY,
    CATEGORY_NON_DIRECTORY,
    CATEGORY_NO_PROJECT,
)

DEFAULT_NO_PROJECT_SENTINEL = "no_project"
DEFAULT_NO_PROJECT_ALIASES: tuple[str, ...] = ("_no_project", "none", "")

REGISTRY_PATH_ENV_VAR = "CHRONIX_PROJECT_REGISTRY"
NON_DIR_DIR_ENV_VAR = "CHRONIX_NON_DIR_DIR"
NO_PROJECT_FILE_ENV_VAR = "CHRONIX_NO_PROJECT_FILE"

DEFAULT_REGISTRY_PATH = Path.home() / "Projects" / "mes-projets" / "registry.yaml"
DEFAULT_NON_DIR_DATA_DIR = Path.home() / ".local" / "share" / "chronix" / "non_dir"
DEFAULT_NO_PROJECT_FILE = Path.home() / ".local" / "share" / "chronix" / "no_project.md"

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclass(frozen=True)
class TaskCategorySpec:
    """Metadata describing one of the three canonical task categories."""

    name: TaskCategory
    description: str
    requires_workspace: bool
    requires_git: bool | str
    aisp_storage: str = ""


@dataclass(frozen=True)
class NonDirProjectSpec:
    """Registry specification for a non-directory project."""

    name: str
    label: str
    category: TaskCategory = CATEGORY_NON_DIRECTORY
    description: str = ""
    google_docs_tab: Optional[str] = None
    root_tab_id: Optional[str] = None


@dataclass(frozen=True)
class NoProjectSpec:
    """Registry specification for tasks not attached to any project."""

    category: TaskCategory = CATEGORY_NO_PROJECT
    sentinel: str = DEFAULT_NO_PROJECT_SENTINEL
    aliases: tuple[str, ...] = DEFAULT_NO_PROJECT_ALIASES
    chronix_source: str = "local_file"
    aisp_storage: str = ""


_DEFAULT_TASK_CATEGORIES: dict[TaskCategory, TaskCategorySpec] = {
    CATEGORY_DIRECTORY: TaskCategorySpec(
        name=CATEGORY_DIRECTORY,
        description="Coding projects with local directory and/or git repositories",
        requires_workspace=True,
        requires_git="optional",
        aisp_storage="$AISP_PROJECTS_ROOT/<project>/.aisp/sessions/<task>/<session-id>/",
    ),
    CATEGORY_NON_DIRECTORY: TaskCategorySpec(
        name=CATEGORY_NON_DIRECTORY,
        description="Projects tracked in registry/Google Docs tabs without a code repository or project directory",
        requires_workspace=False,
        requires_git=False,
        aisp_storage="$AISP_PROJECTS_ROOT/mes-projets/.aisp/non-dir/<project>/sessions/<task>/<session-id>/",
    ),
    CATEGORY_NO_PROJECT: TaskCategorySpec(
        name=CATEGORY_NO_PROJECT,
        description="Tasks/sessions not attached to any project at all",
        requires_workspace=False,
        requires_git=False,
        aisp_storage="$AISP_PROJECTS_ROOT/mes-projets/.aisp/no-project/sessions/<task>/<session-id>/",
    ),
}

_DEFAULT_NON_DIR_PROJECTS: dict[str, NonDirProjectSpec] = {
    "os": NonDirProjectSpec(
        name="os",
        label="OS",
        description="Operating system, desktop, and host administration tasks without a dedicated repository",
    ),
    "workflow": NonDirProjectSpec(
        name="workflow",
        label="Workflow",
        google_docs_tab="workflow",
        root_tab_id="t.1oiv8myvqpiy",
        description="Cross-tool workflow, productivity, and operational practices",
    ),
    "mte": NonDirProjectSpec(
        name="mte",
        label="MTE",
        description="MTE tasks and sessions not tied to a code repository",
    ),
    "agentic-ai": NonDirProjectSpec(
        name="agentic-ai",
        label="Agentic AI",
        google_docs_tab="agentic ai",
        root_tab_id="t.g2nq8oriz6s9",
        description="General agentic AI research and initiatives not tied to a single code repository",
    ),
}

_DEFAULT_NO_PROJECT = NoProjectSpec(
    category=CATEGORY_NO_PROJECT,
    sentinel=DEFAULT_NO_PROJECT_SENTINEL,
    aliases=DEFAULT_NO_PROJECT_ALIASES,
    chronix_source="local_file",
    aisp_storage="$AISP_PROJECTS_ROOT/mes-projets/.aisp/no-project/sessions/<task>/<session-id>/",
)


def validate_task_category(value: Optional[str]) -> Optional[TaskCategory]:
    """Validate and normalize an optional task category value."""
    if value is None:
        return None
    normalized = value.strip().lower()
    if not normalized:
        return None
    if normalized not in VALID_TASK_CATEGORIES:
        raise ValueError(
            f"Invalid task_category '{value}'. Valid categories: {', '.join(VALID_TASK_CATEGORIES)}."
        )
    return normalized  # type: ignore[return-value]


def resolve_registry_path(registry_path: Optional[str | Path] = None) -> Path:
    """Resolve the path to mes-projets/registry.yaml."""
    if registry_path is not None:
        return Path(registry_path).expanduser()
    env_override = os.environ.get(REGISTRY_PATH_ENV_VAR, "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return DEFAULT_REGISTRY_PATH


def resolve_non_dir_base_dir(base_dir: Optional[str | Path] = None) -> Path:
    """Resolve the directory storing local-file fallbacks for non-directory projects."""
    if base_dir is not None:
        return Path(base_dir).expanduser().resolve()
    env_override = os.environ.get(NON_DIR_DIR_ENV_VAR, "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    return DEFAULT_NON_DIR_DATA_DIR.expanduser().resolve()


def resolve_no_project_file(override: Optional[str | Path] = None) -> Path:
    """Resolve the canonical local markdown file path for no_project tasks."""
    if override is not None:
        return Path(override).expanduser().resolve()
    env_override = os.environ.get(NO_PROJECT_FILE_ENV_VAR, "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    return DEFAULT_NO_PROJECT_FILE.expanduser().resolve()


def _safe_filename_slug(name: str) -> str:
    slug = _SAFE_SLUG_RE.sub("-", name.strip()).strip("-.")
    return slug or "unnamed"


def ensure_local_task_file(path: Path, title: str) -> Path:
    """Ensure a local markdown task file exists with a valid Chronix TASKS header."""
    from chronix.core.todo import TaskParser

    resolved = path.expanduser().resolve()
    if resolved.is_file() and resolved.stat().st_size > 0:
        return resolved
    resolved.parent.mkdir(parents=True, exist_ok=True)
    lock_path = resolved.parent / f".{resolved.name}.init.lock"
    try:
        import fcntl
    except ImportError:
        fcntl = None  # type: ignore[assignment]
    with open(lock_path, "a+", encoding="utf-8") as lock_file:
        if fcntl is not None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            if resolved.is_file() and resolved.stat().st_size > 0:
                return resolved
            resolved.write_text(
                f"# {title}\n\n## Tasks\n- [ ] {TaskParser.TASK_IDENTIFIER}\n",
                encoding="utf-8",
            )
        finally:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    return resolved


@dataclass(frozen=True)
class ProjectTaxonomy:
    """Loaded project/task taxonomy from registry.yaml with clean built-in fallbacks."""

    registry_path: Path
    loaded_from_file: bool
    task_categories: dict[TaskCategory, TaskCategorySpec]
    non_dir_projects: dict[str, NonDirProjectSpec]
    no_project: NoProjectSpec
    projects: dict[str, dict[str, Any]] = field(default_factory=dict)
    project_workspaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    shared_google_doc_id: Optional[str] = None
    aisp_storage: dict[str, Any] = field(default_factory=dict)

    def _no_project_tokens(self) -> set[str]:
        tokens = {self.no_project.sentinel.strip().lower()}
        for alias in self.no_project.aliases:
            tokens.add(alias.strip().lower())
        return tokens

    def is_no_project(self, project: Optional[str]) -> bool:
        """Return True if ``project`` is omitted or matches the no_project sentinel/aliases."""
        if project is None or not project.strip():
            return True
        return project.strip().lower() in self._no_project_tokens()

    def find_non_dir_project(self, project: Optional[str]) -> Optional[NonDirProjectSpec]:
        """Look up a non-directory project by canonical name, label, or Google Docs tab."""
        if project is None:
            return None
        needle = project.strip().lower()
        if not needle:
            return None
        for key, spec in self.non_dir_projects.items():
            if needle == key.lower() or needle == spec.label.lower():
                return spec
            if spec.google_docs_tab and needle == spec.google_docs_tab.strip().lower():
                return spec
        return None

    def find_directory_project_name(self, project: Optional[str]) -> Optional[str]:
        """Return the canonical directory project name if present in projects or project_workspaces."""
        if project is None:
            return None
        needle = project.strip().lower()
        if not needle:
            return None
        for mapping in (self.projects, self.project_workspaces):
            for name in mapping:
                if name.lower() == needle:
                    return name
        return None

    def is_directory_project(self, project: Optional[str]) -> bool:
        """Return True if ``project`` is declared under projects or project_workspaces."""
        return self.find_directory_project_name(project) is not None

    def canonicalize_project(self, project: Optional[str]) -> str:
        """Normalize a project token to its canonical sentinel or registry name."""
        if self.is_no_project(project):
            return self.no_project.sentinel
        assert project is not None
        non_dir = self.find_non_dir_project(project)
        if non_dir is not None:
            return non_dir.name
        dir_name = self.find_directory_project_name(project)
        if dir_name is not None:
            return dir_name
        return project.strip()

    def classify(
        self,
        project: Optional[str],
        *,
        explicit_category: Optional[str] = None,
    ) -> TaskCategory:
        """Classify a project/task reference as directory, non_directory, or no_project."""
        validated = validate_task_category(explicit_category)
        if validated is not None:
            return validated
        if self.is_no_project(project):
            return CATEGORY_NO_PROJECT
        if self.find_non_dir_project(project) is not None:
            return CATEGORY_NON_DIRECTORY
        if self.is_directory_project(project):
            return CATEGORY_DIRECTORY
        return CATEGORY_DIRECTORY

    def non_dir_local_file_path(
        self,
        project: str,
        *,
        base_dir: Optional[str | Path] = None,
    ) -> Path:
        """Return a collision-free local markdown fallback path for a non-directory project."""
        import hashlib

        spec = self.find_non_dir_project(project)
        canonical = spec.name if spec is not None else project.strip()
        slug = _safe_filename_slug(canonical)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
        return resolve_non_dir_base_dir(base_dir) / f"{slug}-{digest}.md"

    def no_project_local_file_path(self, *, override: Optional[str | Path] = None) -> Path:
        """Return the canonical local markdown file path for no_project tasks."""
        return resolve_no_project_file(override)


def _parse_yaml_file(path: Path) -> Optional[dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return loaded if isinstance(loaded, dict) else None


def _parse_task_categories(raw: Any) -> dict[TaskCategory, TaskCategorySpec]:
    categories = dict(_DEFAULT_TASK_CATEGORIES)
    if not isinstance(raw, dict):
        return categories
    for key, entry in raw.items():
        if key not in VALID_TASK_CATEGORIES or not isinstance(entry, dict):
            continue
        cat_key: TaskCategory = key  # type: ignore[assignment]
        default = _DEFAULT_TASK_CATEGORIES[cat_key]
        categories[cat_key] = TaskCategorySpec(
            name=cat_key,
            description=str(entry.get("description") or default.description),
            requires_workspace=bool(entry.get("requires_workspace", default.requires_workspace)),
            requires_git=entry.get("requires_git", default.requires_git),
            aisp_storage=str(entry.get("aisp_storage") or default.aisp_storage),
        )
    return categories


def _parse_non_dir_projects(raw: Any) -> dict[str, NonDirProjectSpec]:
    if not isinstance(raw, dict):
        return dict(_DEFAULT_NON_DIR_PROJECTS)
    parsed: dict[str, NonDirProjectSpec] = {}
    for key, entry in raw.items():
        name = str(key).strip()
        if not name:
            continue
        if isinstance(entry, dict):
            parsed[name] = NonDirProjectSpec(
                name=name,
                label=str(entry.get("label") or name),
                category=CATEGORY_NON_DIRECTORY,
                description=str(entry.get("description") or ""),
                google_docs_tab=str(entry["google_docs_tab"]).strip()
                if entry.get("google_docs_tab")
                else None,
                root_tab_id=str(entry["root_tab_id"]).strip()
                if entry.get("root_tab_id")
                else None,
            )
        else:
            parsed[name] = NonDirProjectSpec(name=name, label=name)
    return parsed


def _parse_no_project(raw: Any) -> NoProjectSpec:
    if not isinstance(raw, dict):
        return _DEFAULT_NO_PROJECT
    sentinel = str(raw.get("sentinel") or DEFAULT_NO_PROJECT_SENTINEL).strip() or DEFAULT_NO_PROJECT_SENTINEL
    raw_aliases = raw.get("aliases")
    if isinstance(raw_aliases, list):
        aliases = tuple(str(a) for a in raw_aliases)
    else:
        aliases = DEFAULT_NO_PROJECT_ALIASES
    return NoProjectSpec(
        category=CATEGORY_NO_PROJECT,
        sentinel=sentinel,
        aliases=aliases,
        chronix_source=str(raw.get("chronix_source") or "local_file"),
        aisp_storage=str(raw.get("aisp_storage") or _DEFAULT_NO_PROJECT.aisp_storage),
    )


_TAXONOMY_CACHE: dict[tuple[str, int, int], ProjectTaxonomy] = {}


def load_taxonomy(registry_path: Optional[str | Path] = None) -> ProjectTaxonomy:
    """Load taxonomy metadata from registry.yaml, falling back cleanly when absent."""
    path = resolve_registry_path(registry_path)
    try:
        st = path.stat()
        cache_key: Optional[tuple[str, int, int]] = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        cache_key = None

    if cache_key is not None and cache_key in _TAXONOMY_CACHE:
        return _TAXONOMY_CACHE[cache_key]

    data = _parse_yaml_file(path)
    if data is None:
        return ProjectTaxonomy(
            registry_path=path,
            loaded_from_file=False,
            task_categories=dict(_DEFAULT_TASK_CATEGORIES),
            non_dir_projects=dict(_DEFAULT_NON_DIR_PROJECTS),
            no_project=_DEFAULT_NO_PROJECT,
        )

    raw_projects = data.get("projects")
    projects = {
        str(k): v if isinstance(v, dict) else {}
        for k, v in raw_projects.items()
    } if isinstance(raw_projects, dict) else {}

    raw_workspaces = data.get("project_workspaces")
    workspaces = {
        str(k): v if isinstance(v, dict) else {}
        for k, v in raw_workspaces.items()
    } if isinstance(raw_workspaces, dict) else {}

    google_docs = data.get("google_docs")
    shared_doc_id = (
        str(google_docs["document_id"]).strip()
        if isinstance(google_docs, dict) and google_docs.get("document_id")
        else None
    )

    raw_aisp = data.get("aisp_storage")
    aisp_storage = dict(raw_aisp) if isinstance(raw_aisp, dict) else {}

    taxonomy = ProjectTaxonomy(
        registry_path=path,
        loaded_from_file=True,
        task_categories=_parse_task_categories(data.get("task_categories")),
        non_dir_projects=_parse_non_dir_projects(data.get("non_dir_projects")),
        no_project=_parse_no_project(data.get("no_project")),
        projects=projects,
        project_workspaces=workspaces,
        shared_google_doc_id=shared_doc_id,
        aisp_storage=aisp_storage,
    )
    if cache_key is not None:
        _TAXONOMY_CACHE[cache_key] = taxonomy
    return taxonomy


def classify_project(
    project: Optional[str],
    *,
    explicit_category: Optional[str] = None,
    registry_path: Optional[str | Path] = None,
) -> TaskCategory:
    """Classify any project/task reference as directory, non_directory, or no_project."""
    return load_taxonomy(registry_path).classify(project, explicit_category=explicit_category)


def is_no_project_token(
    project: Optional[str],
    *,
    registry_path: Optional[str | Path] = None,
) -> bool:
    """Return True if the token represents an unattached no_project task."""
    return load_taxonomy(registry_path).is_no_project(project)
