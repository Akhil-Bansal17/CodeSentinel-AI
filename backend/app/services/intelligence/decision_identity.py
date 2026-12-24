"""Deterministic SHA-256 and UUIDv5 identity helpers for EngineeringDecision (Phase 5.5.1)."""

import hashlib
import uuid

ENGINEERING_DECISION_NAMESPACE_UUID = uuid.UUID("e72b9c41-4a1f-4d8e-b310-6f2a8c9d5501")


def build_decision_key(
    *,
    repository_id: str,
    snapshot_id: str,
    root_cause_candidate_id: str,
    policy_id: str,
    policy_version: str,
) -> str:
    """Build deterministic SHA-256 key scoped by repo, snapshot, candidate, and policy version.

    Embedding policy_id + policy_version ensures re-evaluating the same snapshot under a newer
    policy version creates a separate historical record rather than rewriting older decisions.
    """
    payload = "|".join(
        [
            "decision-v1",
            repository_id.strip(),
            snapshot_id.strip(),
            root_cause_candidate_id.strip(),
            policy_id.strip(),
            policy_version.strip(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_decision_id(
    *,
    repository_id: str,
    snapshot_id: str,
    decision_key: str,
) -> str:
    """Derive collision-resistant deterministic UUIDv5 ID scoped to repo and snapshot."""
    seed = f"v1|{repository_id.strip()}|{snapshot_id.strip()}|{decision_key.strip()}"
    return str(uuid.uuid5(ENGINEERING_DECISION_NAMESPACE_UUID, seed))
