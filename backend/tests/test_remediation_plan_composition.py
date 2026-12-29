"""Comprehensive Pure-Domain Tests for Phase 5.5.3b Remediation Plan Composition,
Conflict Detection, Readiness Validation & Execution Safety Boundaries.
"""

import builtins
import copy
from pathlib import Path
import sys
import uuid

import pytest
from pydantic import ValidationError

from backend.app.services.intelligence import (
    DEFAULT_PLAN_TASK_CATALOG,
    GateRequirementLevel,
    ImplementationComplexityTier,
    MAX_PLAN_TASKS,
    PlanActorContext,
    PlanComposer,
    PlanCompositionInput,
    PlanConflictDetector,
    PlanConflictRecord,
    PlanConflictSeverity,
    PlanDependencyEdge,
    PlanDependencyType,
    PlanGateCategory,
    PlanGateStatus,
    PlanReadinessOutcome,
    PlanReadinessValidator,
    PlanScope,
    PlanStatus,
    PlanStrategyInputRef,
    PlanTaskCatalog,
    PlanTaskDraft,
    PlanTaskStatus,
    PlanTaskTemplate,
    PlanTaskType,
    PlanValidationGateDraft,
    RegressionRiskTier,
    RemediationPlanDraft,
    ReversibilityTier,
    StrategyCategory,
    StrategyEligibilityTier,
    StrategyPhase7Compatibility,
    StrategySelectionStatus,
    TaskRollbackMode,
    TaskRollbackSpec,
    build_conflict_key,
    build_gate_key,
    build_plan_family_key,
    build_plan_key,
    build_task_key,
    derive_gate_id,
    derive_plan_id,
    derive_task_id,
)
from backend.app.services.intelligence.plan_contracts import CODE_MODIFYING_TASK_TYPES, DecisionOutcome
from backend.app.services.remediation.applier import SafePatchApplier
from backend.app.services.remediation.service import RemediationService
from backend.app.services.remediation.validator import PatchValidator


# ======================================================================
# Test Helpers
# ======================================================================


def _mk_strat(**overrides) -> PlanStrategyInputRef:
    defaults = dict(
        repository_id="repo-1",
        snapshot_id="snap-1",
        engineering_decision_id="dec-1",
        decision_outcome=DecisionOutcome.ACTION_REQUIRED.value,
        root_cause_candidate_id="cand-1",
        strategy_id="strat-1",
        strategy_key="a" * 64,
        strategy_code="STRAT-DEF-LOCALIZED-FIX",
        strategy_category=StrategyCategory.DIRECT_DEFECT_CORRECTION,
        eligibility_tier=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
        selection_status=StrategySelectionStatus.SELECTED,
        selection_group_key="selgrp:dec-1:symbol_correction",
        requires_code_modification=True,
        supporting_evidence_ids=("ev-1",),
        provenance_verified_count=1,
        provenance_total_count=1,
        affected_files=("src/auth.py",),
        affected_modules=("src/auth.py",),
        affected_packages=(),
        phase7_compatibility=StrategyPhase7Compatibility(
            has_compatible_rule=True,
            compatible_rule_ids=("FIX-PYSEC001-LITERAL-EVAL",),
        ),
    )
    defaults.update(overrides)
    return PlanStrategyInputRef(**defaults)


def _mk_input(
    strategies,
    *,
    plan_scope: PlanScope = PlanScope.SINGLE_DECISION,
    decision_ids=None,
    strategy_ids=None,
    plan_revision: int = 1,
    generation_context=None,
) -> PlanCompositionInput:
    s_tuple = tuple(strategies)
    dec_ids = tuple(decision_ids) if decision_ids is not None else tuple(
        dict.fromkeys(s.engineering_decision_id for s in s_tuple)
    )
    strat_ids = tuple(strategy_ids) if strategy_ids is not None else tuple(
        s.strategy_id for s in s_tuple
    )
    return PlanCompositionInput(
        repository_id=s_tuple[0].repository_id,
        snapshot_id=s_tuple[0].snapshot_id,
        plan_scope=plan_scope,
        engineering_decision_ids=dec_ids,
        selected_strategy_ids=strat_ids,
        strategies=s_tuple,
        plan_revision=plan_revision,
        actor=PlanActorContext.system_default(),
        generation_context=generation_context or {},
    )


def _mk_rollback(**overrides) -> TaskRollbackSpec:
    defaults = dict(
        reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
        rollback_mode=TaskRollbackMode.REVERT_CHANGE,
        recovery_instructions="Revert localized diff cleanly.",
        verification_after_rollback="Verify unit tests and baseline checksum match.",
    )
    defaults.update(overrides)
    return TaskRollbackSpec(**defaults)


