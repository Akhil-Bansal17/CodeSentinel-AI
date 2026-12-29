"""Pure domain contracts, enums, and immutable DTOs for Phase 5.5.3a Remediation Plan."""

from enum import Enum
from typing import Any, Dict, FrozenSet, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.strategy_contracts import (
    ImplementationComplexityTier,
    RegressionRiskTier,
    ReversibilityTier,
    StrategyCategory,
    StrategyEligibilityTier,
    StrategyPhase7Compatibility,
    StrategySelectionStatus,
)

DEFAULT_PLAN_POLICY_ID = "plan_policy"
DEFAULT_PLAN_POLICY_VERSION = "1.0.0"
DEFAULT_PLAN_TASK_CATALOG_VERSION = "1.0.0"

MAX_PLAN_TASKS = 40
MAX_PLAN_STRATEGIES = 20
MAX_PLAN_GATES = 80
MAX_PLAN_CONFLICTS = 50
MAX_PLAN_EDGES = 120
MAX_PLAN_EVIDENCE_REFS = 200
MAX_PLAN_TEXT_ITEMS = 50


class PlanStatus(str, Enum):
    """Controlled lifecycle states for RemediationPlan revisions."""

    DRAFT = "draft"
    BLOCKED = "blocked"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"
    IN_PROGRESS = "in_progress"
    STALE = "stale"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"


class PlanTaskType(str, Enum):
    """Controlled engineering task categories decomposing selected strategies."""

    INVESTIGATION = "investigation"
    EVIDENCE_COLLECTION = "evidence_collection"
    DESIGN = "design"
    DEPENDENCY_PREPARATION = "dependency_preparation"
    IMPLEMENTATION = "implementation"
    CONFIGURATION = "configuration"
    TESTING = "testing"
    SECURITY_VERIFICATION = "security_verification"
    PERFORMANCE_VERIFICATION = "performance_verification"
    DOCUMENTATION = "documentation"
    DEPLOYMENT_PREPARATION = "deployment_preparation"
    POST_DEPLOYMENT_MONITORING = "post_deployment_monitoring"


