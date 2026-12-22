from datetime import timezone
import unittest
from unittest.mock import MagicMock, Mock, patch

from chronix.mcp import tools_write


class TestMCPWriteContext(unittest.TestCase):
    def test_deadline_backfill_loads_all_projects_before_project_scoped_write(self):
        ensure_context = Mock(return_value=None)
        config = MagicMock()
        config.find_project.return_value.name = "alpha"
        aggregator = MagicMock()
        aggregator.aggregate.return_value = []

        def compute_deadlines(tasks, now):
            self.assertTrue(ensure_context.called)
            return []

        with (
            patch.object(tools_write, "_ensure_write_context", ensure_context),
            patch.object(tools_write, "_load_config", return_value=config),
            patch("chronix.core.aggregation.TaskAggregator", return_value=aggregator),
            patch("chronix.core.deadline_backfill.compute_backlog_deadlines", side_effect=compute_deadlines),
            patch.object(tools_write._context, "projects", []),
        ):
            result = tools_write.deadlines_apply(project_token="alpha")

        self.assertEqual(result, {"ok": True, "updated": 0, "message": "No eligible tasks in scope."})
        ensure_context.assert_called_once_with()
        aggregator.aggregate.assert_called_once_with([])

    def test_update_task_loads_context_before_duplicate_ref_check(self):
        ensure_context = Mock(return_value=None)
        config = MagicMock()
        duplicate_check = Mock(return_value=None)

        def check_ref(*args):
            self.assertTrue(ensure_context.called)
            return duplicate_check(*args)

        with (
            patch.object(tools_write, "_ensure_write_context", ensure_context),
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(tools_write, "_find_duplicate_ref_task", side_effect=check_ref),
            patch.object(tools_write, "_apply_update", return_value={"ok": True}) as apply_update,
        ):
            result = tools_write.update_task("task-123", ref="new-ref")

        self.assertEqual(result, {"ok": True})
        ensure_context.assert_called_once_with(None)
        duplicate_check.assert_called_once_with("new-ref", "task-123")
        apply_update.assert_called_once()

    def test_resume_task_loads_context_before_looking_up_task(self):
        task = MagicMock(active_since=None)
        config = MagicMock()

        with (
            patch("chronix.mcp.tools_read._ensure_context", return_value=None) as ensure_context,
            patch.object(tools_write, "_find_task_in_context", return_value=task) as find_task,
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(tools_write, "_apply_update", return_value={"ok": True}) as apply_update,
        ):
            result = tools_write.resume_task("task-123")

        self.assertEqual(result, {"ok": True})
        ensure_context.assert_called_once_with(require_all=True)
        find_task.assert_called_once_with("task-123")
        apply_update.assert_called_once()

    def test_resume_task_returns_context_sync_error_before_task_lookup(self):
        sync_error = {"ok": False, "error": "command_error", "message": "sync failed"}

        with (
            patch("chronix.mcp.tools_read._ensure_context", return_value=sync_error) as ensure_context,
            patch.object(tools_write, "_find_task_in_context") as find_task,
        ):
            result = tools_write.resume_task("task-123", source_token="personal")

        self.assertEqual(result, sync_error)
        ensure_context.assert_called_once_with(["personal"])
        find_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
