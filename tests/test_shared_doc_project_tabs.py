"""Unit tests for shared Google Docs project-tab scoping and sync fetch caching."""

from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from chronix.cli import commands
from chronix.config import ChronixConfig, GoogleDocsSourceConfig, ProjectConfig
from chronix.core.todo import TaskParser, TodoDeriver
from chronix.core.writer import NewTask, TaskNotFoundError, TaskUpdate
from chronix.integrations.google_docs.parser import GoogleDocsParser
from chronix.integrations.google_docs.tabs import RootTabNotFoundError
from chronix.integrations.google_docs.writer import GoogleDocsTaskWriter
from chronix.mcp import tools_read


# ---------------------------------------------------------------------------
# Helpers for building realistic Google Docs API responses
# ---------------------------------------------------------------------------

def _make_paragraph(
    text: str,
    start_index: int,
    *,
    list_id: str | None = None,
    nesting_level: int = 0,
    strikethrough: bool = False,
) -> tuple[dict, int]:
    """Build a Google Docs paragraph structural element and return (element, next_index)."""
    content = text + "\n"
    end_index = start_index + len(content)
    text_style = {"strikethrough": True} if strikethrough else {}
    paragraph: dict = {
        "elements": [
            {
                "startIndex": start_index,
                "endIndex": end_index,
                "textRun": {
                    "content": content,
                    "textStyle": text_style,
                },
            }
        ],
        "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
    }
    if list_id is not None:
        paragraph["bullet"] = {
            "listId": list_id,
            "nestingLevel": nesting_level,
        }
    return {
        "startIndex": start_index,
        "endIndex": end_index,
        "paragraph": paragraph,
    }, end_index


def _make_tab(
    tab_id: str,
    title: str,
    *,
    index: int = 0,
    list_id: str | None = None,
    task_lines: list[str] | None = None,
    include_placeholder: bool = True,
    child_tabs: list[dict] | None = None,
) -> dict:
    """Build a Google Docs tab dict with optional TASKS section and nested childTabs."""
    elements: list[dict] = []
    cursor = 1
    if list_id is not None:
        el, cursor = _make_paragraph(TaskParser.TASK_IDENTIFIER, cursor, list_id=list_id)
        elements.append(el)
        if include_placeholder:
            el, cursor = _make_paragraph("", cursor, list_id=list_id)
            elements.append(el)
        for line in task_lines or []:
            el, cursor = _make_paragraph(line, cursor, list_id=list_id)
            elements.append(el)
    else:
        el, cursor = _make_paragraph(f"Notes for {title}", cursor)
        elements.append(el)

    tab: dict = {
        "tabProperties": {
            "tabId": tab_id,
            "title": title,
            "index": index,
        },
        "documentTab": {
            "body": {
                "content": elements,
            }
        },
    }
    if child_tabs:
        tab["childTabs"] = child_tabs
    return tab


def _make_shared_doc() -> dict:
    """Build a shared Google Doc with two project subtrees and nested childTabs."""
    alpha_deep = _make_tab(
        "t.alpha.deep",
        "Deep Subtab",
        index=0,
        list_id="list-alpha-deep",
        task_lines=["Alpha deep task ::: id=alpdeep1; estimate=30m"],
    )
    alpha_sprint = _make_tab(
        "t.alpha.s1",
        "Sprint 1",
        index=0,
        list_id="list-alpha-s1",
        task_lines=[
            "Alpha sprint task ::: id=alpspr01; estimate=1h",
            "Shared title task ::: estimate=45m",
        ],
        child_tabs=[alpha_deep],
    )
    alpha_root = _make_tab(
        "t.alpha",
        "Alpha",
        index=0,
        list_id="list-alpha",
        task_lines=["Alpha root task ::: id=alproot1; estimate=2h"],
        child_tabs=[alpha_sprint],
    )

    beta_sprint = _make_tab(
        "t.beta.s1",
        "Sprint 1",
        index=0,
        list_id="list-beta-s1",
        task_lines=[
            "Beta sprint task ::: id=betspr01; estimate=1h",
            "Shared title task ::: estimate=30m",
        ],
    )
    beta_root = _make_tab(
        "t.beta",
        "Beta",
        index=1,
        list_id="list-beta",
        task_lines=["Beta root task ::: id=betroot1; estimate=1h"],
        child_tabs=[beta_sprint],
    )

    return {
        "documentId": "shared-doc-1",
        "title": "All Projects",
        "tabs": [alpha_root, beta_root],
    }


