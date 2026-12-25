"""Generic orchestration provider & delegation validation contract.

Provides a provider-agnostic contract for recording who or what owns/executes
a top-level Chronix task or Task Graph subtask:

- ``human``: human execution (no external orchestration metadata required)
- ``provider_agent``: external orchestration provider delegation (requires
  ``orchestration_provider``, and by default ``orchestration_id`` and
  ``assigned_agent`` per provider contract)
- ``internal_subagent``: harness-internal subagent sharing the caller's
  harness/quota (no external orchestration provider required)

Zero provider names are hardcoded in core domain code; any provider name
(e.g. ``"maestro"``, ``"custom"``) works through the generic contract and
optional ``ChronixConfig`` provider registry.
"""

from __future__ import annotations

from typing import Iterable, Literal, Optional, Protocol

DelegationMode = Literal["human", "provider_agent", "internal_subagent"]

VALID_DELEGATION_MODES: tuple[str, ...] = (
    "human",
    "provider_agent",
    "internal_subagent",
)

LEGACY_MIGRATION_ORCHESTRATION_ID = "migrated-legacy"


def classify_legacy_assignee(
    assignee: Optional[str],
) -> Optional[tuple[DelegationMode, Optional[str], Optional[str], Optional[str]]]:
    """Map a legacy ``assignee`` string to structured delegation fields for migration.

    Returns ``(delegation_mode, orchestration_provider, orchestration_id, assigned_agent)``
    or ``None`` if ``assignee`` is empty/whitespace.
    """
    raw = normalize_optional_field(assignee)
    if raw is None:
        return None

    lower = raw.lower()
    if lower == "human":
        return ("human", None, None, None)

    if lower.startswith("maestro:"):
        agent = raw[len("maestro:") :].strip() or "maestro"
        return ("provider_agent", "maestro", LEGACY_MIGRATION_ORCHESTRATION_ID, agent)

    if lower.startswith("maestro "):
        agent = raw[len("maestro ") :].strip() or "maestro"
        return ("provider_agent", "maestro", LEGACY_MIGRATION_ORCHESTRATION_ID, agent)

    if lower.startswith("internal:"):
        return ("internal_subagent", None, None, raw)

    if "agent" in lower or "subagent" in lower:
        return ("internal_subagent", None, None, raw)

    return ("human", None, None, None)


class OrchestrationProviderLike(Protocol):
    """Minimal structural protocol for an orchestration provider config entry."""

    name: str
    enabled: bool
    requires_orchestration_id: bool
    requires_assigned_agent: bool


def normalize_optional_field(value: Optional[str]) -> Optional[str]:
    """Strip whitespace and normalize blank/sentinel values to None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def validate_delegation_fields(
    *,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    providers: Optional[Iterable[OrchestrationProviderLike]] = None,
) -> tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Validate and normalize delegation/orchestration metadata.

    Returns ``(delegation_mode, orchestration_provider, orchestration_id, assigned_agent)``.
    Raises ``ValueError`` with a clear message if the contract is violated.
    """
    mode = normalize_optional_field(delegation_mode)
    provider = normalize_optional_field(orchestration_provider)
    orch_id = normalize_optional_field(orchestration_id)
    agent = normalize_optional_field(assigned_agent)

    if mode is not None and mode not in VALID_DELEGATION_MODES:
        raise ValueError(
            f"Invalid delegation_mode '{mode}'. "
            f"Valid modes: {', '.join(VALID_DELEGATION_MODES)}."
        )

    # Specifying an orchestration_provider implies provider_agent delegation
    # when delegation_mode was omitted.
    if provider is not None and mode is None:
        mode = "provider_agent"

    if mode in ("human", "internal_subagent"):
        if provider is not None:
            raise ValueError(
                f"orchestration_provider cannot be set when delegation_mode='{mode}'. "
                f"Use delegation_mode='provider_agent' for external orchestration providers."
            )
        if orch_id is not None:
            raise ValueError(
                f"orchestration_id cannot be set when delegation_mode='{mode}'. "
                f"Use delegation_mode='provider_agent' for external orchestration providers."
            )

    if mode is None and orch_id is not None:
        raise ValueError(
            "orchestration_id requires delegation_mode='provider_agent' and orchestration_provider."
        )

    if mode == "provider_agent":
        if not provider:
            raise ValueError(
                "orchestration_provider is required when delegation_mode='provider_agent'."
            )

        provider_cfg: Optional[OrchestrationProviderLike] = None
        if providers is not None:
            provider_lower = provider.lower()
            for entry in providers:
                if entry.name.strip().lower() == provider_lower:
                    provider_cfg = entry
                    break

        if provider_cfg is not None and not provider_cfg.enabled:
            raise ValueError(
                f"Orchestration provider '{provider}' is disabled in configuration."
            )

        requires_orch_id = (
            provider_cfg.requires_orchestration_id if provider_cfg is not None else True
        )
        requires_agent = (
            provider_cfg.requires_assigned_agent if provider_cfg is not None else True
        )

        missing: list[str] = []
        if requires_orch_id and not orch_id:
            missing.append("orchestration_id")
        if requires_agent and not agent:
            missing.append("assigned_agent")
        if missing:
            raise ValueError(
                f"delegation_mode='provider_agent' (provider='{provider}') requires "
                f"{' and '.join(missing)}."
            )

    return mode, provider, orch_id, agent


def validate_subtask_done_actor(
    *,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
    providers: Optional[Iterable[OrchestrationProviderLike]] = None,
) -> tuple[str, Optional[str], Optional[str], Optional[str]]:
    """Enforce that a subtask transitioning to ``status='done'`` records delegation_mode.

    Strictly requires ``delegation_mode`` (``'human'``, ``'provider_agent'`` with
    required provider metadata, or ``'internal_subagent'``) with no legacy
    ``assignee`` fallback.
    """
    mode, provider, orch_id, agent = validate_delegation_fields(
        delegation_mode=delegation_mode,
        orchestration_provider=orchestration_provider,
        orchestration_id=orchestration_id,
        assigned_agent=assigned_agent,
        providers=providers,
    )
    if mode is None:
        raise ValueError(
            "Cannot mark subtask done without delegation_mode recorded. "
            "Set delegation_mode ('human', 'provider_agent' with orchestration_provider, "
            "orchestration_id, and assigned_agent, or 'internal_subagent') "
            "before marking status='done'."
        )
    return mode, provider, orch_id, agent


def format_delegation_badge(
    *,
    delegation_mode: Optional[str] = None,
    orchestration_provider: Optional[str] = None,
    orchestration_id: Optional[str] = None,
    assigned_agent: Optional[str] = None,
) -> Optional[str]:
    """Format a compact human-readable badge for CLI/tree rendering."""
    mode = normalize_optional_field(delegation_mode)
    if not mode:
        return None
    if mode == "provider_agent":
        provider = normalize_optional_field(orchestration_provider) or "provider"
        agent = normalize_optional_field(assigned_agent)
        orch_id = normalize_optional_field(orchestration_id)
        target = f"{provider}/{agent}" if agent else provider
        if orch_id:
            return f"provider:{target}#{orch_id}"
        return f"provider:{target}"
    if mode == "internal_subagent":
        agent = normalize_optional_field(assigned_agent)
        return f"subagent:{agent}" if agent else "internal_subagent"
    return "human"
