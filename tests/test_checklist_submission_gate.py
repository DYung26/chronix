from __future__ import annotations

import copy
from pathlib import Path

import pytest

from chronix.core.checklist import (
    CHECKLIST_ITEMS,
    ChecklistValidationError,
    build_checklist_template,
    validate_checklist_submission,
)
from chronix.core.graph import InvalidValueError, TaskGraphStore


def _valid_base_checklist(
    node: dict | None = None,
    *,
    has_children: bool = False,
    extra_context: dict[str, bool] | None = None,
    extra_done: tuple[str, ...] = (),
) -> dict:
    tpl = build_checklist_template(node, has_children=has_children)
    if extra_context:
        tpl["context"].update(extra_context)
    # Mark all items triggered by updated context or extra_done as done
    for item_id in extra_done:
        tpl["items"][item_id]["status"] = "done"
    # Iteratively mark triggered items done for helper
    changed = True
    while changed:
        changed = False
        for spec in CHECKLIST_ITEMS:
            if tpl["items"][spec.id]["status"] == "done":
                continue
            flag_hit = any(tpl["context"].get(f, False) for f in spec.condition_flags)
            item_hit = any(
                tpl["items"][up]["status"] == "done" for up in spec.condition_items
            )
            if spec.requirement == "required" or flag_hit or item_hit:
                tpl["items"][spec.id]["status"] = "done"
                changed = True
    tpl["skill_selection"] = {
        "skills_consulted": ["agent-operating-discipline", "chronix-task-management"],
        "skills_activated": ["agent-operating-discipline"],
        "skills_applied": ["agent-operating-discipline"],
        "none_reason": "",
    }
    return tpl


def test_required_item_skipped_or_missing_is_rejected() -> None:
    sub = _valid_base_checklist()
    # Passes initially
    report = validate_checklist_submission(sub)
    assert report["ok"] is True

    # Skipping a required item fails
    bad = copy.deepcopy(sub)
    bad["items"]["evidence_and_truthfulness"]["status"] = "skipped"
    with pytest.raises(ChecklistValidationError) as exc_info:
        validate_checklist_submission(bad)
    assert any("evidence_and_truthfulness" in v for v in exc_info.value.violations)

    # Removing a required item fails
    bad2 = copy.deepcopy(sub)
    del bad2["items"]["role_identification"]
    with pytest.raises(ChecklistValidationError) as exc_info2:
        validate_checklist_submission(bad2)
    assert any("role_identification" in v for v in exc_info2.value.violations)


def test_conditional_item_triggered_by_explicit_context_flag() -> None:
    sub = _valid_base_checklist()
    sub["context"]["spawned_external_subagents"] = True
    # Did NOT mark maestro_only_delegation_and_aisp_branching done -> MUST fail
    with pytest.raises(ChecklistValidationError) as exc_info:
        validate_checklist_submission(sub)
    assert any(
        "maestro_only_delegation_and_aisp_branching" in v
        and "spawned_external_subagents" in v
        for v in exc_info.value.violations
    )

    sub["items"]["maestro_only_delegation_and_aisp_branching"]["status"] = "done"
    assert validate_checklist_submission(sub)["ok"] is True


def test_chained_upstream_item_conditions_propagate_transitively() -> None:
    # Marking worktree_and_live_testing_before_pr=done MUST transitively require:
    # -> pr_review_and_merge_gate=done
    # -> task_end_cleanup=done
    # -> multi_device_deploy_and_canonical_check=done (via pr_review_and_merge_gate)
    sub = _valid_base_checklist()
    sub["items"]["worktree_and_live_testing_before_pr"]["status"] = "done"
    with pytest.raises(ChecklistValidationError) as exc_info:
        validate_checklist_submission(sub)
    joined = "\n".join(exc_info.value.violations)
    assert "pr_review_and_merge_gate" in joined
    assert "task_end_cleanup" in joined
    assert "multi_device_deploy_and_canonical_check" in joined

    sub["items"]["pr_review_and_merge_gate"]["status"] = "done"
    sub["items"]["task_end_cleanup"]["status"] = "done"
    sub["items"]["multi_device_deploy_and_canonical_check"]["status"] = "done"
    assert validate_checklist_submission(sub)["ok"] is True