def _make_legacy_tabless_doc() -> dict:
    """Build a legacy Google Doc with body content and no tabs array."""
    elements = []
    cursor = 1
    el, cursor = _make_paragraph(TaskParser.TASK_IDENTIFIER, cursor, list_id="list-legacy")
    elements.append(el)
    el, cursor = _make_paragraph("", cursor, list_id="list-legacy")
    elements.append(el)
    el, cursor = _make_paragraph("Legacy task ::: id=leg00001; estimate=1h", cursor, list_id="list-legacy")
    elements.append(el)
    return {
        "documentId": "legacy-doc-1",
        "title": "Legacy Project",
        "body": {"content": elements},
    }


def _mock_docs_service(doc: dict) -> Mock:
    """Create a mock Google Docs API service returning ``doc`` on get()."""
    service = Mock()
    service.documents.return_value.get.return_value.execute.return_value = doc
    service.documents.return_value.batchUpdate.return_value.execute.return_value = {}
    return service


# ---------------------------------------------------------------------------
# 1. Config & TOML serialization tests
# ---------------------------------------------------------------------------

def test_config_carries_tab_scope_and_roundtrips_toml(tmp_path: Path):
    config = ChronixConfig(
        projects=[
            ProjectConfig(
                name="alpha",
                priority=1,
                sources=[
                    GoogleDocsSourceConfig(
                        document_id="shared-doc-1",
                        root_tab_id="  t.alpha  ",
                    )
                ],
            ),
            ProjectConfig(
                name="beta",
                sources=[
                    GoogleDocsSourceConfig(
                        document_id="shared-doc-1",
                        project_tab="  Beta  ",
                    )
                ],
            ),
            ProjectConfig(
                name="legacy",
                sources=[
                    GoogleDocsSourceConfig(
                        document_id="legacy-doc-1",
                        root_tab_id="   ",
                    )
                ],
            ),
        ]
    )

    toml_path = tmp_path / "config.toml"
    config.to_toml(toml_path)
    loaded = ChronixConfig.from_toml(toml_path)

    sources = {s.project_name: s for s in loaded.all_sources()}
    assert sources["alpha"].root_tab_id == "t.alpha"
    assert sources["alpha"].project_tab is None
    assert sources["beta"].root_tab_id is None
    assert sources["beta"].project_tab == "Beta"
    assert sources["legacy"].root_tab_id is None
    assert sources["legacy"].project_tab is None

    resolved_beta = loaded.resolve_source("beta")
    assert resolved_beta is not None
    assert resolved_beta.source_id == "shared-doc-1"
    assert resolved_beta.project_tab == "Beta"


# ---------------------------------------------------------------------------
# 2. Parser tests (scoping, recursive childTabs, fail-closed, legacy)
# ---------------------------------------------------------------------------

def test_parser_scopes_by_root_tab_id_including_nested_child_tabs():
    doc = _make_shared_doc()
    parser = GoogleDocsParser()

    structure = parser.parse_document(doc, root_tab_id="t.alpha")
    assert [t.tab_id for t in structure.tabs] == ["t.alpha", "t.alpha.s1", "t.alpha.deep"]

    tasks = TodoDeriver().derive_todo_list(structure.to_dict())
    titles = [t.title for t in tasks]
    assert titles == ["Alpha root task", "Alpha sprint task", "Shared title task", "Alpha deep task"]
    assert all("Beta" not in title for title in titles)


def test_parser_scopes_by_project_tab_title_case_insensitive_and_by_tab_id():
    doc = _make_shared_doc()
    parser = GoogleDocsParser()

    by_title = parser.parse_document(doc, project_tab="  beta  ")
    assert [t.tab_id for t in by_title.tabs] == ["t.beta", "t.beta.s1"]

    by_id = parser.parse_document(doc, project_tab="t.beta")
    assert [t.tab_id for t in by_id.tabs] == ["t.beta", "t.beta.s1"]


