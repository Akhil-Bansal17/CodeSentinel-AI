"""Domain contracts, enums, and DTOs for Phase 5.4 Risk Prioritization."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


RISK_METHODOLOGY_VERSION = "risk_policy_v1.0.0"


class RiskTier(str, Enum):
    """Deterministic engineering attention & risk tiers."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNASSESSED = "unassessed"


class RiskStatus(str, Enum):
    """Lifecycle status for risk assessment records."""

    ACTIVE = "active"
    OBSOLETE = "obsolete"


class RiskConfidenceTier(str, Enum):
    """Qualitative epistemic certainty tier kept separate from RiskTier and magnitude."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class RiskContributingFactor(BaseModel):
    """Auditable per-factor contribution explaining how a risk tier was computed."""

    model_config = ConfigDict(extra="forbid")

    factor_id: str
    label: str
    raw_value: str
    normalized_value: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight: float = Field(ge=0.0, le=1.0)
    contribution: float
    source: str
    is_known: bool = True
    explanation: str


class RiskAssessmentDraft(BaseModel):
    """In-memory RiskAssessment ready for idempotent persistence and deterministic ranking."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    root_cause_candidate_id: str
    impact_analysis_id: Optional[str] = None
    intelligence_run_id: Optional[str] = None
    risk_key: str
    title: str
    status: RiskStatus = RiskStatus.ACTIVE
    risk_tier: RiskTier
    risk_magnitude_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    risk_confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_tier: RiskConfidenceTier
    priority_rank: int = 0
    priority_score: float = 0.0
    candidate_type: str
    verification_status: str
    source_max_severity: Optional[str] = None
    competing_hypotheses_count: int = 0
    contributing_factors: List[RiskContributingFactor] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    explanation: str
    limitations: str
    methodology_version: str = RISK_METHODOLOGY_VERSION
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RiskExecutionResult(BaseModel):
    """Execution summary returned by RiskAssessmentService.assess_snapshot."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    persisted: bool
    root_causes_considered: int = 0
    active_assessments_count: int = 0
    reconciled_obsolete_count: int = 0
    methodology_version: str = RISK_METHODOLOGY_VERSION
    evaluated_at: datetime
