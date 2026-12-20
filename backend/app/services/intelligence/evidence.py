"""Normalized evidence and multi-entity link builders (Phase 5.1)."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.app.services.intelligence.contracts import (
    EntityReferenceRole,
    EvidenceCategory,
    EvidenceEntityLinkContract,
    EvidenceProvenanceContract,
    INTELLIGENCE_DOMAIN_SCHEMA_VERSION,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    SourceEngine,
    SourceLocationContract,
)
from backend.app.services.intelligence.identity import (
    build_evidence_identity_key,
    derive_evidence_entity_link_id,
    derive_evidence_id,
)
from backend.app.services.intelligence.validation import (
    preserve_severity,
    sanitize_intelligence_metadata,
    sanitize_public_text,
    validate_normalized_evidence,
    validate_source_engine,
)


def build_normalized_evidence(
    *,
    repository_id: str,
    snapshot_id: str,
    source_engine: SourceEngine | str,
    source_record_type: str,
    source_record_id: str,
    evidence_category: EvidenceCategory,
    title: str,
    description: str,
    provenance: EvidenceProvenanceContract,
    raw_severity: Optional[str] = None,
    version_token: Optional[str] = None,
    location: Optional[SourceLocationContract] = None,
    metadata: Optional[Dict[str, Any]] = None,
    source_created_at: Optional[datetime] = None,
    normalized_at: Optional[datetime] = None,
    entity_references: Optional[List[EvidenceEntityLinkContract]] = None,
) -> NormalizedEvidenceContract:
    """Build and validate a NormalizedEvidenceContract without mutating original source data."""
    engine = validate_source_engine(source_engine)
    now = normalized_at or datetime.now(timezone.utc)
    original_sev, norm_sev, mapping_rule = preserve_severity(raw_severity, engine)

    # Ensure provenance preserves the documented severity mapping rule
    prov_with_rule = provenance.model_copy(
        update={
            "severity_mapping_rule": provenance.severity_mapping_rule or mapping_rule,
            "normalized_at": now,
        }
    )

    evidence_key = build_evidence_identity_key(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        source_engine=engine,
        source_record_type=source_record_type,
        source_record_id=source_record_id,
        version_token=version_token,
    )
    evidence_id = derive_evidence_id(evidence_key)

    record = NormalizedEvidenceContract(
        id=evidence_id,
        evidence_key=evidence_key,
        repository_id=repository_id.strip(),
        snapshot_id=snapshot_id.strip(),
        source_engine=engine,
        source_record_type=source_record_type.strip(),
        source_record_id=str(source_record_id).strip(),
        evidence_category=evidence_category,
        title=sanitize_public_text(title, max_length=512) or f"{source_record_type}:{source_record_id}",
        description=sanitize_public_text(description),
        severity=norm_sev,
        original_severity=original_sev,
        severity_mapping_rule=mapping_rule,
        entity_references=list(entity_references or []),
        location=location,
        metadata=sanitize_intelligence_metadata(metadata),
        provenance=prov_with_rule,
        source_created_at=source_created_at or provenance.source_created_at,
        normalized_at=now,
        schema_version=INTELLIGENCE_DOMAIN_SCHEMA_VERSION,
    )
    return validate_normalized_evidence(record)


def build_evidence_entity_link(
    *,
    evidence: NormalizedEvidenceContract,
    entity: NormalizedEntityContract,
    relationship_type: EntityReferenceRole,
    confidence: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    created_at: Optional[datetime] = None,
) -> EvidenceEntityLinkContract:
    """Create a typed evidence-to-entity association preserving source traceability."""
    now = created_at or evidence.normalized_at or datetime.now(timezone.utc)
    link_id = derive_evidence_entity_link_id(
        evidence_id=evidence.id,
        entity_id=entity.id,
        relationship_type=relationship_type,
    )
    return EvidenceEntityLinkContract(
        id=link_id,
        evidence_id=evidence.id,
        entity_id=entity.id,
        entity_type=entity.entity_type,
        canonical_key=entity.canonical_key,
        relationship_type=relationship_type,
        source_reference={
            "source_engine": evidence.source_engine.value,
            "source_record_type": evidence.source_record_type,
            "source_record_id": evidence.source_record_id,
            "entity_source_reference": entity.source_reference,
        },
        confidence=confidence,
        metadata=sanitize_intelligence_metadata(metadata),
        created_at=now,
    )