def test_parser_can_scope_to_nested_child_tab_directly():
    doc = _make_shared_doc()
    parser = GoogleDocsParser()

    structure = parser.parse_document(doc, root_tab_id="t.alpha.s1")
    assert [t.tab_id for t in structure.tabs] == ["t.alpha.s1", "t.alpha.deep"]


def test_parser_fails_closed_when_configured_root_tab_missing():
    doc = _make_shared_doc()
    parser = GoogleDocsParser()

    with pytest.raises(RootTabNotFoundError, match="t.missing"):
        parser.parse_document(doc, root_tab_id="t.missing")

    with pytest.raises(RootTabNotFoundError, match="Nonexistent"):
        parser.parse_document(doc, project_tab="Nonexistent")


def test_parser_fails_closed_when_tab_scope_set_on_tabless_doc():
    doc = _make_legacy_tabless_doc()
    parser = GoogleDocsParser()

    with pytest.raises(RootTabNotFoundError, match="document has no tabs"):
        parser.parse_document(doc, root_tab_id="t.alpha")


def test_parser_unscoped_preserves_whole_document_and_legacy_behavior():
    parser = GoogleDocsParser()

    shared_structure = parser.parse_document(_make_shared_doc())
    assert [t.tab_id for t in shared_structure.tabs] == [
        "t.alpha",
        "t.alpha.s1",
        "t.alpha.deep",
        "t.beta",
        "t.beta.s1",
    ]

    legacy_structure = parser.parse_document(_make_legacy_tabless_doc())
    assert [t.tab_id for t in legacy_structure.tabs] == ["legacy"]
    tasks = TodoDeriver().derive_todo_list(legacy_structure.to_dict())
    assert [t.title for t in tasks] == ["Legacy task"]


# ---------------------------------------------------------------------------
# 3. Writer tests (create, update, delete, backfill scoped to subtree)
# ---------------------------------------------------------------------------

def test_writer_create_task_scoped_to_project_subtree():
    doc = _make_shared_doc()
    service = _mock_docs_service(doc)
    auth = Mock()
    auth.get_service.return_value = service

    writer = GoogleDocsTaskWriter(auth_strategy=auth, project_tab="Beta")
    writer.create_task("shared-doc-1", NewTask(title="New Beta task", duration=timedelta(hours=1), id="newbeta1"))

    body = service.documents.return_value.batchUpdate.call_args.kwargs["body"]
    insert_req = body["requests"][0]["insertText"]
    assert insert_req["location"]["tabId"] == "t.beta"
    assert "New Beta task" in insert_req["text"]


def test_writer_create_task_with_explicit_child_tab_resolves_within_project_only():
    doc = _make_shared_doc()
    service = _mock_docs_service(doc)
    auth = Mock()
    auth.get_service.return_value = service

    # Both Alpha and Beta have a child tab titled "Sprint 1".
    writer = GoogleDocsTaskWriter(auth_strategy=auth, root_tab_id="t.beta")
    writer.create_task(
        "shared-doc-1",
        NewTask(title="Beta sprint item", duration=timedelta(minutes=30), id="bspr0001", tab="Sprint 1"),
    )

    body = service.documents.return_value.batchUpdate.call_args.kwargs["body"]
    insert_req = body["requests"][0]["insertText"]
    assert insert_req["location"]["tabId"] == "t.beta.s1"

    # Trying to target Alpha's tab from Beta's writer must fail closed.
    service.documents.return_value.batchUpdate.reset_mock()
    with pytest.raises(ValueError, match="Tab 'Alpha' not found"):
        writer.create_task(
            "shared-doc-1",
            NewTask(title="Cross-project", duration=timedelta(minutes=30), id="xproj001", tab="Alpha"),
        )
    service.documents.return_value.batchUpdate.assert_not_called()


