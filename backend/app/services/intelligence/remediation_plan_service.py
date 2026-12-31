"""Persistent Remediation Plan & Lifecycle Service (Phase 5.5.3c).

Provides durable PostgreSQL/SQLAlchemy persistence, deterministic idempotency,
revision immutability, normalized provenance/task/dependency/gate storage,
explicit task carry-over evaluation, append-only lifecycle audit trails, and
optimistic/pessimistic concurrency control while keeping pure Phase 5.5.3a/b
domain composition and Phase 7 remediation execution cleanly separated.
"""

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, List, Literal, Optional, Sequence, Set, Tuple
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ConflictError, EntityValidationError, NotFoundError
from backend.app.models.base import Repository, RepositorySnapshot
from backend.app.models.decision import EngineeringDecision
from backend.app.models.plan import (
    TERMINAL_GATE_STATUSES,
    TERMINAL_PLAN_STATUSES,
    TERMINAL_TASK_STATUSES,
    VALID_GATE_TRANSITIONS,
    VALID_PLAN_TRANSITIONS,
    VALID_TASK_TRANSITIONS,
    RemediationPlan,
    RemediationPlanConflict,
    RemediationPlanDecision,
    RemediationPlanGateEvent,
    RemediationPlanLifecycleEvent,
    RemediationPlanReadinessFinding,
    RemediationPlanRevision,
    RemediationPlanStrategy,
    RemediationPlanTask,
    RemediationPlanTaskDependency,
    RemediationPlanTaskLifecycleEvent,
    RemediationPlanValidationGate,
)
from backend.app.models.strategy import RemediationStrategy
from backend.app.services.intelligence.plan_composer import PlanComposer
from backend.app.services.intelligence.plan_contracts import (
    DEFAULT_PLAN_POLICY_ID,
    DEFAULT_PLAN_POLICY_VERSION,
    GateRequirementLevel,
    PlanActorContext,
    PlanCompositionInput,
    PlanCompositionResult,
    PlanDependencyType,
    PlanGateCategory,
    PlanGateStatus,
    PlanScope,
    PlanStatus,
    PlanStrategyInputRef,
    PlanTaskDraft,
    PlanTaskStatus,
    RemediationPlanDraft,
)
from backend.app.services.intelligence.plan_dependency_graph import (
    PlanDependencyGraph,
    PlanGraphCycleError,
    PlanGraphReferenceError,
)
from backend.app.services.intelligence.plan_readiness_validator import (
    PlanReadinessFinding,
    PlanReadinessOutcome,
    PlanReadinessReport,
)
from backend.app.services.intelligence.plan_task_catalog import (
    DEFAULT_PLAN_TASK_CATALOG,
    PlanTaskCatalog,
)
from backend.app.services.intelligence.strategy_contracts import (
    StrategyCategory,
    StrategyEligibilityTier,
    StrategyPhase7Compatibility,
    StrategySelectionStatus,
    StrategyStatus,
)


class TrustedValidationEvidence(BaseModel):
    """Trusted verification proof required before transitioning a validation gate to 'passed'."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_source: Literal[
        "ci_run",
        "test_runner",
        "security_scanner",
        "static_analyzer",
        "architecture_checker",
        "manual_attestation",
    ]
    evidence_record_id: str = Field(..., min_length=1, max_length=128)
    verification_digest: str = Field(..., min_length=16, max_length=128)
    verified_by_actor_id: str = Field(..., min_length=1, max_length=128)
    verified_at: datetime
    summary: str = Field(..., min_length=5, max_length=1000)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _reject_auto_composition_forgery(self) -> "TrustedValidationEvidence":
        cleaned_actor = self.verified_by_actor_id.strip().lower()
        if cleaned_actor in (
            "system:plan_engine",
            "system:plan_composer",
            "system:auto_pass",
        ):
            raise ValueError(
                "Plan composition engine actors cannot issue trusted gate validation evidence."
            )
        if not self.evidence_record_id.strip() or not self.verification_digest.strip():
            raise ValueError("Trusted validation evidence requires non-empty record ID and digest.")
        return self


class TaskCompletionAttestation(BaseModel):
    """Structured attestation required to mark a remediation task 'completed'."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    criteria_satisfied: Tuple[str, ...] = Field(..., min_length=1)
    evidence_refs: Tuple[str, ...] = Field(..., min_length=1)
    summary: str = Field(..., min_length=5, max_length=1500)
    verified_gate_keys: Tuple[str, ...] = Field(default_factory=tuple)


class PlanApprovalAttestation(BaseModel):
    """Explicit non-engine approval attestation required for ready_for_review -> approved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    approver: PlanActorContext
    rationale: str = Field(..., min_length=5, max_length=1500)
    reviewed_conflicts: bool = True

    @model_validator(mode="after")
    def _require_non_system_approver(self) -> "PlanApprovalAttestation":
        if self.approver.actor_type.strip().lower() == "system":
            raise ValueError(
                "A RemediationPlan cannot be approved automatically by a 'system' actor."
            )
        if not self.rationale.strip():
            raise ValueError("Approval rationale must be non-empty.")
        return self


class PlanPersistenceResult(BaseModel):
    """Structured summary of an atomic plan persistence or replanning operation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: str
    plan_family_key: str
    plan_identity_key: str
    revision_id: str
    revision_number: int
    repository_id: str
    snapshot_id: str
    status: str
    readiness_outcome: str
    idempotent_hit: bool
    carried_over_task_ids: Tuple[str, ...] = Field(default_factory=tuple)
    tasks_count: int
    dependencies_count: int
    gates_count: int
    conflicts_count: int
    readiness_findings_count: int
    created_at: datetime


def _derive_plan_aggregate_id(
    *,
    repository_id: str,
    snapshot_id: str,
    plan_family_key: str,
) -> str:
    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"codesentinel:plan-family:{repository_id}:{snapshot_id}:{plan_family_key}",
        )
    )


