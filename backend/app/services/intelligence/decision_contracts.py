"""Domain contracts, enums, and DTOs for Phase 5.5.1 Engineering Decision Domain."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


DEFAULT_DECISION_POLICY_ID = "decision_policy"
DEFAULT_DECISION_POLICY_VERSION = "1.0.0"


class DecisionOutcome(str, Enum):
    """Strongly typed deterministic engineering decision outcomes."""

    ACTION_REQUIRED = "action_required"
    INVESTIGATION_REQUIRED = "investigation_required"
    MONITOR = "monitor"
    NO_ACTION = "no_action"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DecisionStatus(str, Enum):
    """Persistence lifecycle state for EngineeringDecision records."""

    ACTIVE = "active"
    OBSOLETE = "obsolete"


class DecisionConfidenceTier(str, Enum):
    """Qualitative confidence bands separated from risk magnitude."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class DecisionActorContext(BaseModel):
    """Trusted internal execution context compatible with future authenticated actors."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(default="system:decision_engine", min_length=1, max_length=128)
    actor_type: str = Field(default="system", min_length=1, max_length=32)

    @classmethod
    def system_default(cls) -> "DecisionActorContext":
        return cls(actor_id="system:decision_engine", actor_type="system")


class DecisionReasonItem(BaseModel):
    """One explicit, auditable rule reason explaining why a decision was reached."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    dimension: str  # "root_cause" | "risk" | "impact" | "completeness" | "remediation_context"
    statement: str
    weight_role: str  # "decisive" | "supporting" | "cautionary" | "blocking"


class ExistingRemediationContext(BaseModel):
    """Read-only snapshot summary of Phase 7 RemediationProposal state (never mutates proposals)."""

    model_config = ConfigDict(extra="forbid")

    proposals_found: int = 0
    applied_count: int = 0
    approved_count: int = 0
    validated_count: int = 0
    validation_failed_count: int = 0
    stale_count: int = 0
    rejected_count: int = 0
    proposal_ids: List[str] = Field(default_factory=list)
    summary: str = "No existing Phase 7 remediation proposals linked to supporting findings."


class DecisionImpactSnapshot(BaseModel):
    """Verified vs inferred impact summary consumed by DecisionPolicy without DB dependencies."""

    model_config = ConfigDict(extra="forbid")

    impact_analysis_id: Optional[str] = None
    primary_classification: str = "unknown"
    verified_direct_components: int = 0
    verified_indirect_components: int = 0
    inferred_or_unverified_reach: int = 0
    contextual_associations: int = 0
    affected_modules_count: int = 0
    affected_dependencies_count: int = 0
    max_propagation_depth: int = 0
    path_reliability_score: float = Field(default=0.0, ge=0.0, le=1.0)
    has_impact_assessment: bool = False


class DecisionEvaluationInput(BaseModel):
    """Pure, database-free input bundle evaluated deterministically by DecisionPolicy."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    root_cause_candidate_id: str
    candidate_type: str
    candidate_title: str
    candidate_status: str
    verification_status: str
    rca_confidence_score: float = Field(ge=0.0, le=1.0)
    evidence_chain_steps: int = 0
    competing_hypotheses_count: int = 0
    has_strong_or_plausible_alternative: bool = False
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    provenance_verified_count: int = 0
    provenance_total_count: int = 0

    risk_assessment_id: Optional[str] = None
    risk_tier: Optional[str] = None
    risk_magnitude_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    risk_confidence_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    source_max_severity: Optional[str] = None
    unknown_risk_factors: List[str] = Field(default_factory=list)
    priority_rank: int = 0

    impact: DecisionImpactSnapshot = Field(default_factory=DecisionImpactSnapshot)
    remediation_context: ExistingRemediationContext = Field(
        default_factory=ExistingRemediationContext
    )


class EngineeringDecisionDraft(BaseModel):
    """In-memory EngineeringDecision ready for idempotent persistence."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    root_cause_candidate_id: str
    impact_analysis_id: Optional[str] = None
    risk_assessment_id: Optional[str] = None
    intelligence_run_id: Optional[str] = None
    decision_key: str
    decision_outcome: DecisionOutcome
    status: DecisionStatus = DecisionStatus.ACTIVE
    title: str
    explanation: str
    decision_reasons: List[DecisionReasonItem] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    uncertainty_factors: List[str] = Field(default_factory=list)
    change_triggers: List[str] = Field(default_factory=list)
    decision_factors: Dict[str, Any] = Field(default_factory=dict)
    existing_remediation_context: ExistingRemediationContext = Field(
        default_factory=ExistingRemediationContext
    )
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_tier: DecisionConfidenceTier
    policy_id: str = DEFAULT_DECISION_POLICY_ID
    policy_version: str = DEFAULT_DECISION_POLICY_VERSION
    actor_id: str = "system:decision_engine"
    actor_type: str = "system"
    priority_rank: int = 0
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DecisionExecutionResult(BaseModel):
    """Summary returned by EngineeringDecisionService.evaluate_snapshot."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    policy_id: str
    policy_version: str
    persisted: bool
    root_causes_considered: int = 0
    active_decisions_count: int = 0
    reconciled_obsolete_count: int = 0
    rejected_cross_scope_count: int = 0
    counts_by_outcome: Dict[str, int] = Field(default_factory=dict)
    evaluated_at: datetime
