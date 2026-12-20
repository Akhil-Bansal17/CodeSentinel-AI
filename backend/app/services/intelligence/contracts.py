"""Foundational Intelligence Domain enums, constants, and typed contracts (Phase 5.1)."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

INTELLIGENCE_DOMAIN_SCHEMA_VERSION = "5.1.0"
NORMALIZER_VERSION = "1.0.0"
ENTITY_SCOPE_REPOSITORY = "__repository__"


class SourceEngine(str, Enum):
    """Controlled identifiers for supported CodeSentinel analysis & intelligence engines."""

    STATIC_ANALYSIS = "static_analysis"
    DEPENDENCY_ANALYSIS = "dependency_analysis"
    ARCHITECTURE_ANALYSIS = "architecture_analysis"
    CODEBASE_HEALTH = "codebase_health"
    CICD_AUDIT = "cicd_audit"
    CODE_INDEXING = "code_indexing"


class EntityType(str, Enum):
    """Grounded engineering entity types backed by persisted repository data."""

    REPOSITORY = "repository"
    REPOSITORY_SNAPSHOT = "repository_snapshot"
    FILE = "file"
    MODULE = "module"
    DEPENDENCY = "dependency"
    FUNCTION = "function"
    CLASS = "class"
    SYMBOL = "symbol"


class EvidenceCategory(str, Enum):
    """Controlled categories for normalized evidence across CodeSentinel engines."""

    STATIC_FINDING = "static_finding"
    DEPENDENCY_VULNERABILITY = "dependency_vulnerability"
    DEPENDENCY_RELATIONSHIP = "dependency_relationship"
    ARCHITECTURE_VIOLATION = "architecture_violation"
    ARCHITECTURE_COUPLING_METRIC = "architecture_coupling_metric"
    ARCHITECTURE_CYCLE = "architecture_cycle"
    HEALTH_OBSERVATION = "health_observation"
    CICD_AUDIT_FINDING = "cicd_audit_finding"
    SYMBOL_EVIDENCE = "symbol_evidence"


class NormalizedSeverity(str, Enum):
    """Documented common severity scale preserved alongside original engine severity."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class EntityReferenceRole(str, Enum):
    """Explicit relationship roles linking normalized evidence to affected entities."""

    PRIMARY_SUBJECT = "primary_subject"
    AFFECTED_FILE = "affected_file"
    SOURCE_MODULE = "source_module"
    TARGET_MODULE = "target_module"
    VULNERABLE_DEPENDENCY = "vulnerable_dependency"
    DECLARED_DEPENDENCY = "declared_dependency"
    CYCLE_MEMBER = "cycle_member"
    AFFECTED_SYMBOL = "affected_symbol"
    MANIFEST_FILE = "manifest_file"
    REPOSITORY_SNAPSHOT = "repository_snapshot"
    ASSESSED_REPOSITORY = "assessed_repository"


class ProvenanceLinkStatus(str, Enum):
    """Indicates whether source origin & snapshot ownership were verified."""

    VERIFIED = "verified"
    UNRESOLVED = "unresolved"


class SourceLocationContract(BaseModel):
    """Common normalized source location preserving incomplete coordinates safely."""

    model_config = ConfigDict(extra="forbid")

    file_path: Optional[str] = None
    start_line: Optional[int] = Field(default=None, ge=1)
    start_column: Optional[int] = Field(default=None, ge=1)
    end_line: Optional[int] = Field(default=None, ge=1)
    end_column: Optional[int] = Field(default=None, ge=1)
    symbol_name: Optional[str] = None
    symbol_type: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EvidenceProvenanceContract(BaseModel):
    """Full provenance metadata tracing normalized evidence back to its exact origin."""

    model_config = ConfigDict(extra="forbid")

    source_engine: SourceEngine
    source_record_type: str = Field(..., min_length=1, max_length=64)
    source_record_id: str = Field(..., min_length=1, max_length=128)
    source_run_id: Optional[str] = Field(default=None, max_length=36)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    intelligence_run_id: Optional[str] = Field(default=None, max_length=36)
    child_job_id: Optional[str] = Field(default=None, max_length=36)
    source_created_at: Optional[datetime] = None
    normalized_at: datetime
    normalizer_version: str = NORMALIZER_VERSION
    severity_mapping_rule: Optional[str] = None
    link_status: ProvenanceLinkStatus = ProvenanceLinkStatus.VERIFIED