class PlanTaskStatus(str, Enum):
    """Manual/programmatic tracking states prepared for plan task execution."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class PlanDependencyType(str, Enum):
    """Explicit DAG edge semantics distinguishing hard barriers from ordering hints."""

    BLOCKING = "blocking"
    CONDITIONAL = "conditional"
    SOFT_ORDERING = "soft_ordering"


class PlanGateCategory(str, Enum):
    """Controlled validation gate verification categories."""

    UNIT_TEST = "unit_test"
    INTEGRATION_TEST = "integration_test"
    REGRESSION_TEST = "regression_test"
    STATIC_ANALYSIS = "static_analysis"
    SECURITY_SCAN = "security_scan"
    DEPENDENCY_SCAN = "dependency_scan"
    PERFORMANCE_BENCHMARK = "performance_benchmark"
    ARCHITECTURE_CHECK = "architecture_check"
    CONFIGURATION_VALIDATION = "configuration_validation"
    DEPLOYMENT_VERIFICATION = "deployment_verification"
    MANUAL_VERIFICATION = "manual_verification"


class GateRequirementLevel(str, Enum):
    """Strictness classification of a validation gate."""

    REQUIRED = "required"
    CONDITIONAL = "conditional"
    RECOMMENDED = "recommended"
    UNAVAILABLE = "unavailable"


class PlanGateStatus(str, Enum):
    """Execution status of a validation gate (never auto-marked passed on creation)."""

    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    SKIPPED = "skipped"


class PlanConflictSeverity(str, Enum):
    """Severity of composition conflicts across selected strategies."""

    INFORMATIONAL = "informational"
    WARNING = "warning"
    BLOCKING = "blocking"


class PlanScope(str, Enum):
    """Explicit scope preventing accidental automatic cross-decision mixing."""

    SINGLE_DECISION = "single_decision"
    SNAPSHOT_BUNDLE = "snapshot_bundle"


class TaskRollbackMode(str, Enum):
    """Controlled rollback postures documenting recovery guidance without executing it."""

    NOT_APPLICABLE = "not_applicable"
    REVERT_CHANGE = "revert_change"
    RESTORE_PREVIOUS_STATE = "restore_previous_state"
    RESTORE_BACKUP = "restore_backup"
    COMPENSATING_ACTION = "compensating_action"
    MANUAL_RECOVERY = "manual_recovery"
    IRREVERSIBLE = "irreversible"


# Tie-breaker priority when dependencies and DAG waves leave equal readiness
PLAN_TASK_TYPE_PRIORITY: Dict[PlanTaskType, int] = {
    PlanTaskType.EVIDENCE_COLLECTION: 10,
    PlanTaskType.INVESTIGATION: 20,
    PlanTaskType.DESIGN: 30,
    PlanTaskType.DEPENDENCY_PREPARATION: 40,
    PlanTaskType.CONFIGURATION: 50,
    PlanTaskType.IMPLEMENTATION: 60,
    PlanTaskType.TESTING: 70,
    PlanTaskType.SECURITY_VERIFICATION: 80,
    PlanTaskType.PERFORMANCE_VERIFICATION: 90,
    PlanTaskType.DOCUMENTATION: 100,
    PlanTaskType.DEPLOYMENT_PREPARATION: 110,
    PlanTaskType.POST_DEPLOYMENT_MONITORING: 120,
}

CODE_MODIFYING_TASK_TYPES: FrozenSet[PlanTaskType] = frozenset(
    {
        PlanTaskType.DEPENDENCY_PREPARATION,
        PlanTaskType.IMPLEMENTATION,
        PlanTaskType.CONFIGURATION,
        PlanTaskType.DEPLOYMENT_PREPARATION,
    }
)


class PlanActorContext(BaseModel):
    """Trusted internal execution actor context compatible with future RBAC authentication."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_id: str = Field(default="system:plan_engine", min_length=1, max_length=128)
    actor_type: str = Field(default="system", min_length=1, max_length=32)

    @classmethod
    def system_default(cls) -> "PlanActorContext":
        return cls(actor_id="system:plan_engine", actor_type="system")


class TaskRollbackSpec(BaseModel):
    """Structured rollback instructions and irreversibility disclosures (non-executable)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reversibility_tier: ReversibilityTier
    rollback_mode: TaskRollbackMode
    recovery_instructions: str = Field(..., min_length=5, max_length=1500)
    verification_after_rollback: str = Field(..., min_length=5, max_length=1000)
    irreversible_consequences: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    backup_preconditions: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    requires_elevated_human_review: bool = False
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def _validate_irreversibility_and_mode(self) -> "TaskRollbackSpec":
        if (
            self.reversibility_tier == ReversibilityTier.HARD_TO_REVERSE
            or self.rollback_mode == TaskRollbackMode.IRREVERSIBLE
        ):
            if not self.irreversible_consequences:
                raise ValueError(
                    "Hard-to-reverse or irreversible tasks must explicitly declare irreversible_consequences."
                )
            if not self.requires_elevated_human_review:
                raise ValueError(
                    "Hard-to-reverse or irreversible tasks must require elevated human review."
                )
        if (
            self.rollback_mode == TaskRollbackMode.RESTORE_BACKUP
            and not self.backup_preconditions
        ):
            raise ValueError(
                "rollback_mode='restore_backup' must specify backup_preconditions."
            )
        return self


class PlanValidationGateDraft(BaseModel):
    """Immutable validation gate definition attached to a plan or specific task."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(..., min_length=1, max_length=36)
    gate_key: str = Field(..., min_length=64, max_length=64)
    gate_category: PlanGateCategory
    requirement_level: GateRequirementLevel
    initial_status: PlanGateStatus = PlanGateStatus.PENDING
    title: str = Field(..., min_length=3, max_length=256)
    description: str = Field(..., min_length=5, max_length=1000)
    check_target: str = Field(..., min_length=1, max_length=256)
    failure_behavior: str = Field(
        default="block_completion", min_length=1, max_length=64
    )
    associated_task_keys: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TASKS
    )
    supporting_evidence_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_EVIDENCE_REFS
    )
    triggering_conditions: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    unavailable_reason: Optional[str] = Field(default=None, max_length=1000)
    validation_completed: Literal[False] = False

    @model_validator(mode="after")
    def _validate_initial_gate_status(self) -> "PlanValidationGateDraft":
        if self.initial_status not in (PlanGateStatus.PENDING, PlanGateStatus.UNAVAILABLE):
            raise ValueError(
                f"Newly generated PlanValidationGateDraft must start as 'pending' or 'unavailable', not '{self.initial_status.value}'."
            )
        if (
            self.requirement_level == GateRequirementLevel.UNAVAILABLE
            and self.initial_status != PlanGateStatus.UNAVAILABLE
        ):
            raise ValueError(
                "Gate with requirement_level='unavailable' must have initial_status='unavailable'."
            )
        return self


