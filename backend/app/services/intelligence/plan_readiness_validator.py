"""Deterministic Plan Readiness Validator for Phase 5.5.3b (Pure Domain Logic)."""

from enum import Enum
from typing import Dict, List, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.plan_conflict_detector import PlanConflictDetector
from backend.app.services.intelligence.plan_contracts import (
    CODE_MODIFYING_TASK_TYPES,
    GateRequirementLevel,
    MAX_PLAN_TASKS,
    PlanConflictSeverity,
    PlanGateStatus,
    PlanScope,
    PlanStatus,
    PlanStrategyInputRef,
    PlanTaskType,
    RemediationPlanDraft,
    TaskRollbackMode,
)
from backend.app.services.intelligence.plan_dependency_graph import (
    PlanDependencyGraph,
    PlanGraphCycleError,
    PlanGraphReferenceError,
)
from backend.app.services.intelligence.plan_identity import (
    build_plan_family_key,
    build_plan_key,
    derive_plan_id,
)
from backend.app.services.intelligence.strategy_contracts import (
    RegressionRiskTier,
    ReversibilityTier,
    StrategyEligibilityTier,
    StrategySelectionStatus,
)


class PlanReadinessOutcome(str, Enum):
    """Distinct plan readiness classifications separating reviewability from investigation."""

    READY_FOR_REVIEW = "ready_for_review"
    BLOCKED = "blocked"
    REQUIRES_INVESTIGATION = "requires_investigation"


class PlanReadinessFinding(BaseModel):
    """Structured diagnostic explaining a blocking, warning, or informational readiness check."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    finding_code: str = Field(..., min_length=3, max_length=64)
    dimension: str = Field(..., min_length=2, max_length=48)
    severity: PlanConflictSeverity
    message: str = Field(..., min_length=5, max_length=1500)
    affected_task_keys: Tuple[str, ...] = Field(default_factory=tuple)
    affected_strategy_ids: Tuple[str, ...] = Field(default_factory=tuple)
    affected_gate_keys: Tuple[str, ...] = Field(default_factory=tuple)
    remediation_hint: str = Field(..., min_length=5, max_length=1000)


class PlanReadinessReport(BaseModel):
    """Structured readiness report evaluating whether a RemediationPlan can enter review."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_key: str
    plan_revision: int
    recommended_status: PlanStatus
    readiness_outcome: PlanReadinessOutcome
    is_ready_for_review: bool
    corrective_action_permitted: bool
    findings: Tuple[PlanReadinessFinding, ...] = Field(default_factory=tuple)
    blocking_count: int = 0
    warning_count: int = 0
    informational_count: int = 0
    summary: str


_SEV_ORDER: Dict[PlanConflictSeverity, int] = {
    PlanConflictSeverity.BLOCKING: 0,
    PlanConflictSeverity.WARNING: 1,
    PlanConflictSeverity.INFORMATIONAL: 2,
}