def _derive_finding_key(
    *,
    plan_key: str,
    finding: PlanReadinessFinding,
) -> str:
    payload = "|".join(
        [
            "readiness-finding-v1",
            plan_key,
            finding.dimension.strip().lower(),
            finding.finding_code.strip().upper(),
            finding.severity.value,
            ",".join(sorted(finding.affected_task_keys)),
            ",".join(sorted(finding.affected_strategy_ids)),
            ",".join(sorted(finding.affected_gate_keys)),
            finding.message.strip(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _compute_specification_digest(
    *,
    draft: RemediationPlanDraft,
    readiness: PlanReadinessReport,
) -> str:
    """Compute canonical SHA-256 over immutable revision specification (excludes mutable runtime statuses)."""
    canonical = {
        "plan_family_key": draft.plan_family_key,
        "plan_key": draft.plan_key,
        "plan_revision": draft.plan_revision,
        "repository_id": draft.repository_id,
        "snapshot_id": draft.snapshot_id,
        "plan_scope": draft.plan_scope.value,
        "engineering_decision_ids": list(draft.engineering_decision_ids),
        "selected_strategy_ids": list(draft.selected_strategy_ids),
        "decision_outcomes": list(draft.decision_outcomes),
        "policy_id": draft.policy_id,
        "policy_version": draft.policy_version,
        "task_catalog_version": draft.task_catalog_version,
        "tasks": [
            {
                "task_key": t.task_key,
                "task_type": t.task_type.value,
                "template_code": t.template_code,
                "consolidation_key": t.consolidation_key,
                "target_component": t.target_component,
                "target_file_path": t.target_file_path,
                "linked_strategy_ids": list(t.linked_strategy_ids),
                "engineering_decision_ids": list(t.engineering_decision_ids),
                "supporting_evidence_ids": list(t.supporting_evidence_ids),
                "completion_criteria": list(t.completion_criteria),
                "sequence_order": t.sequence_order,
                "dag_wave": t.dag_wave,
            }
            for t in draft.tasks
        ],
        "dependency_edges": [
            {
                "upstream_task_key": e.upstream_task_key,
                "downstream_task_key": e.downstream_task_key,
                "dependency_type": e.dependency_type.value,
                "rationale": e.rationale,
            }
            for e in draft.dependency_edges
        ],
        "validation_gates": [
            {
                "gate_key": g.gate_key,
                "gate_category": g.gate_category.value,
                "requirement_level": g.requirement_level.value,
                "initial_status": g.initial_status.value,
                "check_target": g.check_target,
                "associated_task_keys": list(g.associated_task_keys),
            }
            for g in draft.validation_gates
        ],
        "conflicts": [
            {
                "conflict_key": c.conflict_key,
                "conflict_code": c.conflict_code,
                "severity": c.severity.value,
            }
            for c in draft.conflicts
        ],
        "readiness_findings": [
            {
                "finding_code": f.finding_code,
                "dimension": f.dimension,
                "severity": f.severity.value,
                "message": f.message,
            }
            for f in readiness.findings
        ],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class RemediationPlanService:
    """Transaction-safe persistence & lifecycle service for CodeSentinel RemediationPlans."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _is_postgresql(self) -> bool:
        try:
            bind = self.db.get_bind()
            return bind is not None and bind.dialect.name == "postgresql"
        except Exception:
            return False

    def _finalize_write(self, *, commit: bool) -> None:
        if commit:
            self.db.commit()
        else:
            self.db.flush()

    def _rollback_if_owned(self, *, commit: bool) -> None:
        if commit:
            self.db.rollback()

    def _require_repo_and_snapshot(
        self, repository_id: str, snapshot_id: str
    ) -> Tuple[Repository, RepositorySnapshot]:
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)
        return repo, snap

    def _load_strategy_inputs(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        strategy_ids: Sequence[str],
    ) -> Tuple[
        Tuple[PlanStrategyInputRef, ...],
        Dict[str, RemediationStrategy],
        Dict[str, EngineeringDecision],
    ]:
        if not strategy_ids:
            raise EntityValidationError("At least one selected strategy ID is required.")
        unique_ids = sorted(set(strategy_ids))
        strat_rows = list(
            self.db.scalars(
                select(RemediationStrategy).where(RemediationStrategy.id.in_(unique_ids))
            ).all()
        )
        strat_map = {s.id: s for s in strat_rows}
        missing = [sid for sid in unique_ids if sid not in strat_map]
        if missing:
            raise NotFoundError("RemediationStrategy", missing[0])

        dec_ids: Set[str] = set()
        for s in strat_rows:
            if s.repository_id != repository_id or s.snapshot_id != snapshot_id:
                raise EntityValidationError(
                    f"Strategy '{s.id}' belongs to ({s.repository_id}/{s.snapshot_id}), "
                    f"violating target scope ({repository_id}/{snapshot_id})."
                )
            if s.status != StrategyStatus.ACTIVE.value:
                raise ConflictError(
                    f"Strategy '{s.id}' has status '{s.status}' and cannot enter a plan."
                )
            if s.selection_status != StrategySelectionStatus.SELECTED.value:
                raise EntityValidationError(
                    f"Strategy '{s.id}' is not selected (selection_status='{s.selection_status}')."
                )
            if s.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value:
                raise EntityValidationError(
                    f"Strategy '{s.id}' is rejected_unsafe_or_unsupported and forbidden in planning."
                )
            dec_ids.add(s.engineering_decision_id)

        dec_rows = list(
            self.db.scalars(
                select(EngineeringDecision).where(EngineeringDecision.id.in_(sorted(dec_ids)))
            ).all()
        )
        dec_map = {d.id: d for d in dec_rows}
        for did in sorted(dec_ids):
            d = dec_map.get(did)
            if d is None:
                raise NotFoundError("EngineeringDecision", did)
            if d.repository_id != repository_id or d.snapshot_id != snapshot_id:
                raise EntityValidationError(
                    f"EngineeringDecision '{did}' violates repository/snapshot scope."
                )

        refs: List[PlanStrategyInputRef] = []
        for sid in unique_ids:
            s = strat_map[sid]
            d = dec_map[s.engineering_decision_id]
            comp = s.affected_components_json or {}
            factors = d.decision_factors_json or {}
            comp_info = factors.get("completeness") or {}
            supp_ids = tuple(s.supporting_evidence_ids_json or ())
            prov_total = int(comp_info.get("provenance_total_count", len(supp_ids)))
            prov_verified = int(comp_info.get("provenance_verified_count", len(supp_ids)))
            p7 = s.phase7_compatibility_json or {}
            refs.append(
                PlanStrategyInputRef(
                    repository_id=s.repository_id,
                    snapshot_id=s.snapshot_id,
                    engineering_decision_id=s.engineering_decision_id,
                    decision_outcome=d.decision_outcome,
                    root_cause_candidate_id=s.root_cause_candidate_id,
                    strategy_id=s.id,
                    strategy_key=s.strategy_key,
                    strategy_code=s.strategy_code,
                    strategy_category=StrategyCategory(s.strategy_category),
                    eligibility_tier=StrategyEligibilityTier(s.eligibility_tier),
                    selection_status=StrategySelectionStatus(s.selection_status),
                    selection_group_key=s.selection_group_key,
                    requires_code_modification=bool(s.requires_code_modification),
                    supporting_evidence_ids=supp_ids,
                    provenance_verified_count=max(prov_verified, 1 if supp_ids else 0),
                    provenance_total_count=max(prov_total, len(supp_ids)),
                    affected_files=tuple(comp.get("affected_files") or ()),
                    affected_modules=tuple(comp.get("affected_modules") or ()),
                    affected_packages=tuple(comp.get("affected_packages") or ()),
                    phase7_compatibility=StrategyPhase7Compatibility(**p7)
                    if p7
                    else StrategyPhase7Compatibility(),
                )
            )
        return tuple(refs), strat_map, dec_map

    # ------------------------------------------------------------------
    # Composition & Atomic Persistence
    # ------------------------------------------------------------------

    def compose_and_persist(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        selected_strategy_ids: Sequence[str],
        plan_scope: PlanScope = PlanScope.SINGLE_DECISION,
        plan_revision: int = 1,
        previous_plan_id: Optional[str] = None,
        previous_plan_revision: Optional[int] = None,
        revision_reason: str = "Initial remediation plan composition.",
        policy_id: str = DEFAULT_PLAN_POLICY_ID,
        policy_version: str = DEFAULT_PLAN_POLICY_VERSION,
        task_catalog: PlanTaskCatalog = DEFAULT_PLAN_TASK_CATALOG,
        generation_context: Optional[Dict[str, Any]] = None,
        actor: Optional[PlanActorContext] = None,
        carry_over_completed_tasks: bool = False,
        commit: bool = True,
    ) -> PlanPersistenceResult:
        """Load verified strategies from DB, compose via pure PlanComposer, and persist atomically."""
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        refs, strat_map, dec_map = self._load_strategy_inputs(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            strategy_ids=selected_strategy_ids,
        )
        resolved_actor = actor or PlanActorContext.system_default()
        decision_ids = tuple(sorted({r.engineering_decision_id for r in refs}))
        try:
            comp_input = PlanCompositionInput(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                plan_scope=plan_scope,
                engineering_decision_ids=decision_ids,
                selected_strategy_ids=tuple(r.strategy_id for r in refs),
                strategies=refs,
                policy_id=policy_id,
                policy_version=policy_version,
                plan_revision=plan_revision,
                previous_plan_id=previous_plan_id,
                previous_plan_revision=previous_plan_revision,
                generation_context=generation_context or {},
                actor=resolved_actor,
            )
        except Exception as exc:
            raise EntityValidationError(str(exc)) from exc

        comp_result, readiness = PlanComposer.compose(comp_input, task_catalog=task_catalog)
        return self.persist_composed_plan(
            comp_result,
            readiness,
            revision_reason=revision_reason,
            actor=resolved_actor,
            carry_over_completed_tasks=carry_over_completed_tasks,
            composition_input_snapshot=comp_input.model_dump(mode="json"),
            loaded_strategies=strat_map,
            loaded_decisions=dec_map,
            commit=commit,
        )

    def create_revision(
        self,
        repository_id: str,
        snapshot_id: str,
        plan_id: str,
        *,
        selected_strategy_ids: Optional[Sequence[str]] = None,
        revision_reason: str,
        policy_id: Optional[str] = None,
        policy_version: Optional[str] = None,
        task_catalog: PlanTaskCatalog = DEFAULT_PLAN_TASK_CATALOG,
        generation_context: Optional[Dict[str, Any]] = None,
        actor: Optional[PlanActorContext] = None,
        expected_plan_version: Optional[int] = None,
        carry_over_completed_tasks: bool = True,
        commit: bool = True,
    ) -> PlanPersistenceResult:
        """Replan an existing RemediationPlan cleanly as revision N+1 without mutating historical revisions."""
        cleaned_reason = (revision_reason or "").strip()
        if len(cleaned_reason) < 5:
            raise EntityValidationError("revision_reason must be at least 5 characters.")

        plan = self._get_locked_plan(repository_id, snapshot_id, plan_id)
        if expected_plan_version is not None and plan.version_number != expected_plan_version:
            raise ConflictError(
                f"Optimistic lock mismatch on RemediationPlan '{plan_id}': "
                f"expected version {expected_plan_version}, found {plan.version_number}."
            )
        if plan.status == PlanStatus.SUPERSEDED.value:
            raise ConflictError("Cannot create a new revision on a superseded RemediationPlan.")

        if selected_strategy_ids is not None:
            strat_ids = list(selected_strategy_ids)
        else:
            meta = plan.source_composition_metadata_json or {}
            strat_ids = list(meta.get("selected_strategy_ids") or ())
            if not strat_ids:
                raise EntityValidationError(
                    "Unable to resolve strategy selection from existing plan metadata."
                )

        return self.compose_and_persist(
            repository_id,
            snapshot_id,
            selected_strategy_ids=strat_ids,
            plan_scope=PlanScope(plan.plan_scope),
            plan_revision=plan.current_revision_number + 1,
            previous_plan_id=plan.id,
            previous_plan_revision=plan.current_revision_number,
            revision_reason=cleaned_reason,
            policy_id=policy_id or plan.policy_id,
            policy_version=policy_version or plan.policy_version,
            task_catalog=task_catalog,
            generation_context=generation_context,
            actor=actor,
            carry_over_completed_tasks=carry_over_completed_tasks,
            commit=commit,
        )

    def persist_composed_plan(
        self,
        composition_result: PlanCompositionResult,
        readiness: PlanReadinessReport,
        *,
        revision_reason: str = "Initial remediation plan composition.",
        actor: Optional[PlanActorContext] = None,
        carry_over_completed_tasks: bool = False,
        composition_input_snapshot: Optional[Dict[str, Any]] = None,
        loaded_strategies: Optional[Dict[str, RemediationStrategy]] = None,
        loaded_decisions: Optional[Dict[str, EngineeringDecision]] = None,
        commit: bool = True,
    ) -> PlanPersistenceResult:
        """Persist a pure PlanCompositionResult + PlanReadinessReport atomically."""
        draft = composition_result.plan
        cleaned_reason = (revision_reason or "").strip() or "Initial remediation plan composition."
        resolved_actor = actor or PlanActorContext(
            actor_id=draft.actor_id,
            actor_type=draft.actor_type,
        )

        # Validate pure DAG strictly before any database writes
        if draft.tasks:
            try:
                PlanDependencyGraph.validate_and_order(
                    draft.tasks,
                    draft.dependency_edges,
                    expected_plan_key=draft.plan_key,
                )
            except (PlanGraphCycleError, PlanGraphReferenceError) as exc:
                raise EntityValidationError(f"Dependency DAG validation failed: {exc}") from exc

        # Ensure gates never start 'passed' (Section 3.7 safeguard)
        for g in draft.validation_gates:
            if g.initial_status not in (PlanGateStatus.PENDING, PlanGateStatus.UNAVAILABLE) or g.validation_completed:
                raise EntityValidationError(
                    f"Gate '{g.gate_key}' cannot be persisted in completed/passed initial state."
                )

        self._require_repo_and_snapshot(draft.repository_id, draft.snapshot_id)

        if loaded_strategies is None or loaded_decisions is None:
            _, strat_map, dec_map = self._load_strategy_inputs(
                repository_id=draft.repository_id,
                snapshot_id=draft.snapshot_id,
                strategy_ids=draft.selected_strategy_ids,
            )
        else:
            strat_map = loaded_strategies
            dec_map = loaded_decisions

        if set(draft.engineering_decision_ids) - set(dec_map.keys()):
            raise NotFoundError(
                "EngineeringDecision",
                sorted(set(draft.engineering_decision_ids) - set(dec_map.keys()))[0],
            )
        for did, dec_row in dec_map.items():
            if dec_row.repository_id != draft.repository_id or dec_row.snapshot_id != draft.snapshot_id:
                raise EntityValidationError(
                    f"EngineeringDecision '{did}' violates repository/snapshot scope."
                )

        spec_digest = _compute_specification_digest(draft=draft, readiness=readiness)
        now = datetime.now(timezone.utc)
        plan_agg_id = _derive_plan_aggregate_id(
            repository_id=draft.repository_id,
            snapshot_id=draft.snapshot_id,
            plan_family_key=draft.plan_family_key,
        )

        # Acquire nested savepoint if caller owns outer transaction; otherwise wrap commit/rollback cleanly.
        try:
            with self.db.begin_nested():
                existing_rev = self.db.scalar(
                    select(RemediationPlanRevision).where(
                        RemediationPlanRevision.repository_id == draft.repository_id,
                        RemediationPlanRevision.snapshot_id == draft.snapshot_id,
                        RemediationPlanRevision.revision_identity_key == draft.plan_key,
                    )
                )
                if existing_rev is not None:
                    if existing_rev.specification_digest != spec_digest:
                        raise ConflictError(
                            f"Immutable revision identity '{draft.plan_key}' already exists with a different specification digest."
                        )
                    res_idem = self._build_idempotent_result(existing_rev)
                    if commit:
                        self.db.commit()
                    return res_idem

                existing_plan_stmt = select(RemediationPlan).where(
                    RemediationPlan.repository_id == draft.repository_id,
                    RemediationPlan.snapshot_id == draft.snapshot_id,
                    RemediationPlan.plan_family_key == draft.plan_family_key,
                )
                if self._is_postgresql():
                    existing_plan_stmt = existing_plan_stmt.with_for_update()
                existing_plan = self.db.scalar(existing_plan_stmt)

                if existing_plan is None:
                    plan_row = RemediationPlan(
                        id=plan_agg_id,
                        repository_id=draft.repository_id,
                        snapshot_id=draft.snapshot_id,
                        plan_family_key=draft.plan_family_key,
                        plan_identity_key=draft.plan_key,
                        plan_scope=draft.plan_scope.value,
                        current_revision_number=draft.plan_revision,
                        current_revision_id=draft.id,
                        status=draft.status.value,
                        title=draft.title,
                        summary=draft.summary,
                        policy_id=draft.policy_id,
                        policy_version=draft.policy_version,
                        task_catalog_version=draft.task_catalog_version,
                        source_composition_metadata_json={
                            "decision_outcomes": list(draft.decision_outcomes),
                            "engineering_decision_ids": list(draft.engineering_decision_ids),
                            "selected_strategy_ids": list(draft.selected_strategy_ids),
                            "execution_authorized": False,
                            "requires_human_approval": True,
                        },
                        actor_id=resolved_actor.actor_id,
                        actor_type=resolved_actor.actor_type,
                        execution_authorized=False,
                        requires_human_approval=True,
                        version_number=1,
                        created_at=now,
                        updated_at=now,
                    )
                    self.db.add(plan_row)
                    self.db.flush()
                    prev_rev_row: Optional[RemediationPlanRevision] = None
                else:
                    if existing_plan.status == PlanStatus.SUPERSEDED.value:
                        raise ConflictError(
                            f"Plan '{existing_plan.id}' is superseded and cannot accept new revisions."
                        )
                    if draft.plan_revision <= existing_plan.current_revision_number:
                        # Re-check if revision row exists under lock
                        clash_rev = self.db.scalar(
                            select(RemediationPlanRevision).where(
                                RemediationPlanRevision.plan_id == existing_plan.id,
                                RemediationPlanRevision.revision_number == draft.plan_revision,
                            )
                        )
                        if clash_rev is not None:
                            if clash_rev.specification_digest == spec_digest:
                                res_idem = self._build_idempotent_result(clash_rev)
                                if commit:
                                    self.db.commit()
                                return res_idem
                            raise ConflictError(
                                f"Plan revision {draft.plan_revision} already exists with different content."
                            )
                        raise ConflictError(
                            f"New revision_number ({draft.plan_revision}) must exceed current_revision_number "
                            f"({existing_plan.current_revision_number})."
                        )

                    prev_rev_stmt = select(RemediationPlanRevision).where(
                        RemediationPlanRevision.plan_id == existing_plan.id,
                        RemediationPlanRevision.is_current.is_(True),
                    )
                    if self._is_postgresql():
                        prev_rev_stmt = prev_rev_stmt.with_for_update()
                    prev_rev_row = self.db.scalar(prev_rev_stmt)
                    prev_rev_old_status: Optional[str] = None
                    if prev_rev_row is not None:
                        prev_rev_old_status = prev_rev_row.status
                        prev_rev_row.is_current = False
                        prev_rev_row.status = PlanStatus.SUPERSEDED.value
                        prev_rev_row.superseded_at = now
                        prev_rev_row.version_number += 1
                    self.db.flush()

                    existing_plan.current_revision_number = draft.plan_revision
                    existing_plan.current_revision_id = draft.id
                    existing_plan.plan_identity_key = draft.plan_key
                    existing_plan.status = draft.status.value
                    existing_plan.title = draft.title
                    existing_plan.summary = draft.summary
                    existing_plan.policy_id = draft.policy_id
                    existing_plan.policy_version = draft.policy_version
                    existing_plan.task_catalog_version = draft.task_catalog_version
                    existing_plan.source_composition_metadata_json = {
                        "decision_outcomes": list(draft.decision_outcomes),
                        "engineering_decision_ids": list(draft.engineering_decision_ids),
                        "selected_strategy_ids": list(draft.selected_strategy_ids),
                        "execution_authorized": False,
                        "requires_human_approval": True,
                    }
                    existing_plan.version_number += 1
                    existing_plan.updated_at = now
                    plan_row = existing_plan

                # Insert immutable revision record
                rev_row = RemediationPlanRevision(
                    id=draft.id,
                    plan_id=plan_row.id,
                    repository_id=draft.repository_id,
                    snapshot_id=draft.snapshot_id,
                    revision_number=draft.plan_revision,
                    revision_identity_key=draft.plan_key,
                    specification_digest=spec_digest,
                    status=draft.status.value,
                    is_current=True,
                    previous_revision_id=prev_rev_row.id if prev_rev_row else None,
                    revision_reason=cleaned_reason,
                    composition_input_json=composition_input_snapshot
                    or {
                        "plan_scope": draft.plan_scope.value,
                        "engineering_decision_ids": list(draft.engineering_decision_ids),
                        "selected_strategy_ids": list(draft.selected_strategy_ids),
                        "decision_outcomes": list(draft.decision_outcomes),
                    },
                    decision_refs_json=[
                        {
                            "engineering_decision_id": dec_map[did].id,
                            "decision_key": dec_map[did].decision_key,
                            "decision_outcome": dec_map[did].decision_outcome,
                            "policy_version": dec_map[did].policy_version,
                        }
                        for did in sorted(draft.engineering_decision_ids)
                    ],
                    strategy_refs_json=[
                        {
                            "strategy_id": strat_map[sid].id,
                            "strategy_key": strat_map[sid].strategy_key,
                            "strategy_code": strat_map[sid].strategy_code,
                            "strategy_category": strat_map[sid].strategy_category,
                            "engineering_decision_id": strat_map[sid].engineering_decision_id,
                            "policy_version": strat_map[sid].policy_version,
                        }
                        for sid in sorted(draft.selected_strategy_ids)
                    ],
                    task_spec_snapshot_json=[t.model_dump(mode="json") for t in draft.tasks],
                    dependency_spec_snapshot_json=[
                        e.model_dump(mode="json") for e in draft.dependency_edges
                    ],
                    validation_requirements_json=[
                        g.model_dump(mode="json") for g in draft.validation_gates
                    ],
                    conflict_findings_snapshot_json=[
                        c.model_dump(mode="json") for c in draft.conflicts
                    ],
                    readiness_findings_snapshot_json=[
                        f.model_dump(mode="json") for f in readiness.findings
                    ],
                    readiness_summary_json=readiness.model_dump(mode="json"),
                    dag_waves_json=[list(w) for w in draft.dag_waves],
                    policy_id=draft.policy_id,
                    policy_version=draft.policy_version,
                    task_catalog_version=draft.task_catalog_version,
                    actor_id=resolved_actor.actor_id,
                    actor_type=resolved_actor.actor_type,
                    version_number=1,
                    created_at=now,
                )
                self.db.add(rev_row)
                self.db.flush()

                if prev_rev_row is not None:
                    prev_rev_row.superseded_by_revision_id = rev_row.id
                    self.db.flush()
                    self._append_plan_event(
                        plan_id=plan_row.id,
                        plan_revision_id=prev_rev_row.id,
                        repository_id=draft.repository_id,
                        snapshot_id=draft.snapshot_id,
                        previous_state=prev_rev_old_status,
                        new_state=PlanStatus.SUPERSEDED.value,
                        reason=f"Superseded by revision {draft.plan_revision}: {cleaned_reason}",
                        actor=resolved_actor,
                        metadata={"superseded_by_revision_id": rev_row.id},
                        created_at=now,
                    )

                # Normalized plan-to-decision rows
                for did in sorted(draft.engineering_decision_ids):
                    dec_obj = dec_map[did]
                    self.db.add(
                        RemediationPlanDecision(
                            id=str(
                                uuid.uuid5(
                                    uuid.NAMESPACE_URL,
                                    f"plan-dec:{rev_row.id}:{did}",
                                )
                            ),
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            engineering_decision_id=did,
                            decision_outcome=dec_obj.decision_outcome,
                            provenance_json={
                                "decision_key": dec_obj.decision_key,
                                "policy_id": dec_obj.policy_id,
                                "policy_version": dec_obj.policy_version,
                                "root_cause_candidate_id": dec_obj.root_cause_candidate_id,
                            },
                            created_at=now,
                        )
                    )
                self.db.flush()

                # Normalized plan-to-strategy rows
                for sid in sorted(draft.selected_strategy_ids):
                    st_obj = strat_map[sid]
                    contributing_tasks = [
                        t.task_key
                        for t in draft.tasks
                        if sid in t.linked_strategy_ids
                    ]
                    self.db.add(
                        RemediationPlanStrategy(
                            id=str(
                                uuid.uuid5(
                                    uuid.NAMESPACE_URL,
                                    f"plan-strat:{rev_row.id}:{sid}",
                                )
                            ),
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            remediation_strategy_id=sid,
                            engineering_decision_id=st_obj.engineering_decision_id,
                            strategy_key=st_obj.strategy_key,
                            strategy_code=st_obj.strategy_code,
                            strategy_category=st_obj.strategy_category,
                            strategy_policy_version=st_obj.policy_version,
                            provenance_json={
                                "selection_group_key": st_obj.selection_group_key,
                                "selection_status": st_obj.selection_status,
                                "eligibility_tier": st_obj.eligibility_tier,
                                "supporting_evidence_ids": list(
                                    st_obj.supporting_evidence_ids_json or ()
                                ),
                            },
                            contribution_metadata_json={
                                "contributed_task_keys": contributing_tasks,
                            },
                            created_at=now,
                        )
                    )

                # Evaluate safe task carry-over ONLY when explicitly requested against a prior revision
                carry_over_candidates: Dict[str, Tuple[RemediationPlanTask, str]] = {}
                if carry_over_completed_tasks and prev_rev_row is not None:
                    carry_over_candidates = self._evaluate_carry_over(
                        prev_revision=prev_rev_row,
                        new_tasks=draft.tasks,
                        new_gates=draft.validation_gates,
                        new_conflicts=draft.conflicts,
                    )

                # Normalized tasks (revision-scoped!)
                task_id_by_key: Dict[str, str] = {}
                carried_task_ids: List[str] = []
                for t in draft.tasks:
                    task_id_by_key[t.task_key] = t.id
                    carry_info = carry_over_candidates.get(t.task_key)
                    if carry_info is not None:
                        prev_task, co_reason = carry_info
                        t_status = PlanTaskStatus.COMPLETED.value
                        co_rev_id = prev_rev_row.id if prev_rev_row else None
                        co_task_id = prev_task.id
                        co_evidence = dict(prev_task.completion_evidence_json or {})
                        comp_ev = dict(prev_task.completion_evidence_json or {})
                        carried_task_ids.append(t.id)
                    else:
                        t_status = t.status.value
                        co_rev_id = None
                        co_task_id = None
                        co_reason = None
                        co_evidence = {}
                        comp_ev = {}

                    self.db.add(
                        RemediationPlanTask(
                            id=t.id,
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            task_key=t.task_key,
                            task_type=t.task_type.value,
                            template_code=t.template_code,
                            consolidation_key=t.consolidation_key,
                            title=t.title,
                            description=t.description,
                            target_component=t.target_component,
                            target_file_path=t.target_file_path,
                            status=t_status,
                            sequence_order=t.sequence_order,
                            dag_wave=t.dag_wave,
                            is_blocking=t.is_blocking,
                            completion_criteria_json=list(t.completion_criteria),
                            completion_evidence_json=comp_ev,
                            rollback_spec_json=t.rollback_spec.model_dump(mode="json"),
                            consolidation_metadata_json={
                                "consolidation_reasons": list(t.consolidation_reasons),
                            },
                            source_strategy_ids_json=list(t.linked_strategy_ids),
                            source_decision_ids_json=list(t.engineering_decision_ids),
                            evidence_refs_json=list(t.supporting_evidence_ids),
                            metadata_json={
                                "preconditions": list(t.preconditions),
                                "expected_output": t.expected_output,
                                "skip_consequence_explanation": t.skip_consequence_explanation,
                                "risk_considerations": list(t.risk_considerations),
                                "complexity_tier": t.complexity_tier.value,
                                "regression_risk_tier": t.regression_risk_tier.value,
                                "reversibility_tier": t.reversibility_tier.value,
                                "phase7_compatibility": t.phase7_compatibility.model_dump(
                                    mode="json"
                                ),
                            },
                            carried_over_from_revision_id=co_rev_id,
                            carried_over_from_task_id=co_task_id,
                            carry_over_reason=co_reason,
                            carry_over_evidence_json=co_evidence,
                            execution_authorized=False,
                            version_number=1,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                self.db.flush()

                # Append initial task lifecycle events (explicitly recording carry-over reason if carried)
                for t in draft.tasks:
                    carry_info = carry_over_candidates.get(t.task_key)
                    if carry_info is not None:
                        prev_task, co_reason = carry_info
                        ev_status = PlanTaskStatus.COMPLETED.value
                        ev_reason = co_reason
                        ev_meta = {
                            "carried_over_from_revision_id": prev_rev_row.id if prev_rev_row else None,
                            "carried_over_from_task_id": prev_task.id,
                            "re_executed": False,
                        }
                    else:
                        ev_status = t.status.value
                        ev_reason = "Task created during plan revision composition."
                        ev_meta = {"template_code": t.template_code}
                    self.db.add(
                        RemediationPlanTaskLifecycleEvent(
                            id=str(uuid.uuid4()),
                            task_id=t.id,
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            sequence_no=1,
                            previous_state=None,
                            new_state=ev_status,
                            transition_reason=ev_reason,
                            actor_id=resolved_actor.actor_id,
                            actor_type=resolved_actor.actor_type,
                            metadata_json=ev_meta,
                            created_at=now,
                        )
                    )

                # Normalized task dependencies
                for edge in draft.dependency_edges:
                    up_id = task_id_by_key[edge.upstream_task_key]
                    dn_id = task_id_by_key[edge.downstream_task_key]
                    self.db.add(
                        RemediationPlanTaskDependency(
                            id=str(
                                uuid.uuid5(
                                    uuid.NAMESPACE_URL,
                                    f"plan-dep:{rev_row.id}:{up_id}:{dn_id}",
                                )
                            ),
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            upstream_task_id=up_id,
                            downstream_task_id=dn_id,
                            dependency_type=edge.dependency_type.value,
                            dependency_rationale=edge.rationale,
                            conditional_metadata_json=(
                                {"condition_note": edge.rationale}
                                if edge.dependency_type == PlanDependencyType.CONDITIONAL
                                else {}
                            ),
                            created_at=now,
                        )
                    )

                # Normalized validation gates (never auto-passed)
                for gate in draft.validation_gates:
                    primary_tid = (
                        task_id_by_key.get(gate.associated_task_keys[0])
                        if gate.associated_task_keys
                        else None
                    )
                    self.db.add(
                        RemediationPlanValidationGate(
                            id=gate.id,
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            gate_key=gate.gate_key,
                            gate_category=gate.gate_category.value,
                            requirement_level=gate.requirement_level.value,
                            status=gate.initial_status.value,
                            title=gate.title,
                            description=gate.description,
                            check_target=gate.check_target,
                            failure_behavior=gate.failure_behavior,
                            primary_task_id=primary_tid,
                            associated_task_keys_json=list(gate.associated_task_keys),
                            validation_criteria_json={
                                "failure_behavior": gate.failure_behavior,
                                "check_target": gate.check_target,
                            },
                            conditional_metadata_json={
                                "triggering_conditions": list(gate.triggering_conditions),
                            },
                            unavailable_reason=gate.unavailable_reason,
                            provenance_refs_json=list(gate.supporting_evidence_ids),
                            validation_evidence_json={},
                            version_number=1,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                self.db.flush()

                for gate in draft.validation_gates:
                    self.db.add(
                        RemediationPlanGateEvent(
                            id=str(uuid.uuid4()),
                            gate_id=gate.id,
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            sequence_no=1,
                            previous_state=None,
                            new_state=gate.initial_status.value,
                            transition_reason=(
                                f"Validation gate initialized as '{gate.initial_status.value}' "
                                f"during plan revision composition."
                            ),
                            actor_id=resolved_actor.actor_id,
                            actor_type=resolved_actor.actor_type,
                            validation_evidence_json={},
                            metadata_json={
                                "requirement_level": gate.requirement_level.value,
                            },
                            created_at=now,
                        )
                    )

                # Conflicts & Readiness findings
                for c in draft.conflicts:
                    ckey = c.conflict_key or hashlib.sha256(
                        f"{draft.plan_key}:{c.conflict_code}:{c.explanation}".encode("utf-8")
                    ).hexdigest()
                    self.db.add(
                        RemediationPlanConflict(
                            id=str(
                                uuid.uuid5(
                                    uuid.NAMESPACE_URL,
                                    f"plan-conflict:{rev_row.id}:{ckey}",
                                )
                            ),
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            conflict_key=ckey,
                            conflict_category=c.conflict_category,
                            conflict_code=c.conflict_code,
                            severity=c.severity.value,
                            target_component=c.target_component,
                            explanation=c.explanation,
                            suggested_resolution=c.suggested_resolution,
                            affected_entities_json={
                                "strategy_ids": list(c.involved_strategy_ids),
                                "decision_ids": list(c.involved_decision_ids),
                                "task_keys": list(c.involved_task_keys),
                                "gate_keys": list(c.involved_gate_keys),
                            },
                            provenance_json={"evidence_ids": list(c.evidence_ids)},
                            resolution_status="unresolved",
                            created_at=now,
                        )
                    )

                for rf in readiness.findings:
                    fkey = _derive_finding_key(plan_key=draft.plan_key, finding=rf)
                    self.db.add(
                        RemediationPlanReadinessFinding(
                            id=str(
                                uuid.uuid5(
                                    uuid.NAMESPACE_URL,
                                    f"plan-readiness:{rev_row.id}:{fkey}",
                                )
                            ),
                            plan_revision_id=rev_row.id,
                            plan_id=plan_row.id,
                            repository_id=draft.repository_id,
                            snapshot_id=draft.snapshot_id,
                            finding_key=fkey,
                            dimension=rf.dimension,
                            finding_code=rf.finding_code,
                            severity=rf.severity.value,
                            message=rf.message,
                            remediation_hint=rf.remediation_hint,
                            affected_entities_json={
                                "task_keys": list(rf.affected_task_keys),
                                "strategy_ids": list(rf.affected_strategy_ids),
                                "gate_keys": list(rf.affected_gate_keys),
                            },
                            provenance_json={"readiness_outcome": readiness.readiness_outcome.value},
                            resolution_status="open",
                            created_at=now,
                        )
                    )

                # Plan lifecycle event
                self._append_plan_event(
                    plan_id=plan_row.id,
                    plan_revision_id=rev_row.id,
                    repository_id=draft.repository_id,
                    snapshot_id=draft.snapshot_id,
                    previous_state=None,
                    new_state=draft.status.value,
                    reason=f"Revision {draft.plan_revision} composed ({readiness.readiness_outcome.value}): {cleaned_reason}",
                    actor=resolved_actor,
                    metadata={
                        "readiness_outcome": readiness.readiness_outcome.value,
                        "blocking_count": readiness.blocking_count,
                        "carried_over_count": len(carried_task_ids),
                    },
                    created_at=now,
                )

            self._finalize_write(commit=commit)
            return PlanPersistenceResult(
                plan_id=plan_row.id,
                plan_family_key=plan_row.plan_family_key,
                plan_identity_key=rev_row.revision_identity_key,
                revision_id=rev_row.id,
                revision_number=rev_row.revision_number,
                repository_id=plan_row.repository_id,
                snapshot_id=plan_row.snapshot_id,
                status=rev_row.status,
                readiness_outcome=readiness.readiness_outcome.value,
                idempotent_hit=False,
                carried_over_task_ids=tuple(sorted(carried_task_ids)),
                tasks_count=len(draft.tasks),
                dependencies_count=len(draft.dependency_edges),
                gates_count=len(draft.validation_gates),
                conflicts_count=len(draft.conflicts),
                readiness_findings_count=len(readiness.findings),
                created_at=now,
            )

        except IntegrityError as exc:
            # Handle concurrent creation of the exact same plan/revision safely via read-after-conflict!
            self._rollback_if_owned(commit=commit)
            existing_rev = self.db.scalar(
                select(RemediationPlanRevision).where(
                    RemediationPlanRevision.repository_id == draft.repository_id,
                    RemediationPlanRevision.snapshot_id == draft.snapshot_id,
                    RemediationPlanRevision.revision_identity_key == draft.plan_key,
                )
            )
            if existing_rev is not None:
                if existing_rev.specification_digest == spec_digest:
                    res_idem = self._build_idempotent_result(existing_rev)
                    if commit:
                        self.db.commit()
                    return res_idem
                raise ConflictError(
                    f"Concurrent immutable revision collision on '{draft.plan_key}' with differing specification."
                ) from exc
            raise ConflictError(
                f"Concurrent persistence conflict for plan family '{draft.plan_family_key}'."
            ) from exc
        except Exception:
            self._rollback_if_owned(commit=commit)
            raise

    def _build_idempotent_result(self, rev_row: RemediationPlanRevision) -> PlanPersistenceResult:
        plan_row = self.db.get(RemediationPlan, rev_row.plan_id)
        summary_dict = rev_row.readiness_summary_json or {}
        counts_row = self.db.execute(
            select(
                select(func.count())
                .select_from(RemediationPlanTask)
                .where(RemediationPlanTask.plan_revision_id == rev_row.id)
                .scalar_subquery(),
                select(func.count())
                .select_from(RemediationPlanTaskDependency)
                .where(RemediationPlanTaskDependency.plan_revision_id == rev_row.id)
                .scalar_subquery(),
                select(func.count())
                .select_from(RemediationPlanValidationGate)
                .where(RemediationPlanValidationGate.plan_revision_id == rev_row.id)
                .scalar_subquery(),
                select(func.count())
                .select_from(RemediationPlanConflict)
                .where(RemediationPlanConflict.plan_revision_id == rev_row.id)
                .scalar_subquery(),
                select(func.count())
                .select_from(RemediationPlanReadinessFinding)
                .where(RemediationPlanReadinessFinding.plan_revision_id == rev_row.id)
                .scalar_subquery(),
            )
        ).one()
        tasks_cnt, deps_cnt, gates_cnt, confs_cnt, rf_cnt = (int(x or 0) for x in counts_row)
        carried = tuple(
            sorted(
                self.db.scalars(
                    select(RemediationPlanTask.id).where(
                        RemediationPlanTask.plan_revision_id == rev_row.id,
                        RemediationPlanTask.carried_over_from_task_id.is_not(None),
                    )
                ).all()
            )
        )
        return PlanPersistenceResult(
            plan_id=rev_row.plan_id,
            plan_family_key=plan_row.plan_family_key if plan_row else "",
            plan_identity_key=rev_row.revision_identity_key,
            revision_id=rev_row.id,
            revision_number=rev_row.revision_number,
            repository_id=rev_row.repository_id,
            snapshot_id=rev_row.snapshot_id,
            status=rev_row.status,
            readiness_outcome=str(
                summary_dict.get("readiness_outcome", PlanReadinessOutcome.BLOCKED.value)
            ),
            idempotent_hit=True,
            carried_over_task_ids=carried,
            tasks_count=tasks_cnt,
            dependencies_count=deps_cnt,
            gates_count=gates_cnt,
            conflicts_count=confs_cnt,
            readiness_findings_count=rf_cnt,
            created_at=rev_row.created_at,
        )

    def _evaluate_carry_over(
        self,
        *,
        prev_revision: RemediationPlanRevision,
        new_tasks: Sequence[PlanTaskDraft],
        new_gates: Sequence[Any],
        new_conflicts: Sequence[Any],
    ) -> Dict[str, Tuple[RemediationPlanTask, str]]:
        """Conservative Section 7 carry-over evaluator: only completed, verified, equivalent tasks carry over."""
        if any(c.severity.value == "blocking" for c in new_conflicts):
            return {}

        prev_tasks = list(
            self.db.scalars(
                select(RemediationPlanTask).where(
                    RemediationPlanTask.plan_revision_id == prev_revision.id,
                    RemediationPlanTask.status == PlanTaskStatus.COMPLETED.value,
                )
            ).all()
        )
        if not prev_tasks:
            return {}

        prev_gates = list(
            self.db.scalars(
                select(RemediationPlanValidationGate).where(
                    RemediationPlanValidationGate.plan_revision_id == prev_revision.id
                )
            ).all()
        )
        prev_gate_by_key = {g.gate_key: g for g in prev_gates}

        # Index completed prior tasks by strict semantic identity
        prev_by_sig: Dict[Tuple[str, str, str, str, Optional[str]], RemediationPlanTask] = {}
        for pt in prev_tasks:
            sig = (
                pt.task_type,
                pt.template_code,
                pt.consolidation_key.strip().lower(),
                pt.target_component.strip().lower(),
                pt.target_file_path.strip().lower() if pt.target_file_path else None,
            )
            prev_by_sig[sig] = pt

        gates_by_task: Dict[str, List[Any]] = {}
        for g in new_gates:
            for tk in g.associated_task_keys:
                gates_by_task.setdefault(tk, []).append(g)

        carried: Dict[str, Tuple[RemediationPlanTask, str]] = {}
        for nt in new_tasks:
            sig = (
                nt.task_type.value,
                nt.template_code,
                nt.consolidation_key.strip().lower(),
                nt.target_component.strip().lower(),
                nt.target_file_path.strip().lower() if nt.target_file_path else None,
            )
            prev = prev_by_sig.get(sig)
            if prev is None:
                continue

            # 1. Exact completion criteria equivalence
            if list(prev.completion_criteria_json or ()) != list(nt.completion_criteria):
                continue

            # 2. Completion evidence must be present
            if not (prev.completion_evidence_json or {}):
                continue

            # 3. Supporting evidence in new task must already be covered by prior task
            prev_evs = set(prev.evidence_refs_json or ())
            if not set(nt.supporting_evidence_ids).issubset(prev_evs):
                continue

            # 4. Prior required gates bound to this task must have passed with trusted evidence
            prev_task_gates = [
                pg
                for pg in prev_gates
                if prev.task_key in (pg.associated_task_keys_json or ())
            ]
            required_prev = [
                pg
                for pg in prev_task_gates
                if pg.requirement_level
                in (GateRequirementLevel.REQUIRED.value, GateRequirementLevel.CONDITIONAL.value)
            ]
            if required_prev and not all(
                pg.status == PlanGateStatus.PASSED.value and bool(pg.validation_evidence_json)
                for pg in required_prev
            ):
                continue

            # 5. Required verification categories for new task must match already-passed prior categories
            passed_prev_cats = {
                pg.gate_category
                for pg in prev_task_gates
                if pg.status == PlanGateStatus.PASSED.value
            }
            needed_new_cats = {
                ng.gate_category.value
                for ng in gates_by_task.get(nt.task_key, ())
                if ng.requirement_level
                in (GateRequirementLevel.REQUIRED, GateRequirementLevel.CONDITIONAL)
            }
            if needed_new_cats and not needed_new_cats.issubset(passed_prev_cats):
                continue

            reason = (
                f"Carried over verified completion from revision {prev_revision.revision_number} "
                f"(task_id={prev.id}, template={prev.template_code}): criteria, scope, evidence, "
                f"and passed validation gates remain equivalent without re-execution."
            )
            carried[nt.task_key] = (prev, reason)

        return carried

    def _append_plan_event(
        self,
        *,
        plan_id: str,
        plan_revision_id: str,
        repository_id: str,
        snapshot_id: str,
        previous_state: Optional[str],
        new_state: str,
        reason: str,
        actor: PlanActorContext,
        metadata: Optional[Dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> RemediationPlanLifecycleEvent:
        max_seq = (
            self.db.scalar(
                select(func.max(RemediationPlanLifecycleEvent.sequence_no)).where(
                    RemediationPlanLifecycleEvent.plan_id == plan_id
                )
            )
            or 0
        )
        ev = RemediationPlanLifecycleEvent(
            id=str(uuid.uuid4()),
            plan_id=plan_id,
            plan_revision_id=plan_revision_id,
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            sequence_no=int(max_seq) + 1,
            previous_state=previous_state,
            new_state=new_state,
            transition_reason=reason,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            metadata_json=metadata or {},
            created_at=created_at or datetime.now(timezone.utc),
        )
        self.db.add(ev)
        self.db.flush()
        return ev

    def _append_task_event(
        self,
        *,
        task: RemediationPlanTask,
        previous_state: Optional[str],
        new_state: str,
        reason: str,
        actor: PlanActorContext,
        metadata: Optional[Dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> RemediationPlanTaskLifecycleEvent:
        max_seq = (
            self.db.scalar(
                select(func.max(RemediationPlanTaskLifecycleEvent.sequence_no)).where(
                    RemediationPlanTaskLifecycleEvent.task_id == task.id
                )
            )
            or 0
        )
        ev = RemediationPlanTaskLifecycleEvent(
            id=str(uuid.uuid4()),
            task_id=task.id,
            plan_revision_id=task.plan_revision_id,
            plan_id=task.plan_id,
            repository_id=task.repository_id,
            snapshot_id=task.snapshot_id,
            sequence_no=int(max_seq) + 1,
            previous_state=previous_state,
            new_state=new_state,
            transition_reason=reason,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            metadata_json=metadata or {},
            created_at=created_at or datetime.now(timezone.utc),
        )
        self.db.add(ev)
        self.db.flush()
        return ev

    def _append_gate_event(
        self,
        *,
        gate: RemediationPlanValidationGate,
        previous_state: Optional[str],
        new_state: str,
        reason: str,
        actor: PlanActorContext,
        validation_evidence: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> RemediationPlanGateEvent:
        max_seq = (
            self.db.scalar(
                select(func.max(RemediationPlanGateEvent.sequence_no)).where(
                    RemediationPlanGateEvent.gate_id == gate.id
                )
            )
            or 0
        )
        ev = RemediationPlanGateEvent(
            id=str(uuid.uuid4()),
            gate_id=gate.id,
            plan_revision_id=gate.plan_revision_id,
            plan_id=gate.plan_id,
            repository_id=gate.repository_id,
            snapshot_id=gate.snapshot_id,
            sequence_no=int(max_seq) + 1,
            previous_state=previous_state,
            new_state=new_state,
            transition_reason=reason,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            validation_evidence_json=validation_evidence or {},
            metadata_json=metadata or {},
            created_at=created_at or datetime.now(timezone.utc),
        )
        self.db.add(ev)
        self.db.flush()
        return ev

    # ------------------------------------------------------------------
    # Retrieval Operations (Strict Repository & Snapshot Scope)
    # ------------------------------------------------------------------

    def get_plan(
        self, repository_id: str, snapshot_id: str, plan_id: str
    ) -> Tuple[RemediationPlan, RemediationPlanRevision]:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        plan = self.db.scalar(
            select(RemediationPlan).where(
                RemediationPlan.id == plan_id,
                RemediationPlan.repository_id == repository_id,
                RemediationPlan.snapshot_id == snapshot_id,
            )
        )
        if plan is None:
            raise NotFoundError("RemediationPlan", plan_id)
        rev = self.db.scalar(
            select(RemediationPlanRevision).where(
                RemediationPlanRevision.id == plan.current_revision_id,
                RemediationPlanRevision.plan_id == plan.id,
            )
        )
        if rev is None:
            raise NotFoundError("RemediationPlanRevision", plan.current_revision_id)
        return plan, rev

    def list_revisions(
        self, repository_id: str, snapshot_id: str, plan_id: str
    ) -> List[RemediationPlanRevision]:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        plan = self.db.scalar(
            select(RemediationPlan).where(
                RemediationPlan.id == plan_id,
                RemediationPlan.repository_id == repository_id,
                RemediationPlan.snapshot_id == snapshot_id,
            )
        )
        if plan is None:
            raise NotFoundError("RemediationPlan", plan_id)
        return list(
            self.db.scalars(
                select(RemediationPlanRevision)
                .where(RemediationPlanRevision.plan_id == plan.id)
                .order_by(RemediationPlanRevision.revision_number.asc())
            ).all()
        )

    def get_plan_revision(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> RemediationPlanRevision:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        rev = self.db.scalar(
            select(RemediationPlanRevision).where(
                RemediationPlanRevision.id == plan_revision_id,
                RemediationPlanRevision.repository_id == repository_id,
                RemediationPlanRevision.snapshot_id == snapshot_id,
            )
        )
        if rev is None:
            raise NotFoundError("RemediationPlanRevision", plan_revision_id)
        return rev

    def list_tasks(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> List[RemediationPlanTask]:
        rev = self.get_plan_revision(repository_id, snapshot_id, plan_revision_id)
        return list(
            self.db.scalars(
                select(RemediationPlanTask)
                .where(RemediationPlanTask.plan_revision_id == rev.id)
                .order_by(RemediationPlanTask.sequence_order.asc())
            ).all()
        )

    def list_dependencies(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> List[RemediationPlanTaskDependency]:
        rev = self.get_plan_revision(repository_id, snapshot_id, plan_revision_id)
        return list(
            self.db.scalars(
                select(RemediationPlanTaskDependency).where(
                    RemediationPlanTaskDependency.plan_revision_id == rev.id
                )
            ).all()
        )

    def list_validation_gates(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> List[RemediationPlanValidationGate]:
        rev = self.get_plan_revision(repository_id, snapshot_id, plan_revision_id)
        return list(
            self.db.scalars(
                select(RemediationPlanValidationGate)
                .where(RemediationPlanValidationGate.plan_revision_id == rev.id)
                .order_by(RemediationPlanValidationGate.gate_category.asc(), RemediationPlanValidationGate.gate_key.asc())
            ).all()
        )

    def list_conflicts(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> List[RemediationPlanConflict]:
        rev = self.get_plan_revision(repository_id, snapshot_id, plan_revision_id)
        return list(
            self.db.scalars(
                select(RemediationPlanConflict)
                .where(RemediationPlanConflict.plan_revision_id == rev.id)
                .order_by(RemediationPlanConflict.severity.asc(), RemediationPlanConflict.conflict_code.asc())
            ).all()
        )

    def list_readiness_findings(
        self, repository_id: str, snapshot_id: str, plan_revision_id: str
    ) -> List[RemediationPlanReadinessFinding]:
        rev = self.get_plan_revision(repository_id, snapshot_id, plan_revision_id)
        return list(
            self.db.scalars(
                select(RemediationPlanReadinessFinding)
                .where(RemediationPlanReadinessFinding.plan_revision_id == rev.id)
                .order_by(
                    RemediationPlanReadinessFinding.severity.asc(),
                    RemediationPlanReadinessFinding.finding_code.asc(),
                )
            ).all()
        )

    def list_lifecycle_events(
        self, repository_id: str, snapshot_id: str, plan_id: str
    ) -> List[RemediationPlanLifecycleEvent]:
        plan, _ = self.get_plan(repository_id, snapshot_id, plan_id)
        return list(
            self.db.scalars(
                select(RemediationPlanLifecycleEvent)
                .where(RemediationPlanLifecycleEvent.plan_id == plan.id)
                .order_by(RemediationPlanLifecycleEvent.sequence_no.asc())
            ).all()
        )

    def list_task_lifecycle_events(
        self, repository_id: str, snapshot_id: str, task_id: str
    ) -> List[RemediationPlanTaskLifecycleEvent]:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        task = self.db.scalar(
            select(RemediationPlanTask).where(
                RemediationPlanTask.id == task_id,
                RemediationPlanTask.repository_id == repository_id,
                RemediationPlanTask.snapshot_id == snapshot_id,
            )
        )
        if task is None:
            raise NotFoundError("RemediationPlanTask", task_id)
        return list(
            self.db.scalars(
                select(RemediationPlanTaskLifecycleEvent)
                .where(RemediationPlanTaskLifecycleEvent.task_id == task.id)
                .order_by(RemediationPlanTaskLifecycleEvent.sequence_no.asc())
            ).all()
        )

    def list_gate_events(
        self, repository_id: str, snapshot_id: str, gate_id: str
    ) -> List[RemediationPlanGateEvent]:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        gate = self.db.scalar(
            select(RemediationPlanValidationGate).where(
                RemediationPlanValidationGate.id == gate_id,
                RemediationPlanValidationGate.repository_id == repository_id,
                RemediationPlanValidationGate.snapshot_id == snapshot_id,
            )
        )
        if gate is None:
            raise NotFoundError("RemediationPlanValidationGate", gate_id)
        return list(
            self.db.scalars(
                select(RemediationPlanGateEvent)
                .where(RemediationPlanGateEvent.gate_id == gate.id)
                .order_by(RemediationPlanGateEvent.sequence_no.asc())
            ).all()
        )

    # ------------------------------------------------------------------
    # Lifecycle State Transitions (Strict Guards + Optimistic/Pessimistic Locks)
    # ------------------------------------------------------------------

    def _get_locked_plan(
        self, repository_id: str, snapshot_id: str, plan_id: str
    ) -> RemediationPlan:
        self._require_repo_and_snapshot(repository_id, snapshot_id)
        stmt = select(RemediationPlan).where(
            RemediationPlan.id == plan_id,
            RemediationPlan.repository_id == repository_id,
            RemediationPlan.snapshot_id == snapshot_id,
        )
        if self._is_postgresql():
            stmt = stmt.with_for_update()
        plan = self.db.scalar(stmt)
        if plan is None:
            raise NotFoundError("RemediationPlan", plan_id)
        return plan

    def transition_plan_status(
        self,
        repository_id: str,
        snapshot_id: str,
        plan_id: str,
        *,
        new_status: PlanStatus,
        reason: str,
        actor: Optional[PlanActorContext] = None,
        expected_version: Optional[int] = None,
        approval_attestation: Optional[PlanApprovalAttestation] = None,
        commit: bool = True,
    ) -> RemediationPlan:
        """Apply a validated, concurrency-safe plan lifecycle transition with audit event."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Lifecycle transition reason must not be empty.")

        resolved_actor = actor or PlanActorContext.system_default()
        try:
            with self.db.begin_nested():
                plan = self._get_locked_plan(repository_id, snapshot_id, plan_id)
                if expected_version is not None and plan.version_number != expected_version:
                    raise ConflictError(
                        f"Stale RemediationPlan version: expected {expected_version}, found {plan.version_number}."
                    )

                rev_stmt = select(RemediationPlanRevision).where(
                    RemediationPlanRevision.id == plan.current_revision_id
                )
                if self._is_postgresql():
                    rev_stmt = rev_stmt.with_for_update()
                rev = self.db.scalar(rev_stmt)
                if rev is None:
                    raise NotFoundError("RemediationPlanRevision", plan.current_revision_id)

                curr = plan.status
                target = new_status.value
                if curr in TERMINAL_PLAN_STATUSES:
                    raise ConflictError(
                        f"Plan '{plan_id}' is in terminal state '{curr}' and cannot transition to '{target}'."
                    )
                if target not in VALID_PLAN_TRANSITIONS.get(curr, frozenset()):
                    raise ConflictError(
                        f"Invalid plan lifecycle transition: '{curr}' -> '{target}'."
                    )

                # Guard 1: Blocked plan cannot become ready_for_review while unresolved blocking findings remain
                if target == PlanStatus.READY_FOR_REVIEW.value:
                    blocking_conf = int(
                        self.db.scalar(
                            select(func.count()).select_from(RemediationPlanConflict).where(
                                RemediationPlanConflict.plan_revision_id == rev.id,
                                RemediationPlanConflict.severity == "blocking",
                                RemediationPlanConflict.resolution_status == "unresolved",
                            )
                        )
                        or 0
                    )
                    blocking_rf = int(
                        self.db.scalar(
                            select(func.count()).select_from(RemediationPlanReadinessFinding).where(
                                RemediationPlanReadinessFinding.plan_revision_id == rev.id,
                                RemediationPlanReadinessFinding.severity == "blocking",
                                RemediationPlanReadinessFinding.resolution_status == "open",
                            )
                        )
                        or 0
                    )
                    if blocking_conf > 0 or blocking_rf > 0:
                        raise ConflictError(
                            f"Cannot transition plan to 'ready_for_review': {blocking_conf} unresolved "
                            f"blocking conflict(s) and {blocking_rf} open blocking readiness finding(s) remain."
                        )

                # Guard 2: Approval requires explicit non-system attestation
                if target == PlanStatus.APPROVED.value:
                    if approval_attestation is None:
                        raise EntityValidationError(
                            "Transitioning plan to 'approved' requires an explicit non-system PlanApprovalAttestation."
                        )

                # Guard 3: Completion requires all blocking/active tasks completed and all required/conditional gates passed
                if target == PlanStatus.COMPLETED.value:
                    incomplete_tasks = int(
                        self.db.scalar(
                            select(func.count()).select_from(RemediationPlanTask).where(
                                RemediationPlanTask.plan_revision_id == rev.id,
                                RemediationPlanTask.status.notin_(
                                    [
                                        PlanTaskStatus.COMPLETED.value,
                                        PlanTaskStatus.SKIPPED.value,
                                        PlanTaskStatus.CANCELLED.value,
                                    ]
                                ),
                            )
                        )
                        or 0
                    )
                    unpassed_gates = int(
                        self.db.scalar(
                            select(func.count()).select_from(RemediationPlanValidationGate).where(
                                RemediationPlanValidationGate.plan_revision_id == rev.id,
                                or_(
                                    and_(
                                        RemediationPlanValidationGate.requirement_level
                                        == GateRequirementLevel.REQUIRED.value,
                                        RemediationPlanValidationGate.status
                                        != PlanGateStatus.PASSED.value,
                                    ),
                                    and_(
                                        RemediationPlanValidationGate.requirement_level
                                        == GateRequirementLevel.CONDITIONAL.value,
                                        RemediationPlanValidationGate.status.notin_(
                                            [
                                                PlanGateStatus.PASSED.value,
                                                PlanGateStatus.SKIPPED.value,
                                            ]
                                        ),
                                    ),
                                ),
                            )
                        )
                        or 0
                    )
                    if incomplete_tasks > 0 or unpassed_gates > 0:
                        raise ConflictError(
                            f"Cannot complete plan: {incomplete_tasks} task(s) remain unresolved and "
                            f"{unpassed_gates} required/conditional gate(s) are not passed."
                        )

                now = datetime.now(timezone.utc)
                new_ver = plan.version_number + 1
                res = self.db.execute(
                    update(RemediationPlan)
                    .where(
                        RemediationPlan.id == plan.id,
                        RemediationPlan.version_number == plan.version_number,
                    )
                    .values(status=target, version_number=new_ver, updated_at=now)
                )
                if int(res.rowcount or 0) != 1:
                    raise ConflictError(
                        f"Concurrent modification detected on RemediationPlan '{plan_id}'."
                    )

                rev.status = target
                rev.version_number += 1

                meta: Dict[str, Any] = {"version_number": new_ver}
                if approval_attestation is not None:
                    meta["approval_attestation"] = approval_attestation.model_dump(mode="json")

                self._append_plan_event(
                    plan_id=plan.id,
                    plan_revision_id=rev.id,
                    repository_id=plan.repository_id,
                    snapshot_id=plan.snapshot_id,
                    previous_state=curr,
                    new_state=target,
                    reason=cleaned_reason,
                    actor=resolved_actor,
                    metadata=meta,
                    created_at=now,
                )

            self._finalize_write(commit=commit)
            self.db.refresh(plan)
            return plan
        except Exception:
            self._rollback_if_owned(commit=commit)
            raise

    def transition_task_status(
        self,
        repository_id: str,
        snapshot_id: str,
        task_id: str,
        *,
        new_status: PlanTaskStatus,
        reason: str,
        actor: Optional[PlanActorContext] = None,
        expected_version: Optional[int] = None,
        completion_attestation: Optional[TaskCompletionAttestation] = None,
        commit: bool = True,
    ) -> RemediationPlanTask:
        """Apply a validated, concurrency-safe transition to a revision-scoped task."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Task lifecycle transition reason must not be empty.")

        self._require_repo_and_snapshot(repository_id, snapshot_id)
        resolved_actor = actor or PlanActorContext.system_default()

        try:
            with self.db.begin_nested():
                stmt = select(RemediationPlanTask).where(
                    RemediationPlanTask.id == task_id,
                    RemediationPlanTask.repository_id == repository_id,
                    RemediationPlanTask.snapshot_id == snapshot_id,
                )
                if self._is_postgresql():
                    stmt = stmt.with_for_update()
                task = self.db.scalar(stmt)
                if task is None:
                    raise NotFoundError("RemediationPlanTask", task_id)

                if expected_version is not None and task.version_number != expected_version:
                    raise ConflictError(
                        f"Stale RemediationPlanTask version: expected {expected_version}, found {task.version_number}."
                    )

                rev = self.db.get(RemediationPlanRevision, task.plan_revision_id)
                if rev is None or not rev.is_current or rev.status in (
                    PlanStatus.SUPERSEDED.value,
                    PlanStatus.CANCELLED.value,
                    PlanStatus.STALE.value,
                ):
                    raise ConflictError(
                        f"Cannot transition task on non-active or superseded revision '{task.plan_revision_id}'."
                    )

                curr = task.status
                target = new_status.value
                if curr in TERMINAL_TASK_STATUSES:
                    raise ConflictError(
                        f"Task '{task_id}' is in terminal state '{curr}' and cannot transition to '{target}'."
                    )
                if target not in VALID_TASK_TRANSITIONS.get(curr, frozenset()):
                    raise ConflictError(
                        f"Invalid task lifecycle transition: '{curr}' -> '{target}'."
                    )

                # Enforce blocking upstream tasks before starting/completing
                if target in (PlanTaskStatus.IN_PROGRESS.value, PlanTaskStatus.COMPLETED.value):
                    blocking_edges = list(
                        self.db.scalars(
                            select(RemediationPlanTaskDependency).where(
                                RemediationPlanTaskDependency.plan_revision_id == task.plan_revision_id,
                                RemediationPlanTaskDependency.downstream_task_id == task.id,
                                RemediationPlanTaskDependency.dependency_type == PlanDependencyType.BLOCKING.value,
                            )
                        ).all()
                    )
                    if blocking_edges:
                        up_ids = [e.upstream_task_id for e in blocking_edges]
                        unmet = int(
                            self.db.scalar(
                                select(func.count()).select_from(RemediationPlanTask).where(
                                    RemediationPlanTask.id.in_(up_ids),
                                    RemediationPlanTask.status != PlanTaskStatus.COMPLETED.value,
                                )
                            )
                            or 0
                        )
                        if unmet > 0:
                            raise ConflictError(
                                f"Task '{task_id}' has {unmet} incomplete blocking upstream prerequisite(s)."
                            )

                # Completion criteria safeguard
                comp_ev_payload: Dict[str, Any] = dict(task.completion_evidence_json or {})
                if target == PlanTaskStatus.COMPLETED.value:
                    if completion_attestation is None:
                        raise EntityValidationError(
                            "Marking a task 'completed' requires explicit TaskCompletionAttestation satisfying completion_criteria."
                        )
                    required_criteria = {
                        c.strip() for c in (task.completion_criteria_json or ()) if c and c.strip()
                    }
                    satisfied = {c.strip() for c in completion_attestation.criteria_satisfied if c.strip()}
                    missing_criteria = required_criteria - satisfied
                    if missing_criteria:
                        raise EntityValidationError(
                            f"Task completion criteria unmet: {sorted(missing_criteria)}"
                        )
                    comp_ev_payload = completion_attestation.model_dump(mode="json")

                now = datetime.now(timezone.utc)
                new_ver = task.version_number + 1
                res = self.db.execute(
                    update(RemediationPlanTask)
                    .where(
                        RemediationPlanTask.id == task.id,
                        RemediationPlanTask.version_number == task.version_number,
                    )
                    .values(
                        status=target,
                        completion_evidence_json=comp_ev_payload,
                        version_number=new_ver,
                        updated_at=now,
                    )
                )
                if int(res.rowcount or 0) != 1:
                    raise ConflictError(
                        f"Concurrent modification detected on RemediationPlanTask '{task_id}'."
                    )

                self._append_task_event(
                    task=task,
                    previous_state=curr,
                    new_state=target,
                    reason=cleaned_reason,
                    actor=resolved_actor,
                    metadata={"version_number": new_ver},
                    created_at=now,
                )

            self._finalize_write(commit=commit)
            self.db.refresh(task)
            return task
        except Exception:
            self._rollback_if_owned(commit=commit)
            raise

    def transition_gate_status(
        self,
        repository_id: str,
        snapshot_id: str,
        gate_id: str,
        *,
        new_status: PlanGateStatus,
        reason: str,
        actor: Optional[PlanActorContext] = None,
        expected_version: Optional[int] = None,
        validation_evidence: Optional[TrustedValidationEvidence] = None,
        commit: bool = True,
    ) -> RemediationPlanValidationGate:
        """Transition a validation gate with strict trusted evidence verification for 'passed'."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Validation gate transition reason must not be empty.")

        self._require_repo_and_snapshot(repository_id, snapshot_id)
        resolved_actor = actor or PlanActorContext.system_default()

        try:
            with self.db.begin_nested():
                stmt = select(RemediationPlanValidationGate).where(
                    RemediationPlanValidationGate.id == gate_id,
                    RemediationPlanValidationGate.repository_id == repository_id,
                    RemediationPlanValidationGate.snapshot_id == snapshot_id,
                )
                if self._is_postgresql():
                    stmt = stmt.with_for_update()
                gate = self.db.scalar(stmt)
                if gate is None:
                    raise NotFoundError("RemediationPlanValidationGate", gate_id)

                if expected_version is not None and gate.version_number != expected_version:
                    raise ConflictError(
                        f"Stale ValidationGate version: expected {expected_version}, found {gate.version_number}."
                    )

                rev = self.db.get(RemediationPlanRevision, gate.plan_revision_id)
                if rev is None or not rev.is_current or rev.status in (
                    PlanStatus.SUPERSEDED.value,
                    PlanStatus.CANCELLED.value,
                ):
                    raise ConflictError(
                        f"Cannot update validation gate on inactive or superseded revision '{gate.plan_revision_id}'."
                    )

                curr = gate.status
                target = new_status.value
                if curr in TERMINAL_GATE_STATUSES:
                    raise ConflictError(
                        f"ValidationGate '{gate_id}' is already in terminal state '{curr}'; "
                        f"duplicate or contradictory transition to '{target}' is forbidden."
                    )
                if target not in VALID_GATE_TRANSITIONS.get(curr, frozenset()):
                    raise ConflictError(
                        f"Invalid validation gate transition: '{curr}' -> '{target}'."
                    )

                ev_payload: Dict[str, Any] = dict(gate.validation_evidence_json or {})
                if target == PlanGateStatus.PASSED.value:
                    if gate.requirement_level == GateRequirementLevel.UNAVAILABLE.value:
                        raise ConflictError(
                            "An unavailable validation gate cannot transition directly to 'passed'."
                        )
                    if validation_evidence is None:
                        raise EntityValidationError(
                            "Passing a validation gate requires explicit TrustedValidationEvidence."
                        )
                    if (
                        validation_evidence.evidence_source == "manual_attestation"
                        and gate.gate_category != PlanGateCategory.MANUAL_VERIFICATION.value
                    ):
                        raise EntityValidationError(
                            f"Manual attestation cannot bypass automated gate category '{gate.gate_category}'."
                        )
                    ev_payload = validation_evidence.model_dump(mode="json")

                now = datetime.now(timezone.utc)
                new_ver = gate.version_number + 1
                res = self.db.execute(
                    update(RemediationPlanValidationGate)
                    .where(
                        RemediationPlanValidationGate.id == gate.id,
                        RemediationPlanValidationGate.version_number == gate.version_number,
                    )
                    .values(
                        status=target,
                        validation_evidence_json=ev_payload,
                        version_number=new_ver,
                        updated_at=now,
                    )
                )
                if int(res.rowcount or 0) != 1:
                    raise ConflictError(
                        f"Concurrent modification detected on ValidationGate '{gate_id}'."
                    )

                self._append_gate_event(
                    gate=gate,
                    previous_state=curr,
                    new_state=target,
                    reason=cleaned_reason,
                    actor=resolved_actor,
                    validation_evidence=ev_payload if target == PlanGateStatus.PASSED.value else {},
                    metadata={"version_number": new_ver},
                    created_at=now,
                )

            self._finalize_write(commit=commit)
            self.db.refresh(gate)
            return gate
        except Exception:
            self._rollback_if_owned(commit=commit)
            raise

    def supersede_plan(
        self,
        repository_id: str,
        snapshot_id: str,
        old_plan_id: str,
        new_plan_id: str,
        *,
        reason: str,
        actor: Optional[PlanActorContext] = None,
        expected_version: Optional[int] = None,
        commit: bool = True,
    ) -> RemediationPlan:
        """Explicitly supersede one RemediationPlan with another within the same repository/snapshot."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Supersession reason must not be empty.")
        if old_plan_id == new_plan_id:
            raise EntityValidationError("A RemediationPlan cannot supersede itself.")

        self._require_repo_and_snapshot(repository_id, snapshot_id)
        resolved_actor = actor or PlanActorContext.system_default()

        try:
            with self.db.begin_nested():
                stmt = (
                    select(RemediationPlan)
                    .where(
                        RemediationPlan.id.in_([old_plan_id, new_plan_id]),
                        RemediationPlan.repository_id == repository_id,
                        RemediationPlan.snapshot_id == snapshot_id,
                    )
                    .order_by(RemediationPlan.id.asc())
                )
                if self._is_postgresql():
                    stmt = stmt.with_for_update()
                rows = {p.id: p for p in self.db.scalars(stmt).all()}
                old_p = rows.get(old_plan_id)
                new_p = rows.get(new_plan_id)
                if old_p is None:
                    raise NotFoundError("RemediationPlan", old_plan_id)
                if new_p is None:
                    raise NotFoundError("RemediationPlan", new_plan_id)
                if expected_version is not None and old_p.version_number != expected_version:
                    raise ConflictError(
                        f"Stale RemediationPlan version on '{old_plan_id}': "
                        f"expected {expected_version}, found {old_p.version_number}."
                    )

                if old_p.status == PlanStatus.SUPERSEDED.value:
                    if old_p.superseded_by_plan_id == new_p.id:
                        return old_p
                    raise ConflictError(
                        f"Plan '{old_p.id}' was already superseded by '{old_p.superseded_by_plan_id}'."
                    )
                if old_p.status == PlanStatus.COMPLETED.value:
                    raise ConflictError("Completed plan cannot be superseded.")
                if new_p.status in (PlanStatus.SUPERSEDED.value, PlanStatus.CANCELLED.value):
                    raise EntityValidationError(
                        f"Target superseding plan '{new_p.id}' has non-active status '{new_p.status}'."
                    )

                # Cycle check along superseded_by_plan_id
                visited: Set[str] = {new_p.id}
                nxt = new_p.superseded_by_plan_id
                while nxt:
                    if nxt == old_p.id or nxt in visited:
                        raise EntityValidationError("Supersession cycle detected across plans.")
                    visited.add(nxt)
                    nxt = self.db.scalar(
                        select(RemediationPlan.superseded_by_plan_id).where(RemediationPlan.id == nxt)
                    )

                now = datetime.now(timezone.utc)
                prev_status = old_p.status
                old_p.status = PlanStatus.SUPERSEDED.value
                old_p.superseded_by_plan_id = new_p.id
                old_p.supersession_reason = cleaned_reason
                old_p.superseded_at = now
                old_p.version_number += 1
                old_p.updated_at = now

                cur_rev = self.db.get(RemediationPlanRevision, old_p.current_revision_id)
                if cur_rev is not None and cur_rev.status != PlanStatus.SUPERSEDED.value:
                    cur_rev.status = PlanStatus.SUPERSEDED.value
                    cur_rev.superseded_at = now
                    cur_rev.version_number += 1

                self._append_plan_event(
                    plan_id=old_p.id,
                    plan_revision_id=old_p.current_revision_id,
                    repository_id=old_p.repository_id,
                    snapshot_id=old_p.snapshot_id,
                    previous_state=prev_status,
                    new_state=PlanStatus.SUPERSEDED.value,
                    reason=cleaned_reason,
                    actor=resolved_actor,
                    metadata={"superseded_by_plan_id": new_p.id},
                    created_at=now,
                )

            self._finalize_write(commit=commit)
            self.db.refresh(old_p)
            return old_p
        except Exception:
            self._rollback_if_owned(commit=commit)
            raise
