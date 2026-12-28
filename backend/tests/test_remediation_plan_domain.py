"""Comprehensive Pure-Domain Tests for Phase 5.5.3a Remediation Plan Foundation."""

import builtins
from pathlib import Path
import sys
import uuid

import pytest
from pydantic import ValidationError

from backend.app.services.intelligence import (
    DEFAULT_PLAN_POLICY_ID,
    DEFAULT_PLAN_POLICY_VERSION,
    DEFAULT_PLAN_TASK_CATALOG,
    DEFAULT_PLAN_TASK_CATALOG_VERSION,
    DEFAULT_STRATEGY_TAXONOMY_CATALOG,
    GateRequirementLevel,
    ImplementationComplexityTier,
    MAX_PLAN_TASKS,
    PlanActorContext,
    PlanCompositionInput,
    PlanConflictRecord,
    PlanConflictSeverity,
    PlanDependencyEdge,
    PlanDependencyGraph,
    PlanDependencyType,
    PlanGateCategory,
    PlanGateStatus,
    PlanGraphCycleError,
    PlanGraphReferenceError,
    PlanScope,
    PlanStatus,
    PlanStrategyInputRef,
    PlanTaskCatalog,
    PlanTaskDraft,
    PlanTaskStatus,
    PlanTaskTemplate,
    PlanTaskType,
    PlanUnsupportedStrategyError,
    PlanUnsupportedTemplateError,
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
    build_gate_key,
    build_plan_family_key,
    build_plan_key,
    build_task_key,
    derive_gate_id,
    derive_plan_id,
    derive_task_id,
)
from backend.app.services.intelligence.plan_contracts import DecisionOutcome
from backend.app.services.remediation.applier import SafePatchApplier
from backend.app.services.remediation.service import RemediationService
from backend.app.services.remediation.validator import PatchValidator


def _mk_strat_ref(**overrides) -> PlanStrategyInputRef:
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


def _mk_rollback(**overrides) -> TaskRollbackSpec:
    defaults = dict(
        reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
        rollback_mode=TaskRollbackMode.REVERT_CHANGE,
        recovery_instructions="Revert single localized patch diff cleanly.",
        verification_after_rollback="Confirm unit suite and file hash match baseline.",
    )
    defaults.update(overrides)
    return TaskRollbackSpec(**defaults)


def _mk_task(
    *,
    plan_key: str,
    task_type: PlanTaskType,
    consolidation_key: str,
    depends_on: tuple[str, ...] = (),
    is_blocking: bool = True,
    repository_id: str = "repo-1",
    snapshot_id: str = "snap-1",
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
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        task_type=task_type,
        template_code="TPL-IMPL-LOCALIZED-FIX",
        consolidation_key=consolidation_key,
        title=f"Task {consolidation_key}",
        description=f"Deterministic engineering task for {consolidation_key}.",
        target_component="src/auth.py",
        target_file_path="src/auth.py",
        linked_strategy_ids=("strat-1",),
        engineering_decision_ids=("dec-1",),
        root_cause_candidate_ids=("cand-1",),
        supporting_evidence_ids=("ev-1",),
        preconditions=("Verified finding present.",),
        expected_output="Clean verified artifact.",
        completion_criteria=("Verification gate passes.",),
        skip_consequence_explanation="Skipping leaves defect unresolved.",
        risk_considerations=("Low localized impact.",),
        complexity_tier=ImplementationComplexityTier.LOW,
        regression_risk_tier=RegressionRiskTier.LOW,
        reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
        rollback_spec=_mk_rollback(),
        validation_gate_keys=(),
        depends_on_task_keys=depends_on,
        is_blocking=is_blocking,
    )


# ======================================================================
# 1. Identity Tests (Section 6 & 12.2)
# ======================================================================


