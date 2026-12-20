"""Provenance construction and snapshot verification helpers (Phase 5.1)."""

from datetime import datetime, timezone
from typing import Optional

from backend.app.core.exceptions import EntityValidationError
from backend.app.services.intelligence.contracts import (
    EvidenceProvenanceContract,
    NORMALIZER_VERSION,
    ProvenanceLinkStatus,
    SourceEngine,
)
from backend.app.services.intelligence.validation import validate_source_engine


def verify_snapshot_ownership(
    *,
    expected_repository_id: str,
    expected_snapshot_id: str,
    record_repository_id: Optional[str],
    record_snapshot_id: Optional[str],
    source_record_type: str,
    source_record_id: str,
) -> None:
    """Verify source record repository and snapshot association without guessing latest snapshots."""
    if not record_snapshot_id or not str(record_snapshot_id).strip():
        raise EntityValidationError(
            f"Source record {source_record_type}:{source_record_id} lacks snapshot_id and cannot be assumed.",
            details={"source_record_type": source_record_type, "source_record_id": source_record_id},
        )
    if str(record_snapshot_id).strip() != expected_snapshot_id.strip():
        raise EntityValidationError(
            f"Snapshot mismatch on {source_record_type}:{source_record_id}: "
            f"expected {expected_snapshot_id}, got {record_snapshot_id}.",
            details={"source_record_id": source_record_id},
        )
    if record_repository_id is not None and str(record_repository_id).strip() != expected_repository_id.strip():
        raise EntityValidationError(
            f"Repository ownership mismatch on {source_record_type}:{source_record_id}.",
            details={"source_record_id": source_record_id},
        )


def attach_provenance(
    *,
    source_engine: SourceEngine | str,
    source_record_type: str,
    source_record_id: str,
    repository_id: str,
    snapshot_id: str,
    source_run_id: Optional[str] = None,
    intelligence_run_id: Optional[str] = None,
    child_job_id: Optional[str] = None,
    source_created_at: Optional[datetime] = None,
    normalized_at: Optional[datetime] = None,
    severity_mapping_rule: Optional[str] = None,
    normalizer_version: str = NORMALIZER_VERSION,
) -> EvidenceProvenanceContract:
    """Construct verified provenance linking normalized evidence back to its persisted origin."""
    engine = validate_source_engine(source_engine)
    now = normalized_at or datetime.now(timezone.utc)
    if not str(source_record_id or "").strip():
        raise EntityValidationError(f"Provenance requires non-empty source_record_id for {source_record_type}.")
    if not str(snapshot_id or "").strip():
        raise EntityValidationError(f"Provenance requires non-empty snapshot_id for {source_record_type}.")

    return EvidenceProvenanceContract(
        source_engine=engine,
        source_record_type=source_record_type.strip(),
        source_record_id=str(source_record_id).strip(),
        source_run_id=source_run_id.strip() if source_run_id else None,
        repository_id=repository_id.strip(),
        snapshot_id=snapshot_id.strip(),
        intelligence_run_id=intelligence_run_id.strip() if intelligence_run_id else None,
        child_job_id=child_job_id.strip() if child_job_id else None,
        source_created_at=source_created_at,
        normalized_at=now,
        normalizer_version=normalizer_version,
        severity_mapping_rule=severity_mapping_rule,
        link_status=ProvenanceLinkStatus.VERIFIED,
    )
