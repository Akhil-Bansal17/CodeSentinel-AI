"""Deterministic, snapshot-aware correlation identity builders (Phase 5.2)."""

import hashlib
from typing import Iterable
import uuid

from backend.app.services.intelligence.correlation_contracts import (
    CorrelationMembershipRole,
    CorrelationType,
)

CORRELATION_GROUP_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30201")
CORRELATION_MEMBERSHIP_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30202")


def build_correlation_key(
    *,
    repository_id: str,
    snapshot_id: str,
    correlation_type: CorrelationType | str,
    rule_id: str,
    rule_version: str,
    anchor_key: str,
    entity_keys: Iterable[str],
    evidence_keys: Iterable[str],
) -> str:
    """Compute a deterministic SHA-256 identity key for a CorrelationGroup.

    Incorporates repository, snapshot, rule ID/version, correlation type, canonical anchor,
    sorted entity canonical keys, and sorted evidence identity keys so repeated runs remain
    strictly idempotent while changed evidence triggers clean reconciliation.
    """
    ctype = (
        correlation_type.value
        if isinstance(correlation_type, CorrelationType)
        else str(correlation_type)
    )
    sorted_entities = ",".join(sorted({k.strip() for k in entity_keys if k and k.strip()}))
    sorted_evidence = ",".join(sorted({k.strip() for k in evidence_keys if k and k.strip()}))
    payload = "|".join(
        [
            "v1",
            repository_id.strip(),
            snapshot_id.strip(),
            ctype.strip(),
            rule_id.strip(),
            rule_version.strip(),
            anchor_key.strip(),
            sorted_entities,
            sorted_evidence,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_correlation_group_id(
    *,
    repository_id: str,
    snapshot_id: str,
    correlation_key: str,
) -> str:
    """Derive a collision-resistant UUIDv5 group ID scoped cleanly to repo & snapshot."""
    seed = f"v1|{repository_id.strip()}|{snapshot_id.strip()}|{correlation_key.strip()}"
    return str(uuid.uuid5(CORRELATION_GROUP_NAMESPACE_UUID, seed))


def derive_correlation_membership_id(
    *,
    correlation_group_id: str,
    evidence_id: str,
    entity_id: str,
    relationship_role: CorrelationMembershipRole | str,
) -> str:
    """Derive deterministic UUIDv5 membership ID preventing duplicate association rows."""
    role_val = (
        relationship_role.value
        if isinstance(relationship_role, CorrelationMembershipRole)
        else str(relationship_role)
    )
    seed = f"{correlation_group_id.strip()}|{evidence_id.strip()}|{entity_id.strip()}|{role_val}"
    return str(uuid.uuid5(CORRELATION_MEMBERSHIP_NAMESPACE_UUID, seed))
