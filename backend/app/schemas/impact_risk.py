"""Read-only API response schemas for Phase 5.4 Impact Analysis & Risk Prioritization."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ImpactPathStepResponse(BaseModel):
    """One hop along an impact propagation path."""

    step_order: int
    source_entity_id: Optional[str] = None
    source_label: str
    target_entity_id: Optional[str] = None
    target_label: str
    relationship_type: str
    relationship_classification: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    explanation: str


class ImpactPathResponse(BaseModel):
    """Bounded propagation path connecting a root cause to a potentially affected entity."""

    path_id: str
    target_entity_id: Optional[str] = None
    target_label: str
    target_entity_type: str
    impact_classification: str
    relationship_classification: str
    propagation_depth: int
    path_reliability: float
    steps: List[ImpactPathStepResponse] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)


class BlastRadiusSummaryResponse(BaseModel):
    """Structured blast-radius breakdown distinguishing verified reach from contextual/unknown reach."""

    verified_direct_components: int = 0
    indirectly_reachable_components: int = 0
    contextual_associations: int = 0
    unverified_potential_reach: int = 0
    affected_files: List[str] = Field(default_factory=list)
    affected_modules: List[str] = Field(default_factory=list)
    affected_symbols: List[str] = Field(default_factory=list)
    affected_packages: List[str] = Field(default_factory=list)
    affected_dependencies: List[str] = Field(default_factory=list)
    derivation_explanation: str = ""
    reachability_disclaimer: str = ""


class ImpactNodeResponse(BaseModel):
    """Affected or reachable engineering entity inside an ImpactAnalysis."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    impact_analysis_id: str
    entity_id: Optional[str] = None
    entity_type: str
    entity_display_name: str
    entity_canonical_key: str
    normalized_path: Optional[str] = None
    impact_classification: str
    relationship_classification: str
    propagation_depth: int
    is_verified_reach: bool
    path_reliability: float
    explanation: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    propagation_path: List[str] = Field(default_factory=list)
    status: str


class ImpactAnalysisResponse(BaseModel):
    """Full ImpactAnalysis record with blast radius, nodes, and propagation paths."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: str
    root_cause_candidate_id: str
    intelligence_run_id: Optional[str] = None
    impact_key: str
    title: str
    summary: str
    status: str
    primary_classification: str
    direct_entity_count: int
    indirect_entity_count: int
    contextual_entity_count: int
    unknown_entity_count: int
    affected_files_count: int
    affected_symbols_count: int
    affected_modules_count: int
    affected_packages_count: int
    affected_dependencies_count: int
    max_propagation_depth: int
    evidence_coverage_ratio: float
    path_reliability_score: float
    blast_radius_summary: BlastRadiusSummaryResponse = Field(
        default_factory=BlastRadiusSummaryResponse
    )
    impact_paths: List[ImpactPathResponse] = Field(default_factory=list)
    nodes: List[ImpactNodeResponse] = Field(default_factory=list)
    limitations: str
    methodology_version: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    last_evaluated_at: datetime
    created_at: datetime
    updated_at: datetime


class ImpactSummaryResponse(BaseModel):
    """Aggregate impact summary for a snapshot or intelligence run."""

    repository_id: str
    snapshot_id: str
    active_analyses: int = 0
    obsolete_analyses: int = 0
    total_direct_entities: int = 0
    total_indirect_entities: int = 0
    by_classification: Dict[str, int] = Field(default_factory=dict)


class ImpactListResponse(BaseModel):
    """Paginated list of ImpactAnalysis records."""

    items: List[ImpactAnalysisResponse]
    total: int
    page: int
    page_size: int
    summary: ImpactSummaryResponse


class RiskContributingFactorResponse(BaseModel):
    """Auditable factor breakdown entry inside a RiskAssessment."""

    factor_id: str
    label: str
    raw_value: str
    normalized_value: Optional[float] = None
    weight: float
    contribution: float
    source: str
    is_known: bool
    explanation: str


class RiskImpactBriefResponse(BaseModel):
    """Lightweight linked ImpactAnalysis summary hydrated onto RiskAssessment."""

    id: str
    primary_classification: str
    direct_entity_count: int
    indirect_entity_count: int
    contextual_entity_count: int
    affected_modules_count: int
    affected_dependencies_count: int
    max_propagation_depth: int


class RiskAssessmentResponse(BaseModel):
    """Full prioritized RiskAssessment with separated magnitude vs epistemic confidence."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: str
    root_cause_candidate_id: str
    impact_analysis_id: Optional[str] = None
    intelligence_run_id: Optional[str] = None
    risk_key: str
    title: str
    status: str
    risk_tier: str
    risk_magnitude_score: Optional[float] = None
    risk_confidence_score: float
    confidence_tier: str
    priority_rank: int
    priority_score: float
    candidate_type: str
    verification_status: str
    source_max_severity: Optional[str] = None
    competing_hypotheses_count: int
    contributing_factors: List[RiskContributingFactorResponse] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    contradicting_evidence_ids: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    impact_summary: Optional[RiskImpactBriefResponse] = None
    explanation: str
    limitations: str
    methodology_version: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    last_evaluated_at: datetime
    created_at: datetime
    updated_at: datetime


class RiskSummaryResponse(BaseModel):
    """Aggregate summary of active/obsolete risk tiers, verification, and confidence states."""

    repository_id: str
    snapshot_id: str
    active_assessments: int = 0
    obsolete_assessments: int = 0
    by_risk_tier: Dict[str, int] = Field(default_factory=dict)
    by_verification_status: Dict[str, int] = Field(default_factory=dict)
    by_confidence_tier: Dict[str, int] = Field(default_factory=dict)


class RiskListResponse(BaseModel):
    """Paginated prioritized list of RiskAssessment records."""

    items: List[RiskAssessmentResponse]
    total: int
    page: int
    page_size: int
    summary: RiskSummaryResponse
