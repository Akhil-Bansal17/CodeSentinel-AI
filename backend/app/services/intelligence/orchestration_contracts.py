"""Typed Domain Contracts for Phase 5.5.4 Intelligence-to-Planning Orchestration."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.services.intelligence.decision_contracts import (
    DEFAULT_DECISION_POLICY_ID,
    DEFAULT_DECISION_POLICY_VERSION,
)
from backend.app.services.intelligence.plan_contracts import (
    DEFAULT_PLAN_POLICY_ID,
    DEFAULT_PLAN_POLICY_VERSION,
    PlanActorContext,
    PlanScope,
)
from backend.app.services.intelligence.strategy_contracts import (
    DEFAULT_STRATEGY_POLICY_ID,
    DEFAULT_STRATEGY_POLICY_VERSION,
)


class IntelligenceExecutionMode(str, Enum):
    """Explicit execution scope modes preserving backward compatibility with Phase 4."""

    INTELLIGENCE_ONLY = "intelligence_only"
    STRATEGY_ENABLED = "strategy_enabled"
    PLANNING_ENABLED = "planning_enabled"
    FULL_PIPELINE = "full_pipeline"


class OrchestrationStageStatus(str, Enum):
    """Execution outcome of an individual pipeline stage."""

    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class OverallOrchestrationStatus(str, Enum):
    """Top-level operational outcome across all pipeline stages."""

    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class StageErrorRecord(BaseModel):
    """Structured failure entry pinpointing which orchestration stage failed and why."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage_name: str = Field(..., min_length=1, max_length=64)
    error_code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=1500)
    recoverable: bool = True


class PersistedDecisionRef(BaseModel):
    """Compact reference to a persisted EngineeringDecision without duplicating evidence payloads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: str
    decision_key: str
    decision_outcome: str
    status: str
    root_cause_candidate_id: str
    policy_id: str
    policy_version: str


class PersistedStrategyRef(BaseModel):
    """Compact reference to a persisted RemediationStrategy respecting selection/rejection state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy_id: str
    strategy_key: str
    strategy_code: str
    strategy_category: str
    engineering_decision_id: str
    eligibility_tier: str
    selection_status: str
    selection_group_key: str
    status: str
    policy_id: str
    policy_version: str


class PersistedPlanRef(BaseModel):
    """Compact reference distinguishing operational persistence from plan readiness/blocking state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: str
    plan_family_key: str
    plan_identity_key: str
    revision_id: str
    revision_number: int
    plan_scope: str
    status: str
    readiness_outcome: str
    is_blocked: bool
    idempotent_hit: bool
    engineering_decision_ids: Tuple[str, ...] = Field(default_factory=tuple)
    selected_strategy_ids: Tuple[str, ...] = Field(default_factory=tuple)
    tasks_count: int = 0
    dependencies_count: int = 0
    gates_count: int = 0
    conflicts_count: int = 0
    readiness_findings_count: int = 0
    policy_id: str
    policy_version: str


class OrchestrationStageResult(BaseModel):
    """Structured telemetry and outcome record for one orchestration stage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage_name: str
    status: OrchestrationStageStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_ms: float = 0.0
    reused_existing: bool = False
    policy_id: Optional[str] = None
    policy_version: Optional[str] = None
    warnings: Tuple[str, ...] = Field(default_factory=tuple)
    errors: Tuple[StageErrorRecord, ...] = Field(default_factory=tuple)
    metrics: Dict[str, Any] = Field(default_factory=dict)


class PipelineExecutionOptions(BaseModel):
    """Validated options controlling execution mode, policy versions, and explicit bundle scope."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_mode: IntelligenceExecutionMode = IntelligenceExecutionMode.INTELLIGENCE_ONLY
    include_decisions_in_intelligence_only: bool = False
    reuse_existing_upstream: bool = True
    plan_scope: PlanScope = PlanScope.SINGLE_DECISION
    snapshot_bundle_decision_ids: Optional[Tuple[str, ...]] = None
    carry_over_completed_tasks: bool = True
    revision_reason: str = Field(
        default="Orchestrated remediation plan composition.",
        min_length=5,
        max_length=1000,
    )
    decision_policy_id: str = Field(default=DEFAULT_DECISION_POLICY_ID, min_length=1, max_length=64)
    decision_policy_version: str = Field(
        default=DEFAULT_DECISION_POLICY_VERSION, min_length=1, max_length=32
    )
    strategy_policy_id: str = Field(default=DEFAULT_STRATEGY_POLICY_ID, min_length=1, max_length=64)
    strategy_policy_version: str = Field(
        default=DEFAULT_STRATEGY_POLICY_VERSION, min_length=1, max_length=32
    )
    plan_policy_id: str = Field(default=DEFAULT_PLAN_POLICY_ID, min_length=1, max_length=64)
    plan_policy_version: str = Field(
        default=DEFAULT_PLAN_POLICY_VERSION, min_length=1, max_length=32
    )
    actor: PlanActorContext = Field(default_factory=PlanActorContext.system_default)
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def _validate_explicit_bundle_contract(self) -> "PipelineExecutionOptions":
        if (
            self.snapshot_bundle_decision_ids is not None
            and self.plan_scope != PlanScope.SNAPSHOT_BUNDLE
        ):
            raise ValueError(
                "snapshot_bundle_decision_ids requires explicit plan_scope='snapshot_bundle'."
            )
        return self


class PipelineOrchestrationResult(BaseModel):
    """Unified structured result covering intelligence, decision, strategy, and planning stages."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    orchestration_id: str
    intelligence_run_id: Optional[str] = None
    repository_id: str
    snapshot_id: str
    execution_mode: IntelligenceExecutionMode
    overall_status: OverallOrchestrationStatus
    intelligence_stage: OrchestrationStageResult
    decision_stage: OrchestrationStageResult
    strategy_stage: OrchestrationStageResult
    planning_stage: OrchestrationStageResult
    decision_refs: Tuple[PersistedDecisionRef, ...] = Field(default_factory=tuple)
    strategy_refs: Tuple[PersistedStrategyRef, ...] = Field(default_factory=tuple)
    plan_refs: Tuple[PersistedPlanRef, ...] = Field(default_factory=tuple)
    warnings: Tuple[str, ...] = Field(default_factory=tuple)
    errors: Tuple[StageErrorRecord, ...] = Field(default_factory=tuple)
    partial_completion: bool = False
    has_blocked_plans: bool = False
    has_ready_plans: bool = False
    retry_count: int = 0
    started_at: datetime
    completed_at: datetime
    duration_ms: float = 0.0
    execution_authorized: Literal[False] = False