def test_plan_identity_determinism_revisions_scope_and_isolation():
    f_single = build_plan_family_key(
        repository_id=" repo-1 ",
        snapshot_id=" snap-1 ",
        plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"],
        selected_strategy_ids=["s2", "s1"],
        policy_id="PLAN_POLICY",
        policy_version=" 1.0.0 ",
    )
    assert len(f_single) == 64

    # Strategy ID ordering normalization produces identical family key
    f_reordered = build_plan_family_key(
        repository_id="repo-1",
        snapshot_id="snap-1",
        plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"],
        selected_strategy_ids=["s1", "s2", "s1"],
        policy_id="plan_policy",
        policy_version="1.0.0",
    )
    assert f_reordered == f_single

    # Strict scope separation: single_decision != snapshot_bundle even with identical IDs!
    f_bundle = build_plan_family_key(
        repository_id="repo-1",
        snapshot_id="snap-1",
        plan_scope=PlanScope.SNAPSHOT_BUNDLE,
        engineering_decision_ids=["dec-1"],
        selected_strategy_ids=["s1", "s2"],
        policy_id="plan_policy",
        policy_version="1.0.0",
    )
    assert f_bundle != f_single

    # SINGLE_DECISION rejects multiple decisions
    with pytest.raises(ValueError):
        build_plan_family_key(
            repository_id="repo-1",
            snapshot_id="snap-1",
            plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=["dec-1", "dec-2"],
            selected_strategy_ids=["s1"],
            policy_id="plan_policy",
            policy_version="1.0.0",
        )

    # Isolation across repo, snapshot, decision, strategy set, and policy version
    assert build_plan_family_key(
        repository_id="repo-2", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["s1", "s2"],
        policy_id="plan_policy", policy_version="1.0.0",
    ) != f_single
    assert build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-2", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["s1", "s2"],
        policy_id="plan_policy", policy_version="1.0.0",
    ) != f_single
    assert build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-2"], selected_strategy_ids=["s1", "s2"],
        policy_id="plan_policy", policy_version="1.0.0",
    ) != f_single
    assert build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["s1"],
        policy_id="plan_policy", policy_version="1.0.0",
    ) != f_single
    assert build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["s1", "s2"],
        policy_id="plan_policy", policy_version="2.0.0",
    ) != f_single

    # Revision isolation + UUIDv5
    pk1 = build_plan_key(plan_family_key=f_single, plan_revision=1)
    pk2 = build_plan_key(plan_family_key=f_single, plan_revision=2)
    assert pk1 != pk2
    pid1 = derive_plan_id(repository_id="repo-1", snapshot_id="snap-1", plan_key=pk1)
    pid2 = derive_plan_id(repository_id="repo-1", snapshot_id="snap-1", plan_key=pk2)
    assert uuid.UUID(pid1).version == 5
    assert pid1 != pid2

    # Task & Gate identity stability (case/whitespace normalized, prose/sequence independent)
    tk_a = build_task_key(
        plan_key=pk1,
        task_type=PlanTaskType.TESTING,
        consolidation_key="  REGRESSION:SRC/AUTH.PY ",
    )
    tk_b = build_task_key(
        plan_key=pk1,
        task_type="testing",
        consolidation_key="regression:src/auth.py",
    )
    assert tk_a == tk_b
    tid_a = derive_task_id(plan_key=pk1, task_key=tk_a)
    assert uuid.UUID(tid_a).version == 5

    gk_a = build_gate_key(
        plan_key=pk1,
        gate_category=PlanGateCategory.STATIC_ANALYSIS,
        check_target=" SRC/AUTH.PY ",
        task_key=tk_a,
    )
    gk_b = build_gate_key(
        plan_key=pk1,
        gate_category="static_analysis",
        check_target="src/auth.py",
        task_key=tk_b,
    )
    assert gk_a == gk_b
    assert gk_a != build_gate_key(
        plan_key=pk1,
        gate_category=PlanGateCategory.STATIC_ANALYSIS,
        check_target="src/auth.py",
        task_key=None,
    )
    assert uuid.UUID(derive_gate_id(plan_key=pk1, gate_key=gk_a)).version == 5


# ======================================================================
# 2. Contract Validation, Posture Safety & Bounds Tests (Section 12.1)
# ======================================================================


