"""Deterministic SHA-256 and UUIDv5 identity helpers for RemediationStrategy (Phase 5.5.2a)."""

import uuid
import hashlib

REMEDIATION_STRATEGY_NAMESPACE_UUID = uuid.UUID("c41f8b2d-7e91-4d3a-9c52-8b3d1e6a5520")


def _normalize_required_part(value: str, field_name: str, *, case: str = "preserve") -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty or whitespace.")
    if case == "upper":
        return cleaned.upper()
    if case == "lower":
        return cleaned.lower()
    return cleaned


def build_strategy_key(
    *,
    repository_id: str,
    snapshot_id: str,
    engineering_decision_id: str,
    strategy_code: str,
    policy_id: str,
    policy_version: str,
) -> str:
    """Build deterministic SHA-256 key scoped by repo, snapshot, decision, strategy code, and policy version.

    Deliberately excludes timestamps, recommendation rank, explanation prose, or mutable metadata so
    descriptive improvements or ranking ties never alter semantic strategy identity.
    """
    payload = "|".join(
        [
            "strategy-v1",
            _normalize_required_part(repository_id, "repository_id"),
            _normalize_required_part(snapshot_id, "snapshot_id"),
            _normalize_required_part(engineering_decision_id, "engineering_decision_id"),
            _normalize_required_part(strategy_code, "strategy_code", case="upper"),
            _normalize_required_part(policy_id, "policy_id", case="lower"),
            _normalize_required_part(policy_version, "policy_version"),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_strategy_id(
    *,
    repository_id: str,
    snapshot_id: str,
    engineering_decision_id: str,
    strategy_code: str,
    policy_id: str,
    policy_version: str,
) -> str:
    """Derive collision-resistant deterministic UUIDv5 identifier from normalized semantic components."""
    strategy_key = build_strategy_key(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        engineering_decision_id=engineering_decision_id,
        strategy_code=strategy_code,
        policy_id=policy_id,
        policy_version=policy_version,
    )
    repo_norm = _normalize_required_part(repository_id, "repository_id")
    snap_norm = _normalize_required_part(snapshot_id, "snapshot_id")
    seed = f"v1|{repo_norm}|{snap_norm}|{strategy_key}"
    return str(uuid.uuid5(REMEDIATION_STRATEGY_NAMESPACE_UUID, seed))