def test_writer_update_and_delete_are_scoped_to_project_subtree():
    doc = _make_shared_doc()
    service = _mock_docs_service(doc)
    auth = Mock()
    auth.get_service.return_value = service

    beta_writer = GoogleDocsTaskWriter(auth_strategy=auth, root_tab_id="t.beta")

    # Updating a task in Beta's nested child tab succeeds and targets t.beta.s1.
    beta_writer.update_task("shared-doc-1", "betspr01", TaskUpdate(completed=True))
    body = service.documents.return_value.batchUpdate.call_args.kwargs["body"]
    assert body["requests"][0]["updateTextStyle"]["range"]["tabId"] == "t.beta.s1"

    # Updating or deleting a task that belongs to Alpha must fail with TaskNotFoundError.
    service.documents.return_value.batchUpdate.reset_mock()
    with pytest.raises(TaskNotFoundError):
        beta_writer.update_task("shared-doc-1", "alpspr01", TaskUpdate(completed=True))
    with pytest.raises(TaskNotFoundError):
        beta_writer.delete_task("shared-doc-1", "alproot1")
    service.documents.return_value.batchUpdate.assert_not_called()


def test_writer_fails_closed_when_root_tab_missing():
    doc = _make_shared_doc()
    service = _mock_docs_service(doc)
    auth = Mock()
    auth.get_service.return_value = service

    writer = GoogleDocsTaskWriter(auth_strategy=auth, root_tab_id="t.deleted")
    with pytest.raises(RootTabNotFoundError):
        writer.create_task("shared-doc-1", NewTask(title="X", duration=timedelta(hours=1), id="x1234567"))
    with pytest.raises(RootTabNotFoundError):
        writer.update_task("shared-doc-1", "alproot1", TaskUpdate(completed=True))
    with pytest.raises(RootTabNotFoundError):
        writer.delete_task("shared-doc-1", "alproot1")
    service.documents.return_value.batchUpdate.assert_not_called()


def test_writer_backfill_missing_ids_scoped_to_project_subtree():
    doc = _make_shared_doc()
    service = _mock_docs_service(doc)
    auth = Mock()
    auth.get_service.return_value = service

    # Both Alpha and Beta have an untagged task titled "Shared title task".
    beta_structure = GoogleDocsParser().parse_document(doc, root_tab_id="t.beta")
    beta_tasks = TodoDeriver().derive_todo_list(beta_structure.to_dict())
    assert any(t.title == "Shared title task" and t.id is None for t in beta_tasks)

    beta_writer = GoogleDocsTaskWriter(auth_strategy=auth, root_tab_id="t.beta")
    updated_tasks = beta_writer.backfill_missing_ids("shared-doc-1", beta_tasks, source_data=doc)

    assert all(t.id is not None for t in updated_tasks)
    body = service.documents.return_value.batchUpdate.call_args.kwargs["body"]
    assert len(body["requests"]) == 1
    assert body["requests"][0]["insertText"]["location"]["tabId"] == "t.beta.s1"


# ---------------------------------------------------------------------------
# 4. CLI tabs_command & MCP tabs tests
# ---------------------------------------------------------------------------

def test_tabs_command_and_mcp_tabs_scope_to_project_subtree():
    doc = _make_shared_doc()
    config = ChronixConfig(
        projects=[
            ProjectConfig(
                name="alpha",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", root_tab_id="t.alpha")],
            ),
            ProjectConfig(
                name="broken",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", project_tab="Missing")],
            ),
        ]
    )
    client = Mock()
    client.authenticate.return_value = True
    client.fetch_document.return_value = doc

    with (
        patch.object(commands._context, "config", config),
        patch.object(commands._context, "_ensure_google_client", return_value=client),
        patch.object(commands, "console") as console,
    ):
        rc = commands.tabs_command(["alpha"])
        assert rc == 0
        printed = "\n".join(str(call.args[0]) for call in console.print.call_args_list if call.args)
        assert "t.alpha" in printed
        assert "t.alpha.s1" in printed
        assert "t.alpha.deep" in printed
        assert "t.beta" not in printed

        # Missing root tab fails closed with exit code 1.
        rc_broken = commands.tabs_command(["broken"])
        assert rc_broken == 1

    with (
        patch.object(tools_read._context, "config", config),
        patch.object(tools_read._context, "_ensure_google_client", return_value=client),
    ):
        res = tools_read.tabs("alpha")
        assert res["ok"] is True
        assert [t["tab_id"] for t in res["tabs"]] == ["t.alpha", "t.alpha.s1", "t.alpha.deep"]

        res_broken = tools_read.tabs("broken")
        assert res_broken["ok"] is False
        assert "Missing" in res_broken["message"]


