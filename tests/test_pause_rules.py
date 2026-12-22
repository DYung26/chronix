from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from chronix.cli import commands as cli_commands
from chronix.core.metadata import KEY_ACTIVE_SINCE, KEY_SESSIONS
from chronix.core.models import Task
from chronix.mcp import tools_write


def _active_task(task_id: str, *, hours_ago: float, est_hours: float = 2.0) -> Task:
    return Task(
        id=task_id,
        title="Long running task",
        estimated_duration=timedelta(hours=est_hours),
        active_since=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        source="local_file",
    )


class TestPauseRules:
    def test_pause_task_succeeds_over_estimate_with_warning(self):
        task = _active_task("t-over", hours_ago=10.0, est_hours=2.0)
        config = MagicMock()

        with (
            patch.object(tools_write, "_ensure_write_context", return_value=None),
            patch.object(tools_write, "_find_task_in_context", return_value=task),
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(tools_write, "_apply_update", return_value={"ok": True, "task_id": "t-over"}) as apply_update,
        ):
            res = tools_write.pause_task("t-over")

        assert res["ok"] is True
        assert res["over_estimate"] is True
        assert "warning" in res
        assert "session_duration" in res
        apply_update.assert_called_once()
        update = apply_update.call_args[0][2]
        assert KEY_SESSIONS in update.metadata
        assert KEY_ACTIVE_SINCE in update.metadata_remove

    def test_pause_task_discard_session_clears_active_since_without_logging(self):
        task = _active_task("t-stale", hours_ago=800.0, est_hours=4.0)
        config = MagicMock()

        with (
            patch.object(tools_write, "_ensure_write_context", return_value=None),
            patch.object(tools_write, "_find_task_in_context", return_value=task),
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(tools_write, "_apply_update", return_value={"ok": True, "task_id": "t-stale"}) as apply_update,
        ):
            res = tools_write.pause_task("t-stale", discard_session=True)

        assert res["ok"] is True
        assert res["discarded"] is True
        apply_update.assert_called_once()
        update = apply_update.call_args[0][2]
        assert KEY_SESSIONS not in update.metadata
        assert update.metadata_remove == [KEY_ACTIVE_SINCE]

    def test_pause_task_discard_session_rejects_inactive_task(self):
        task = Task(
            id="t-idle",
            title="Idle task",
            estimated_duration=timedelta(hours=1),
            active_since=None,
            source="local_file",
        )
        config = MagicMock()

        with (
            patch.object(tools_write, "_ensure_write_context", return_value=None),
            patch.object(tools_write, "_find_task_in_context", return_value=task),
            patch.object(tools_write, "_load_config", return_value=config),
            patch.object(tools_write, "_configured_tz", return_value=timezone.utc),
            patch.object(tools_write, "_apply_update") as apply_update,
        ):
            res = tools_write.pause_task("t-idle", discard_session=True)

        assert res["ok"] is False
        assert res["error"] == "validation_error"
        apply_update.assert_not_called()

    def test_cli_pause_command_discard_flag_clears_active_since(self):
        task = _active_task("t-cli", hours_ago=48.0, est_hours=1.0)
        config = MagicMock()
        config.scheduling.timezone = "UTC"

        with (
            patch.object(cli_commands, "_find_task_in_context", return_value=task),
            patch.object(cli_commands._context, "config", config),
            patch.object(cli_commands, "_run_task_update", return_value=0) as run_update,
        ):
            rc = cli_commands.pause_command(["t-cli", "--discard"])

        assert rc == 0
        run_update.assert_called_once()
        update = run_update.call_args[0][1]
        assert KEY_SESSIONS not in update.metadata
        assert update.metadata_remove == [KEY_ACTIVE_SINCE]

    def test_cli_pause_command_over_estimate_succeeds_without_prompting(self):
        task = _active_task("t-cli-over", hours_ago=5.0, est_hours=1.0)
        config = MagicMock()
        config.scheduling.timezone = "UTC"

        with (
            patch.object(cli_commands, "_find_task_in_context", return_value=task),
            patch.object(cli_commands._context, "config", config),
            patch.object(cli_commands, "_run_task_update", return_value=0) as run_update,
        ):
            rc = cli_commands.pause_command(["t-cli-over"])

        assert rc == 0
        run_update.assert_called_once()
        update = run_update.call_args[0][1]
        assert KEY_SESSIONS in update.metadata
        assert KEY_ACTIVE_SINCE in update.metadata_remove