def _mk_task(
    *,
    plan_key: str,
    task_type: PlanTaskType,
    consolidation_key: str,
    template_code: str = "TPL-IMPL-LOCALIZED-FIX",
    target_component: str = "src/auth.py",
    target_file_path: str | None = "src/auth.py",
    linked_strategy_ids=("strat-1",),
    engineering_decision_ids=("dec-1",),
    supporting_evidence_ids=("ev-1",),
    depends_on=(),
    validation_gate_keys=(),
    is_blocking: bool = True,
    rollback_spec=None,
) -> PlanTaskDraft:
    tkey = build_task_key(
        plan_key=plan_key,
        task_type=task_type,
        consolidation_key=consolidation_key,
    )
    tid = derive_task_id(plan_key=plan_key, task_key=tkey)
    return PlanTaskDraft(
        id=tid,
        plan_key=plan_key,
        task_key=tkey,
        repository_id="repo-1",
        snapshot_id="snap-1",
        task_type=task_type,
        template_code=template_code,
        consolidation_key=consolidation_key,
        title=f"Task {consolidation_key}",
        description=f"Deterministic task execution guidance for {consolidation_key}.",
        target_component=target_component,
        target_file_path=target_file_path,
        linked_strategy_ids=tuple(linked_strategy_ids),
        engineering_decision_ids=tuple(engineering_decision_ids),
        root_cause_candidate_ids=("cand-1",),
        supporting_evidence_ids=tuple(supporting_evidence_ids),
        preconditions=("Verified evidence exists.",),
        expected_output="Verified engineering artifact.",
        completion_criteria=("Verification gate passes.",),
        skip_consequence_explanation="Skipping leaves defect unresolved.",
        risk_considerations=("Bounded localized scope.",),
        complexity_tier=ImplementationComplexityTier.LOW,
        regression_risk_tier=RegressionRiskTier.LOW,
        reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
        rollback_spec=rollback_spec or _mk_rollback(),
        validation_gate_keys=tuple(validation_gate_keys),
        depends_on_task_keys=tuple(depends_on),
        is_blocking=is_blocking,
    )


def _mk_gate(
    *,
    plan_key: str,
    task_key: str,
    category: PlanGateCategory = PlanGateCategory.UNIT_TEST,
    requirement_level: GateRequirementLevel = GateRequirementLevel.REQUIRED,
    initial_status: PlanGateStatus = PlanGateStatus.PENDING,
    check_target: str = "src/auth.py",
    triggering_conditions=(),
    unavailable_reason=None,
) -> PlanValidationGateDraft:
    gkey = build_gate_key(
        plan_key=plan_key,
        gate_category=category,
        check_target=check_target,
        task_key=task_key,
    )
    return PlanValidationGateDraft(
        id=derive_gate_id(plan_key=plan_key, gate_key=gkey),
        gate_key=gkey,
        gate_category=category,
        requirement_level=requirement_level,
        initial_status=initial_status,
        title=f"Gate {category.value} for {check_target}",
        description=f"Verification gate checking {category.value} on {check_target}.",
        check_target=check_target,
        associated_task_keys=(task_key,),
        supporting_evidence_ids=("ev-1",),
        triggering_conditions=tuple(triggering_conditions),
        unavailable_reason=unavailable_reason,
    )


def _build_draft_from_components(
    *,
    strategies,
    tasks,
    edges=(),
    gates=(),
    conflicts=(),
    plan_scope: PlanScope = PlanScope.SINGLE_DECISION,
    decision_outcomes=None,
) -> RemediationPlanDraft:
    dec_ids = tuple(sorted({s.engineering_decision_id for s in strategies}))
    strat_ids = tuple(sorted({s.strategy_id for s in strategies}))
    fam = build_plan_family_key(
        repository_id="repo-1",
        snapshot_id="snap-1",
        plan_scope=plan_scope,
        engineering_decision_ids=dec_ids,
        selected_strategy_ids=strat_ids,
        policy_id="plan_policy",
        policy_version="1.0.0",
    )
    pk = build_plan_key(plan_family_key=fam, plan_revision=1)
    pid = derive_plan_id(repository_id="repo-1", snapshot_id="snap-1", plan_key=pk)
    return RemediationPlanDraft(
        id=pid,
        plan_family_key=fam,
        plan_key=pk,
        plan_revision=1,
        repository_id="repo-1",
        snapshot_id="snap-1",
        plan_scope=plan_scope,
        engineering_decision_ids=dec_ids,
        selected_strategy_ids=strat_ids,
        decision_outcomes=decision_outcomes or (DecisionOutcome.ACTION_REQUIRED.value,),
        status=PlanStatus.DRAFT,
        title="Synthetic verification plan",
        summary="Synthetic plan draft for conflict and readiness validation testing.",
        tasks=tuple(tasks),
        dependency_edges=tuple(edges),
        validation_gates=tuple(gates),
        conflicts=tuple(conflicts),
    )


# ======================================================================
# 1. Plan Composer Core Flows & Provenance
# ======================================================================


def test_compose_single_strategy_localized_fix_ready_for_review():
    strat = _mk_strat()
    inp = _mk_input([strat])
    res, report = PlanComposer.compose(inp)

    plan = res.plan
    assert plan.status == PlanStatus.READY_FOR_REVIEW
    assert report.readiness_outcome == PlanReadinessOutcome.READY_FOR_REVIEW
    assert report.is_ready_for_review is True
    assert report.corrective_action_permitted is True
    assert plan.execution_authorized is False
    assert plan.requires_human_approval is True
    assert plan.plan_scope == PlanScope.SINGLE_DECISION
    assert len(plan.tasks) == 1

    task = plan.tasks[0]
    assert task.template_code == "TPL-IMPL-LOCALIZED-FIX"
    assert task.target_file_path == "src/auth.py"
    assert task.linked_strategy_ids == ("strat-1",)
    assert task.engineering_decision_ids == ("dec-1",)
    assert task.supporting_evidence_ids == ("ev-1",)
    assert task.rollback_spec.rollback_mode == TaskRollbackMode.REVERT_CHANGE
    assert task.rollback_spec.execution_authorized is False
    assert task.phase7_compatibility.has_compatible_rule is True
    assert task.phase7_compatibility.compatible_rule_ids == ("FIX-PYSEC001-LITERAL-EVAL",)

    # Gates are pending, never auto-passed, and bound to task
    assert len(plan.validation_gates) >= 2
    for g in plan.validation_gates:
        assert g.initial_status == PlanGateStatus.PENDING
        assert g.validation_completed is False
        assert task.task_key in g.associated_task_keys


