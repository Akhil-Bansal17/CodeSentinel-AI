"""Read-only API response schemas for Phase 5.3 Root Cause Analysis (RCA)."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class EvidenceChainStepResponse(BaseModel):
    """One explicit reasoning step separating observations, structure, inference, and gaps."""

    step_order: int
    step_kind: str
    statement: str
    evidence_ids: List[str] = Field(default_factory=list)
    entity_ids: List[str] = Field(default_factory=list)
    rule_id: Optional[str] = None


class AlternativeHypothesisResponse(BaseModel):
    """Competing hypothesis with supporting/contradicting evidence and distinguishing checks."""

    hypothesis_id: str
    title: str
    description: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    relative_support: str
    distinguishing_evidence_needed: str


class CausalGraphNodeResponse(BaseModel):
    """Node inside a bounded snapshot-scoped CausalEvidenceGraph."""

    node_id: str
    node_type: str
    label: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class CausalGraphEdgeResponse(BaseModel):
    """Directed edge strictly tagged as verified_relationship, evidence_association, or hypothesized_causal."""

    source_node_id: str
    target_node_id: str
    relationship_class: str
    relationship_type: str
    description: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    rule_id: Optional[str] = None
    confidence_assessment: Optional[float] = None
    verification_status: Optional[str] = None


class CausalEvidenceGraphResponse(BaseModel):
    """Bounded, cycle-safe causal evidence graph separating verified structure from hypotheses."""

    nodes: List[CausalGraphNodeResponse] = Field(default_factory=list)
    verified_relationships: List[CausalGraphEdgeResponse] = Field(default_factory=list)
    evidence_associations: List[CausalGraphEdgeResponse] = Field(default_factory=list)
    hypothesized_causal_relationships: List[CausalGraphEdgeResponse] = Field(default_factory=list)
    traversal_depth_limit: int = 3
    truncated: bool = False


class RootCauseEvidenceItemResponse(BaseModel):
    """Serialized evidence link explaining support or contradiction for an RCA candidate."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    root_cause_candidate_id: str
    evidence_id: str
    entity_id: Optional[str] = None
    evidence_role: str
    support_strength: float
    is_independent: bool
    explanation: str
    provenance_reference: Dict[str, Any] = Field(default_factory=dict)
    status: str
    evidence_title: str
    evidence_category: str
    source_engine: str
    severity: Optional[str] = None
    original_severity: Optional[str] = None
    location: Optional[Dict[str, Any]] = None
    entity_type: Optional[str] = None
    entity_display_name: Optional[str] = None
    entity_canonical_key: Optional[str] = None


class RootCauseCandidateResponse(BaseModel):
    """Serialized persistent RootCauseCandidate with reasoning chain, alternatives, and causal graph."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    correlation_group_id: Optional[str] = None
    correlation_group_ids: List[str] = Field(default_factory=list)
    candidate_key: str
    candidate_type: str
    title: str
    description: str
    status: str
    verification_status: str
    confidence_score: float
    confidence_tier: str
    confidence_method: str
    confidence_factors: Dict[str, float] = Field(default_factory=dict)
    reasoning_summary: str
    evidence_chain: List[EvidenceChainStepResponse] = Field(default_factory=list)
    alternative_hypotheses: List[AlternativeHypothesisResponse] = Field(default_factory=list)
    causal_graph: CausalEvidenceGraphResponse = Field(default_factory=CausalEvidenceGraphResponse)
    missing_evidence: List[str] = Field(default_factory=list)
    limitations: str
    rule_id: str
    rule_version: str
    supporting_evidence_count: int
    contradicting_evidence_count: int
    metadata: Dict[str, Any] = Field(default_factory=dict)
    last_evaluated_at: datetime
    created_at: datetime
    updated_at: datetime
    evidence_items: List[RootCauseEvidenceItemResponse] = Field(default_factory=list)


class RootCauseSummaryResponse(BaseModel):
    """Aggregate summary of RootCauseCandidate states, types, confidence tiers, and verification statuses."""

    repository_id: str
    snapshot_id: str
    active_candidates: int = 0
    obsolete_candidates: int = 0
    rejected_candidates: int = 0
    candidates_by_type: Dict[str, int] = Field(default_factory=dict)
    candidates_by_confidence_tier: Dict[str, int] = Field(default_factory=dict)
    candidates_by_verification_status: Dict[str, int] = Field(default_factory=dict)


class RootCauseListResponse(BaseModel):
    """Paginated read-only response of RootCauseCandidate records for a snapshot or run."""

    items: List[RootCauseCandidateResponse]
    total: int
    page: int
    page_size: int
    summary: RootCauseSummaryResponse