def test_plan_contracts_enums_immutability_validation_and_posture_safety():
    # Enum inventories match spec cleanly
    assert {s.value for s in PlanStatus} == {
        "draft", "blocked", "ready_for_review", "approved", "in_progress",
        "stale", "completed", "failed", "cancelled", "superseded",
    }
    assert len(list(PlanTaskType)) == 12
    assert {s.value for s in PlanTaskStatus} == {
        "pending", "in_progress", "blocked", "completed", "cancelled", "skipped",
    }
    assert {d.value for d in PlanDependencyType} == {"blocking", "conditional", "soft_ordering"}
    assert len(list(PlanGateCategory)) == 11
    assert {l.value for l in GateRequirementLevel} == {"required", "conditional", "recommended", "unavailable"}
    assert {g.value for g in PlanGateStatus} == {"pending", "passed", "failed", "unavailable", "skipped"}
    assert {c.value for c in PlanConflictSeverity} == {"informational", "warning", "blocking"}
    assert {sc.value for sc in PlanScope} == {"single_decision", "snapshot_bundle"}
    assert len(list(TaskRollbackMode)) == 7

    # Rollback safety rules: hard_to_reverse requires irreversible_consequences + elevated human review
    with pytest.raises(ValidationError):
        _mk_rollback(reversibility_tier=ReversibilityTier.HARD_TO_REVERSE)
    with pytest.raises(ValidationError):
        _mk_rollback(
            reversibility_tier=ReversibilityTier.HARD_TO_REVERSE,
            irreversible_consequences=("API break for legacy callers.",),
            requires_elevated_human_review=False,
        )
    valid_hard_rb = _mk_rollback(
        reversibility_tier=ReversibilityTier.HARD_TO_REVERSE,
        rollback_mode=TaskRollbackMode.IRREVERSIBLE,
        irreversible_consequences=("Database drop cannot auto-revert.",),
        requires_elevated_human_review=True,
    )
    assert valid_hard_rb.execution_authorized is False

    # Newly generated gates can NEVER start as passed
    fam = build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["strat-1"],
        policy_id=DEFAULT_PLAN_POLICY_ID, policy_version=DEFAULT_PLAN_POLICY_VERSION,
    )
    pk = build_plan_key(plan_family_key=fam, plan_revision=1)
    gk = build_gate_key(plan_key=pk, gate_category=PlanGateCategory.UNIT_TEST, check_target="src/auth.py")
    gid = derive_gate_id(plan_key=pk, gate_key=gk)

    with pytest.raises(ValidationError):
        PlanValidationGateDraft(
            id=gid, gate_key=gk, gate_category=PlanGateCategory.UNIT_TEST,
            requirement_level=GateRequirementLevel.REQUIRED,
            initial_status=PlanGateStatus.PASSED,
            title="Unit test", description="Run unit tests", check_target="src/auth.py",
        )
    gate_ok = PlanValidationGateDraft(
        id=gid, gate_key=gk, gate_category=PlanGateCategory.UNIT_TEST,
        requirement_level=GateRequirementLevel.REQUIRED,
        initial_status=PlanGateStatus.PENDING,
        title="Unit test", description="Run unit tests", check_target="src/auth.py",
    )
    assert gate_ok.validation_completed is False
    with pytest.raises(ValidationError):
        gate_ok.initial_status = PlanGateStatus.PASSED  # type: ignore[misc]

    # Cross-repository, rejected/unselected strategy & missing provenance rejected in PlanCompositionInput
    with pytest.raises(ValidationError):
        _mk_strat_ref(selection_status=StrategySelectionStatus.CANDIDATE)
    with pytest.raises(ValidationError):
        _mk_strat_ref(eligibility_tier=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED)
    with pytest.raises(ValidationError):
        _mk_strat_ref(provenance_verified_count=0, provenance_total_count=1)
    with pytest.raises(ValidationError):
        _mk_strat_ref(supporting_evidence_ids=(), provenance_verified_count=0, provenance_total_count=0)

    cross_repo_ref = _mk_strat_ref(repository_id="repo-OTHER")
    with pytest.raises(ValidationError):
        PlanCompositionInput(
            repository_id="repo-1", snapshot_id="snap-1",
            plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1",),
            selected_strategy_ids=("strat-1",),
            strategies=(cross_repo_ref,),
        )
    with pytest.raises(ValidationError):
        PlanCompositionInput(
            repository_id="repo-1", snapshot_id="snap-1",
            plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1", "dec-2"),
            selected_strategy_ids=("strat-1",),
            strategies=(_mk_strat_ref(),),
        )

    # Collection cap: MAX_PLAN_TASKS = 40 enforced cleanly
    too_many_tasks = tuple(
        _mk_task(plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key=f"c-{i}")
        for i in range(MAX_PLAN_TASKS + 1)
    )
    pid = derive_plan_id(repository_id="repo-1", snapshot_id="snap-1", plan_key=pk)
    with pytest.raises(ValidationError):
        RemediationPlanDraft(
            id=pid, plan_family_key=fam, plan_key=pk, plan_revision=1,
            repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1",), selected_strategy_ids=("strat-1",),
            decision_outcomes=(DecisionOutcome.ACTION_REQUIRED.value,),
            status=PlanStatus.DRAFT, title="Cap test", summary="Too many tasks",
            tasks=too_many_tasks,
        )

    # Blocking conflicts cannot yield ready_for_review or approved plans
    blocker = PlanConflictRecord(
        conflict_code="PKG_CONFLICT", severity=PlanConflictSeverity.BLOCKING,
        involved_strategy_ids=("strat-1",), explanation="Conflicting selections",
        suggested_resolution="Reject one option.",
    )
    with pytest.raises(ValidationError):
        RemediationPlanDraft(
            id=pid, plan_family_key=fam, plan_key=pk, plan_revision=1,
            repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1",), selected_strategy_ids=("strat-1",),
            decision_outcomes=(DecisionOutcome.ACTION_REQUIRED.value,),
            status=PlanStatus.READY_FOR_REVIEW, title="Conflict", summary="Blocked",
            conflicts=(blocker,),
        )

    # Upstream posture gating: investigation_required / insufficient_evidence / monitor / no_action
    impl_task = _mk_task(plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="impl-1")
    with pytest.raises(ValidationError):
        RemediationPlanDraft(
            id=pid, plan_family_key=fam, plan_key=pk, plan_revision=1,
            repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1",), selected_strategy_ids=("strat-1",),
            decision_outcomes=(DecisionOutcome.INVESTIGATION_REQUIRED.value,),
            status=PlanStatus.DRAFT, title="Unsafe inv plan", summary="Must fail",
            tasks=(impl_task,),
        )
    test_char_task = _mk_task(plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key="char-1")
    with pytest.raises(ValidationError):
        RemediationPlanDraft(
            id=pid, plan_family_key=fam, plan_key=pk, plan_revision=1,
            repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
            engineering_decision_ids=("dec-1",), selected_strategy_ids=("strat-1",),
            decision_outcomes=(DecisionOutcome.INSUFFICIENT_EVIDENCE.value,),
            status=PlanStatus.DRAFT, title="Bad ins plan", summary="Only evidence/inv allowed",
            tasks=(test_char_task,),
        )
    inv_task = _mk_task(plan_key=pk, task_type=PlanTaskType.INVESTIGATION, consolidation_key="inv-1")
    inv_plan = RemediationPlanDraft(
        id=pid, plan_family_key=fam, plan_key=pk, plan_revision=1,
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=("dec-1",), selected_strategy_ids=("strat-1",),
        decision_outcomes=(DecisionOutcome.INVESTIGATION_REQUIRED.value,),
        status=PlanStatus.READY_FOR_REVIEW, title="Valid inv plan", summary="Safe inv posture",
        tasks=(inv_task, test_char_task),
    )
    assert inv_plan.execution_authorized is False
    assert inv_plan.requires_human_approval is True