def test_compose_multi_strategy_complementary_orders_dag_and_enforces_required_gates():
    s_dep = _mk_strat(
        strategy_id="strat-dep",
        strategy_key="b" * 64,
        strategy_code="STRAT-DEP-TARGETED-UPGRADE",
        strategy_category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
        selection_group_key="selgrp:dec-1:package_strategy",
        affected_files=(),
        affected_modules=(),
        affected_packages=("requests",),
        supporting_evidence_ids=("ev-dep",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )
    s_mit = _mk_strat(
        strategy_id="strat-mit",
        strategy_key="c" * 64,
        strategy_code="STRAT-MIT-TEMP-CONTAINMENT",
        strategy_category=StrategyCategory.RISK_MITIGATION_OR_CONTAINMENT,
        selection_group_key="selgrp:dec-1:containment",
        affected_files=("src/gateway.py",),
        affected_modules=("src/gateway.py",),
        supporting_evidence_ids=("ev-mit",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )
    s_test = _mk_strat(
        strategy_id="strat-test",
        strategy_key="d" * 64,
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:verification",
        requires_code_modification=True,
        affected_files=("src/gateway.py",),
        affected_modules=("src/gateway.py",),
        supporting_evidence_ids=("ev-test",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )

    res, report = PlanComposer.compose(_mk_input([s_dep, s_mit, s_test]))
    plan = res.plan

    assert report.readiness_outcome == PlanReadinessOutcome.READY_FOR_REVIEW
    assert plan.status == PlanStatus.READY_FOR_REVIEW

    # Verify cross-strategy causal ordering:
    # containment & dependency prep precede regression verification; verification precedes rollout prep
    by_tpl = {t.template_code: t for t in plan.tasks}
    assert {
        "TPL-DEP-TARGETED-UPGRADE",
        "TPL-IMPL-CONTAINMENT-TEMP",
        "TPL-TEST-REGRESSION-EXPANSION",
        "TPL-DEP-SAFE-ROLLOUT",
    }.issubset(set(by_tpl.keys()))

    assert (
        by_tpl["TPL-IMPL-CONTAINMENT-TEMP"].sequence_order
        < by_tpl["TPL-TEST-REGRESSION-EXPANSION"].sequence_order
    )
    assert (
        by_tpl["TPL-DEP-TARGETED-UPGRADE"].sequence_order
        < by_tpl["TPL-TEST-REGRESSION-EXPANSION"].sequence_order
    )
    assert (
        by_tpl["TPL-TEST-REGRESSION-EXPANSION"].sequence_order
        < by_tpl["TPL-DEP-SAFE-ROLLOUT"].sequence_order
    )

    # Deployment preparation task must have at least one REQUIRED gate
    rollout_task = by_tpl["TPL-DEP-SAFE-ROLLOUT"]
    rollout_gates = [g for g in plan.validation_gates if g.gate_key in rollout_task.validation_gate_keys]
    assert any(g.requirement_level == GateRequirementLevel.REQUIRED for g in rollout_gates)

    # Overlapping localized patch + structural refactor on same file warns cleanly without blocking
    s_loc = _mk_strat(strategy_id="strat-loc", strategy_key="e" * 64, affected_files=("src/gateway.py",))
    s_ref = _mk_strat(
        strategy_id="strat-ref",
        strategy_key="f" * 64,
        strategy_code="STRAT-REFAC-MODULAR-DECOMPOSITION",
        strategy_category=StrategyCategory.REFACTORING,
        selection_group_key="selgrp:dec-1:refactor",
        affected_files=("src/gateway.py",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )
    res_ov, _ = PlanComposer.compose(_mk_input([s_loc, s_ref]))
    warning_codes = {c.conflict_code for c in res_ov.plan.conflicts if c.severity == PlanConflictSeverity.WARNING}
    assert "CONFLICT_OVERLAPPING_FILE_SCOPE" in warning_codes
    assert res_ov.plan.status == PlanStatus.READY_FOR_REVIEW
    ov_by_tpl = {t.template_code: t for t in res_ov.plan.tasks}
    assert ov_by_tpl["TPL-IMPL-REFAC-SPLIT"].sequence_order < ov_by_tpl["TPL-IMPL-LOCALIZED-FIX"].sequence_order


def test_compose_snapshot_bundle_combines_decisions_while_preserving_provenance():
    s1 = _mk_strat(
        strategy_id="s-dec1",
        strategy_key="1" * 64,
        engineering_decision_id="dec-1",
        strategy_code="STRAT-DEF-LOCALIZED-FIX",
        affected_files=("src/a.py",),
        affected_modules=("src/a.py",),
        supporting_evidence_ids=("ev-1",),
    )
    s2 = _mk_strat(
        strategy_id="s-dec2",
        strategy_key="2" * 64,
        engineering_decision_id="dec-2",
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-2:verification",
        affected_files=("src/a.py",),
        affected_modules=("src/a.py",),
        supporting_evidence_ids=("ev-2",),
    )

    # Single-decision scope must forbid mixing two decisions
    with pytest.raises(ValidationError):
        _mk_input([s1, s2], plan_scope=PlanScope.SINGLE_DECISION, decision_ids=("dec-1", "dec-2"))

    # Explicit snapshot bundle succeeds and preserves both decision IDs and shared-component disclosure
    res, report = PlanComposer.compose(
        _mk_input([s1, s2], plan_scope=PlanScope.SNAPSHOT_BUNDLE, decision_ids=("dec-1", "dec-2"))
    )
    plan = res.plan
    assert plan.plan_scope == PlanScope.SNAPSHOT_BUNDLE
    assert set(plan.engineering_decision_ids) == {"dec-1", "dec-2"}
    assert plan.status == PlanStatus.READY_FOR_REVIEW
    info_codes = {c.conflict_code for c in plan.conflicts if c.severity == PlanConflictSeverity.INFORMATIONAL}
    assert "INFO_CROSS_DECISION_SHARED_COMPONENT" in info_codes

    by_tpl = {t.template_code: t for t in plan.tasks}
    assert by_tpl["TPL-IMPL-LOCALIZED-FIX"].engineering_decision_ids == ("dec-1",)
    assert by_tpl["TPL-TEST-REGRESSION-EXPANSION"].engineering_decision_ids == ("dec-2",)


def test_compose_rejects_cross_repo_and_cross_snapshot_inputs():
    s1 = _mk_strat(strategy_id="s1", repository_id="repo-1", snapshot_id="snap-1")
    s_other_repo = _mk_strat(strategy_id="s2", repository_id="repo-2", snapshot_id="snap-1")
    s_other_snap = _mk_strat(strategy_id="s3", repository_id="repo-1", snapshot_id="snap-2")

    with pytest.raises(ValidationError):
        _mk_input([s1, s_other_repo], plan_scope=PlanScope.SNAPSHOT_BUNDLE)

    with pytest.raises(ValidationError):
        _mk_input([s1, s_other_snap], plan_scope=PlanScope.SNAPSHOT_BUNDLE)


# ======================================================================
# 2. Safe Consolidation vs Unsafe Consolidation & Determinism
# ======================================================================


def test_safe_task_consolidation_merges_provenance_without_over_merging():
    # Two cross-decision strategies both requiring identical TPL-TEST-REGRESSION-EXPANSION on src/auth.py
    # MUST consolidate safely while preserving both strategy IDs, decision IDs, and evidence IDs.
    s1 = _mk_strat(
        strategy_id="s1",
        strategy_key="1" * 64,
        engineering_decision_id="dec-1",
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:verify",
        affected_files=("src/auth.py",),
        affected_modules=("src/auth.py",),
        supporting_evidence_ids=("ev-1",),
    )
    s2 = _mk_strat(
        strategy_id="s2",
        strategy_key="2" * 64,
        engineering_decision_id="dec-2",
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-2:verify",
        affected_files=("src/auth.py",),
        affected_modules=("src/auth.py",),
        supporting_evidence_ids=("ev-2",),
    )

    res, report = PlanComposer.compose(
        _mk_input([s1, s2], plan_scope=PlanScope.SNAPSHOT_BUNDLE, decision_ids=("dec-1", "dec-2"))
    )
    assert report.readiness_outcome == PlanReadinessOutcome.READY_FOR_REVIEW
    assert len(res.plan.tasks) == 1
    consolidated = res.plan.tasks[0]
    assert consolidated.linked_strategy_ids == ("s1", "s2")
    assert consolidated.engineering_decision_ids == ("dec-1", "dec-2")
    assert consolidated.supporting_evidence_ids == ("ev-1", "ev-2")
    assert len(consolidated.consolidation_reasons) == 1
    assert "Consolidated equivalent" in consolidated.consolidation_reasons[0]

    # Distinct target files MUST NOT consolidate
    s_other_file = _mk_strat(
        strategy_id="s3",
        strategy_key="3" * 64,
        engineering_decision_id="dec-2",
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-2:verify",
        affected_files=("src/billing.py",),
        affected_modules=("src/billing.py",),
        supporting_evidence_ids=("ev-3",),
    )
    res_sep, _ = PlanComposer.compose(
        _mk_input([s1, s_other_file], plan_scope=PlanScope.SNAPSHOT_BUNDLE, decision_ids=("dec-1", "dec-2"))
    )
    assert len(res_sep.plan.tasks) == 2

    # Different templates on SAME file (characterization vs regression expansion) MUST NOT consolidate
    s_char = _mk_strat(
        strategy_id="s4",
        strategy_key="4" * 64,
        engineering_decision_id="dec-1",
        strategy_code="STRAT-TEST-CHARACTERIZATION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:char",
        affected_files=("src/auth.py",),
        affected_modules=("src/auth.py",),
        supporting_evidence_ids=("ev-4",),
    )
    res_diff_tpl, _ = PlanComposer.compose(
        _mk_input([s1, s_char], plan_scope=PlanScope.SINGLE_DECISION, decision_ids=("dec-1",))
    )
    assert {t.template_code for t in res_diff_tpl.plan.tasks} == {
        "TPL-TEST-CHARACTERIZATION",
        "TPL-TEST-REGRESSION-EXPANSION",
    }


def test_composition_is_strictly_deterministic_regardless_of_input_ordering():
    s1 = _mk_strat(
        strategy_id="s-alpha",
        strategy_key="1" * 64,
        strategy_code="STRAT-TEST-CHARACTERIZATION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:char",
        supporting_evidence_ids=("ev-b", "ev-a"),
    )
    s2 = _mk_strat(
        strategy_id="s-beta",
        strategy_key="2" * 64,
        strategy_code="STRAT-DEF-LOCALIZED-FIX",
        supporting_evidence_ids=("ev-c", "ev-a"),
    )
    s3 = _mk_strat(
        strategy_id="s-gamma",
        strategy_key="3" * 64,
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:reg",
        supporting_evidence_ids=("ev-d",),
    )

    res_a, rep_a = PlanComposer.compose(_mk_input([s1, s2, s3]))
    res_b, rep_b = PlanComposer.compose(
        _mk_input([s3, s1, s2], strategy_ids=("s-gamma", "s-alpha", "s-beta"))
    )
    assert res_a.model_dump() == res_b.model_dump()
    assert rep_a.model_dump() == rep_b.model_dump()


# ======================================================================
# 3. Decision-Aware Planning Semantics
# ======================================================================


def test_decision_posture_investigation_required_blocks_corrections():
    s_inv = _mk_strat(
        strategy_id="s-inv",
        decision_outcome=DecisionOutcome.INVESTIGATION_REQUIRED.value,
        strategy_code="STRAT-INV-CONTRADICTION-AUDIT",
        strategy_category=StrategyCategory.INVESTIGATION_BEFORE_CORRECTION,
        eligibility_tier=StrategyEligibilityTier.INVESTIGATION_FIRST,
        selection_group_key="selgrp:dec-1:investigation",
        requires_code_modification=False,
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )

    res, report = PlanComposer.compose(_mk_input([s_inv]))
    plan = res.plan
    assert plan.status == PlanStatus.READY_FOR_REVIEW
    assert report.readiness_outcome == PlanReadinessOutcome.REQUIRES_INVESTIGATION
    assert report.is_ready_for_review is True
    assert report.corrective_action_permitted is False
    assert len(plan.tasks) == 1
    assert plan.tasks[0].task_type == PlanTaskType.INVESTIGATION
    assert plan.tasks[0].task_type not in CODE_MODIFYING_TASK_TYPES


def test_decision_posture_monitor_produces_monitoring_only_plan():
    s_mon = _mk_strat(
        strategy_id="s-mon",
        decision_outcome=DecisionOutcome.MONITOR.value,
        strategy_code="STRAT-OPS-MONITORING-POSTURE",
        strategy_category=StrategyCategory.MONITORING_POSTURE,
        selection_group_key="selgrp:dec-1:monitoring",
        requires_code_modification=False,
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )

    res, report = PlanComposer.compose(_mk_input([s_mon]))
    assert res.plan.status == PlanStatus.READY_FOR_REVIEW
    assert report.readiness_outcome == PlanReadinessOutcome.READY_FOR_REVIEW
    assert len(res.plan.tasks) == 1
    assert res.plan.tasks[0].task_type == PlanTaskType.POST_DEPLOYMENT_MONITORING
    assert not any(t.task_type in CODE_MODIFYING_TASK_TYPES for t in res.plan.tasks)


def test_decision_posture_no_action_and_insufficient_evidence():
    s_no_act = _mk_strat(
        strategy_id="s-noact",
        decision_outcome=DecisionOutcome.NO_ACTION.value,
        strategy_code="STRAT-DEF-LOCALIZED-FIX",
        supporting_evidence_ids=("ev-1",),
    )
    res_no, rep_no = PlanComposer.compose(_mk_input([s_no_act]))
    assert res_no.plan.status == PlanStatus.BLOCKED
    assert rep_no.corrective_action_permitted is False
    assert res_no.plan.tasks == ()
    assert any(c.conflict_code == "CONFLICT_NO_ACTION_POSTURE" for c in res_no.plan.conflicts)

    s_insuff = _mk_strat(
        strategy_id="s-insuff",
        decision_outcome=DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
        strategy_code="STRAT-INV-COLLECT-EVIDENCE",
        strategy_category=StrategyCategory.INVESTIGATION_BEFORE_CORRECTION,
        eligibility_tier=StrategyEligibilityTier.INVESTIGATION_FIRST,
        selection_group_key="selgrp:dec-1:investigation",
        requires_code_modification=False,
        supporting_evidence_ids=("ev-1",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )
    res_in, rep_in = PlanComposer.compose(_mk_input([s_insuff]))
    assert res_in.plan.status == PlanStatus.READY_FOR_REVIEW
    assert rep_in.readiness_outcome == PlanReadinessOutcome.REQUIRES_INVESTIGATION
    assert rep_in.corrective_action_permitted is False
    assert len(res_in.plan.tasks) == 1
    assert res_in.plan.tasks[0].task_type == PlanTaskType.EVIDENCE_COLLECTION


# ======================================================================
# 4. Bounded Limits Without Silent Truncation (MAX_PLAN_TASKS = 40)
# ======================================================================


def test_task_limit_exceeded_blocks_explicitly_without_silent_truncation():
    # Create an isolated pure-domain catalog containing 45 distinct task templates
    # mapped to one strategy code so expansion produces 45 unique tasks (> 40).
    base_tpl = DEFAULT_PLAN_TASK_CATALOG.require_for_strategy("STRAT-DEF-LOCALIZED-FIX")[0]
    many_templates = tuple(
        base_tpl.model_copy(
            update={
                "template_code": f"TPL-SYNTH-{i:03d}",
                "title_template": f"Synthetic check {i:03d} on {{target}}",
            }
        )
        for i in range(MAX_PLAN_TASKS + 5)
    )
    oversized_catalog = PlanTaskCatalog(many_templates)

    strat = _mk_strat(strategy_id="strat-big")
    res, report = PlanComposer.compose(_mk_input([strat]), task_catalog=oversized_catalog)

    assert res.plan.status == PlanStatus.BLOCKED
    assert report.readiness_outcome == PlanReadinessOutcome.BLOCKED
    assert res.plan.tasks == ()  # No silent truncated subset emitted!
    conflict_codes = {c.conflict_code for c in res.plan.conflicts}
    assert "CONFLICT_TASK_LIMIT_EXCEEDED" in conflict_codes


# ======================================================================
# 5. Conflict Detector Coverage Across All 4 Categories
# ======================================================================


def test_conflict_detector_strategy_collisions():
    # 1. Mutually exclusive strategies in same selection group
    s_a = _mk_strat(
        strategy_id="s-a",
        strategy_key="1" * 64,
        selection_group_key="selgrp:dec-1:same",
    )
    s_b = _mk_strat(
        strategy_id="s-b",
        strategy_key="2" * 64,
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:same",
    )
    conflicts_ex = PlanConflictDetector.detect_strategy_conflicts([s_a, s_b])
    assert any(
        c.conflict_code == "CONFLICT_MUTUALLY_EXCLUSIVE_STRATEGIES"
        and c.severity == PlanConflictSeverity.BLOCKING
        for c in conflicts_ex
    )

    # 2. Package upgrade vs package replacement on same package across different selection groups
    s_up = _mk_strat(
        strategy_id="s-up",
        strategy_key="3" * 64,
        strategy_code="STRAT-DEP-TARGETED-UPGRADE",
        strategy_category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
        selection_group_key="selgrp:dec-1:upgrade",
        affected_files=(),
        affected_modules=(),
        affected_packages=("PyYAML",),
    )
    s_rep = _mk_strat(
        strategy_id="s-rep",
        strategy_key="4" * 64,
        strategy_code="STRAT-DEP-REPLACEMENT",
        strategy_category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
        selection_group_key="selgrp:dec-1:replace",
        affected_files=(),
        affected_modules=(),
        affected_packages=("pyyaml",),
    )
    conflicts_pkg = PlanConflictDetector.detect_strategy_conflicts([s_up, s_rep])
    assert any(
        c.conflict_code == "CONFLICT_PACKAGE_STRATEGY_INCOMPATIBLE"
        and c.severity == PlanConflictSeverity.BLOCKING
        for c in conflicts_pkg
    )

    # 3. Contradictory posture mixing correction + no_action across decisions
    s_fix = _mk_strat(
        strategy_id="s-fix",
        engineering_decision_id="dec-1",
        decision_outcome=DecisionOutcome.ACTION_REQUIRED.value,
    )
    s_noop = _mk_strat(
        strategy_id="s-noop",
        strategy_key="5" * 64,
        engineering_decision_id="dec-2",
        decision_outcome=DecisionOutcome.NO_ACTION.value,
        selection_group_key="selgrp:dec-2:same",
    )
    conflicts_posture = PlanConflictDetector.detect_strategy_conflicts(
        [s_fix, s_noop], plan_scope=PlanScope.SNAPSHOT_BUNDLE
    )
    assert any(
        c.conflict_code == "CONFLICT_CONTRADICTORY_POSTURE"
        and c.severity == PlanConflictSeverity.BLOCKING
        for c in conflicts_posture
    )


def test_conflict_detector_task_dependency_and_gate_conflicts():
    s_fix = _mk_strat(strategy_id="s1")
    draft_base = _build_draft_from_components(strategies=[s_fix], tasks=())
    pk = draft_base.plan_key

    # Task A (implementation on src/auth.py) and Task B (duplicate unconsolidated same template/scope,
    # missing required gate, plus contradictory dependency cycle and unspecified conditional edge)
    t_a = _mk_task(plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="dup-same")
    t_b = _mk_task(plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="dup-b").model_copy(
        update={"consolidation_key": "dup-same"}
    )
    g_unavail_bad = _mk_gate(
        plan_key=pk,
        task_key=t_a.task_key,
        category=PlanGateCategory.SECURITY_SCAN,
        requirement_level=GateRequirementLevel.UNAVAILABLE,
        initial_status=PlanGateStatus.UNAVAILABLE,
        unavailable_reason=None,  # Unexplained unavailable gate!
    )
    edge_cycle_1 = PlanDependencyEdge(
        upstream_task_key=t_a.task_key,
        downstream_task_key=t_b.task_key,
        dependency_type=PlanDependencyType.CONDITIONAL,
        rationale="tbd-cond",  # < 10 chars -> triggers CONFLICT_CONDITIONAL_DEPENDENCY_UNSPECIFIED
    )
    edge_cycle_2 = PlanDependencyEdge(
        upstream_task_key=t_b.task_key,
        downstream_task_key=t_a.task_key,
        dependency_type=PlanDependencyType.BLOCKING,
        rationale="Reverse cycle edge.",
    )

    plan = draft_base.model_copy(
        update={
            "tasks": (t_a, t_b),
            "dependency_edges": (edge_cycle_1, edge_cycle_2),
            "validation_gates": (g_unavail_bad,),
        }
    )

    conflicts = PlanConflictDetector.detect_plan_conflicts(plan, strategies=[s_fix])
    codes = {c.conflict_code for c in conflicts}
    assert "CONFLICT_DUPLICATE_UNCONSOLIDATED_TASK" in codes
    assert "CONFLICT_DEPENDENCY_CYCLE" in codes
    assert "CONFLICT_CONDITIONAL_DEPENDENCY_UNSPECIFIED" in codes
    assert "CONFLICT_UNAVAILABLE_GATE_UNEXPLAINED" in codes
    assert "CONFLICT_MISSING_REQUIRED_GATE" in codes

    # Conflict keys are deterministic 64-char SHA-256 hashes
    assert all(len(c.conflict_key) == 64 for c in conflicts)
    conflicts_repeat = PlanConflictDetector.detect_plan_conflicts(plan, strategies=[s_fix])
    assert [c.conflict_key for c in conflicts] == [c.conflict_key for c in conflicts_repeat]


def test_conflict_detector_missing_prerequisite_investigation_and_dangling_refs():
    s_fix = _mk_strat(strategy_id="s1")
    draft_base = _build_draft_from_components(strategies=[s_fix], tasks=())
    pk = draft_base.plan_key

    t_impl = _mk_task(
        plan_key=pk,
        task_type=PlanTaskType.IMPLEMENTATION,
        consolidation_key="impl-1",
    )
    t_inv = _mk_task(
        plan_key=pk,
        task_type=PlanTaskType.INVESTIGATION,
        consolidation_key="inv-1",
        template_code="TPL-INV-CONTRADICTION-AUDIT",
    )
    g_impl = _mk_gate(
        plan_key=pk,
        task_key=t_impl.task_key,
        category=PlanGateCategory.UNIT_TEST,
        requirement_level=GateRequirementLevel.REQUIRED,
        initial_status=PlanGateStatus.PENDING,
    )
    t_impl = t_impl.model_copy(update={"validation_gate_keys": (g_impl.gate_key,)})
    g_inv = _mk_gate(
        plan_key=pk,
        task_key=t_inv.task_key,
        category=PlanGateCategory.MANUAL_VERIFICATION,
        requirement_level=GateRequirementLevel.REQUIRED,
        initial_status=PlanGateStatus.PENDING,
    )
    t_inv = t_inv.model_copy(update={"validation_gate_keys": (g_inv.gate_key,)})

    # Reversed ordering: implementation placed upstream of investigation + dangling ref + missing investigation check
    bad_edge = PlanDependencyEdge(
        upstream_task_key=t_impl.task_key,
        downstream_task_key=t_inv.task_key,
        dependency_type=PlanDependencyType.BLOCKING,
        rationale="Incorrectly ordered implementation before investigation.",
    )
    dangling_edge = PlanDependencyEdge(
        upstream_task_key=t_inv.task_key,
        downstream_task_key="0" * 64,
        dependency_type=PlanDependencyType.BLOCKING,
        rationale="Dangling reference edge.",
    )

    plan = draft_base.model_copy(
        update={
            "tasks": (t_impl, t_inv),
            "dependency_edges": (bad_edge, dangling_edge),
            "validation_gates": (g_impl, g_inv),
        }
    )

    conflicts = PlanConflictDetector.detect_plan_conflicts(plan, strategies=[s_fix])
    codes = {c.conflict_code for c in conflicts}
    assert "CONFLICT_CONTRADICTORY_DEPENDENCY_ORDER" in codes
    assert "CONFLICT_INVALID_DEPENDENCY_REF" in codes

    # Also verify CONFLICT_MISSING_PREREQUISITE_INVESTIGATION when investigation_required has code mod without inv
    plan_missing_inv = draft_base.model_copy(
        update={
            "decision_outcomes": (DecisionOutcome.INVESTIGATION_REQUIRED.value,),
            "tasks": (t_impl,),
            "validation_gates": (g_impl,),
        }
    )
    conflicts_missing_inv = PlanConflictDetector.detect_plan_conflicts(plan_missing_inv, strategies=[s_fix])
    assert any(
        c.conflict_code == "CONFLICT_MISSING_PREREQUISITE_INVESTIGATION"
        for c in conflicts_missing_inv
    )


# ======================================================================
# 6. Plan Readiness Validator Coverage
# ======================================================================


def test_readiness_validator_blocks_unready_plans_and_explains_unavailable_gates():
    # Unavailable gate with explicit explanation triggers WARNING (not silent pass), plan remains reviewable
    strat = _mk_strat()
    res_unavail, rep_unavail = PlanComposer.compose(
        _mk_input(
            [strat],
            generation_context={"unavailable_gate_categories": ["static_analysis"]},
        )
    )
    # TPL-IMPL-LOCALIZED-FIX also has UNIT_TEST required, so static_analysis unavailable adds a warning cleanly
    assert any(
        f.finding_code == "READINESS_GATE_UNAVAILABLE_DISCLOSURE"
        and f.severity == PlanConflictSeverity.WARNING
        for f in rep_unavail.findings
    )
    assert any(
        g.gate_category == PlanGateCategory.STATIC_ANALYSIS
        and g.initial_status == PlanGateStatus.UNAVAILABLE
        and g.unavailable_reason is not None
        for g in res_unavail.plan.validation_gates
    )
    assert res_unavail.plan.status == PlanStatus.READY_FOR_REVIEW

    # Empty tasks with corrective action_required blocks readiness
    empty_draft = _build_draft_from_components(strategies=[strat], tasks=())
    rep_empty = PlanReadinessValidator.validate(empty_draft, strategies=[strat])
    assert rep_empty.recommended_status == PlanStatus.BLOCKED
    assert rep_empty.readiness_outcome == PlanReadinessOutcome.BLOCKED
    assert any(f.finding_code == "READINESS_EMPTY_TASK_SET" for f in rep_empty.findings)

    # Hard-to-reverse strategy (STRAT-DEP-REPLACEMENT) propagates elevated review & irreversible disclosure
    s_rep = _mk_strat(
        strategy_id="s-rep",
        strategy_code="STRAT-DEP-REPLACEMENT",
        strategy_category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
        selection_group_key="selgrp:dec-1:dep",
        affected_files=(),
        affected_modules=(),
        affected_packages=("legacy-pkg",),
        phase7_compatibility=StrategyPhase7Compatibility(has_compatible_rule=False),
    )
    res_rep, rep_rep = PlanComposer.compose(_mk_input([s_rep]))
    assert res_rep.plan.status == PlanStatus.READY_FOR_REVIEW
    assert any(
        t.rollback_spec.requires_elevated_human_review
        and len(t.rollback_spec.irreversible_consequences) >= 1
        and t.rollback_spec.rollback_mode == TaskRollbackMode.IRREVERSIBLE
        for t in res_rep.plan.tasks
    )
    assert rep_rep.is_ready_for_review is True


def test_readiness_blocks_evidence_less_plan_and_mutated_identity():
    strat = _mk_strat()
    res, _ = PlanComposer.compose(_mk_input([strat]))
    valid_plan = res.plan

    # Tampered evidence on task blocks readiness
    tampered_task = valid_plan.tasks[0].model_copy(update={"supporting_evidence_ids": ()})
    bad_ev_plan = valid_plan.model_copy(update={"tasks": (tampered_task,)})
    rep_ev = PlanReadinessValidator.validate(bad_ev_plan, strategies=[strat])
    assert rep_ev.readiness_outcome == PlanReadinessOutcome.BLOCKED
    assert any(f.finding_code == "READINESS_TASK_MISSING_EVIDENCE" for f in rep_ev.findings)

    # Tampered plan_key vs deterministic derivation blocks readiness
    bad_id_plan = valid_plan.model_copy(update={"plan_key": "f" * 64})
    rep_id = PlanReadinessValidator.validate(bad_id_plan, strategies=[strat])
    assert rep_id.readiness_outcome == PlanReadinessOutcome.BLOCKED
    assert any(f.finding_code == "READINESS_IDENTITY_MISMATCH" for f in rep_id.findings)


# ======================================================================
# 7. Pure-Domain Safety Boundary Tests (Section 9)
# ======================================================================


def test_composition_modules_never_import_db_or_touch_filesystem_or_phase7(monkeypatch):
    for mod_name in (
        "backend.app.services.intelligence.plan_composer",
        "backend.app.services.intelligence.plan_conflict_detector",
        "backend.app.services.intelligence.plan_readiness_validator",
    ):
        src = Path(sys.modules[mod_name].__file__).read_text(encoding="utf-8")
        assert "sqlalchemy" not in src.lower()
        assert "Session" not in src
        assert "backend.app.services.remediation" not in src

    def _forbid(*args, **kwargs):
        raise AssertionError("Pure domain plan composition must never perform I/O or Phase 7 execution!")

    monkeypatch.setattr(builtins, "open", _forbid)
    monkeypatch.setattr(Path, "read_text", _forbid)
    monkeypatch.setattr(Path, "write_text", _forbid)
    monkeypatch.setattr(PatchValidator, "validate", _forbid)
    monkeypatch.setattr(SafePatchApplier, "apply_patch", _forbid)
    monkeypatch.setattr(RemediationService, "create_proposal", _forbid)
    monkeypatch.setattr(RemediationService, "apply_proposal", _forbid)

    s_dep = _mk_strat(
        strategy_id="s-dep",
        strategy_key="b" * 64,
        strategy_code="STRAT-DEP-TARGETED-UPGRADE",
        strategy_category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
        selection_group_key="selgrp:dec-1:dep",
        affected_files=(),
        affected_modules=(),
        affected_packages=("requests",),
    )
    s_test = _mk_strat(
        strategy_id="s-test",
        strategy_key="c" * 64,
        strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
        strategy_category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
        selection_group_key="selgrp:dec-1:verify",
    )
    snapshot_before = copy.deepcopy((s_dep.model_dump(), s_test.model_dump()))
    res, rep = PlanComposer.compose(_mk_input([s_dep, s_test]))
    assert res.plan.status == PlanStatus.READY_FOR_REVIEW
    assert rep.is_ready_for_review is True
    assert (s_dep.model_dump(), s_test.model_dump()) == snapshot_before