class NormalizedEntityContract(BaseModel):
    """Common normalized representation of a grounded repository engineering component."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=36)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: Optional[str] = Field(default=None, max_length=36)
    entity_type: EntityType
    canonical_key: str = Field(..., min_length=1, max_length=512)
    display_name: str = Field(..., min_length=1, max_length=512)
    normalized_path: Optional[str] = Field(default=None, max_length=1024)
    language: Optional[str] = Field(default=None, max_length=64)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    source_reference: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class EvidenceEntityLinkContract(BaseModel):
    """Explicit relationship binding normalized evidence to an engineering entity."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=36)
    evidence_id: str = Field(..., min_length=1, max_length=36)
    entity_id: str = Field(..., min_length=1, max_length=36)
    entity_type: EntityType
    canonical_key: str = Field(..., min_length=1, max_length=512)
    relationship_type: EntityReferenceRole
    source_reference: Dict[str, Any] = Field(default_factory=dict)
    confidence: Optional[str] = Field(default=None, max_length=32)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class NormalizedEvidenceContract(BaseModel):
    """Common normalized evidence record originating from an analysis engine."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=36)
    evidence_key: str = Field(..., min_length=64, max_length=64)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    source_engine: SourceEngine
    source_record_type: str = Field(..., min_length=1, max_length=64)
    source_record_id: str = Field(..., min_length=1, max_length=128)
    evidence_category: EvidenceCategory
    title: str = Field(..., min_length=1, max_length=512)
    description: str
    severity: Optional[NormalizedSeverity] = None
    original_severity: Optional[str] = Field(default=None, max_length=64)
    severity_mapping_rule: Optional[str] = Field(default=None, max_length=64)
    entity_references: List[EvidenceEntityLinkContract] = Field(default_factory=list)
    location: Optional[SourceLocationContract] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    provenance: EvidenceProvenanceContract
    source_created_at: Optional[datetime] = None
    normalized_at: datetime
    schema_version: str = INTELLIGENCE_DOMAIN_SCHEMA_VERSION


class RejectedRecordDetail(BaseModel):
    """Structured record of any source record excluded or rejected during validation."""

    model_config = ConfigDict(extra="forbid")

    source_engine: str
    source_record_type: str
    source_record_id: Optional[str] = None
    reason_code: str
    message: str


class AdapterExtractionResult(BaseModel):
    """Typed output produced by an engine adapter prior to batch validation/persistence."""

    model_config = ConfigDict(extra="forbid")

    source_engine: SourceEngine
    entities: List[NormalizedEntityContract] = Field(default_factory=list)
    evidence: List[NormalizedEvidenceContract] = Field(default_factory=list)
    links: List[EvidenceEntityLinkContract] = Field(default_factory=list)
    rejected_records: List[RejectedRecordDetail] = Field(default_factory=list)


class NormalizationBatchResult(BaseModel):
    """Execution summary returned by IntelligenceNormalizationPipeline."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    persisted: bool
    entities_normalized: int = 0
    evidence_normalized: int = 0
    links_normalized: int = 0
    rejected_count: int = 0
    engines_processed: List[SourceEngine] = Field(default_factory=list)
    entities: List[NormalizedEntityContract] = Field(default_factory=list)
    evidence: List[NormalizedEvidenceContract] = Field(default_factory=list)
    links: List[EvidenceEntityLinkContract] = Field(default_factory=list)
    rejected_records: List[RejectedRecordDetail] = Field(default_factory=list)
