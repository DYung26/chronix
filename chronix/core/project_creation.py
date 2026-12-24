"""Full Chronix project creation: Google Doc / tab provisioning + config.toml persistence."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from chronix.config.settings import (
    ChronixConfig,
    GoogleDocsSourceConfig,
    ProjectConfig,
)
from chronix.core.todo import EXCLUDED_TAB_TITLES
from chronix.integrations.google_docs.client import GoogleDocsClient


class ProjectCreationError(Exception):
    """Structured error raised during project creation."""

    def __init__(self, message: str, *, error_code: str = "command_error") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class CreatedProjectResult:
    """Outcome of creating a Chronix project and persisting it to config.toml."""

    name: str
    mode: Literal["tab", "new_doc"]
    document_id: str
    tab_id: Optional[str]
    project_tab: Optional[str]
    priority: Optional[int]
    config_path: Path
    config: ChronixConfig
    project_config: ProjectConfig

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "mode": self.mode,
            "source": "google_docs",
            "document_id": self.document_id,
            "tab_id": self.tab_id,
            "project_tab": self.project_tab,
            "priority": self.priority,
            "config_path": str(self.config_path),
        }


def _is_auth_error_message(msg: str) -> bool:
    lower = msg.lower()
    return (
        "interactive authorization" in lower
        or "re-authenticate" in lower
        or "invalid_grant" in lower
        or "no google credentials found" in lower
        or "oauth credentials not found" in lower
        or "service account credentials not found" in lower
        or "authentication" in lower
    )


def create_project(
    name: str,
    *,
    new_doc: bool = False,
    require_tab: bool = False,
    document_id: Optional[str] = None,
    priority: Optional[int] = None,
    config_path: Optional[Path] = None,
    google_client: Optional[GoogleDocsClient] = None,
    interactive_auth: bool = True,
    initialize_tasks_section: bool = True,
) -> CreatedProjectResult:
    """Provision a Google Docs tab or document for a new project and persist it in config.toml.

    Resolution rules:
    - If ``new_doc`` is True, creates a brand-new Google Document (cannot be combined with ``document_id`` or ``require_tab``).
    - Otherwise, uses ``document_id`` if provided, falling back to ``google_docs.default_project_document_id``.
    - If a target document ID is available, creates a new tab in that document via ``addDocumentTab``.
    - If no target document ID is available:
      - Raises a validation error when ``require_tab`` is True.
      - Otherwise creates a brand-new Google Document via ``documents.create``.
    """
    clean_name = (name or "").strip()
    if not clean_name:
        raise ProjectCreationError("Project name is required.", error_code="validation_error")

    clean_doc_id = (document_id or "").strip() or None
    if new_doc and clean_doc_id:
        raise ProjectCreationError(
            "Cannot specify both --new-doc and a document_id.",
            error_code="validation_error",
        )
    if new_doc and require_tab:
        raise ProjectCreationError(
            "Cannot request both a new document and a tab in an existing document.",
            error_code="validation_error",
        )

    if priority is not None:
        if isinstance(priority, bool) or not isinstance(priority, int) or priority < 1:
            raise ProjectCreationError(
                "Project priority must be a positive integer.",
                error_code="validation_error",
            )

    effective_config_path = config_path or ChronixConfig.get_default_path()
    try:
        config = (
            ChronixConfig.from_toml(effective_config_path)
            if effective_config_path.exists()
            else ChronixConfig()
        )
    except Exception as exc:
        raise ProjectCreationError(
            f"Failed to load configuration from {effective_config_path}: {exc}",
            error_code="validation_error",
        ) from exc

    if any(p.name == clean_name for p in config.projects):
        raise ProjectCreationError(
            f"Project '{clean_name}' already exists in {effective_config_path}.",
            error_code="already_exists",
        )

    if new_doc:
        mode: Literal["tab", "new_doc"] = "new_doc"
        target_doc_id: Optional[str] = None
    else:
        default_doc = (config.google_docs.default_project_document_id or "").strip() or None
        target_doc_id = clean_doc_id or default_doc
        if target_doc_id:
            mode = "tab"
        elif require_tab:
            raise ProjectCreationError(
                "No document_id provided and google_docs.default_project_document_id is not set in config.toml.",
                error_code="validation_error",
            )
        else:
            mode = "new_doc"

    if mode == "tab" and clean_name.lower() in EXCLUDED_TAB_TITLES:
        reserved = ", ".join(sorted(EXCLUDED_TAB_TITLES))
        raise ProjectCreationError(
            f"Project name '{clean_name}' is reserved for excluded Google Docs tabs ({reserved}). "
            "Choose a different name or create a standalone document with --new-doc.",
            error_code="validation_error",
        )

    try:
        client = google_client if google_client is not None else GoogleDocsClient()
        if not client.authenticate(interactive=interactive_auth):
            raise ProjectCreationError(
                "Google authentication failed. Check credentials or re-authenticate.",
                error_code="auth_error",
            )
    except ProjectCreationError:
        raise
    except Exception as exc:
        msg = str(exc)
        code = "auth_error" if _is_auth_error_message(msg) else "google_docs_error"
        raise ProjectCreationError(msg, error_code=code) from exc

    try:
        if mode == "tab":
            assert target_doc_id is not None
            created = client.create_tab(
                target_doc_id,
                clean_name,
                initialize_tasks_section=initialize_tasks_section,
            )
            created_doc_id = created["document_id"]
            created_tab_id: Optional[str] = created["tab_id"]
            project_tab: Optional[str] = clean_name
            source = GoogleDocsSourceConfig(
                document_id=created_doc_id,
                root_tab_id=created_tab_id,
                project_tab=project_tab,
            )
        else:
            created = client.create_document(
                clean_name,
                initialize_tasks_section=initialize_tasks_section,
            )
            created_doc_id = created["document_id"]
            created_tab_id = None
            project_tab = None
            source = GoogleDocsSourceConfig(document_id=created_doc_id)
    except ProjectCreationError:
        raise
    except Exception as exc:
        msg = str(exc)
        code = "auth_error" if _is_auth_error_message(msg) else "google_docs_error"
        raise ProjectCreationError(
            f"Google Docs API error while creating project '{clean_name}': {msg}",
            error_code=code,
        ) from exc

    project_config = ProjectConfig(
        name=clean_name,
        priority=priority,
        sources=[source],
    )
    config.projects.append(project_config)
    try:
        config.to_toml(effective_config_path)
    except Exception as exc:
        raise ProjectCreationError(
            f"Created Google Docs resource ({created_doc_id}) but failed to save {effective_config_path}: {exc}",
            error_code="config_write_error",
        ) from exc

    return CreatedProjectResult(
        name=clean_name,
        mode=mode,
        document_id=created_doc_id,
        tab_id=created_tab_id,
        project_tab=project_tab,
        priority=priority,
        config_path=effective_config_path,
        config=config,
        project_config=project_config,
    )