def test_node_ground_truth_inference_and_contradiction_detection() -> None:
    fake_node = {
        "id": "n_1234",
        "pr_url": "https://github.com/DYung26/chronix/pull/85",
        "delegation_mode": "provider_agent",
        "orchestration_provider": "maestro",
        "parent_id": "n_root",
    }
    sub = _valid_base_checklist()
    # Explicitly trying to claim opened_pr=False when node.pr_url is set -> contradiction!
    sub["context"]["opened_pr"] = False
    with pytest.raises(ChecklistValidationError) as exc_info:
        validate_checklist_submission(sub, node=fake_node, has_children=False)
    joined = "\n".join(exc_info.value.violations)
    assert "contradicting Chronix node state" in joined
    assert "worktree_and_live_testing_before_pr" in joined
    assert "provider_identity" in joined
    assert "parent_nudge_back" in joined

    # Valid submission matching node state passes
    good = _valid_base_checklist(fake_node)
    rep = validate_checklist_submission(good, node=fake_node)
    assert rep["ok"] is True
    assert rep["inferred_context"]["opened_pr"] is True
    assert rep["inferred_context"]["used_maestro_orchestration"] is True
    assert rep["inferred_context"]["has_parent_orchestrator"] is True


def test_skill_selection_record_validation() -> None:
    sub = _valid_base_checklist()
    sub["skill_selection"] = {
        "skills_consulted": [],
        "skills_activated": [],
        "skills_applied": [],
        "none_reason": "",
    }
    with pytest.raises(ChecklistValidationError, match="none_reason"):
        validate_checklist_submission(sub)

    sub["skill_selection"]["none_reason"] = "Local-only task with no matching skill."
    assert validate_checklist_submission(sub)["ok"] is True


def test_graph_store_enforces_checklist_before_agent_done_and_revalidates_stale(
    tmp_path: Path,
) -> None:
    store = TaskGraphStore(db_path=tmp_path / "graph.db")
    node = store.create_node("Implement checklist gate", project="chronix")

    # Agent cannot mark done without checklist
    with pytest.raises(InvalidValueError, match="without a validated checklist submission"):
        store.update_node(
            node["id"],
            status="done",
            delegation_mode="provider_agent",
            orchestration_provider="maestro",
            orchestration_id="run-1",
            assigned_agent="chronix-specialist",
        )

    # Submit valid checklist BEFORE adding pr_url
    initial_sub = _valid_base_checklist(
        {
            **node,
            "delegation_mode": "provider_agent",
            "orchestration_provider": "maestro",
        }
    )
    saved = store.submit_checklist(node["id"], initial_sub, actor="chronix-specialist")
    assert saved["submission_id"].startswith("chk_")

    # Now add pr_url -> earlier checklist is stale because opened_pr wasn't checked!
    store.update_node(
        node["id"],
        pr_url="https://github.com/DYung26/chronix/pull/85",
    )
    with pytest.raises(InvalidValueError, match="no longer valid against current node state"):
        store.update_node(
            node["id"],
            status="done",
            delegation_mode="provider_agent",
            orchestration_provider="maestro",
            orchestration_id="run-1",
            assigned_agent="chronix-specialist",
        )

    # Submit updated checklist inline with update_node -> succeeds atomically!
    updated_node = store.get_node(node["id"])
    full_sub = _valid_base_checklist(
        {
            **updated_node,
            "delegation_mode": "provider_agent",
            "orchestration_provider": "maestro",
        }
    )
    done_node = store.update_node(
        node["id"],
        status="done",
        delegation_mode="provider_agent",
        orchestration_provider="maestro",
        orchestration_id="run-1",
        assigned_agent="chronix-specialist",
        checklist=full_sub,
    )
    assert done_node["status"] == "done"
    latest = store.get_latest_checklist(node["id"])
    assert latest is not None
    assert latest["report"]["ok"] is True

    # Human completion still works without checklist
    human_node = store.create_node("Quick manual fix", project="chronix")
    human_done = store.update_node(
        human_node["id"],
        status="done",
        delegation_mode="human",
    )
    assert human_done["status"] == "done"
