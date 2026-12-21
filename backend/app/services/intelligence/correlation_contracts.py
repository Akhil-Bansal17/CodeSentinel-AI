"""Domain contracts, enums, and DTOs for Phase 5.2 Cross-Engine Correlation Engine."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class CorrelationType(str, Enum):
    """Supported deterministic cross-engine correlation classifications."""

    EXACT_ENTITY = "exact_entity"
    DEPENDENCY_TO_SOURCE = "dependency_to_source"
    ARCHITECTURE_TO_CODE = "architecture_to_code"
    CROSS_ENGINE = "cross_engine"
    CONTEXTUAL_FILE_ASSOCIATION = "contextual_file_association"


class CorrelationStatus(str, Enum):
    """Lifecycle status enabling safe snapshot reconciliation without losing history."""

    ACTIVE = "active"
    OBSOLETE = "obsolete"


class ConfidenceTier(str, Enum):
    """Coarse qualitative bands derived deterministically from numeric confidence."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class CorrelationMembershipRole(str, Enum):
    """Explicit verifiable roles explaining why each evidence-entity edge belongs to a group."""

    SHARED_SYMBOL = "shared_symbol"
    SHARED_DEPENDENCY = "shared_dependency"
    CONTAINED_IN_SYMBOL = "contained_in_symbol"
    IMPORTED_DEPENDENCY = "imported_dependency"
    IMPORTING_MODULE = "importing_module"
    DECLARED_IN_MANIFEST = "declared_in_manifest"
    CYCLE_PARTICIPANT = "cycle_participant"
    VIOLATION_SOURCE_MODULE = "violation_source_module"
    VIOLATION_TARGET_MODULE = "violation_target_module"
    LINE_MATCHED_SYMBOL = "line_matched_symbol"
    MODULE_LEVEL_CONTEXT = "module_level_context"
    CONTRIBUTING_RUN_EVIDENCE = "contributing_run_evidence"
    INTERNAL_EDGE_LINKED = "internal_edge_linked"
    SAME_FILE_CONTEXTUAL = "same_file_contextual"


class CorrelationRuleDefinition(BaseModel):
    """Metadata describing a registered deterministic correlation rule."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    rule_version: str = "1.0.0"
    name: str
    description: str
    correlation_type: CorrelationType
    supported_evidence_categories: List[str] = Field(default_factory=list)
    required_entity_types: List[str] = Field(default_factory=list)
    required_relationship_conditions: List[str] = Field(default_factory=list)
    confidence_method: str
    max_confidence: float = Field(ge=0.0, le=1.0)
    is_contextual: bool = False
    explanation_template: str
    limitations_template: str
    minimum_evidence_count: int = 2


class ConfidenceAssessment(BaseModel):
    """Reproducible, transparent factor breakdown for a correlation score."""

    model_config = ConfigDict(extra="forbid")

    confidence: float = Field(ge=0.0, le=1.0)
    confidence_tier: ConfidenceTier
    confidence_method: str
    factors: Dict[str, float] = Field(default_factory=dict)
    max_cap_applied: float
    rationale: str


class CorrelationMembershipDraft(BaseModel):
    """In-memory membership draft ready for idempotent persistence."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    entity_id: str
    relationship_role: CorrelationMembershipRole
    relationship_explanation: str
    provenance_reference: Dict[str, Any] = Field(default_factory=dict)


class CorrelationGroupDraft(BaseModel):
    """In-memory correlation group candidate emitted by a correlation rule."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    correlation_key: str
    correlation_type: CorrelationType
    title: str
    is_contextual: bool
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_tier: ConfidenceTier
    confidence_method: str
    confidence_factors: Dict[str, float] = Field(default_factory=dict)
    explanation: str
    limitations: str
    rule_id: str
    rule_version: str
    source_engines: List[str] = Field(default_factory=list)
    memberships: List[CorrelationMembershipDraft] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class CorrelationExecutionResult(BaseModel):
    """Summary returned by CorrelationEngine.correlate_snapshot."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    persisted: bool
    evaluated_rules: List[str] = Field(default_factory=list)
    evidence_considered: int = 0
    rejected_evidence_count: int = 0
    active_groups_count: int = 0
    reconciled_obsolete_count: int = 0
    memberships_count: int = 0
    evaluated_at: datetime