class PlanConflictRecord(BaseModel):
    """Explicit composition or dependency conflict detected across selected strategies."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conflict_key: Optional[str] = Field(default=None, min_length=64, max_length=64)
    conflict_category: str = Field(default="general", min_length=1, max_length=48)
    conflict_code: str = Field(..., min_length=3, max_length=64)
    severity: PlanConflictSeverity
    involved_strategy_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    involved_decision_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_STRATEGIES
    )
    involved_task_keys: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TASKS
    )
    involved_gate_keys: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_GATES
    )
    target_component: Optional[str] = Field(default=None, max_length=512)
    explanation: str = Field(..., min_length=5, max_length=1500)
    evidence_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_EVIDENCE_REFS
    )
    suggested_resolution: str = Field(..., min_length=5, max_length=1000)
    auto_resolved: Literal[False] = False


class PlanDependencyEdge(BaseModel):
    """Directed edge in a RemediationPlan task dependency DAG."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    upstream_task_key: str = Field(..., min_length=64, max_length=64)
    downstream_task_key: str = Field(..., min_length=64, max_length=64)
    dependency_type: PlanDependencyType = PlanDependencyType.BLOCKING
    rationale: str = Field(..., min_length=5, max_length=512)

    @model_validator(mode="after")
    def _reject_self_loop(self) -> "PlanDependencyEdge":
        if self.upstream_task_key == self.downstream_task_key:
            raise ValueError("Task cannot depend on itself (self-dependency loop).")
        return self


