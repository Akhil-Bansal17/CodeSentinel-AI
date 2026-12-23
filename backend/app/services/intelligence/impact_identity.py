"""Deterministic identity generation for Phase 5.4 Impact Analysis."""

import hashlib
import uuid

IMPACT_ANALYSIS_NAMESPACE_UUID = uuid.UUID("b9d34f1e-5a7c-4f2d-8e9a-3c6b1f8a2054")
IMPACT_NODE_NAMESPACE_UUID = uuid.UUID("d1a82e44-9b1c-4c3f-a7e2-5d4f9c2b1054")


def build_impact_key(
    *,
    repository_id: str,
    snapshot_id: str,
    root_cause_candidate_id: str,
    methodology_version: str,
) -> str:
    """Build deterministic SHA-256 identity key for an ImpactAnalysis record."""
    payload = "|".join(
        [
            "impact-v1",
            repository_id.strip(),
            snapshot_id.strip(),
            root_cause_candidate_id.strip(),
            methodology_version.strip(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_impact_id(
    *,
    repository_id: str,
    snapshot_id: str,
    impact_key: str,
) -> str:
    """Derive collision-resistant UUIDv5 ImpactAnalysis ID scoped to repo and snapshot."""
    seed = f"v1|{repository_id.strip()}|{snapshot_id.strip()}|{impact_key.strip()}"
    return str(uuid.uuid5(IMPACT_ANALYSIS_NAMESPACE_UUID, seed))


def build_impact_node_key(
    *,
    entity_id: str | None,
    entity_canonical_key: str,
) -> str:
    """Canonical node key preventing duplicate entity entries within one ImpactAnalysis."""
    raw = f"entity:{entity_id.strip()}" if entity_id else f"key:{entity_canonical_key.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def derive_impact_node_id(
    *,
    impact_analysis_id: str,
    node_key: str,
) -> str:
    """Derive deterministic UUIDv5 ImpactNode ID within an ImpactAnalysis."""
    seed = f"{impact_analysis_id.strip()}|{node_key.strip()}"
    return str(uuid.uuid5(IMPACT_NODE_NAMESPACE_UUID, seed))