# ======================================================================
# 3. Task Catalog Tests (Section 7 & 12.3)
# ======================================================================


def test_plan_task_catalog_uniqueness_strategy_grounding_and_immutability():
    templates = DEFAULT_PLAN_TASK_CATALOG.list_templates()
    assert isinstance(templates, tuple)
    assert DEFAULT_PLAN_TASK_CATALOG.taxonomy_version == DEFAULT_PLAN_TASK_CATALOG_VERSION

    # Unique template codes & non-empty validation gates where needed
    t_codes = [t.template_code for t in templates]
    assert len(t_codes) == len(set(t_codes))

    # Every Phase 5.5.2 strategy code has at least one template mapping cleanly
    strat_codes = {e.strategy_code for e in DEFAULT_STRATEGY_TAXONOMY_CATALOG.list_entries()}
    covered_codes = {t.strategy_code for t in templates}
    assert strat_codes == covered_codes

    dep_templates = DEFAULT_PLAN_TASK_CATALOG.get_for_strategy("STRAT-DEP-MAJOR-MIGRATION")
    assert [t.task_type for t in dep_templates] == [
        PlanTaskType.DEPENDENCY_PREPARATION,
        PlanTaskType.IMPLEMENTATION,
    ]
    assert DEFAULT_PLAN_TASK_CATALOG.get_template("UNKNOWN-TPL") is None
    with pytest.raises(PlanUnsupportedTemplateError):
        DEFAULT_PLAN_TASK_CATALOG.require_template("UNKNOWN-TPL")
    with pytest.raises(PlanUnsupportedStrategyError):
        DEFAULT_PLAN_TASK_CATALOG.require_for_strategy("STRAT-DOES-NOT-EXIST")

    # Duplicate template codes or ungrounded strategy code rejected
    sample = templates[0]
    with pytest.raises(ValueError):
        PlanTaskCatalog([sample, sample])
    bad_strat_tpl = PlanTaskTemplate(**{**sample.model_dump(), "template_code": "TPL-BAD", "strategy_code": "STRAT-NONE"})
    with pytest.raises(PlanUnsupportedStrategyError):
        PlanTaskCatalog([bad_strat_tpl])