class PlanStrategyInputRef(BaseModel):
    """Compact snapshot reference of a selected Phase 5.5.2 RemediationStrategy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    engineering_decision_id: str = Field(..., min_length=1, max_length=36)
    decision_outcome: str = Field(..., min_length=1, max_length=32)
    root_cause_candidate_id: Optional[str] = Field(default=None, max_length=36)
    strategy_id: str = Field(..., min_length=1, max_length=36)
    strategy_key: str = Field(..., min_length=64, max_length=64)
    strategy_code: str = Field(..., min_length=3, max_length=64)
    strategy_category: StrategyCategory
    eligibility_tier: StrategyEligibilityTier
    selection_status: StrategySelectionStatus
    selection_group_key: str = Field(..., min_length=1, max_length=128)
    requires_code_modification: bool = True
    supporting_evidence_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_EVIDENCE_REFS
    )
    provenance_verified_count: int = Field(default=0, ge=0)
    provenance_total_count: int = Field(default=0, ge=0)
    affected_files: Tuple[str, ...] = Field(default_factory=tuple, max_length=100)
    affected_modules: Tuple[str, ...] = Field(default_factory=tuple, max_length=100)
    affected_packages: Tuple[str, ...] = Field(default_factory=tuple, max_length=100)
    phase7_compatibility: StrategyPhase7Compatibility = Field(
        default_factory=StrategyPhase7Compatibility
    )

    @model_validator(mode="after")
    def _validate_strategy_admission_and_provenance(self) -> "PlanStrategyInputRef":
        if self.selection_status != StrategySelectionStatus.SELECTED:
            raise ValueError(
                f"Only 'selected' strategies may enter PlanCompositionInput (got '{self.selection_status.value}')."
            )
        if self.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED:
            raise ValueError(
                "Strategies with eligibility_tier='rejected_unsafe_or_unsupported' cannot enter a plan."
            )
        if self.provenance_verified_count > self.provenance_total_count:
            raise ValueError("provenance_verified_count cannot exceed provenance_total_count.")
        if self.provenance_total_count > 0 and self.provenance_verified_count < self.provenance_total_count:
            raise ValueError(
                "All supporting provenance links on an admitted strategy must be verified."
            )
        if (
            self.decision_outcome == DecisionOutcome.ACTION_REQUIRED.value
            and (len(self.supporting_evidence_ids) == 0 or self.provenance_verified_count == 0)
        ):
            raise ValueError(
                "Action-required strategies must include verified supporting_evidence_ids."
            )
        return self


class PlanCompositionInput(BaseModel):
    """Pure, database-free input bundle consumed to build a versioned RemediationPlan."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    plan_scope: PlanScope = PlanScope.SINGLE_DECISION
    engineering_decision_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    selected_strategy_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    strategies: Tuple[PlanStrategyInputRef, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    policy_id: str = Field(default=DEFAULT_PLAN_POLICY_ID, min_length=1, max_length=64)
    policy_version: str = Field(default=DEFAULT_PLAN_POLICY_VERSION, min_length=1, max_length=32)
    plan_revision: int = Field(default=1, ge=1)
    previous_plan_id: Optional[str] = Field(default=None, max_length=36)
    previous_plan_revision: Optional[int] = Field(default=None, ge=1)
    generation_context: Dict[str, Any] = Field(default_factory=dict)
    actor: PlanActorContext = Field(default_factory=PlanActorContext.system_default)

    @model_validator(mode="after")
    def _validate_scope_isolation_and_revision(self) -> "PlanCompositionInput":
        unique_decs = set(self.engineering_decision_ids)
        unique_strats = set(self.selected_strategy_ids)
        if len(unique_strats) != len(self.selected_strategy_ids):
            raise ValueError("selected_strategy_ids must not contain duplicates.")
        if self.plan_scope == PlanScope.SINGLE_DECISION and len(unique_decs) != 1:
            raise ValueError(
                "PlanScope.SINGLE_DECISION requires exactly one engineering_decision_id."
            )
        if self.previous_plan_revision is not None and self.previous_plan_revision >= self.plan_revision:
            raise ValueError(
                "previous_plan_revision must be strictly less than plan_revision."
            )

        strat_ids_from_refs = [s.strategy_id for s in self.strategies]
        if len(set(strat_ids_from_refs)) != len(strat_ids_from_refs):
            raise ValueError("Duplicate strategy entries in strategies collection.")
        if set(strat_ids_from_refs) != unique_strats:
            raise ValueError("strategies collection must match selected_strategy_ids exactly.")

        for s in self.strategies:
            if s.repository_id != self.repository_id:
                raise ValueError(
                    f"Cross-repository strategy '{s.strategy_id}' ({s.repository_id}) rejected for repository '{self.repository_id}'."
                )
            if s.snapshot_id != self.snapshot_id:
                raise ValueError(
                    f"Cross-snapshot strategy '{s.strategy_id}' ({s.snapshot_id}) rejected for snapshot '{self.snapshot_id}'."
                )
            if s.engineering_decision_id not in unique_decs:
                raise ValueError(
                    f"Strategy '{s.strategy_id}' references decision '{s.engineering_decision_id}' outside declared engineering_decision_ids."
                )
        return self


class PlanTaskDraft(BaseModel):
    """Immutable decomposed engineering task node within a RemediationPlan DAG."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(..., min_length=1, max_length=36)
    plan_key: str = Field(..., min_length=64, max_length=64)
    task_key: str = Field(..., min_length=64, max_length=64)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    task_type: PlanTaskType
    status: PlanTaskStatus = PlanTaskStatus.PENDING
    template_code: str = Field(..., min_length=3, max_length=64)
    consolidation_key: str = Field(..., min_length=3, max_length=256)

    title: str = Field(..., min_length=3, max_length=512)
    description: str = Field(..., min_length=5, max_length=3000)
    target_component: str = Field(..., min_length=1, max_length=512)
    target_file_path: Optional[str] = Field(default=None, max_length=1024)

    linked_strategy_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    engineering_decision_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    root_cause_candidate_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_STRATEGIES
    )
    supporting_evidence_ids: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_EVIDENCE_REFS
    )

    preconditions: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    expected_output: str = Field(..., min_length=5, max_length=1500)
    completion_criteria: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_TEXT_ITEMS
    )
    skip_consequence_explanation: str = Field(..., min_length=5, max_length=1000)
    risk_considerations: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )

    complexity_tier: ImplementationComplexityTier
    regression_risk_tier: RegressionRiskTier
    reversibility_tier: ReversibilityTier
    rollback_spec: TaskRollbackSpec

    validation_gate_keys: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=20
    )
    depends_on_task_keys: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TASKS
    )
    consolidation_reasons: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_STRATEGIES
    )
    is_blocking: bool = True
    sequence_order: int = Field(default=0, ge=0)
    dag_wave: int = Field(default=0, ge=0)

    phase7_compatibility: StrategyPhase7Compatibility = Field(
        default_factory=StrategyPhase7Compatibility
    )
    execution_authorized: Literal[False] = False


class RemediationPlanDraft(BaseModel):
    """Versioned immutable RemediationPlan composed from selected RemediationStrategies."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(..., min_length=1, max_length=36)
    plan_family_key: str = Field(..., min_length=64, max_length=64)
    plan_key: str = Field(..., min_length=64, max_length=64)
    plan_revision: int = Field(default=1, ge=1)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    plan_scope: PlanScope
    engineering_decision_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    selected_strategy_ids: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )
    decision_outcomes: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_STRATEGIES
    )

    status: PlanStatus = PlanStatus.DRAFT
    title: str = Field(..., min_length=3, max_length=512)
    summary: str = Field(..., min_length=5, max_length=3000)

    tasks: Tuple[PlanTaskDraft, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TASKS
    )
    dependency_edges: Tuple[PlanDependencyEdge, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_EDGES
    )
    validation_gates: Tuple[PlanValidationGateDraft, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_GATES
    )
    conflicts: Tuple[PlanConflictRecord, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_CONFLICTS
    )
    dag_waves: Tuple[Tuple[str, ...], ...] = Field(default_factory=tuple)

    policy_id: str = Field(default=DEFAULT_PLAN_POLICY_ID, min_length=1, max_length=64)
    policy_version: str = Field(default=DEFAULT_PLAN_POLICY_VERSION, min_length=1, max_length=32)
    task_catalog_version: str = Field(
        default=DEFAULT_PLAN_TASK_CATALOG_VERSION, min_length=1, max_length=32
    )
    actor_id: str = Field(default="system:plan_engine", min_length=1, max_length=128)
    actor_type: str = Field(default="system", min_length=1, max_length=32)
    execution_authorized: Literal[False] = False
    requires_human_approval: Literal[True] = True

    @model_validator(mode="after")
    def _validate_invariants_and_decision_posture_safety(self) -> "RemediationPlanDraft":
        has_blocking_conflict = any(
            c.severity == PlanConflictSeverity.BLOCKING for c in self.conflicts
        )
        if has_blocking_conflict and self.status in (
            PlanStatus.READY_FOR_REVIEW,
            PlanStatus.APPROVED,
            PlanStatus.IN_PROGRESS,
            PlanStatus.COMPLETED,
        ):
            raise ValueError(
                "A plan with blocking conflicts cannot enter ready_for_review, approved, in_progress, or completed state."
            )

        # Enforce strict upstream EngineeringDecision posture safety (Section 10):
        # never emit code-modifying implementation tasks when decision posture forbids correction.
        non_action_only = all(
            out
            in (
                DecisionOutcome.INVESTIGATION_REQUIRED.value,
                DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
                DecisionOutcome.MONITOR.value,
                DecisionOutcome.NO_ACTION.value,
            )
            for out in self.decision_outcomes
        )
        for task in self.tasks:
            if task.repository_id != self.repository_id or task.snapshot_id != self.snapshot_id:
                raise ValueError("Task repository/snapshot scope mismatch with parent plan.")
            if task.plan_key != self.plan_key:
                raise ValueError("Task plan_key does not match parent plan_key.")
            if non_action_only and task.task_type in CODE_MODIFYING_TASK_TYPES:
                raise ValueError(
                    f"Code-modifying task type '{task.task_type.value}' is forbidden under non-action decision posture {self.decision_outcomes}."
                )
            if (
                all(o == DecisionOutcome.INSUFFICIENT_EVIDENCE.value for o in self.decision_outcomes)
                and task.task_type not in (PlanTaskType.EVIDENCE_COLLECTION, PlanTaskType.INVESTIGATION)
            ):
                raise ValueError(
                    f"Task type '{task.task_type.value}' is forbidden under insufficient_evidence posture."
                )
            if (
                all(o == DecisionOutcome.NO_ACTION.value for o in self.decision_outcomes)
                and self.tasks
            ):
                raise ValueError("no_action decision posture must not generate active remediation tasks.")
        return self