class PlanReadinessValidator:
    """Validates a composed RemediationPlanDraft across 14 deterministic safety and completeness checks."""

    @classmethod
    def validate(
        cls,
        plan: RemediationPlanDraft,
        *,
        strategies: Sequence[PlanStrategyInputRef] = (),
    ) -> PlanReadinessReport:
        findings: List[PlanReadinessFinding] = []

        # 1. Plan scope & identity consistency
        if plan.plan_scope == PlanScope.SINGLE_DECISION and len(set(plan.engineering_decision_ids)) != 1:
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_INVALID_SINGLE_DECISION_SCOPE",
                    dimension="scope_identity",
                    severity=PlanConflictSeverity.BLOCKING,
                    message="Single-decision plan must reference exactly one EngineeringDecision.",
                    remediation_hint="Use PlanScope.SNAPSHOT_BUNDLE when coordinating multiple decisions.",
                )
            )
        try:
            expected_fam = build_plan_family_key(
                repository_id=plan.repository_id,
                snapshot_id=plan.snapshot_id,
                plan_scope=plan.plan_scope,
                engineering_decision_ids=plan.engineering_decision_ids,
                selected_strategy_ids=plan.selected_strategy_ids,
                policy_id=plan.policy_id,
                policy_version=plan.policy_version,
            )
            expected_pk = build_plan_key(
                plan_family_key=expected_fam,
                plan_revision=plan.plan_revision,
            )
            expected_pid = derive_plan_id(
                repository_id=plan.repository_id,
                snapshot_id=plan.snapshot_id,
                plan_key=expected_pk,
            )
            if (
                plan.plan_family_key != expected_fam
                or plan.plan_key != expected_pk
                or plan.id != expected_pid
            ):
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_IDENTITY_MISMATCH",
                        dimension="scope_identity",
                        severity=PlanConflictSeverity.BLOCKING,
                        message="Plan id/plan_key/plan_family_key does not match deterministic SHA-256/UUIDv5 derivation.",
                        remediation_hint="Derive all plan identifiers exclusively via plan_identity helpers.",
                    )
                )
        except ValueError as exc:
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_IDENTITY_INVALID",
                    dimension="scope_identity",
                    severity=PlanConflictSeverity.BLOCKING,
                    message=str(exc),
                    remediation_hint="Provide valid non-empty scope and policy identifiers.",
                )
            )

        # 2. Policy & taxonomy version metadata consistency
        if not plan.policy_id.strip() or not plan.policy_version.strip() or not plan.task_catalog_version.strip():
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_MISSING_POLICY_PROVENANCE",
                    dimension="policy_version",
                    severity=PlanConflictSeverity.BLOCKING,
                    message="Plan policy_id, policy_version, or task_catalog_version is missing.",
                    remediation_hint="Attach explicit policy and catalog version identifiers.",
                )
            )

        # 3 & 4. Strategy eligibility, repo/snapshot scope & decision posture checks
        is_investigation_posture = all(
            o in (DecisionOutcome.INVESTIGATION_REQUIRED.value, DecisionOutcome.INSUFFICIENT_EVIDENCE.value)
            for o in plan.decision_outcomes
        )
        is_no_action_posture = all(
            o == DecisionOutcome.NO_ACTION.value for o in plan.decision_outcomes
        )

        if is_no_action_posture:
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_NO_ACTION_DECISION_BLOCKED",
                    dimension="decision_eligibility",
                    severity=PlanConflictSeverity.BLOCKING,
                    message="EngineeringDecision posture is 'no_action'; corrective remediation planning is prohibited.",
                    remediation_hint="Do not compose remediation plans for 'no_action' decisions.",
                )
            )

        for s in strategies:
            if s.repository_id != plan.repository_id or s.snapshot_id != plan.snapshot_id:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_CROSS_SCOPE_STRATEGY",
                        dimension="repository_snapshot",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Strategy '{s.strategy_id}' does not belong to plan repository/snapshot.",
                        affected_strategy_ids=(s.strategy_id,),
                        remediation_hint="Include only strategies scoped to the target repository and snapshot.",
                    )
                )
            if s.selection_status != StrategySelectionStatus.SELECTED:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_UNSELECTED_STRATEGY",
                        dimension="strategy_eligibility",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Strategy '{s.strategy_code}' has selection_status='{s.selection_status.value}' instead of 'selected'.",
                        affected_strategy_ids=(s.strategy_id,),
                        remediation_hint="Select the strategy explicitly before composing a plan.",
                    )
                )
            if s.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_REJECTED_STRATEGY_FORBIDDEN",
                        dimension="strategy_eligibility",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Strategy '{s.strategy_code}' is marked rejected_unsafe_or_unsupported.",
                        affected_strategy_ids=(s.strategy_id,),
                        remediation_hint="Remove unsafe strategy from selection.",
                    )
                )
            if s.provenance_total_count > 0 and s.provenance_verified_count < s.provenance_total_count:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_UNVERIFIED_STRATEGY_PROVENANCE",
                        dimension="provenance",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Strategy '{s.strategy_code}' relies on unverified evidence provenance links.",
                        affected_strategy_ids=(s.strategy_id,),
                        remediation_hint="Re-verify evidence provenance before planning.",
                    )
                )

        # 5 & 6. Task completeness & provenance checks
        if not plan.tasks and not is_no_action_posture:
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_EMPTY_TASK_SET",
                    dimension="task_completeness",
                    severity=PlanConflictSeverity.BLOCKING,
                    message="Plan contains zero engineering tasks and cannot enter review.",
                    remediation_hint="Verify upstream strategy mappings or conflict blockers preventing task generation.",
                )
            )
        if len(plan.tasks) > MAX_PLAN_TASKS:
            findings.append(
                PlanReadinessFinding(
                    finding_code="READINESS_TASK_LIMIT_EXCEEDED",
                    dimension="limits",
                    severity=PlanConflictSeverity.BLOCKING,
                    message=f"Plan has {len(plan.tasks)} tasks exceeding MAX_PLAN_TASKS={MAX_PLAN_TASKS}.",
                    remediation_hint="Split selected strategies into separate snapshot-scoped plans.",
                )
            )

        has_action_strategy = any(
            o == DecisionOutcome.ACTION_REQUIRED.value for o in plan.decision_outcomes
        )
        for task in plan.tasks:
            if not task.linked_strategy_ids or not task.engineering_decision_ids:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_TASK_MISSING_PROVENANCE",
                        dimension="provenance",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Task '{task.title}' lacks linked strategy or decision provenance.",
                        affected_task_keys=(task.task_key,),
                        remediation_hint="Bind every task to at least one strategy and decision.",
                    )
                )
            if (
                has_action_strategy
                and task.task_type in CODE_MODIFYING_TASK_TYPES
                and not task.supporting_evidence_ids
            ):
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_TASK_MISSING_EVIDENCE",
                        dimension="provenance",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Code-modifying task '{task.title}' has empty supporting_evidence_ids.",
                        affected_task_keys=(task.task_key,),
                        affected_strategy_ids=task.linked_strategy_ids,
                        remediation_hint="Attach verified supporting evidence before authorizing code work.",
                    )
                )

            # 12. Rollback & safety validation per task
            rb = task.rollback_spec
            if (
                task.task_type in CODE_MODIFYING_TASK_TYPES
                and rb.rollback_mode == TaskRollbackMode.NOT_APPLICABLE
            ):
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_CODE_TASK_MISSING_ROLLBACK",
                        dimension="rollback",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=(
                            f"Code-modifying task '{task.title}' cannot claim rollback_mode='not_applicable'."
                        ),
                        affected_task_keys=(task.task_key,),
                        remediation_hint="Specify concrete revert/restore/manual recovery instructions.",
                    )
                )
            if (
                task.regression_risk_tier == RegressionRiskTier.HIGH
                or task.reversibility_tier == ReversibilityTier.HARD_TO_REVERSE
                or rb.rollback_mode == TaskRollbackMode.IRREVERSIBLE
            ) and not rb.requires_elevated_human_review:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_HIGH_RISK_MISSING_ELEVATED_REVIEW",
                        dimension="rollback",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=(
                            f"High-risk or hard-to-reverse task '{task.title}' lacks elevated human review flag."
                        ),
                        affected_task_keys=(task.task_key,),
                        remediation_hint="Enable requires_elevated_human_review and document irreversible effects.",
                    )
                )
            if rb.rollback_mode == TaskRollbackMode.MANUAL_RECOVERY:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_MANUAL_RECOVERY_NOTICE",
                        dimension="rollback",
                        severity=PlanConflictSeverity.WARNING,
                        message=f"Task '{task.title}' requires manual recovery if reverted.",
                        affected_task_keys=(task.task_key,),
                        remediation_hint="Review manual rollback steps before approving plan.",
                    )
                )

        # 7 & 8. Dependency graph validation
        if plan.tasks:
            try:
                PlanDependencyGraph.validate_and_order(
                    plan.tasks,
                    plan.dependency_edges,
                    expected_plan_key=plan.plan_key,
                )
            except (PlanGraphCycleError, PlanGraphReferenceError) as exc:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_INVALID_DEPENDENCY_GRAPH",
                        dimension="dependency_graph",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=str(exc),
                        remediation_hint="Resolve cyclic, dangling, or cross-plan task dependencies.",
                    )
                )

        # 9, 10, 11. Run full conflict detector (covers conflicts + validation gates + conditional/unavailable rules)
        detected_conflicts = PlanConflictDetector.detect_plan_conflicts(
            plan,
            strategies=strategies,
            pre_existing_conflicts=plan.conflicts,
        )
        for c in detected_conflicts:
            findings.append(
                PlanReadinessFinding(
                    finding_code=c.conflict_code,
                    dimension=f"conflict:{c.conflict_category}",
                    severity=c.severity,
                    message=c.explanation,
                    affected_task_keys=c.involved_task_keys,
                    affected_strategy_ids=c.involved_strategy_ids,
                    affected_gate_keys=c.involved_gate_keys,
                    remediation_hint=c.suggested_resolution,
                )
            )

        # Explicitly verify no gate claims completion / passed state on readiness review
        for gate in plan.validation_gates:
            if gate.initial_status == PlanGateStatus.PASSED or gate.validation_completed:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_PREMATURE_PASSED_GATE",
                        dimension="validation_gates",
                        severity=PlanConflictSeverity.BLOCKING,
                        message=f"Validation gate '{gate.title}' cannot claim passed/completed status before execution.",
                        affected_gate_keys=(gate.gate_key,),
                        remediation_hint="Reset newly generated validation gate initial_status to 'pending'.",
                    )
                )
            elif gate.initial_status == PlanGateStatus.UNAVAILABLE and gate.unavailable_reason:
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_GATE_UNAVAILABLE_DISCLOSURE",
                        dimension="validation_gates",
                        severity=PlanConflictSeverity.WARNING,
                        message=f"Validation gate '{gate.title}' is unavailable: {gate.unavailable_reason}",
                        affected_gate_keys=(gate.gate_key,),
                        remediation_hint="Verify manual or external CI coverage substitutes for unavailable tooling.",
                    )
                )
            elif (
                gate.requirement_level == GateRequirementLevel.RECOMMENDED
                and gate.failure_behavior == "block_downstream"
            ):
                findings.append(
                    PlanReadinessFinding(
                        finding_code="READINESS_RECOMMENDED_GATE_OVERBLOCK",
                        dimension="validation_gates",
                        severity=PlanConflictSeverity.INFORMATIONAL,
                        message=f"Recommended gate '{gate.title}' is configured with block_downstream behavior.",
                        affected_gate_keys=(gate.gate_key,),
                        remediation_hint="Confirm whether gate should be promoted to 'required'.",
                    )
                )

        deduped_findings = tuple(
            sorted(
                findings,
                key=lambda f: (
                    _SEV_ORDER.get(f.severity, 99),
                    f.dimension,
                    f.finding_code,
                    f.message,
                ),
            )
        )
        blocking_count = sum(
            1 for f in deduped_findings if f.severity == PlanConflictSeverity.BLOCKING
        )
        warning_count = sum(
            1 for f in deduped_findings if f.severity == PlanConflictSeverity.WARNING
        )
        info_count = sum(
            1 for f in deduped_findings if f.severity == PlanConflictSeverity.INFORMATIONAL
        )

        if blocking_count > 0:
            readiness_outcome = PlanReadinessOutcome.BLOCKED
            recommended_status = PlanStatus.BLOCKED
            is_ready = False
            corrective_ok = False
            summary = (
                f"Plan is BLOCKED by {blocking_count} blocking readiness finding(s) "
                f"({warning_count} warning(s), {info_count} informational)."
            )
        elif is_investigation_posture:
            readiness_outcome = PlanReadinessOutcome.REQUIRES_INVESTIGATION
            recommended_status = PlanStatus.READY_FOR_REVIEW
            is_ready = True
            corrective_ok = False
            summary = (
                f"Plan requires investigation before corrective work: {len(plan.tasks)} investigation/verification "
                f"task(s) ready for review ({warning_count} warning(s), {info_count} informational)."
            )
        else:
            readiness_outcome = PlanReadinessOutcome.READY_FOR_REVIEW
            recommended_status = PlanStatus.READY_FOR_REVIEW
            is_ready = True
            corrective_ok = any(t.task_type in CODE_MODIFYING_TASK_TYPES for t in plan.tasks)
            summary = (
                f"Plan is READY FOR REVIEW with {len(plan.tasks)} task(s) across {len(plan.dag_waves)} DAG wave(s) "
                f"({warning_count} warning(s), {info_count} informational); awaiting explicit human approval."
            )

        return PlanReadinessReport(
            plan_key=plan.plan_key,
            plan_revision=plan.plan_revision,
            recommended_status=recommended_status,
            readiness_outcome=readiness_outcome,
            is_ready_for_review=is_ready,
            corrective_action_permitted=corrective_ok,
            findings=deduped_findings,
            blocking_count=blocking_count,
            warning_count=warning_count,
            informational_count=info_count,
            summary=summary,
        )