# ---------------------------------------------------------------------------
# 5. Shared-document fetch deduplication during multi-project sync
# ---------------------------------------------------------------------------

def test_cli_sync_deduplicates_shared_document_fetches():
    shared_doc = _make_shared_doc()
    legacy_doc = _make_legacy_tabless_doc()
    config = ChronixConfig(
        projects=[
            ProjectConfig(
                name="alpha",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", root_tab_id="t.alpha")],
            ),
            ProjectConfig(
                name="beta",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", project_tab="Beta")],
            ),
            ProjectConfig(
                name="legacy",
                sources=[GoogleDocsSourceConfig(document_id="legacy-doc-1")],
            ),
        ]
    )

    docs_by_id = {"shared-doc-1": shared_doc, "legacy-doc-1": legacy_doc}
    client = Mock()
    client.authenticate.return_value = True
    client.auth_strategy = Mock()
    client.auth_strategy.get_service.return_value = _mock_docs_service(shared_doc)
    client.fetch_document.side_effect = lambda doc_id: docs_by_id[doc_id]

    with (
        patch.object(ChronixConfig, "load_or_default", return_value=config),
        patch.object(commands._context, "_ensure_google_client", return_value=client),
        patch.object(commands._context, "projects", []),
        patch.object(commands._context, "ad_hoc_meetings", []),
        patch.object(commands, "print_sync_summary"),
    ):
        rc = commands.sync_command([])
        assert rc == 0

        # shared-doc-1 fetched ONCE even though two projects reference it; legacy-doc-1 fetched ONCE.
        fetched_ids = [call.args[0] for call in client.fetch_document.call_args_list]
        assert fetched_ids == ["shared-doc-1", "legacy-doc-1"]

        by_project = {p.project_context.project_id: p for p in commands._context.projects}
        assert set(by_project.keys()) == {"alpha", "beta", "legacy"}
        assert {t.title for t in by_project["alpha"].tasks} == {
            "Alpha root task",
            "Alpha sprint task",
            "Shared title task",
            "Alpha deep task",
        }
        assert {t.title for t in by_project["beta"].tasks} == {
            "Beta root task",
            "Beta sprint task",
            "Shared title task",
        }
        assert {t.title for t in by_project["legacy"].tasks} == {"Legacy task"}


def test_mcp_sync_deduplicates_fetches_and_fails_closed_for_missing_tab():
    shared_doc = _make_shared_doc()
    config = ChronixConfig(
        projects=[
            ProjectConfig(
                name="broken",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", root_tab_id="t.missing")],
            ),
            ProjectConfig(
                name="beta",
                sources=[GoogleDocsSourceConfig(document_id="shared-doc-1", project_tab="Beta")],
            ),
        ]
    )

    client = Mock()
    client.authenticate.return_value = True
    client.auth_strategy = Mock()
    client.auth_strategy.get_service.return_value = _mock_docs_service(shared_doc)
    client.fetch_document.return_value = shared_doc

    with (
        patch.object(ChronixConfig, "load_or_default", return_value=config),
        patch.object(tools_read._context, "_ensure_google_client", return_value=client),
        patch.object(tools_read._context, "projects", []),
        patch.object(tools_read._context, "ad_hoc_meetings", []),
    ):
        res = tools_read.sync()

        # Fetched only once despite two projects (and broken project did not retry).
        assert client.fetch_document.call_count == 1
        assert res["ok"] is False
        assert len(res["failures"]) == 1
        assert res["failures"][0]["project_name"] == "broken"
        assert "t.missing" in res["failures"][0]["reason"]

        # Beta still synced cleanly with only Beta's tasks.
        assert len(tools_read._context.projects) == 1
        assert tools_read._context.projects[0].project_context.project_id == "beta"
        assert {t.title for t in tools_read._context.projects[0].tasks} == {
            "Beta root task",
            "Beta sprint task",
            "Shared title task",
        }
