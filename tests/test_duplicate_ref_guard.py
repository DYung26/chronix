from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from chronix.api.server import _status_for_result
from chronix.cli import commands as cli_commands
from chronix.core.aggregation import ProjectTodoList
from chronix.core.models import Task
from chronix.core.todo import TaskParser
from chronix.core.writer import DuplicateRefError, NewTask, TaskUpdate
from chronix.integrations.google_docs.writer import GoogleDocsTaskWriter
from chronix.integrations.local_files.writer import LocalFileTaskWriter
from chronix.mcp import tools_write


def _make_project(project_name: str, tasks: list[Task]) -> ProjectTodoList:
    return ProjectTodoList(
        project_name=project_name,
        tasks=tasks,
        project_id=project_name,
        source="local_file",
        document_id=f"/tmp/{project_name}.md",
        priority=1,
    )


def _make_task(task_id: str, title: str, ref: str | None = None) -> Task:
    return Task(
        id=task_id,
        title=title,
        estimated_duration=timedelta(minutes=30),
        ref=ref,
        source="local_file",
    )


def _make_gdoc(paragraphs: list[str], *, list_id: str = "list-1") -> dict:
    content = []
    idx = 1
    for text in paragraphs:
        full = text + "\n"
        end = idx + len(full)
        content.append(
            {
                "startIndex": idx,
                "endIndex": end,
                "paragraph": {
                    "bullet": {"listId": list_id},
                    "elements": [{"textRun": {"content": full}}],
                },
            }
        )
        idx = end
    return {"body": {"content": content}}


class TestLocalFileWriterDuplicateRef:
    def test_create_task_rejects_duplicate_ref_without_modifying_file(self, tmp_path: Path):
        task_file = tmp_path / "tasks.md"
        original = (
            "## Tasks\n"
            "- [ ] Existing task ::: id=abc12345; est=30m; ref=unique-ref\n"
        )
        task_file.write_text(original, encoding="utf-8")

        writer = LocalFileTaskWriter(tz=timezone.utc)
        with pytest.raises(DuplicateRefError) as exc_info:
            writer.create_task(
                str(task_file),
                NewTask(
                    title="Retry task",
                    duration=timedelta(minutes=30),
                    id="def67890",
                    ref="  unique-ref  ",
                ),
            )

        assert exc_info.value.ref == "unique-ref"
        assert exc_info.value.existing_task_id == "abc12345"
        assert exc_info.value.existing_title == "Existing task"
        assert task_file.read_text(encoding="utf-8") == original

    def test_update_task_rejects_other_tasks_ref_but_allows_own_ref(self, tmp_path: Path):
        task_file = tmp_path / "tasks.md"
        original = (
            "## Tasks\n"
            "- [ ] First task ::: id=task1; est=30m; ref=ref-one\n"
            "- [ ] Second task ::: id=task2; est=30m; ref=ref-two\n"
        )
        task_file.write_text(original, encoding="utf-8")

        writer = LocalFileTaskWriter(tz=timezone.utc)
        with pytest.raises(DuplicateRefError) as exc_info:
            writer.update_task(str(task_file), "task2", TaskUpdate(metadata={"ref": "ref-one"}))
        assert exc_info.value.existing_task_id == "task1"
        assert task_file.read_text(encoding="utf-8") == original

        # Updating task2 while keeping its own ref succeeds
        writer.update_task(
            str(task_file),
            "task2",
            TaskUpdate(title="Second task renamed", metadata={"ref": "ref-two"}),
        )
        assert "Second task renamed" in task_file.read_text(encoding="utf-8")


