"""HTTP client for Dyung's private Notify (WhatsApp) notification gateway."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from chronix.config.settings import NotifyConfig

VALID_TEMPLATES: tuple[str, ...] = ("alert", "event", "message", "health")


class NotifyError(Exception):
    """Raised when sending a notification through the Notify gateway fails."""

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _format_utc_timestamp(value: Optional[datetime | str] = None) -> str:
    """Format a datetime (or current UTC time) as an ISO-8601 UTC string ending in Z."""
    if isinstance(value, str):
        return value
    if value is None:
        dt = datetime.now(timezone.utc)
    elif value.tzinfo is None:
        dt = value.replace(tzinfo=timezone.utc)
    else:
        dt = value.astimezone(timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _node_field(node: Any, field: str, default: Any = None) -> Any:
    """Read a field from either a TaskGraphStore node dict or an attribute-bearing object."""
    if isinstance(node, Mapping):
        return node.get(field, default)
    return getattr(node, field, default)


class NotifyClient:
    """Thin stdlib HTTP client for ``POST /v1/notifications`` on the Notify gateway."""

    def __init__(self, config: NotifyConfig) -> None:
        self.config = config

    def is_configured(self) -> bool:
        """Return True when Notify is enabled and has both a base URL and API key."""
        return bool(
            self.config.enabled
            and self.config.effective_api_url()
            and self.config.effective_api_key()
        )

    def build_payload(
        self,
        template: str,
        title: str,
        body: str,
        *,
        idempotency_key: Optional[str] = None,
        recipient: Optional[str] = None,
        source: Optional[str] = None,
        occurred_at: Optional[datetime | str] = None,
    ) -> dict[str, Any]:
        """Build the JSON payload matching Notify's per-template contract."""
        if template not in VALID_TEMPLATES:
            raise NotifyError(
                f"Invalid template '{template}'. Expected one of: {', '.join(VALID_TEMPLATES)}"
            )

        payload: dict[str, Any] = {
            "template": template,
            "title": title,
            "body": body,
        }

        resolved_source = source if source is not None else self.config.source
        if template in ("alert", "event"):
            payload["source"] = resolved_source
            payload["occurredAt"] = _format_utc_timestamp(occurred_at)
        elif template == "message":
            payload["source"] = resolved_source
        elif template == "health":
            payload["checkedAt"] = _format_utc_timestamp(occurred_at)

        if idempotency_key:
            payload["idempotencyKey"] = idempotency_key

        resolved_recipient = recipient if recipient is not None else self.config.recipient
        if resolved_recipient:
            payload["recipient"] = resolved_recipient

        return payload

    def send(
        self,
        template: str,
        title: str,
        body: str,
        *,
        idempotency_key: Optional[str] = None,
        recipient: Optional[str] = None,
        source: Optional[str] = None,
        occurred_at: Optional[datetime | str] = None,
    ) -> dict[str, Any]:
        """Send a notification via ``POST /v1/notifications``.

        Returns ``{"skipped": True, "reason": "disabled"}`` when ``config.enabled`` is False.
        Raises ``NotifyError`` on validation, configuration, HTTP, or network failure.
        """
        if template not in VALID_TEMPLATES:
            raise NotifyError(
                f"Invalid template '{template}'. Expected one of: {', '.join(VALID_TEMPLATES)}"
            )

        if not self.config.enabled:
            return {"skipped": True, "reason": "disabled"}

        api_url = self.config.effective_api_url()
        if not api_url:
            raise NotifyError("Notify API URL is not configured (set notify.api_url or NOTIFY_API_URL).")

        api_key = self.config.effective_api_key()
        if not api_key:
            raise NotifyError("Notify API key is not configured (set notify.api_key or NOTIFY_API_KEY).")

        payload = self.build_payload(
            template,
            title,
            body,
            idempotency_key=idempotency_key,
            recipient=recipient,
            source=source,
            occurred_at=occurred_at,
        )

        url = f"{api_url}/v1/notifications"
        data = json.dumps(payload).encode("utf-8")
        request = Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw = response.read().decode("utf-8").strip()
                if not raw:
                    return {"status": getattr(response, "status", 200)}
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
                return {"response": parsed}
        except HTTPError as exc:
            detail = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace").strip()
                if err_body:
                    detail = f": {err_body}"
            except Exception:
                pass
            raise NotifyError(
                f"Notify API returned HTTP {exc.code}{detail}",
                status_code=exc.code,
            ) from exc
        except URLError as exc:
            raise NotifyError(f"Failed to reach Notify API at {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise NotifyError(f"Timed out calling Notify API at {url}") from exc
        except json.JSONDecodeError as exc:
            raise NotifyError(f"Notify API returned invalid JSON: {exc}") from exc
        except OSError as exc:
            raise NotifyError(f"Network error calling Notify API at {url}: {exc}") from exc

    def send_alert(
        self,
        title: str,
        body: str,
        *,
        idempotency_key: Optional[str] = None,
        recipient: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send an operational alert using the ``alert`` template."""
        return self.send(
            "alert",
            title,
            body,
            idempotency_key=idempotency_key,
            recipient=recipient,
        )

    def send_task_blocked(self, node: Any, *, reason: str = "") -> dict[str, Any]:
        """Send an alert when a task graph node enters ``blocked`` status."""
        node_id = _node_field(node, "id", "unknown")
        node_title = _node_field(node, "title", str(node_id))
        node_version = _node_field(node, "version", 1)
        node_project = _node_field(node, "project", "")

        project_prefix = f"[{node_project}] " if node_project else ""
        title = f"{project_prefix}Task blocked: {node_title}"

        body_parts = [f"Node {node_id} (v{node_version}) is now blocked."]
        if reason:
            body_parts.append(f"Reason: {reason}")
        body = " ".join(body_parts)

        idempotency_key = f"chronix-blocked-{node_id}-v{node_version}"
        return self.send_alert(title, body, idempotency_key=idempotency_key)

    def send_approval_needed(
        self,
        title: str,
        body: str,
        *,
        thread_url: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send an alert indicating an approval/review is waiting."""
        full_body = body
        if thread_url:
            full_body = f"{body}\n{thread_url}" if body else thread_url
        return self.send_alert(title, full_body, idempotency_key=idempotency_key)