# ======================================================================
# 4. Dependency Graph Engine Tests (Section 8, 9 & 12.4)
# ======================================================================


def test_plan_dependency_graph_waves_ordering_edges_and_rejections():
    fam = build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["strat-1"],
        policy_id=DEFAULT_PLAN_POLICY_ID, policy_version=DEFAULT_PLAN_POLICY_VERSION,
    )
    pk = build_plan_key(plan_family_key=fam, plan_revision=1)

    t_inv = _mk_task(plan_key=pk, task_type=PlanTaskType.INVESTIGATION, consolidation_key="inv")
    t_char = _mk_task(plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key="char", depends_on=(t_inv.task_key,))
    t_guard = _mk_task(plan_key=pk, task_type=PlanTaskType.CONFIGURATION, consolidation_key="guard", depends_on=(t_inv.task_key,))
    t_impl = _mk_task(
        plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="impl",
        depends_on=(t_char.task_key, t_guard.task_key),
    )
    t_reg = _mk_task(
        plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key="reg",
        depends_on=(t_impl.task_key,),
    )
    t_sec = _mk_task(
        plan_key=pk, task_type=PlanTaskType.SECURITY_VERIFICATION, consolidation_key="sec",
        depends_on=(t_reg.task_key,),
    )

    edges = [
        PlanDependencyEdge(upstream_task_key=t_inv.task_key, downstream_task_key=t_char.task_key, dependency_type=PlanDependencyType.BLOCKING, rationale="Investigation precedes characterization."),
        PlanDependencyEdge(upstream_task_key=t_inv.task_key, downstream_task_key=t_guard.task_key, dependency_type=PlanDependencyType.CONDITIONAL, rationale="Guard conditional on investigation."),
        # Soft-ordering hint between two Wave 1 peers: char and guard remain parallelizable in Wave 1 while ordering deterministic sequence!
        PlanDependencyEdge(upstream_task_key=t_char.task_key, downstream_task_key=t_guard.task_key, dependency_type=PlanDependencyType.SOFT_ORDERING, rationale="Prefer baseline test before config guard."),
        PlanDependencyEdge(upstream_task_key=t_char.task_key, downstream_task_key=t_impl.task_key, dependency_type=PlanDependencyType.BLOCKING, rationale="Characterization precedes implementation."),
        PlanDependencyEdge(upstream_task_key=t_guard.task_key, downstream_task_key=t_impl.task_key, dependency_type=PlanDependencyType.BLOCKING, rationale="Guard precedes implementation."),
        PlanDependencyEdge(upstream_task_key=t_impl.task_key, downstream_task_key=t_reg.task_key, dependency_type=PlanDependencyType.BLOCKING, rationale="Implementation precedes regression."),
        PlanDependencyEdge(upstream_task_key=t_reg.task_key, downstream_task_key=t_sec.task_key, dependency_type=PlanDependencyType.BLOCKING, rationale="Regression precedes security sign-off."),
    ]

    # Run twice with reversed input orders -> identical deterministic output
    res1 = PlanDependencyGraph.validate_and_order([t_sec, t_impl, t_inv, t_reg, t_guard, t_char], edges, expected_plan_key=pk)
    res2 = PlanDependencyGraph.validate_and_order([t_inv, t_char, t_guard, t_impl, t_reg, t_sec], list(reversed(edges)), expected_plan_key=pk)
    assert res1 == res2
    assert res1.is_acyclic is True

    # Verify Investigation -> Characterization -> Guard (soft-ordered in same wave 1!) -> Impl -> Reg -> Sec
    assert res1.ordered_task_keys == (
        t_inv.task_key,
        t_char.task_key,
        t_guard.task_key,
        t_impl.task_key,
        t_reg.task_key,
        t_sec.task_key,
    )
    assert res1.task_waves[t_inv.task_key] == 0
    assert res1.task_waves[t_char.task_key] == 1
    assert res1.task_waves[t_guard.task_key] == 1
    assert res1.task_waves[t_impl.task_key] == 2
    assert res1.task_waves[t_reg.task_key] == 3
    assert res1.task_waves[t_sec.task_key] == 4
    assert res1.parallel_groups[1] == (t_char.task_key, t_guard.task_key)
    assert res1.root_task_keys == (t_inv.task_key,)
    assert res1.leaf_task_keys == (t_sec.task_key,)

    # Self-loop rejection in PlanDependencyEdge and Graph
    with pytest.raises(ValidationError):
        PlanDependencyEdge(upstream_task_key=t_inv.task_key, downstream_task_key=t_inv.task_key, rationale="Self loop")

    # Duplicate edge rejection
    with pytest.raises(PlanGraphReferenceError):
        PlanDependencyGraph.validate_and_order([t_inv, t_char], [edges[0], edges[0]])

    # Dangling edge rejection
    with pytest.raises(PlanGraphReferenceError):
        PlanDependencyGraph.validate_and_order(
            [t_inv],
            [PlanDependencyEdge(upstream_task_key=t_inv.task_key, downstream_task_key=t_char.task_key, rationale="Dangling")],
        )

    # Cross-plan task rejection
    other_pk = build_plan_key(plan_family_key=fam, plan_revision=99)
    foreign_task = _mk_task(plan_key=other_pk, task_type=PlanTaskType.TESTING, consolidation_key="foreign")
    with pytest.raises(PlanGraphReferenceError):
        PlanDependencyGraph.validate_and_order([t_inv, foreign_task], (), expected_plan_key=pk)

    # Cycle detection (3-node cycle) raises PlanGraphCycleError with cycle_path
    t_a = _mk_task(plan_key=pk, task_type=PlanTaskType.DESIGN, consolidation_key="node-a")
    t_b = _mk_task(plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="node-b")
    t_c = _mk_task(plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key="node-c")
    cyclic_edges = [
        PlanDependencyEdge(upstream_task_key=t_a.task_key, downstream_task_key=t_b.task_key, rationale="edge a->b"),
        PlanDependencyEdge(upstream_task_key=t_b.task_key, downstream_task_key=t_c.task_key, rationale="edge b->c"),
        PlanDependencyEdge(upstream_task_key=t_c.task_key, downstream_task_key=t_a.task_key, rationale="edge c->a cycle"),
    ]
    with pytest.raises(PlanGraphCycleError) as exc_info:
        PlanDependencyGraph.validate_and_order([t_a, t_b, t_c], cyclic_edges)
    assert len(exc_info.value.cycle_path) == 4
    assert exc_info.value.cycle_path[0] == exc_info.value.cycle_path[-1]

    # Multiple independent roots + parallel Wave 0 + dangling depends_on_task_keys
    t_r1 = _mk_task(plan_key=pk, task_type=PlanTaskType.TESTING, consolidation_key="root-1")
    t_r2 = _mk_task(plan_key=pk, task_type=PlanTaskType.INVESTIGATION, consolidation_key="root-2")
    multi_root = PlanDependencyGraph.validate_and_order([t_r1, t_r2], ())
    assert multi_root.parallel_groups == ((t_r2.task_key, t_r1.task_key),)  # inv priority 20 < testing 70
    assert set(multi_root.root_task_keys) == {t_r1.task_key, t_r2.task_key}

    t_bad_dep = _mk_task(
        plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="bad-dep",
        depends_on=(t_r1.task_key,),
    )
    with pytest.raises(PlanGraphReferenceError):
        PlanDependencyGraph.validate_and_order([t_bad_dep], ())