class TestGoogleDocsWriterDuplicateRef:
    def test_create_task_rejects_duplicate_ref_before_batch_update(self):
        doc = _make_gdoc(
            [
                TaskParser.TASK_IDENTIFIER,
                "Existing task ::: id=abc12345; est=30m; ref=dup-gdoc",
            ]
        )
        service = MagicMock()
        service.documents.return_value.get.return_value.execute.return_value = doc
        auth = MagicMock()
        auth.get_service.return_value = service

        writer = GoogleDocsTaskWriter(auth_strategy=auth, tz=timezone.utc)
        with pytest.raises(DuplicateRefError) as exc_info:
            writer.create_task(
                "doc-1",
                NewTask(title="New", duration=timedelta(minutes=30), id="new1", ref="dup-gdoc"),
            )

        assert exc_info.value.existing_task_id == "abc12345"
        service.documents.return_value.batchUpdate.assert_not_called()

    def test_update_task_rejects_other_tasks_ref_before_batch_update(self):
        doc = _make_gdoc(
            [
                TaskParser.TASK_IDENTIFIER,
                "First task ::: id=task1; est=30m; ref=ref-a",
                "Second task ::: id=task2; est=30m; ref=ref-b",
            ]
        )
        service = MagicMock()
        service.documents.return_value.get.return_value.execute.return_value = doc
        auth = MagicMock()
        auth.get_service.return_value = service

        writer = GoogleDocsTaskWriter(auth_strategy=auth, tz=timezone.utc)
        with pytest.raises(DuplicateRefError) as exc_info:
            writer.update_task("doc-1", "task2", TaskUpdate(metadata={"ref": "ref-a"}))

        assert exc_info.value.existing_task_id == "task1"
        service.documents.return_value.batchUpdate.assert_not_called()


class TestMCPWriteDuplicateRef:
    def test_add_task_loads_full_context_and_rejects_cross_project_duplicate(self):
        config = MagicMock()
        source = MagicMock(source_id="src-a", project_name="alpha", type="local_file")
        config.all_sources.return_value = [source]
        config.resolve_source.return_value = source

        projects = [
            _make_project("beta", [_make_task("task-beta", "Existing in beta", ref="shared-ref")]),
        ]
        mcp_sync = Mock(return_value={"ok": True, "failures": []})

        with (
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch("chronix.mcp.tools_read.sync", mcp_sync),
            patch.object(tools_write, "_get_task_writer") as get_writer,
            patch.object(cli_commands._context, "projects", projects),
        ):
            result = tools_write.add_task(
                duration="30m",
                title="Duplicate retry",
                source_token="alpha",
                ref=" shared-ref ",
            )

        assert result["ok"] is False
        assert result["error"] == "duplicate_ref"
        assert result["ref"] == "shared-ref"
        assert result["existing_task_id"] == "task-beta"
        assert result["existing_title"] == "Existing in beta"
        assert result["existing_project"] == "beta"
        assert _status_for_result(result) == 409
        mcp_sync.assert_called_once_with()
        get_writer.assert_not_called()

    def test_add_task_maps_writer_duplicate_ref_error_to_structured_409(self):
        config = MagicMock()
        source = MagicMock(source_id="src-a", project_name="personal", type="google_docs")
        config.all_sources.return_value = [source]
        config.resolve_source.return_value = source

        writer = MagicMock()
        writer.create_task.side_effect = DuplicateRefError(
            "race-ref", existing_task_id="live-id", existing_title="Live task"
        )

        with (
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch("chronix.mcp.tools_read.sync", return_value={"ok": True, "failures": []}),
            patch.object(tools_write, "_get_task_writer", return_value=writer),
            patch.object(cli_commands._context, "projects", []),
        ):
            result = tools_write.add_task(
                duration="30m",
                title="Racy retry",
                source_token="personal",
                ref="race-ref",
            )

        assert result["ok"] is False
        assert result["error"] == "duplicate_ref"
        assert result["existing_task_id"] == "live-id"
        assert result["existing_project"] == "personal"
        assert _status_for_result(result) == 409

    def test_update_task_rejects_duplicate_ref_via_metadata_dict(self):
        config = MagicMock()
        projects = [
            _make_project("personal", [_make_task("existing-1", "Original", ref="taken-ref")]),
        ]

        with (
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch("chronix.mcp.tools_read.sync", return_value={"ok": True, "failures": []}) as mcp_sync,
            patch.object(tools_write, "_apply_update") as apply_update,
            patch.object(cli_commands._context, "projects", projects),
        ):
            result = tools_write.update_task("other-2", metadata={"ref": "taken-ref"})

        assert result["ok"] is False
        assert result["error"] == "duplicate_ref"
        assert result["existing_task_id"] == "existing-1"
        mcp_sync.assert_called_once_with()
        apply_update.assert_not_called()

    def test_set_metadata_rejects_duplicate_ref(self):
        projects = [
            _make_project("chronix", [_make_task("existing-1", "Original", ref="taken-ref")]),
        ]

        with (
            patch("chronix.mcp.tools_read.sync", return_value={"ok": True, "failures": []}) as mcp_sync,
            patch.object(tools_write, "_apply_update") as apply_update,
            patch.object(cli_commands._context, "projects", projects),
        ):
            result = tools_write.set_metadata("other-2", metadata={"ref": "taken-ref"})

        assert result["ok"] is False
        assert result["error"] == "duplicate_ref"
        assert result["existing_task_id"] == "existing-1"
        assert result["existing_project"] == "chronix"
        mcp_sync.assert_called_once_with()
        apply_update.assert_not_called()


