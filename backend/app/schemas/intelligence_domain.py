"""API & Domain contract schemas for Phase 5.1 normalized Intelligence entities & evidence."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class SourceLocationSchema(BaseModel):
    """Normalized source location handling partial line/file/symbol coordinates safely."""

    model_config = ConfigDict(from_attributes=True)

    file_path: Optional[str] = None
    start_line: Optional[int] = Field(default=None, ge=1)
    start_column: Optional[int] = Field(default=None, ge=1)
    end_line: Optional[int] = Field(default=None, ge=1)
    end_column: Optional[int] = Field(default=None, ge=1)
    symbol_name: Optional[str] = None
    symbol_type: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EvidenceProvenanceSchema(BaseModel):
    """Full provenance metadata tracing normalized evidence to its exact source origin."""

    model_config = ConfigDict(from_attributes=True)

    source_engine: str
    source_record_type: str
    source_record_id: str
    source_run_id: Optional[str] = None
    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    child_job_id: Optional[str] = None
    source_created_at: Optional[datetime] = None
    normalized_at: datetime
    normalizer_version: str
    severity_mapping_rule: Optional[str] = None
    link_status: str = "verified"


class EngineeringEntitySchema(BaseModel):
    """Normalized representation of a grounded repository engineering entity."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: Optional[str] = None
    entity_type: str
    canonical_key: str
    display_name: str
    normalized_path: Optional[str] = None
    language: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    source_reference: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class EvidenceEntityReferenceSchema(BaseModel):
    """Relationship reference linking a normalized evidence record to an engineering entity."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_id: str
    entity_id: str
    entity_type: str
    canonical_key: str
    relationship_type: str
    source_reference: Dict[str, Any] = Field(default_factory=dict)
    confidence: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class NormalizedEvidenceSchema(BaseModel):
    """Normalized evidence record originating from a supported analysis engine."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_key: str
    repository_id: str
    snapshot_id: str
    source_engine: str
    source_record_type: str
    source_record_id: str
    evidence_category: str
    title: str
    description: str
    severity: Optional[str] = None
    original_severity: Optional[str] = None
    severity_mapping_rule: Optional[str] = None
    entity_references: List[EvidenceEntityReferenceSchema] = Field(default_factory=list)
    location: Optional[SourceLocationSchema] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    provenance: EvidenceProvenanceSchema
    source_created_at: Optional[datetime] = None
    normalized_at: datetime
    schema_version: str


class NormalizedDomainSummarySchema(BaseModel):
    """Read-only overview counts of normalized entities, evidence, and links for a snapshot."""

    repository_id: str
    snapshot_id: str
    entities_total: int = 0
    evidence_total: int = 0
    links_total: int = 0
    entities_by_type: Dict[str, int] = Field(default_factory=dict)
    evidence_by_engine: Dict[str, int] = Field(default_factory=dict)
    evidence_by_category: Dict[str, int] = Field(default_factory=dict)


class NormalizedEntityListResponse(BaseModel):
    """Paginated read-only response of EngineeringEntitySchema records."""

    items: List[EngineeringEntitySchema]
    total: int
    page: int
    page_size: int


class NormalizedEvidenceListResponse(BaseModel):
    """Paginated read-only response of NormalizedEvidenceSchema records."""

    items: List[NormalizedEvidenceSchema]
    total: int
    page: int
    page_size: int