# ======================================================================
# 5. Pure-Domain Safety Boundary Tests (Section 11 & 12.5)
# ======================================================================


def test_plan_domain_never_imports_db_or_touches_filesystem_or_phase7(monkeypatch):
    # Pure modules must NOT depend on sqlalchemy or remediation execution services at import/runtime
    plan_mod_names = (
        "backend.app.services.intelligence.plan_contracts",
        "backend.app.services.intelligence.plan_identity",
        "backend.app.services.intelligence.plan_task_catalog",
        "backend.app.services.intelligence.plan_dependency_graph",
    )
    for mod_name in plan_mod_names:
        mod = sys.modules[mod_name]
        assert not any("sqlalchemy" in str(k) for k in vars(mod).keys())

    def _forbidden(*args, **kwargs):
        raise AssertionError("Forbidden I/O or Phase 7 execution call inside pure plan domain!")

    monkeypatch.setattr(builtins, "open", _forbidden)
    monkeypatch.setattr(Path, "read_text", _forbidden)
    monkeypatch.setattr(PatchValidator, "validate", _forbidden)
    monkeypatch.setattr(SafePatchApplier, "apply_patch", _forbidden)
    monkeypatch.setattr(RemediationService, "create_proposal", _forbidden)
    monkeypatch.setattr(RemediationService, "apply_proposal", _forbidden)

    fam = build_plan_family_key(
        repository_id="repo-1", snapshot_id="snap-1", plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=["dec-1"], selected_strategy_ids=["strat-1"],
        policy_id=DEFAULT_PLAN_POLICY_ID, policy_version=DEFAULT_PLAN_POLICY_VERSION,
    )
    pk = build_plan_key(plan_family_key=fam, plan_revision=1)
    t1 = _mk_task(plan_key=pk, task_type=PlanTaskType.DESIGN, consolidation_key="des-1")
    t2 = _mk_task(plan_key=pk, task_type=PlanTaskType.IMPLEMENTATION, consolidation_key="impl-1", depends_on=(t1.task_key,))
    res = PlanDependencyGraph.validate_and_order(
        [t1, t2],
        [PlanDependencyEdge(upstream_task_key=t1.task_key, downstream_task_key=t2.task_key, rationale="design first")],
    )
    assert res.ordered_task_keys == (t1.task_key, t2.task_key)