class TestCLIDuplicateRef:
    def test_add_command_syncs_cold_context_and_rejects_duplicate_ref(self):
        config = MagicMock()
        config.scheduling.timezone = "UTC"
        source = MagicMock(source_id="/tmp/personal.md", project_name="personal", type="local_file")
        config.all_sources.return_value = [source]
        config.resolve_source.return_value = source
        project_cfg = MagicMock(sources=[source])
        project_cfg.name = "personal"
        config.projects = [project_cfg]

        synced_projects = [
            _make_project("personal", [_make_task("t-1", "Already here", ref="cli-dup")])
        ]

        def fake_sync():
            cli_commands._context.projects = synced_projects
            return {"ok": True, "failures": []}

        with (
            patch.object(cli_commands._context, "config", config),
            patch.object(cli_commands._context, "projects", []),
            patch("chronix.mcp.tools_read.sync", side_effect=fake_sync) as sync_mock,
            patch.object(cli_commands, "_get_task_writer") as get_writer,
        ):
            rc = cli_commands.add_command(
                ["30m", "Duplicate task", "--source", "personal", "--ref", "cli-dup"]
            )

        assert rc == 1
        sync_mock.assert_called_once_with()
        get_writer.assert_not_called()

    def test_meta_command_rejects_duplicate_ref(self):
        config = MagicMock()
        source = MagicMock(source_id="/tmp/personal.md", project_name="personal", type="local_file")
        config.all_sources.return_value = [source]
        config.resolve_source.return_value = source
        project_cfg = MagicMock(sources=[source])
        project_cfg.name = "personal"
        config.projects = [project_cfg]

        projects = [
            _make_project(
                "personal",
                [
                    _make_task("t-1", "Owner", ref="owned-ref"),
                    _make_task("t-2", "Other", ref=None),
                ],
            )
        ]

        with (
            patch.object(cli_commands._context, "config", config),
            patch.object(cli_commands._context, "projects", projects),
            patch("chronix.mcp.tools_read.sync", return_value={"ok": True, "failures": []}),
            patch.object(cli_commands, "_get_task_writer") as get_writer,
        ):
            rc = cli_commands.meta_command(["t-2", "ref=owned-ref", "--source", "personal"])

        assert rc == 1
        get_writer.assert_not_called()

    def test_validate_unique_ref_fails_closed_when_sync_fails(self):
        config = MagicMock()
        source = MagicMock()
        project_cfg = MagicMock(sources=[source])
        project_cfg.name = "personal"
        config.projects = [project_cfg]

        with (
            patch.object(cli_commands._context, "projects", []),
            patch("chronix.mcp.tools_read.sync", return_value={"ok": False, "failures": ["boom"]}),
        ):
            assert cli_commands._validate_unique_ref_for_cli("new-ref", config) is False
