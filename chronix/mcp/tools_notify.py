"""MCP tool for sending WhatsApp notifications through Dyung's private Notify gateway."""

from __future__ import annotations

from typing import Any, Optional

from chronix.config import ChronixConfig
from chronix.integrations.notify import VALID_TEMPLATES, NotifyClient, NotifyError
from chronix.mcp.errors import command_error, validation_error


def notify_send(
    title: str,
    body: str,
    template: str = "alert",
    idempotency_key: Optional[str] = None,
    recipient: Optional[str] = None,
    source: Optional[str] = None,
) -> dict[str, Any]:
    """Send a WhatsApp notification via the configured Notify HTTP gateway.

    `template` must be one of `"alert"` (default), `"event"`, `"message"`, or
    `"health"`. When `notify.enabled` is false in Chronix config, returns
    `{"ok": True, "skipped": True, "reason": "disabled"}` without making an
    HTTP call.
    """
    if not title or not title.strip():
        return validation_error("Notification title must not be empty.", field="title")
    if not body or not body.strip():
        return validation_error("Notification body must not be empty.", field="body")
    if template not in VALID_TEMPLATES:
        return validation_error(
            f"Invalid template '{template}'. Expected one of: {', '.join(VALID_TEMPLATES)}",
            field="template",
        )

    try:
        config = ChronixConfig.load_or_default()
        client = NotifyClient(config.notify)
        result = client.send(
            template,
            title,
            body,
            idempotency_key=idempotency_key,
            recipient=recipient,
            source=source,
        )
    except NotifyError as exc:
        return command_error(str(exc))
    except Exception as exc:
        return command_error(f"Failed to send notification: {exc}")

    if result.get("skipped"):
        return {
            "ok": True,
            "skipped": True,
            "reason": result.get("reason", "disabled"),
        }

    return {"ok": True, "result": result}