class PlanCompositionResult(BaseModel):
    """Typed output container for pure plan composition & validation workflows."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan: RemediationPlanDraft
    policy_id: str
    policy_version: str
    task_catalog_version: str
    summary_reason: str = Field(..., min_length=5, max_length=1500)


class PlanTaskTemplate(BaseModel):
    """Immutable versioned task template mapping a Phase 5.5.2 strategy code to a controlled task."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    template_code: str = Field(..., min_length=3, max_length=64)
    strategy_code: str = Field(..., min_length=3, max_length=64)
    task_type: PlanTaskType
    title_template: str = Field(..., min_length=3, max_length=256)
    description_template: str = Field(..., min_length=10, max_length=2000)
    preconditions: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    required_evidence: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    expected_output: str = Field(..., min_length=5, max_length=1000)
    completion_criteria: Tuple[str, ...] = Field(
        ..., min_length=1, max_length=MAX_PLAN_TEXT_ITEMS
    )
    skip_consequence_template: str = Field(..., min_length=5, max_length=1000)
    complexity_tier: ImplementationComplexityTier
    regression_risk_tier: RegressionRiskTier
    reversibility_tier: ReversibilityTier
    rollback_mode: TaskRollbackMode
    rollback_instructions_template: str = Field(..., min_length=5, max_length=1500)
    rollback_verification_template: str = Field(..., min_length=5, max_length=1000)
    requires_elevated_human_review: bool = False
    validation_gate_categories: Tuple[PlanGateCategory, ...] = Field(
        default_factory=tuple, max_length=10
    )
    default_dependency_hints: Tuple[PlanTaskType, ...] = Field(
        default_factory=tuple, max_length=10
    )
    is_blocking: bool = True
    requires_code_modification: bool = True
    supports_phase7_proposal: bool = False
    applicability_constraints: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_PLAN_TEXT_ITEMS
    )
    taxonomy_version: str = Field(
        default=DEFAULT_PLAN_TASK_CATALOG_VERSION, min_length=1, max_length=32
    )


class PlanGraphResult(BaseModel):
    """Deterministic DAG validation, topological ordering, and wave grouping result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    validated_edges: Tuple[PlanDependencyEdge, ...] = Field(default_factory=tuple)
    ordered_task_keys: Tuple[str, ...] = Field(default_factory=tuple)
    task_waves: Dict[str, int] = Field(default_factory=dict)
    parallel_groups: Tuple[Tuple[str, ...], ...] = Field(default_factory=tuple)
    root_task_keys: Tuple[str, ...] = Field(default_factory=tuple)
    leaf_task_keys: Tuple[str, ...] = Field(default_factory=tuple)
    edge_counts_by_type: Dict[str, int] = Field(default_factory=dict)
    is_acyclic: Literal[True] = True
