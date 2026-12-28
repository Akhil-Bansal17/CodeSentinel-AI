"""Deterministic SHA-256 and UUIDv5 identity helpers for RemediationPlan (Phase 5.5.3a)."""

import hashlib
from typing import Optional, Sequence
import uuid

from backend.app.services.intelligence.plan_contracts import (
    PlanGateCategory,
    PlanScope,
    PlanTaskType,
)

REMEDIATION_PLAN_NAMESPACE_UUID = uuid.UUID("a92d4e18-5c73-4f19-8a64-2b1e7c4d5530")


def _norm_part(value: str, field_name: str, *, case: str = "preserve") -> str:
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


def _norm_id_tuple(values: Sequence[str], field_name: str) -> tuple[str, ...]:
    if not values:
        raise ValueError(f"{field_name} must contain at least one identifier.")
    cleaned = sorted({_norm_part(v, field_name) for v in values})
    return tuple(cleaned)


def build_plan_family_key(
    *,
    repository_id: str,
    snapshot_id: str,
    plan_scope: PlanScope | str,
    engineering_decision_ids: Sequence[str],
    selected_strategy_ids: Sequence[str],
    policy_id: str,
    policy_version: str,
) -> str:
    """Build deterministic SHA-256 key identifying a logical composition family.

    Strictly separates SINGLE_DECISION from SNAPSHOT_BUNDLE and orders strategy/decision IDs
    canonically without including timestamps, mutable descriptions, or revision numbers.
    """
    scope_enum = plan_scope if isinstance(plan_scope, PlanScope) else PlanScope(str(plan_scope).strip())
    norm_decs = _norm_id_tuple(engineering_decision_ids, "engineering_decision_ids")
    if scope_enum == PlanScope.SINGLE_DECISION and len(norm_decs) != 1:
        raise ValueError(
            "SINGLE_DECISION plan family requires exactly one engineering_decision_id."
        )
    norm_strats = _norm_id_tuple(selected_strategy_ids, "selected_strategy_ids")

    payload = "|".join(
        [
            "plan-family-v1",
            _norm_part(repository_id, "repository_id"),
            _norm_part(snapshot_id, "snapshot_id"),
            scope_enum.value,
            ",".join(norm_decs),
            ",".join(norm_strats),
            _norm_part(policy_id, "policy_id", case="lower"),
            _norm_part(policy_version, "policy_version"),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_plan_key(
    *,
    plan_family_key: str,
    plan_revision: int,
) -> str:
    """Build deterministic SHA-256 key for an immutable plan revision."""
    family_norm = _norm_part(plan_family_key, "plan_family_key", case="lower")
    if len(family_norm) != 64:
        raise ValueError("plan_family_key must be a 64-character SHA-256 hex digest.")
    if not isinstance(plan_revision, int) or isinstance(plan_revision, bool) or plan_revision < 1:
        raise ValueError("plan_revision must be an integer >= 1.")

    payload = f"plan-rev-v1|{family_norm}|{plan_revision}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_plan_id(
    *,
    repository_id: str,
    snapshot_id: str,
    plan_key: str,
) -> str:
    """Derive deterministic UUIDv5 identifier for a versioned RemediationPlan."""
    repo_norm = _norm_part(repository_id, "repository_id")
    snap_norm = _norm_part(snapshot_id, "snapshot_id")
    key_norm = _norm_part(plan_key, "plan_key", case="lower")
    if len(key_norm) != 64:
        raise ValueError("plan_key must be a 64-character SHA-256 hex digest.")
    return str(uuid.uuid5(REMEDIATION_PLAN_NAMESPACE_UUID, f"plan-id-v1|{repo_norm}|{snap_norm}|{key_norm}"))


def build_task_key(
    *,
    plan_key: str,
    task_type: PlanTaskType | str,
    consolidation_key: str,
) -> str:
    """Build deterministic SHA-256 task identity independent of prose, status, or sequence order."""
    p_key = _norm_part(plan_key, "plan_key", case="lower")
    if len(p_key) != 64:
        raise ValueError("plan_key must be a 64-character SHA-256 hex digest.")
    t_type = task_type if isinstance(task_type, PlanTaskType) else PlanTaskType(str(task_type).strip())
    cons_norm = _norm_part(consolidation_key, "consolidation_key", case="lower")
    payload = f"plan-task-v1|{p_key}|{t_type.value}|{cons_norm}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_task_id(
    *,
    plan_key: str,
    task_key: str,
) -> str:
    """Derive deterministic UUIDv5 identifier for a RemediationPlanTask."""
    p_key = _norm_part(plan_key, "plan_key", case="lower")
    t_key = _norm_part(task_key, "task_key", case="lower")
    return str(uuid.uuid5(REMEDIATION_PLAN_NAMESPACE_UUID, f"task-id-v1|{p_key}|{t_key}"))


def build_gate_key(
    *,
    plan_key: str,
    gate_category: PlanGateCategory | str,
    check_target: str,
    task_key: Optional[str] = None,
) -> str:
    """Build deterministic SHA-256 validation gate identity deduplicating equivalent checks."""
    p_key = _norm_part(plan_key, "plan_key", case="lower")
    if len(p_key) != 64:
        raise ValueError("plan_key must be a 64-character SHA-256 hex digest.")
    cat = gate_category if isinstance(gate_category, PlanGateCategory) else PlanGateCategory(str(gate_category).strip())
    target_norm = _norm_part(check_target, "check_target", case="lower")
    scope_task = _norm_part(task_key, "task_key", case="lower") if task_key is not None else "__plan__"
    payload = f"plan-gate-v1|{p_key}|{cat.value}|{target_norm}|{scope_task}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_gate_id(
    *,
    plan_key: str,
    gate_key: str,
) -> str:
    """Derive deterministic UUIDv5 identifier for a RemediationPlanValidationGate."""
    p_key = _norm_part(plan_key, "plan_key", case="lower")
    g_key = _norm_part(gate_key, "gate_key", case="lower")
    return str(uuid.uuid5(REMEDIATION_PLAN_NAMESPACE_UUID, f"gate-id-v1|{p_key}|{g_key}"))
