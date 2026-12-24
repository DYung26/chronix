"""Google Docs API client."""

from typing import Any, Optional

from chronix.core.todo import TaskParser
from chronix.integrations.base import TaskSourceIntegration
from chronix.integrations.google_docs.auth import get_default_auth_strategy, AuthStrategy

_BULLET_PRESET_CHECKBOX = "BULLET_CHECKBOX"


class GoogleDocsClient(TaskSourceIntegration):
    """Client for fetching, reading, and creating Google Docs documents and tabs."""

    def __init__(self, auth_strategy: Optional[AuthStrategy] = None):
        self.auth_strategy = auth_strategy or get_default_auth_strategy()
        self._service = None
        self._interactive_auth = True

    @property
    def service(self) -> Any:
        """Lazily initialize and return the Google Docs API service."""
        if self._service is None:
            self._service = self.auth_strategy.get_service(interactive=self._interactive_auth)
        return self._service

    def authenticate(self, interactive: bool = True) -> bool:
        """Authenticate and cache the Google Docs service.

        ``interactive=False`` is used by MCP so expired/unusable credentials
        produce a normal authentication error instead of attempting browser OAuth.
        """
        self._interactive_auth = interactive
        self._service = self.auth_strategy.get_service(interactive=interactive)
        return True

    def validate_connection(self) -> bool:
        """Validate connection to Google Docs API."""
        return self.authenticate()

    def fetch_document(self, document_id: str) -> dict[str, Any]:
        """Fetch a single document by ID."""
        return self.service.documents().get(
            documentId=document_id,
            includeTabsContent=True
        ).execute()

    def fetch_document_metadata(self, document_id: str) -> dict[str, Any]:
        """Fetch document metadata (title, creation date, etc)."""
        doc = self.fetch_document(document_id)
        return {
            "document_id": doc.get("documentId"),
            "title": doc.get("title"),
            "revision_id": doc.get("revisionId"),
        }

    def _initialize_tasks_section(
        self,
        document_id: str,
        *,
        tab_id: Optional[str] = None,
    ) -> None:
        """Seed a newly created document or tab with a TASKS checkbox header and placeholder."""
        header_text = f"{TaskParser.TASK_IDENTIFIER}\n"
        insert_location: dict[str, Any] = {"index": 1}
        bullet_range: dict[str, Any] = {
            "startIndex": 1,
            "endIndex": 1 + len(header_text) + 1,
        }
        if tab_id is not None:
            insert_location["tabId"] = tab_id
            bullet_range["tabId"] = tab_id

        requests = [
            {"insertText": {"location": insert_location, "text": header_text}},
            {
                "createParagraphBullets": {
                    "range": bullet_range,
                    "bulletPreset": _BULLET_PRESET_CHECKBOX,
                }
            },
        ]
        self.service.documents().batchUpdate(
            documentId=document_id,
            body={"requests": requests},
        ).execute()

    def create_document(
        self,
        title: str,
        *,
        initialize_tasks_section: bool = True,
    ) -> dict[str, Any]:
        """Create a brand-new Google Document and optionally seed its TASKS section."""
        doc = self.service.documents().create(body={"title": title}).execute()
        document_id = doc.get("documentId")
        if not document_id:
            raise RuntimeError("Google Docs API did not return a documentId for the created document.")

        first_tab_id: Optional[str] = None
        tabs = doc.get("tabs") or []
        if tabs:
            first_tab_id = tabs[0].get("tabProperties", {}).get("tabId") or None

        if initialize_tasks_section:
            self._initialize_tasks_section(document_id, tab_id=first_tab_id)

        return {
            "document_id": document_id,
            "title": doc.get("title") or title,
        }

    def create_tab(
        self,
        document_id: str,
        title: str,
        *,
        initialize_tasks_section: bool = True,
    ) -> dict[str, Any]:
        """Add a new tab to an existing Google Document and optionally seed its TASKS section."""
        response = self.service.documents().batchUpdate(
            documentId=document_id,
            body={
                "requests": [
                    {
                        "addDocumentTab": {
                            "tabProperties": {
                                "title": title,
                            }
                        }
                    }
                ]
            },
        ).execute()

        tab_props: dict[str, Any] = {}
        for reply in response.get("replies") or []:
            add_reply = reply.get("addDocumentTab")
            if isinstance(add_reply, dict) and isinstance(add_reply.get("tabProperties"), dict):
                tab_props = add_reply["tabProperties"]
                break

        tab_id = tab_props.get("tabId")
        if not tab_id:
            raise RuntimeError(
                f"Google Docs API did not return a tabId when adding tab '{title}' to document '{document_id}'."
            )

        if initialize_tasks_section:
            self._initialize_tasks_section(document_id, tab_id=tab_id)

        return {
            "document_id": document_id,
            "tab_id": tab_id,
            "title": tab_props.get("title") or title,
        }

    def fetch_tasks(self) -> list[Any]:
        """Fetch tasks from Google Docs (placeholder for TaskSourceIntegration)."""
        raise NotImplementedError(
            "Use fetch_document() to retrieve raw content. "
            "Task extraction is handled by a separate parser."
        )

