"""Domain contracts, enums, and DTOs for Phase 5.3 Root Cause Analysis (RCA)."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class RootCauseCandidateType(str, Enum):
    """Supported deterministic RCA candidate classifications."""

    DEPENDENCY_ORIGIN = "dependency_origin"
    ARCHITECTURAL_DEPENDENCY = "architectural_dependency"
    SHARED_SYMBOL_DEFECT_CLUSTER = "shared_symbol_defect_cluster"
    CROSS_ENGINE_FAILURE_CHAIN = "cross_engine_failure_chain"
    EVIDENCE_GAP = "insufficient_evidence_gap"


class RootCauseStatus(str, Enum):
    """Lifecycle states preserving rejection history and obsolete reconciliation."""

    PROPOSED = "proposed"
    UNDER_INVESTIGATION = "under_investigation"
    SUPPORTED = "supported"
    REJECTED = "rejected"
    OBSOLETE = "obsolete"


class VerificationStatus(str, Enum):
    """Explicit epistemic verification status kept strictly separate from confidence."""

    UNVERIFIED = "unverified"
    PARTIALLY_VERIFIED = "partially_verified"
    EVIDENCE_SUPPORTED = "evidence_supported"
    INDEPENDENTLY_VERIFIED = "independently_verified"
    CONTRADICTED = "contradicted"


class RCAConfidenceTier(str, Enum):
    """Coarse qualitative bands derived reproducibly from RCA confidence score."""

    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class RootCauseEvidenceRole(str, Enum):
    """Explicit role connecting an intelligence evidence record to an RCA candidate."""

    PRIMARY_SUPPORT = "primary_support"
    SECONDARY_SUPPORT = "secondary_support"
    SYMPTOM = "symptom"
    CONTRADICTING = "contradicting"
    CONTEXTUAL = "contextual"
    VERIFICATION = "verification"


class CausalGraphRelationshipClass(str, Enum):
    """Strictly enforces separation of verified facts from evidence links and causal hypotheses."""

    VERIFIED_RELATIONSHIP = "verified_relationship"
    EVIDENCE_ASSOCIATION = "evidence_association"
    HYPOTHESIZED_CAUSAL = "hypothesized_causal"


class EvidenceChainStep(BaseModel):
    """One inspectable reasoning step separating observation, structure, inference, and unknowns."""

    model_config = ConfigDict(extra="forbid")

    step_order: int
    step_kind: str  # "observed" | "verified_structure" | "inferred_hypothesis" | "unknown_gap"
    statement: str
    evidence_ids: List[str] = Field(default_factory=list)
    entity_ids: List[str] = Field(default_factory=list)
    rule_id: Optional[str] = None


class AlternativeHypothesisItem(BaseModel):
    """Competing explanation with supporting/contradicting evidence and distinguishing checks."""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str
    title: str
    description: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    relative_support: str  # "stronger" | "plausible" | "weaker" | "insufficient_evidence"
    distinguishing_evidence_needed: str


class CausalGraphNode(BaseModel):
    """Node inside a bounded snapshot-scoped CausalEvidenceGraph."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    node_type: str  # "entity" | "evidence" | "correlation_group" | "hypothesis"
    label: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class CausalGraphEdge(BaseModel):
    """Directed edge strictly tagged as verified, evidence_association, or hypothesized_causal."""

    model_config = ConfigDict(extra="forbid")

    source_node_id: str
    target_node_id: str
    relationship_class: CausalGraphRelationshipClass
    relationship_type: str
    description: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    rule_id: Optional[str] = None
    confidence_assessment: Optional[float] = None
    verification_status: Optional[str] = None


class CausalEvidenceGraphSnapshot(BaseModel):
    """Bounded, cycle-safe causal graph snapshot serialized with a RootCauseCandidate."""

    model_config = ConfigDict(extra="forbid")

    nodes: List[CausalGraphNode] = Field(default_factory=list)
    verified_relationships: List[CausalGraphEdge] = Field(default_factory=list)
    evidence_associations: List[CausalGraphEdge] = Field(default_factory=list)
    hypothesized_causal_relationships: List[CausalGraphEdge] = Field(default_factory=list)
    traversal_depth_limit: int = 3
    truncated: bool = False


class RootCauseRuleDefinition(BaseModel):
    """Metadata specifying a deterministic RCA investigation rule."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    rule_version: str = "1.0.0"
    name: str
    description: str
    candidate_type: RootCauseCandidateType
    supported_evidence_categories: List[str] = Field(default_factory=list)
    required_relationship_conditions: List[str] = Field(default_factory=list)
    supporting_evidence_requirements: List[str] = Field(default_factory=list)
    contradicting_evidence_conditions: List[str] = Field(default_factory=list)
    confidence_method: str
    max_confidence: float = Field(ge=0.0, le=1.0)
    limitations_template: str


class RCAConfidenceAssessment(BaseModel):
    """Deterministic, reproducible RCA confidence evaluation with missing/contradiction penalties."""

    model_config = ConfigDict(extra="forbid")

    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_tier: RCAConfidenceTier
    confidence_method: str
    factors: Dict[str, float] = Field(default_factory=dict)
    independent_support_count: int = 0
    duplicate_support_ignored: int = 0
    contradicting_count: int = 0
    missing_evidence_penalty: float = 0.0
    contradiction_penalty: float = 0.0
    rationale: str


class RootCauseEvidenceDraft(BaseModel):
    """In-memory evidence link connecting an evidence item to a RootCauseCandidate."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    entity_id: Optional[str] = None
    evidence_role: RootCauseEvidenceRole
    support_strength: float = Field(ge=0.0, le=1.0)
    is_independent: bool = True
    explanation: str
    provenance_reference: Dict[str, Any] = Field(default_factory=dict)


class RootCauseCandidateDraft(BaseModel):
    """In-memory RCA candidate ready for idempotent persistence and reconciliation."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    correlation_group_id: Optional[str] = None
    correlation_group_ids: List[str] = Field(default_factory=list)
    candidate_key: str
    candidate_type: RootCauseCandidateType
    title: str
    description: str
    status: RootCauseStatus
    verification_status: VerificationStatus
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_tier: RCAConfidenceTier
    confidence_method: str
    confidence_factors: Dict[str, float] = Field(default_factory=dict)
    reasoning_summary: str
    evidence_chain: List[EvidenceChainStep] = Field(default_factory=list)
    alternative_hypotheses: List[AlternativeHypothesisItem] = Field(default_factory=list)
    causal_graph: CausalEvidenceGraphSnapshot
    missing_evidence: List[str] = Field(default_factory=list)
    limitations: str
    rule_id: str
    rule_version: str
    evidence_links: List[RootCauseEvidenceDraft] = Field(default_factory=list)
    supporting_evidence_count: int = 0
    contradicting_evidence_count: int = 0
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RootCauseExecutionResult(BaseModel):
    """Summary returned by RootCauseAnalyzer.analyze_snapshot."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    persisted: bool
    evaluated_rules: List[str] = Field(default_factory=list)
    correlations_considered: int = 0
    evidence_considered: int = 0
    rejected_evidence_count: int = 0
    active_candidates_count: int = 0
    rejected_candidates_count: int = 0
    reconciled_obsolete_count: int = 0
    evaluated_at: datetime
