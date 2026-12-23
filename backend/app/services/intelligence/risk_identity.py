"""Deterministic identity generation for Phase 5.4 Risk Assessments."""

import hashlib
import uuid

RISK_ASSESSMENT_NAMESPACE_UUID = uuid.UUID("c4f19a82-3d5b-4a9e-9c12-7e8d4b5f9054")


def build_risk_key(
    *,
    repository_id: str,
    snapshot_id: str,
    root_cause_candidate_id: str,
    methodology_version: str,
) -> str:
    """Build deterministic SHA-256 identity key for a RiskAssessment record."""
    payload = "|".join(
        [
            "risk-v1",
            repository_id.strip(),
            snapshot_id.strip(),
            root_cause_candidate_id.strip(),
            methodology_version.strip(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_risk_id(
    *,
    repository_id: str,
    snapshot_id: str,
    risk_key: str,
) -> str:
    """Derive collision-resistant UUIDv5 RiskAssessment ID scoped to repo and snapshot."""
    seed = f"v1|{repository_id.strip()}|{snapshot_id.strip()}|{risk_key.strip()}"
    return str(uuid.uuid5(RISK_ASSESSMENT_NAMESPACE_UUID, seed))
