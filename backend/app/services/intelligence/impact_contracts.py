"""Domain contracts, enums, and DTOs for Phase 5.4 Impact Analysis."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


IMPACT_METHODOLOGY_VERSION = "impact_propagation_v1.0.0"


class ImpactClassification(str, Enum):
    """Defines how directly an entity may be impacted by a root cause."""

    DIRECT = "direct"
    INDIRECT = "indirect"
    CONTEXTUAL = "contextual"
    UNKNOWN = "unknown"


class ImpactRelationshipClass(str, Enum):
    """Explicit classification of every relationship traversed during impact analysis."""

    VERIFIED_RELATIONSHIP = "verified_relationship"
    EVIDENCE_SUPPORTED = "evidence_supported"
    INFERRED_IMPACT = "inferred_impact"
    UNKNOWN_RELATIONSHIP = "unknown_relationship"


class ImpactStatus(str, Enum):
    """Lifecycle status for impact analysis records."""

    ACTIVE = "active"
    OBSOLETE = "obsolete"


class ImpactPathStep(BaseModel):
    """Single directional edge along an impact propagation path."""

    model_config = ConfigDict(extra="forbid")

    step_order: int
    source_entity_id: Optional[str] = None
    source_label: str
    target_entity_id: Optional[str] = None
    target_label: str
    relationship_type: str
    relationship_classification: ImpactRelationshipClass
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    explanation: str


class ImpactPathDraft(BaseModel):
    """Bounded, cycle-free propagation path from an originating root cause to a target entity."""

    model_config = ConfigDict(extra="forbid")

    path_id: str
    target_entity_id: Optional[str] = None
    target_label: str
    target_entity_type: str
    impact_classification: ImpactClassification
    relationship_classification: ImpactRelationshipClass
    propagation_depth: int = Field(ge=0)
    path_reliability: float = Field(ge=0.0, le=1.0)
    steps: List[ImpactPathStep] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)


class BlastRadiusSummaryContract(BaseModel):
    """Structured blast-radius summary clearly separating verified vs potential reach."""

    model_config = ConfigDict(extra="forbid")

    verified_direct_components: int = 0
    indirectly_reachable_components: int = 0
    contextual_associations: int = 0
    unverified_potential_reach: int = 0
    affected_files: List[str] = Field(default_factory=list)
    affected_modules: List[str] = Field(default_factory=list)
    affected_symbols: List[str] = Field(default_factory=list)
    affected_packages: List[str] = Field(default_factory=list)
    affected_dependencies: List[str] = Field(default_factory=list)
    derivation_explanation: str
    reachability_disclaimer: str = (
        "Reachability indicates potential exposure along analyzed dependencies or symbols; "
        "it does not prove that downstream entities contain active defects."
    )


class ImpactNodeDraft(BaseModel):
    """Affected or reachable entity tracked inside an ImpactAnalysis."""

    model_config = ConfigDict(extra="forbid")

    node_key: str
    entity_id: Optional[str] = None
    entity_type: str
    entity_display_name: str
    entity_canonical_key: str
    normalized_path: Optional[str] = None
    impact_classification: ImpactClassification
    relationship_classification: ImpactRelationshipClass
    propagation_depth: int = Field(ge=0)
    is_verified_reach: bool
    path_reliability: float = Field(ge=0.0, le=1.0)
    explanation: str
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    propagation_path: List[str] = Field(default_factory=list)


class ImpactAnalysisDraft(BaseModel):
    """In-memory ImpactAnalysis ready for idempotent persistence and reconciliation."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    root_cause_candidate_id: str
    intelligence_run_id: Optional[str] = None
    impact_key: str
    title: str
    summary: str
    status: ImpactStatus = ImpactStatus.ACTIVE
    primary_classification: ImpactClassification
    direct_entity_count: int = 0
    indirect_entity_count: int = 0
    contextual_entity_count: int = 0
    unknown_entity_count: int = 0
    affected_files_count: int = 0
    affected_symbols_count: int = 0
    affected_modules_count: int = 0
    affected_packages_count: int = 0
    affected_dependencies_count: int = 0
    max_propagation_depth: int = 0
    evidence_coverage_ratio: float = Field(ge=0.0, le=1.0)
    path_reliability_score: float = Field(ge=0.0, le=1.0)
    blast_radius_summary: BlastRadiusSummaryContract
    impact_paths: List[ImpactPathDraft] = Field(default_factory=list)
    nodes: List[ImpactNodeDraft] = Field(default_factory=list)
    limitations: str
    methodology_version: str = IMPACT_METHODOLOGY_VERSION
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ImpactExecutionResult(BaseModel):
    """Execution summary returned by ImpactAnalysisService.analyze_snapshot."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    persisted: bool
    root_causes_considered: int = 0
    skipped_rejected_root_causes: int = 0
    active_impacts_count: int = 0
    total_nodes_count: int = 0
    reconciled_obsolete_count: int = 0
    methodology_version: str = IMPACT_METHODOLOGY_VERSION
    evaluated_at: datetime
