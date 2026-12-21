"""Read-only API response schemas for Phase 5.2 Cross-Engine Correlations."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class CorrelationMembershipResponse(BaseModel):
    """Serialized evidence-entity membership explaining its role inside a CorrelationGroup."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    correlation_group_id: str
    evidence_id: str
    entity_id: str
    relationship_role: str
    relationship_explanation: str
    provenance_reference: Dict[str, Any] = Field(default_factory=dict)
    status: str
    evidence_title: str
    evidence_category: str
    source_engine: str
    severity: Optional[str] = None
    original_severity: Optional[str] = None
    location: Optional[Dict[str, Any]] = None
    entity_type: str
    entity_display_name: str
    entity_canonical_key: str
    entity_normalized_path: Optional[str] = None


class CorrelationGroupResponse(BaseModel):
    """Serialized persistent CorrelationGroup with confidence breakdown & explanation."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    correlation_key: str
    correlation_type: str
    title: str
    status: str
    is_contextual: bool
    confidence: float
    confidence_tier: str
    confidence_method: str
    confidence_factors: Dict[str, float] = Field(default_factory=dict)
    explanation: str
    limitations: str
    rule_id: str
    rule_version: str
    source_engines: List[str] = Field(default_factory=list)
    evidence_count: int
    entity_count: int
    metadata: Dict[str, Any] = Field(default_factory=dict)
    last_evaluated_at: datetime
    created_at: datetime
    updated_at: datetime
    memberships: List[CorrelationMembershipResponse] = Field(default_factory=list)


class CorrelationSummaryResponse(BaseModel):
    """Aggregate summary of active/obsolete and contextual/strong correlations for a snapshot."""

    repository_id: str
    snapshot_id: str
    active_groups: int = 0
    obsolete_groups: int = 0
    contextual_groups: int = 0
    strong_groups: int = 0
    groups_by_type: Dict[str, int] = Field(default_factory=dict)
    groups_by_confidence_tier: Dict[str, int] = Field(default_factory=dict)


class CorrelationListResponse(BaseModel):
    """Paginated read-only response of CorrelationGroup records for a snapshot or run."""

    items: List[CorrelationGroupResponse]
    total: int
    page: int
    page_size: int
    summary: CorrelationSummaryResponse
