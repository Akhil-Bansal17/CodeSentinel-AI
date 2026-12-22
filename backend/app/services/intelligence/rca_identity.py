"""Deterministic, snapshot-aware Root Cause Candidate identity helpers (Phase 5.3)."""

import hashlib
from typing import Iterable, Optional
import uuid

from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    RootCauseEvidenceRole,
)

RCA_CANDIDATE_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30301")
RCA_EVIDENCE_LINK_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30302")


def build_candidate_key(
    *,
    repository_id: str,
    snapshot_id: str,
    rule_id: str,
    rule_version: str,
    candidate_type: RootCauseCandidateType | str,
    anchor_key: str,
    correlation_keys: Iterable[str],
    evidence_keys: Iterable[str],
) -> str:
    """Compute a deterministic SHA-256 identity key for a RootCauseCandidate.

    Accounts for repository, snapshot, rule identity/version, candidate type,
    canonical anchor entity, participating correlation keys, and supporting
    evidence keys so repeated runs remain idempotent without database-ID drift.
    """
    ctype = (
        candidate_type.value
        if isinstance(candidate_type, RootCauseCandidateType)
        else str(candidate_type)
    )
    sorted_corrs = ",".join(sorted({k.strip() for k in correlation_keys if k and k.strip()}))
    sorted_evs = ",".join(sorted({k.strip() for k in evidence_keys if k and k.strip()}))
    payload = "|".join(
        [
            "v1",
            repository_id.strip(),
            snapshot_id.strip(),
            rule_id.strip(),
            rule_version.strip(),
            ctype.strip(),
            anchor_key.strip(),
            sorted_corrs,
            sorted_evs,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_candidate_id(
    *,
    repository_id: str,
    snapshot_id: str,
    candidate_key: str,
) -> str:
    """Derive collision-resistant deterministic UUIDv5 candidate ID scoped to repo and snapshot."""
    seed = f"v1|{repository_id.strip()}|{snapshot_id.strip()}|{candidate_key.strip()}"
    return str(uuid.uuid5(RCA_CANDIDATE_NAMESPACE_UUID, seed))


def derive_rca_evidence_link_id(
    *,
    candidate_id: str,
    evidence_id: str,
    evidence_role: RootCauseEvidenceRole | str,
) -> str:
    """Derive deterministic UUIDv5 ID for a RootCauseEvidence association row."""
    role = (
        evidence_role.value
        if isinstance(evidence_role, RootCauseEvidenceRole)
        else str(evidence_role)
    )
    seed = f"{candidate_id.strip()}|{evidence_id.strip()}|{role.strip()}"
    return str(uuid.uuid5(RCA_EVIDENCE_LINK_NAMESPACE_UUID, seed))


def dedup_evidence_signature(
    *,
    source_engine: str,
    source_record_type: str,
    metadata: Optional[dict],
    file_path: Optional[str],
    start_line: Optional[int],
    evidence_id: str,
) -> str:
    """Produce a deduplication signature so identical findings are never double-counted as corroboration."""
    meta = metadata or {}
    fp = meta.get("fingerprint") or meta.get("advisory_id") or meta.get("cycle_id")
    if fp and file_path:
        return f"{source_engine}:{source_record_type}:{fp}:{file_path}:{start_line or 0}"
    if fp:
        return f"{source_engine}:{source_record_type}:{fp}"
    return f"{source_engine}:{source_record_type}:{evidence_id}"
