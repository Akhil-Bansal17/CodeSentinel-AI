"""Persistent Remediation Strategy Domain Service (Phase 5.5.2b).

Owns database persistence, batched loading, cross-scope ownership validation,
idempotent concurrent upserts, selection-group concurrency locking, human decision
preservation, and explicit supersession while keeping StrategyEvaluator 100% pure.
"""

from collections import defaultdict
from datetime import datetime, timezone
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, desc, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ConflictError, EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import (
    AnalysisFinding,
    ArchitectureViolation,
    DependencyVulnerability,
    RemediationProposal,
    Repository,
    RepositorySnapshot,
)
from backend.app.models.decision import EngineeringDecision
from backend.app.models.impact_risk import ImpactAnalysis, ImpactNode, RiskAssessment
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import IntelligenceEvidence
from backend.app.models.root_cause import RootCauseCandidate, RootCauseEvidence
from backend.app.models.strategy import RemediationStrategy
from backend.app.services.intelligence.contracts import (
    EvidenceProvenanceContract,
    ProvenanceLinkStatus,
)
from backend.app.services.intelligence.decision_contracts import (
    DecisionStatus,
    ExistingRemediationContext,
)
from backend.app.services.intelligence.rca_contracts import (
    RootCauseEvidenceRole,
    RootCauseStatus,
)
from backend.app.services.intelligence.risk_contracts import RiskStatus
from backend.app.services.intelligence.strategy_catalog import (
    DEFAULT_STRATEGY_TAXONOMY_CATALOG,
    StrategyTaxonomyCatalog,
)
from backend.app.services.intelligence.strategy_contracts import (
    DEFAULT_STRATEGY_POLICY_ID,
    DEFAULT_STRATEGY_POLICY_VERSION,
    DEFAULT_STRATEGY_TAXONOMY_VERSION,
    RemediationStrategyDraft,
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategyEvaluationInput,
    StrategyExecutionResult,
    StrategySelectionStatus,
    StrategyStatus,
)
from backend.app.services.intelligence.strategy_evaluator import StrategyEvaluator
from backend.app.services.intelligence.impact_contracts import ImpactStatus

STRATEGY_BATCH_SIZE = 200
MAX_STRATEGY_DECISIONS = 5000


class StrategyPersistenceResult(BaseModel):
    """Structured summary returned by RemediationStrategyService.evaluate_and_persist."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    policy_id: str
    policy_version: str
    taxonomy_version: str
    persisted: bool
    decisions_considered: int = 0
    viable_strategies_count: int = 0
    rejected_strategies_count: int = 0
    reconciled_obsolete_count: int = 0
    rejected_cross_scope_count: int = 0
    preserved_human_decisions_count: int = 0
    counts_by_category: Dict[str, int] = Field(default_factory=dict)
    counts_by_eligibility: Dict[str, int] = Field(default_factory=dict)
    evaluated_at: datetime


def _extract_leading_major(version_str: Optional[str]) -> Optional[int]:
    if not version_str:
        return None
    m = re.search(r"(\d+)\.", version_str)
    if m:
        return int(m.group(1))
    m2 = re.search(r"(\d+)", version_str)
    return int(m2.group(1)) if m2 else None


class RemediationStrategyService:
    """Evaluates, persists, selects, rejects, and supersedes snapshot-isolated RemediationStrategies."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def evaluate_and_persist(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        engineering_decision_id: Optional[str] = None,
        decision_policy_version: Optional[str] = None,
        intelligence_run_id: Optional[str] = None,
        catalog: StrategyTaxonomyCatalog = DEFAULT_STRATEGY_TAXONOMY_CATALOG,
        policy_id: str = DEFAULT_STRATEGY_POLICY_ID,
        policy_version: str = DEFAULT_STRATEGY_POLICY_VERSION,
        actor: Optional[StrategyActorContext] = None,
        persist: bool = True,
        max_decisions: int = MAX_STRATEGY_DECISIONS,
    ) -> Tuple[StrategyPersistenceResult, List[StrategyExecutionResult]]:
        """Evaluate active EngineeringDecisions in a snapshot via StrategyEvaluator and persist idempotently."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)

        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        if intelligence_run_id is not None:
            irun = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
            if (
                irun is None
                or irun.repository_id != repository_id
                or (irun.snapshot_id is not None and irun.snapshot_id != snapshot_id)
            ):
                raise EntityValidationError(
                    "Intelligence run does not belong to the specified repository and snapshot."
                )

        resolved_actor = actor or StrategyActorContext.system_default()

        # 1. Load active EngineeringDecisions for exact repo + snapshot scope
        dec_conditions = [
            EngineeringDecision.repository_id == repository_id,
            EngineeringDecision.snapshot_id == snapshot_id,
            EngineeringDecision.status != DecisionStatus.OBSOLETE.value,
        ]
        if engineering_decision_id is not None:
            dec_conditions.append(EngineeringDecision.id == engineering_decision_id)
        if decision_policy_version is not None:
            dec_conditions.append(EngineeringDecision.policy_version == decision_policy_version)

        decisions = list(
            self.db.scalars(
                select(EngineeringDecision)
                .where(*dec_conditions)
                .order_by(EngineeringDecision.priority_rank.asc(), EngineeringDecision.id.asc())
                .limit(max_decisions)
            ).all()
        )

        if engineering_decision_id is not None and not decisions:
            raise NotFoundError("EngineeringDecision", engineering_decision_id)

        rejected_cross_scope = 0

        # 2. Batched load of linked RCA, Evidence, Impact, Risk, Source Findings & Phase 7 Proposals
        rca_ids = sorted({d.root_cause_candidate_id for d in decisions if d.root_cause_candidate_id})
        impact_ids = sorted({d.impact_analysis_id for d in decisions if d.impact_analysis_id})
        risk_ids = sorted({d.risk_assessment_id for d in decisions if d.risk_assessment_id})

        ev_id_set: Set[str] = set()
        for d in decisions:
            ev_id_set.update(d.supporting_evidence_ids_json or [])
            ev_id_set.update(d.contradicting_evidence_ids_json or [])
        all_ev_ids = sorted(ev_id_set)

        rca_map: Dict[str, RootCauseCandidate] = {}
        for start in range(0, len(rca_ids), STRATEGY_BATCH_SIZE):
            for r in self.db.scalars(
                select(RootCauseCandidate).where(
                    RootCauseCandidate.id.in_(rca_ids[start : start + STRATEGY_BATCH_SIZE])
                )
            ).all():
                if r.repository_id != repository_id or r.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                rca_map[r.id] = r

        impact_map: Dict[str, ImpactAnalysis] = {}
        nodes_by_impact: Dict[str, List[ImpactNode]] = defaultdict(list)
        for start in range(0, len(impact_ids), STRATEGY_BATCH_SIZE):
            batch_ids = impact_ids[start : start + STRATEGY_BATCH_SIZE]
            for imp in self.db.scalars(
                select(ImpactAnalysis).where(
                    ImpactAnalysis.id.in_(batch_ids),
                    ImpactAnalysis.status == ImpactStatus.ACTIVE.value,
                )
            ).all():
                if imp.repository_id != repository_id or imp.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                impact_map[imp.id] = imp

        valid_impact_ids = sorted(impact_map.keys())
        for start in range(0, len(valid_impact_ids), STRATEGY_BATCH_SIZE):
            for n in self.db.scalars(
                select(ImpactNode).where(
                    ImpactNode.impact_analysis_id.in_(
                        valid_impact_ids[start : start + STRATEGY_BATCH_SIZE]
                    ),
                    ImpactNode.status == ImpactStatus.ACTIVE.value,
                )
            ).all():
                if n.repository_id != repository_id or n.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                nodes_by_impact[n.impact_analysis_id].append(n)

        risk_map: Dict[str, RiskAssessment] = {}
        for start in range(0, len(risk_ids), STRATEGY_BATCH_SIZE):
            for r in self.db.scalars(
                select(RiskAssessment).where(
                    RiskAssessment.id.in_(risk_ids[start : start + STRATEGY_BATCH_SIZE]),
                    RiskAssessment.status == RiskStatus.ACTIVE.value,
                )
            ).all():
                if r.repository_id != repository_id or r.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                risk_map[r.id] = r

        ev_map: Dict[str, IntelligenceEvidence] = {}
        for start in range(0, len(all_ev_ids), STRATEGY_BATCH_SIZE):
            for ev in self.db.scalars(
                select(IntelligenceEvidence).where(
                    IntelligenceEvidence.id.in_(all_ev_ids[start : start + STRATEGY_BATCH_SIZE])
                )
            ).all():
                if ev.repository_id != repository_id or ev.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                if self._is_provenance_verified(ev):
                    ev_map[ev.id] = ev

        # Collect source record IDs referenced by verified IntelligenceEvidence
        static_finding_ids: Set[str] = set()
        dep_vuln_ids: Set[str] = set()
        arch_violation_ids: Set[str] = set()
        for ev in ev_map.values():
            if not ev.source_record_id:
                continue
            if ev.source_engine == "static_analysis":
                static_finding_ids.add(ev.source_record_id)
            elif ev.source_engine == "dependency_analysis" and ev.evidence_category == "dependency_vulnerability":
                dep_vuln_ids.add(ev.source_record_id)
            elif ev.source_engine == "architecture_analysis":
                arch_violation_ids.add(ev.source_record_id)

        finding_map: Dict[str, AnalysisFinding] = {}
        for start in range(0, len(static_finding_ids), STRATEGY_BATCH_SIZE):
            batch = sorted(static_finding_ids)[start : start + STRATEGY_BATCH_SIZE]
            for f in self.db.scalars(
                select(AnalysisFinding).where(AnalysisFinding.id.in_(batch))
            ).all():
                if f.repository_id != repository_id or f.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                finding_map[f.id] = f

        vuln_map: Dict[str, DependencyVulnerability] = {}
        for start in range(0, len(dep_vuln_ids), STRATEGY_BATCH_SIZE):
            batch = sorted(dep_vuln_ids)[start : start + STRATEGY_BATCH_SIZE]
            for v in self.db.scalars(
                select(DependencyVulnerability).where(DependencyVulnerability.id.in_(batch))
            ).all():
                if v.repository_id != repository_id or v.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                vuln_map[v.id] = v

        arch_viol_map: Dict[str, ArchitectureViolation] = {}
        for start in range(0, len(arch_violation_ids), STRATEGY_BATCH_SIZE):
            batch = sorted(arch_violation_ids)[start : start + STRATEGY_BATCH_SIZE]
            for av in self.db.scalars(
                select(ArchitectureViolation).where(ArchitectureViolation.id.in_(batch))
            ).all():
                if av.repository_id != repository_id or av.snapshot_id != snapshot_id:
                    rejected_cross_scope += 1
                    continue
                arch_viol_map[av.id] = av

        # Read-only lookup of existing Phase 7 RemediationProposals (never mutated)
        all_proposal_ids: Set[str] = set()
        for d in decisions:
            ctx_dict = d.existing_remediation_context_json or {}
            for pid in (ctx_dict.get("proposal_ids") or []):
                if isinstance(pid, str) and pid:
                    all_proposal_ids.add(pid)
        proposals_by_finding: Dict[str, List[RemediationProposal]] = defaultdict(list)
        all_p7_finding_ids = sorted(static_finding_ids | dep_vuln_ids)
        for start in range(0, len(all_p7_finding_ids), STRATEGY_BATCH_SIZE):
            batch = all_p7_finding_ids[start : start + STRATEGY_BATCH_SIZE]
            for p in self.db.scalars(
                select(RemediationProposal).where(
                    RemediationProposal.repository_id == repository_id,
                    RemediationProposal.snapshot_id == snapshot_id,
                    RemediationProposal.finding_id.in_(batch),
                )
            ).all():
                if p.finding_id:
                    proposals_by_finding[p.finding_id].append(p)

        # 3. Evaluate each decision strictly through pure Phase 5.5.2a StrategyEvaluator
        execution_results: List[StrategyExecutionResult] = []
        all_drafts: List[RemediationStrategyDraft] = []
        counts_by_category: Dict[str, int] = defaultdict(int)
        counts_by_eligibility: Dict[str, int] = defaultdict(int)
        viable_total = 0
        rejected_total = 0

        for dec in decisions:
            cand = rca_map.get(dec.root_cause_candidate_id)
            if cand is None:
                # Cross-scope or deleted RCA without verified ownership -> skip safely
                rejected_cross_scope += 1
                continue

            imp = impact_map.get(dec.impact_analysis_id) if dec.impact_analysis_id else None
            risk = risk_map.get(dec.risk_assessment_id) if dec.risk_assessment_id else None
            imp_nodes = nodes_by_impact.get(imp.id, []) if imp is not None else []

            eval_input = self._build_evaluation_input(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id or dec.intelligence_run_id,
                dec=dec,
                cand=cand,
                imp=imp,
                imp_nodes=imp_nodes,
                risk=risk,
                ev_map=ev_map,
                finding_map=finding_map,
                vuln_map=vuln_map,
                arch_viol_map=arch_viol_map,
                proposals_by_finding=proposals_by_finding,
            )

            exec_res = StrategyEvaluator.evaluate(
                eval_input,
                catalog=catalog,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )
            execution_results.append(exec_res)

            for s in exec_res.viable_strategies:
                all_drafts.append(s)
                viable_total += 1
                counts_by_category[s.strategy_category.value] += 1
                counts_by_eligibility[s.eligibility_tier.value] += 1

            for r in exec_res.rejected_strategies:
                all_drafts.append(r)
                rejected_total += 1
                counts_by_category[r.strategy_category.value] += 1
                counts_by_eligibility[r.eligibility_tier.value] += 1

        evaluated_at = datetime.now(timezone.utc)
        reconciled_obsolete = 0
        preserved_human = 0

        if persist:
            reconciled_obsolete, preserved_human = self._persist_and_reconcile(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                policy_id=policy_id,
                policy_version=policy_version,
                drafts=all_drafts,
                scoped_decision_id=engineering_decision_id,
                evaluated_at=evaluated_at,
            )

        summary = StrategyPersistenceResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            persisted=persist,
            decisions_considered=len(decisions),
            viable_strategies_count=viable_total,
            rejected_strategies_count=rejected_total,
            reconciled_obsolete_count=reconciled_obsolete,
            rejected_cross_scope_count=rejected_cross_scope,
            preserved_human_decisions_count=preserved_human,
            counts_by_category=dict(counts_by_category),
            counts_by_eligibility=dict(counts_by_eligibility),
            evaluated_at=evaluated_at,
        )
        return summary, execution_results

    # ------------------------------------------------------------------
    # Retrieval Operations (Strict Repository & Snapshot Scope)
    # ------------------------------------------------------------------

    def list_strategies(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        engineering_decision_id: Optional[str] = None,
        root_cause_candidate_id: Optional[str] = None,
        strategy_code: Optional[str] = None,
        strategy_category: Optional[str] = None,
        eligibility_tier: Optional[str] = None,
        selection_status: Optional[str] = None,
        selection_group_key: Optional[str] = None,
        status: Optional[str] = StrategyStatus.ACTIVE.value,
        policy_version: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        conditions = [
            RemediationStrategy.repository_id == repository_id,
            RemediationStrategy.snapshot_id == snapshot_id,
        ]
        if status:
            conditions.append(RemediationStrategy.status == status)
        if engineering_decision_id:
            conditions.append(
                RemediationStrategy.engineering_decision_id == engineering_decision_id
            )
        if root_cause_candidate_id:
            conditions.append(
                RemediationStrategy.root_cause_candidate_id == root_cause_candidate_id
            )
        if strategy_code:
            conditions.append(
                RemediationStrategy.strategy_code == strategy_code.strip().upper()
            )
        if strategy_category:
            conditions.append(RemediationStrategy.strategy_category == strategy_category)
        if eligibility_tier:
            conditions.append(RemediationStrategy.eligibility_tier == eligibility_tier)
        if selection_status:
            conditions.append(RemediationStrategy.selection_status == selection_status)
        if selection_group_key:
            conditions.append(
                RemediationStrategy.selection_group_key == selection_group_key
            )
        if policy_version:
            conditions.append(RemediationStrategy.policy_version == policy_version)

        safe_page_size = max(1, min(page_size, STRATEGY_BATCH_SIZE))
        safe_page = max(1, page)
        total = int(
            self.db.scalar(
                select(func.count(RemediationStrategy.id)).where(*conditions)
            )
            or 0
        )
        offset = (safe_page - 1) * safe_page_size
        rows = list(
            self.db.scalars(
                select(RemediationStrategy)
                .where(*conditions)
                .order_by(
                    RemediationStrategy.recommendation_rank.asc(),
                    desc(RemediationStrategy.confidence_score),
                    RemediationStrategy.strategy_code.asc(),
                )
                .offset(offset)
                .limit(safe_page_size)
            ).all()
        )
        return [self._serialize_row(r) for r in rows], total

    def get_strategy(
        self,
        repository_id: str,
        snapshot_id: str,
        strategy_id: str,
    ) -> Dict[str, Any]:
        row = self.db.scalar(
            select(RemediationStrategy).where(
                RemediationStrategy.id == strategy_id,
                RemediationStrategy.repository_id == repository_id,
                RemediationStrategy.snapshot_id == snapshot_id,
            )
        )
        if row is None:
            raise NotFoundError("RemediationStrategy", strategy_id)
        return self._serialize_row(row)

    # ------------------------------------------------------------------
    # Explicit Actor Selection, Rejection & Supersession Operations
    # ------------------------------------------------------------------

    def select_strategy(
        self,
        repository_id: str,
        snapshot_id: str,
        strategy_id: str,
        *,
        actor: Optional[StrategyActorContext] = None,
        rationale: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Explicitly select an eligible active strategy, enforcing one winner per selection group."""
        resolved_actor = actor or StrategyActorContext.system_default()

        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        try:
            # Read immutable selection_group_key unlocked first to acquire a single
            # canonically ordered (id ASC) group lock, avoiding AB-BA deadlocks under contention.
            group_key = self.db.scalar(
                select(RemediationStrategy.selection_group_key).where(
                    RemediationStrategy.id == strategy_id,
                    RemediationStrategy.repository_id == repository_id,
                    RemediationStrategy.snapshot_id == snapshot_id,
                )
            )
            if group_key is None:
                raise NotFoundError("RemediationStrategy", strategy_id)

            grp_stmt = (
                select(RemediationStrategy)
                .where(
                    RemediationStrategy.repository_id == repository_id,
                    RemediationStrategy.snapshot_id == snapshot_id,
                    RemediationStrategy.selection_group_key == group_key,
                )
                .order_by(RemediationStrategy.id.asc())
            )
            if self._is_postgresql():
                grp_stmt = grp_stmt.with_for_update()

            group_rows = list(self.db.scalars(grp_stmt).all())
            target = next((r for r in group_rows if r.id == strategy_id), None)
            if target is None:
                raise NotFoundError("RemediationStrategy", strategy_id)

            if target.status != StrategyStatus.ACTIVE.value:
                raise ConflictError(
                    f"Cannot select strategy in lifecycle status '{target.status}'."
                )
            if target.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value:
                raise EntityValidationError(
                    "Rejected or unsafe strategy cannot be selected."
                )
            if target.selection_status == StrategySelectionStatus.REJECTED_BY_ACTOR.value:
                raise ConflictError(
                    "Strategy was explicitly rejected by an actor and cannot be selected."
                )

            for sibling in group_rows:
                if (
                    sibling.id != target.id
                    and sibling.status == StrategyStatus.ACTIVE.value
                    and sibling.selection_status == StrategySelectionStatus.SELECTED.value
                ):
                    raise ConflictError(
                        f"Selection group '{target.selection_group_key}' already has selected strategy '{sibling.id}'; "
                        "do not silently overwrite an existing human selection."
                    )

            if target.selection_status == StrategySelectionStatus.SELECTED.value:
                return self._serialize_row(target)

            now = datetime.now(timezone.utc)
            target.selection_status = StrategySelectionStatus.SELECTED.value
            target.selection_actor_id = resolved_actor.actor_id
            target.selection_actor_type = resolved_actor.actor_type
            target.selected_at = now
            target.selection_rationale = rationale.strip() if rationale else None
            target.updated_at = now

            self.db.commit()
            self.db.refresh(target)
            return self._serialize_row(target)

        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "Concurrent selection conflict within mutually exclusive selection group."
            ) from exc
        except Exception:
            self.db.rollback()
            raise

    def reject_strategy(
        self,
        repository_id: str,
        snapshot_id: str,
        strategy_id: str,
        *,
        reason: str,
        actor: Optional[StrategyActorContext] = None,
    ) -> Dict[str, Any]:
        """Explicitly reject a viable strategy while preserving history and evidence."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Rejection rationale must not be empty.")

        resolved_actor = actor or StrategyActorContext.system_default()
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        try:
            stmt = select(RemediationStrategy).where(
                RemediationStrategy.id == strategy_id,
                RemediationStrategy.repository_id == repository_id,
                RemediationStrategy.snapshot_id == snapshot_id,
            )
            if self._is_postgresql():
                stmt = stmt.with_for_update()

            target = self.db.scalar(stmt)
            if target is None:
                raise NotFoundError("RemediationStrategy", strategy_id)
            if target.status != StrategyStatus.ACTIVE.value:
                raise ConflictError(
                    f"Cannot reject strategy in lifecycle status '{target.status}'."
                )

            now = datetime.now(timezone.utc)
            target.selection_status = StrategySelectionStatus.REJECTED_BY_ACTOR.value
            target.human_rejected_actor_id = resolved_actor.actor_id
            target.human_rejected_at = now
            target.human_rejection_reason = cleaned_reason
            target.updated_at = now

            self.db.commit()
            self.db.refresh(target)
            return self._serialize_row(target)
        except Exception:
            self.db.rollback()
            raise

    def supersede_strategy(
        self,
        repository_id: str,
        snapshot_id: str,
        old_strategy_id: str,
        new_strategy_id: str,
        *,
        reason: str,
        actor: Optional[StrategyActorContext] = None,
    ) -> Dict[str, Any]:
        """Explicitly supersede an invalidated strategy within same repository & snapshot scope."""
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise EntityValidationError("Supersession reason must not be empty.")
        if old_strategy_id == new_strategy_id:
            raise EntityValidationError("A strategy cannot supersede itself.")

        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        try:
            stmt = (
                select(RemediationStrategy)
                .where(
                    RemediationStrategy.id.in_([old_strategy_id, new_strategy_id]),
                    RemediationStrategy.repository_id == repository_id,
                    RemediationStrategy.snapshot_id == snapshot_id,
                )
                .order_by(RemediationStrategy.id.asc())
            )
            if self._is_postgresql():
                stmt = stmt.with_for_update()

            rows = {r.id: r for r in self.db.scalars(stmt).all()}
            old_row = rows.get(old_strategy_id)
            if old_row is None:
                raise NotFoundError("RemediationStrategy", old_strategy_id)
            new_row = rows.get(new_strategy_id)
            if new_row is None:
                raise NotFoundError("RemediationStrategy", new_strategy_id)

            if old_row.status == StrategyStatus.SUPERSEDED.value:
                if old_row.superseded_by_strategy_id == new_row.id:
                    return self._serialize_row(old_row)
                raise ConflictError(
                    f"Strategy '{old_row.id}' was already superseded by '{old_row.superseded_by_strategy_id}'."
                )
            if old_row.status == StrategyStatus.OBSOLETE.value:
                raise ConflictError(
                    f"Cannot supersede obsolete strategy '{old_row.id}'."
                )

            if new_row.status in (
                StrategyStatus.SUPERSEDED.value,
                StrategyStatus.OBSOLETE.value,
            ):
                raise EntityValidationError(
                    f"Cannot supersede with target strategy in status '{new_row.status}'."
                )
            if new_row.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value:
                raise EntityValidationError(
                    "Cannot supersede with an unsuitable/rejected strategy."
                )

            # Cycle prevention: walk forward from new_row along superseded_by_strategy_id
            visited: Set[str] = {new_row.id}
            cursor_next = new_row.superseded_by_strategy_id
            while cursor_next:
                if cursor_next == old_row.id or cursor_next in visited:
                    raise EntityValidationError(
                        "Supersession cycle detected across strategy lineage."
                    )
                visited.add(cursor_next)
                cursor_next = self.db.scalar(
                    select(RemediationStrategy.superseded_by_strategy_id).where(
                        RemediationStrategy.id == cursor_next
                    )
                )

            now = datetime.now(timezone.utc)
            resolved_actor = actor or StrategyActorContext.system_default()
            # Preserve selection_status, selection_actor_id, selected_at, selection_rationale verbatim!
            old_row.status = StrategyStatus.SUPERSEDED.value
            old_row.superseded_by_strategy_id = new_row.id
            old_row.supersession_reason = cleaned_reason
            old_row.superseded_at = now
            old_row.updated_at = now
            meta = dict(old_row.metadata_json or {})
            meta["superseded_by_actor_id"] = resolved_actor.actor_id
            old_row.metadata_json = meta

            self.db.commit()
            self.db.refresh(old_row)
            return self._serialize_row(old_row)
        except Exception:
            self.db.rollback()
            raise

    # ------------------------------------------------------------------
    # Internal Helpers, Input Synthesis & Persistence
    # ------------------------------------------------------------------

    @staticmethod
    def _is_provenance_verified(ev: IntelligenceEvidence) -> bool:
        try:
            prov = EvidenceProvenanceContract(**(ev.provenance_json or {}))
            return prov.link_status == ProvenanceLinkStatus.VERIFIED and bool(
                prov.source_record_id
            )
        except Exception:
            return False

    def _build_evaluation_input(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        dec: EngineeringDecision,
        cand: RootCauseCandidate,
        imp: Optional[ImpactAnalysis],
        imp_nodes: Sequence[ImpactNode],
        risk: Optional[RiskAssessment],
        ev_map: Dict[str, IntelligenceEvidence],
        finding_map: Dict[str, AnalysisFinding],
        vuln_map: Dict[str, DependencyVulnerability],
        arch_viol_map: Dict[str, ArchitectureViolation],
        proposals_by_finding: Dict[str, List[RemediationProposal]],
    ) -> StrategyEvaluationInput:
        supp_ids = [eid for eid in (dec.supporting_evidence_ids_json or []) if eid in ev_map]
        contra_ids = [eid for eid in (dec.contradicting_evidence_ids_json or []) if eid in ev_map]

        verif_direct: List[str] = []
        verif_indirect: List[str] = []
        inferred_reach: List[str] = []
        contextual: List[str] = []

        for n in imp_nodes:
            label = n.entity_canonical_key or n.entity_display_name
            if n.impact_classification == "direct" and n.is_verified_reach:
                verif_direct.append(label)
            elif n.impact_classification == "indirect" and n.is_verified_reach:
                verif_indirect.append(label)
            elif n.impact_classification == "contextual":
                contextual.append(label)
            else:
                inferred_reach.append(label)

        br = (imp.blast_radius_summary_json or {}) if imp is not None else {}

        finding_rules: List[str] = []
        file_line_sites: Set[Tuple[str, int]] = set()
        has_adv_fix = False
        adv_hint: Optional[str] = None
        has_breaking_major = False
        has_arch_cycle = False
        has_arch_edges = False
        has_config = False
        has_perf = False
        finding_ids_for_props: Set[str] = set()

        for eid in supp_ids:
            ev = ev_map.get(eid)
            if ev is None:
                continue
            if ev.source_engine == "static_analysis" and ev.source_record_id:
                f = finding_map.get(ev.source_record_id)
                if f is not None:
                    finding_ids_for_props.add(f.id)
                    if f.rule_id and f.rule_id not in finding_rules:
                        finding_rules.append(f.rule_id)
                    file_line_sites.add((f.file_path, f.start_line))
                    cat_upper = (f.category or "").upper()
                    if cat_upper in ("CONFIG", "CICD", "CONFIGURATION"):
                        has_config = True
                    if cat_upper in ("PERFORMANCE",):
                        has_perf = True
            elif ev.source_engine == "dependency_analysis" and ev.source_record_id:
                v = vuln_map.get(ev.source_record_id)
                if v is not None:
                    finding_ids_for_props.add(v.id)
                    if "DEP_VULN" not in finding_rules:
                        finding_rules.append("DEP_VULN")
                    if v.remediation_version and v.remediation_version.strip():
                        has_adv_fix = True
                        if adv_hint is None:
                            adv_hint = v.remediation_version.strip()
                        res_maj = _extract_leading_major(v.resolved_version)
                        fix_maj = _extract_leading_major(v.remediation_version)
                        if res_maj is not None and fix_maj is not None and fix_maj > res_maj:
                            has_breaking_major = True
                    meta = v.metadata_json or {}
                    if meta.get("breaking_major_upgrade"):
                        has_breaking_major = True
            elif ev.source_engine == "architecture_analysis":
                has_arch_edges = True
                if ev.evidence_category == "architecture_cycle":
                    has_arch_cycle = True
                elif ev.source_record_id in arch_viol_map:
                    av = arch_viol_map[ev.source_record_id]
                    if "cycle" in (av.description or "").lower() or "cycle" in (av.violated_boundary or "").lower():
                        has_arch_cycle = True
            elif ev.source_engine == "cicd_audit":
                has_config = True

        for n in imp_nodes:
            if n.relationship_classification == "verified_relationship":
                has_arch_edges = True

        # Reconstruct read-only Phase 7 context from DB proposals or persisted decision snapshot
        seen_props: Dict[str, RemediationProposal] = {}
        for fid in finding_ids_for_props:
            for p in proposals_by_finding.get(fid, []):
                seen_props[p.id] = p

        if seen_props:
            applied = approved = validated = failed = stale = rejected = 0
            for p in seen_props.values():
                st = (p.status or "").upper()
                if st == "APPLIED":
                    applied += 1
                elif st == "APPROVED":
                    approved += 1
                elif st == "VALIDATED":
                    validated += 1
                elif st == "VALIDATION_FAILED":
                    failed += 1
                elif st == "STALE":
                    stale += 1
                elif st == "REJECTED":
                    rejected += 1
            rem_ctx = ExistingRemediationContext(
                proposals_found=len(seen_props),
                applied_count=applied,
                approved_count=approved,
                validated_count=validated,
                validation_failed_count=failed,
                stale_count=stale,
                rejected_count=rejected,
                proposal_ids=sorted(seen_props.keys()),
                summary=(
                    f"Found {len(seen_props)} Phase 7 RemediationProposal(s) on snapshot "
                    f"(applied={applied}, approved={approved}, validated={validated}, "
                    f"validation_failed={failed}, stale={stale}, rejected={rejected})."
                ),
            )
        else:
            rem_ctx = ExistingRemediationContext(**(dec.existing_remediation_context_json or {}))

        factors = dec.decision_factors_json or {}
        comp_info = factors.get("completeness") or {}
        risk_info = factors.get("risk") or {}
        alts = list(cand.alternative_hypotheses_json or [])
        has_plausible_alt = any(
            isinstance(a, dict) and str(a.get("relative_support") or "").lower() in ("stronger", "plausible")
            for a in alts
        )

        return StrategyEvaluationInput(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            engineering_decision_id=dec.id,
            decision_outcome=dec.decision_outcome,
            decision_confidence_score=float(dec.confidence_score),
            decision_confidence_tier=dec.confidence_tier,
            decision_missing_information=tuple(dec.missing_information_json or ()),
            decision_uncertainty_factors=tuple(dec.uncertainty_factors_json or ()),
            root_cause_candidate_id=cand.id,
            candidate_type=cand.candidate_type,
            candidate_title=cand.title,
            verification_status=cand.verification_status,
            rca_confidence_score=float(cand.confidence_score),
            competing_hypotheses_count=len(alts),
            has_strong_or_plausible_alternative=has_plausible_alt,
            supporting_evidence_ids=tuple(supp_ids),
            contradicting_evidence_ids=tuple(contra_ids),
            provenance_verified_count=int(comp_info.get("provenance_verified_count", len(supp_ids))),
            provenance_total_count=int(comp_info.get("provenance_total_count", len(supp_ids) + len(contra_ids))),
            risk_assessment_id=risk.id if risk else dec.risk_assessment_id,
            risk_tier=risk.risk_tier if risk else (risk_info.get("risk_tier") if risk_info.get("risk_tier") != "unavailable" else None),
            risk_magnitude_score=risk.risk_magnitude_score if risk else risk_info.get("risk_magnitude_score"),
            risk_confidence_score=risk.risk_confidence_score if risk else risk_info.get("risk_confidence_score"),
            source_max_severity=risk.source_max_severity if risk else risk_info.get("source_max_severity"),
            unknown_risk_factors=tuple(risk_info.get("unknown_risk_factors") or ()),
            has_impact_assessment=imp is not None,
            impact_analysis_id=imp.id if imp else dec.impact_analysis_id,
            verified_direct_components=tuple(dict.fromkeys(verif_direct)),
            verified_indirect_components=tuple(dict.fromkeys(verif_indirect)),
            inferred_or_unverified_reach_components=tuple(dict.fromkeys(inferred_reach)),
            contextual_components=tuple(dict.fromkeys(contextual)),
            affected_files=tuple(br.get("affected_files") or ()),
            affected_modules=tuple(br.get("affected_modules") or ()),
            affected_symbols=tuple(br.get("affected_symbols") or ()),
            affected_packages=tuple(br.get("affected_packages") or ()),
            finding_rule_ids=tuple(finding_rules),
            has_advisory_fixed_version=has_adv_fix,
            advisory_fixed_version_hint=adv_hint,
            has_breaking_major_upgrade_signal=has_breaking_major,
            has_verified_architecture_cycle=has_arch_cycle,
            has_verified_architecture_edges=has_arch_edges,
            has_multi_site_defect_cluster=len(file_line_sites) >= 2,
            has_config_signal=has_config,
            has_performance_signal=has_perf,
            has_test_coverage_data=False,
            remediation_context=rem_ctx,
        )

    def _is_postgresql(self) -> bool:
        try:
            bind = self.db.get_bind()
            return bind is not None and bind.dialect.name == "postgresql"
        except Exception:
            return False

    def _persist_and_reconcile(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        policy_id: str,
        policy_version: str,
        drafts: List[RemediationStrategyDraft],
        scoped_decision_id: Optional[str],
        evaluated_at: datetime,
    ) -> Tuple[int, int]:
        rows: List[Dict[str, Any]] = []
        active_keys: Set[str] = set()

        for d in drafts:
            active_keys.add(d.strategy_key)
            ctx_dump = d.evaluation_context.model_dump(mode="json")
            p7_dump = ctx_dump.pop("phase7_compatibility", {})
            rows.append(
                {
                    "id": d.id,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "engineering_decision_id": d.engineering_decision_id,
                    "root_cause_candidate_id": d.root_cause_candidate_id,
                    "impact_analysis_id": d.impact_analysis_id,
                    "risk_assessment_id": d.risk_assessment_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "strategy_key": d.strategy_key,
                    "strategy_code": d.strategy_code,
                    "strategy_category": d.strategy_category.value,
                    "eligibility_tier": d.eligibility_tier.value,
                    "status": d.status.value,
                    "selection_status": d.selection_status.value,
                    "selection_group_key": d.selection_group_key,
                    "recommendation_rank": d.recommendation_rank,
                    "is_primary_recommendation": d.is_primary_recommendation,
                    "requires_code_modification": d.requires_code_modification,
                    "title": d.title,
                    "technical_description": d.technical_description,
                    "proposed_approach": d.proposed_approach,
                    "expected_outcome": d.expected_outcome,
                    "scope_tier": d.scope_tier.value,
                    "suitability_tier": d.suitability_tier.value,
                    "complexity_tier": d.complexity_tier.value,
                    "regression_risk_tier": d.regression_risk_tier.value,
                    "reversibility_tier": d.reversibility_tier.value,
                    "confidence_score": d.confidence_score,
                    "confidence_tier": d.confidence_tier.value,
                    "evaluation_dimensions_json": [x.model_dump(mode="json") for x in d.evaluation_dimensions],
                    "evaluation_explanation_json": d.evaluation_explanation.model_dump(mode="json"),
                    "supporting_evidence_ids_json": list(d.supporting_evidence_ids),
                    "contradicting_evidence_ids_json": list(d.contradicting_evidence_ids),
                    "affected_components_json": ctx_dump,
                    "assumptions_json": list(d.assumptions),
                    "preconditions_json": list(d.preconditions),
                    "technical_risks_json": list(d.technical_risks),
                    "uncertainty_factors_json": list(d.uncertainty_factors),
                    "missing_information_json": list(d.missing_information),
                    "validation_requirements_json": [v.model_dump(mode="json") for v in d.validation_requirements],
                    "alternatives_comparison_json": [a.model_dump(mode="json") for a in d.alternative_strategies],
                    "rejection_reasons_json": [d.rejection_explanation] if d.rejection_explanation else [],
                    "rejection_explanation": d.rejection_explanation,
                    "phase7_compatibility_json": p7_dump,
                    "metadata_json": {
                        "execution_authorized": False,
                        "requires_human_approval": True,
                    },
                    "policy_id": d.policy_id,
                    "policy_version": d.policy_version,
                    "taxonomy_version": d.taxonomy_version,
                    "actor_id": d.actor_id,
                    "actor_type": d.actor_type,
                    "last_evaluated_at": evaluated_at,
                    "created_at": evaluated_at,
                    "updated_at": evaluated_at,
                }
            )

        # Count existing preserved human selections / rejections / superseded states
        preserved_human = 0
        if active_keys:
            existing_locked = list(
                self.db.scalars(
                    select(RemediationStrategy).where(
                        RemediationStrategy.repository_id == repository_id,
                        RemediationStrategy.snapshot_id == snapshot_id,
                        RemediationStrategy.strategy_key.in_(active_keys),
                    )
                ).all()
            )
            for row in existing_locked:
                if (
                    row.selection_status
                    in (
                        StrategySelectionStatus.SELECTED.value,
                        StrategySelectionStatus.REJECTED_BY_ACTOR.value,
                    )
                    or row.status == StrategyStatus.SUPERSEDED.value
                ):
                    preserved_human += 1

        try:
            if rows:
                if self._is_postgresql():
                    self._upsert_postgresql(rows=rows)
                else:
                    self._upsert_generic(rows=rows)

            # Reconcile non-human-locked, active strategies removed within EXACT policy_id + policy_version
            human_locked_statuses = [
                StrategySelectionStatus.SELECTED.value,
                StrategySelectionStatus.REJECTED_BY_ACTOR.value,
            ]
            rec_conditions = [
                RemediationStrategy.repository_id == repository_id,
                RemediationStrategy.snapshot_id == snapshot_id,
                RemediationStrategy.policy_id == policy_id,
                RemediationStrategy.policy_version == policy_version,
                RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                RemediationStrategy.selection_status.notin_(human_locked_statuses),
            ]
            if scoped_decision_id is not None:
                rec_conditions.append(
                    RemediationStrategy.engineering_decision_id == scoped_decision_id
                )
            if active_keys:
                rec_conditions.append(RemediationStrategy.strategy_key.notin_(active_keys))

            obsolete_ids = list(
                self.db.scalars(select(RemediationStrategy.id).where(*rec_conditions)).all()
            )
            reconciled_count = 0
            if obsolete_ids:
                for start in range(0, len(obsolete_ids), STRATEGY_BATCH_SIZE):
                    batch = obsolete_ids[start : start + STRATEGY_BATCH_SIZE]
                    res = self.db.execute(
                        update(RemediationStrategy)
                        .where(
                            RemediationStrategy.id.in_(batch),
                            RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                            RemediationStrategy.selection_status.notin_(human_locked_statuses),
                        )
                        .values(
                            status=StrategyStatus.OBSOLETE.value,
                            last_evaluated_at=evaluated_at,
                            updated_at=evaluated_at,
                        )
                    )
                    reconciled_count += int(res.rowcount or 0)

            self.db.commit()
            return reconciled_count, preserved_human
        except Exception:
            self.db.rollback()
            raise

    def _upsert_postgresql(self, *, rows: List[Dict[str, Any]]) -> None:
        human_or_superseded = (
            RemediationStrategy.selection_status.in_(
                [
                    StrategySelectionStatus.SELECTED.value,
                    StrategySelectionStatus.REJECTED_BY_ACTOR.value,
                ]
            )
            | (RemediationStrategy.status == StrategyStatus.SUPERSEDED.value)
        )
        is_selected = (
            RemediationStrategy.selection_status == StrategySelectionStatus.SELECTED.value
        )

        for start in range(0, len(rows), STRATEGY_BATCH_SIZE):
            chunk = rows[start : start + STRATEGY_BATCH_SIZE]
            stmt = postgresql.insert(RemediationStrategy).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_rem_strategy_identity",
                set_={
                    "impact_analysis_id": stmt.excluded.impact_analysis_id,
                    "risk_assessment_id": stmt.excluded.risk_assessment_id,
                    "intelligence_run_id": stmt.excluded.intelligence_run_id,
                    "status": case(
                        (
                            RemediationStrategy.status == StrategyStatus.SUPERSEDED.value,
                            RemediationStrategy.status,
                        ),
                        else_=stmt.excluded.status,
                    ),
                    "selection_status": case(
                        (human_or_superseded, RemediationStrategy.selection_status),
                        else_=stmt.excluded.selection_status,
                    ),
                    # Never mutate eligibility_tier into rejected_unsafe_or_unsupported on an already selected row; require explicit supersession
                    "eligibility_tier": case(
                        (is_selected, RemediationStrategy.eligibility_tier),
                        else_=stmt.excluded.eligibility_tier,
                    ),
                    "recommendation_rank": case(
                        (human_or_superseded, RemediationStrategy.recommendation_rank),
                        else_=stmt.excluded.recommendation_rank,
                    ),
                    "is_primary_recommendation": case(
                        (
                            human_or_superseded,
                            RemediationStrategy.is_primary_recommendation,
                        ),
                        else_=stmt.excluded.is_primary_recommendation,
                    ),
                    "title": case(
                        (is_selected, RemediationStrategy.title),
                        else_=stmt.excluded.title,
                    ),
                    "technical_description": case(
                        (is_selected, RemediationStrategy.technical_description),
                        else_=stmt.excluded.technical_description,
                    ),
                    "proposed_approach": case(
                        (is_selected, RemediationStrategy.proposed_approach),
                        else_=stmt.excluded.proposed_approach,
                    ),
                    "expected_outcome": case(
                        (is_selected, RemediationStrategy.expected_outcome),
                        else_=stmt.excluded.expected_outcome,
                    ),
                    "scope_tier": stmt.excluded.scope_tier,
                    "suitability_tier": stmt.excluded.suitability_tier,
                    "complexity_tier": stmt.excluded.complexity_tier,
                    "regression_risk_tier": stmt.excluded.regression_risk_tier,
                    "reversibility_tier": stmt.excluded.reversibility_tier,
                    "confidence_score": stmt.excluded.confidence_score,
                    "confidence_tier": stmt.excluded.confidence_tier,
                    "evaluation_dimensions_json": stmt.excluded.evaluation_dimensions_json,
                    "evaluation_explanation_json": stmt.excluded.evaluation_explanation_json,
                    "supporting_evidence_ids_json": stmt.excluded.supporting_evidence_ids_json,
                    "contradicting_evidence_ids_json": stmt.excluded.contradicting_evidence_ids_json,
                    "affected_components_json": stmt.excluded.affected_components_json,
                    "assumptions_json": stmt.excluded.assumptions_json,
                    "preconditions_json": stmt.excluded.preconditions_json,
                    "technical_risks_json": stmt.excluded.technical_risks_json,
                    "uncertainty_factors_json": stmt.excluded.uncertainty_factors_json,
                    "missing_information_json": stmt.excluded.missing_information_json,
                    "validation_requirements_json": stmt.excluded.validation_requirements_json,
                    "alternatives_comparison_json": stmt.excluded.alternatives_comparison_json,
                    "rejection_reasons_json": stmt.excluded.rejection_reasons_json,
                    "rejection_explanation": stmt.excluded.rejection_explanation,
                    "phase7_compatibility_json": stmt.excluded.phase7_compatibility_json,
                    "metadata_json": case(
                        (human_or_superseded, RemediationStrategy.metadata_json),
                        else_=stmt.excluded.metadata_json,
                    ),
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(self, *, rows: List[Dict[str, Any]]) -> None:
        s_ids = [r["id"] for r in rows]
        existing_map: Dict[str, RemediationStrategy] = {}
        for start in range(0, len(s_ids), STRATEGY_BATCH_SIZE):
            for row in self.db.scalars(
                select(RemediationStrategy).where(
                    RemediationStrategy.id.in_(s_ids[start : start + STRATEGY_BATCH_SIZE])
                )
            ).all():
                existing_map[row.id] = row

        for r in rows:
            existing = existing_map.get(r["id"])
            if existing is None:
                self.db.add(RemediationStrategy(**r))
                continue

            is_superseded = existing.status == StrategyStatus.SUPERSEDED.value
            is_selected = existing.selection_status == StrategySelectionStatus.SELECTED.value
            is_human_rejected = (
                existing.selection_status == StrategySelectionStatus.REJECTED_BY_ACTOR.value
            )
            human_locked = is_selected or is_human_rejected or is_superseded

            # Always keep human decisions, historical supersession, and actor rationales untouched
            if not human_locked:
                existing.status = r["status"]
                existing.selection_status = r["selection_status"]
                existing.recommendation_rank = r["recommendation_rank"]
                existing.is_primary_recommendation = r["is_primary_recommendation"]
            if not is_selected:
                existing.eligibility_tier = r["eligibility_tier"]
                existing.title = r["title"]
                existing.technical_description = r["technical_description"]
                existing.proposed_approach = r["proposed_approach"]
                existing.expected_outcome = r["expected_outcome"]
            else:
                meta = dict(existing.metadata_json or {})
                if r["eligibility_tier"] == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value:
                    meta["upstream_invalidation_pending"] = True
                existing.metadata_json = meta

            for k in (
                "impact_analysis_id",
                "risk_assessment_id",
                "intelligence_run_id",
                "scope_tier",
                "suitability_tier",
                "complexity_tier",
                "regression_risk_tier",
                "reversibility_tier",
                "confidence_score",
                "confidence_tier",
                "evaluation_dimensions_json",
                "evaluation_explanation_json",
                "supporting_evidence_ids_json",
                "contradicting_evidence_ids_json",
                "affected_components_json",
                "assumptions_json",
                "preconditions_json",
                "technical_risks_json",
                "uncertainty_factors_json",
                "missing_information_json",
                "validation_requirements_json",
                "alternatives_comparison_json",
                "rejection_reasons_json",
                "rejection_explanation",
                "phase7_compatibility_json",
                "last_evaluated_at",
                "updated_at",
            ):
                setattr(existing, k, r[k])

            if not is_selected:
                existing.metadata_json = r["metadata_json"]

    @staticmethod
    def _serialize_row(r: RemediationStrategy) -> Dict[str, Any]:
        return {
            "id": r.id,
            "repository_id": r.repository_id,
            "snapshot_id": r.snapshot_id,
            "engineering_decision_id": r.engineering_decision_id,
            "root_cause_candidate_id": r.root_cause_candidate_id,
            "impact_analysis_id": r.impact_analysis_id,
            "risk_assessment_id": r.risk_assessment_id,
            "intelligence_run_id": r.intelligence_run_id,
            "strategy_key": r.strategy_key,
            "strategy_code": r.strategy_code,
            "strategy_category": r.strategy_category,
            "eligibility_tier": r.eligibility_tier,
            "status": r.status,
            "selection_status": r.selection_status,
            "selection_group_key": r.selection_group_key,
            "recommendation_rank": r.recommendation_rank,
            "is_primary_recommendation": r.is_primary_recommendation,
            "requires_code_modification": r.requires_code_modification,
            "title": r.title,
            "technical_description": r.technical_description,
            "proposed_approach": r.proposed_approach,
            "expected_outcome": r.expected_outcome,
            "scope_tier": r.scope_tier,
            "suitability_tier": r.suitability_tier,
            "complexity_tier": r.complexity_tier,
            "regression_risk_tier": r.regression_risk_tier,
            "reversibility_tier": r.reversibility_tier,
            "confidence_score": r.confidence_score,
            "confidence_tier": r.confidence_tier,
            "evaluation_dimensions": list(r.evaluation_dimensions_json or []),
            "evaluation_explanation": dict(r.evaluation_explanation_json or {}),
            "supporting_evidence_ids": list(r.supporting_evidence_ids_json or []),
            "contradicting_evidence_ids": list(r.contradicting_evidence_ids_json or []),
            "affected_components": dict(r.affected_components_json or {}),
            "assumptions": list(r.assumptions_json or []),
            "preconditions": list(r.preconditions_json or []),
            "technical_risks": list(r.technical_risks_json or []),
            "uncertainty_factors": list(r.uncertainty_factors_json or []),
            "missing_information": list(r.missing_information_json or []),
            "validation_requirements": list(r.validation_requirements_json or []),
            "alternatives_comparison": list(r.alternatives_comparison_json or []),
            "rejection_reasons": list(r.rejection_reasons_json or []),
            "rejection_explanation": r.rejection_explanation,
            "phase7_compatibility": dict(r.phase7_compatibility_json or {}),
            "metadata": dict(r.metadata_json or {}),
            "policy_id": r.policy_id,
            "policy_version": r.policy_version,
            "taxonomy_version": r.taxonomy_version,
            "actor_id": r.actor_id,
            "actor_type": r.actor_type,
            "selection_actor_id": r.selection_actor_id,
            "selection_actor_type": r.selection_actor_type,
            "selected_at": r.selected_at,
            "selection_rationale": r.selection_rationale,
            "human_rejected_actor_id": r.human_rejected_actor_id,
            "human_rejected_at": r.human_rejected_at,
            "human_rejection_reason": r.human_rejection_reason,
            "superseded_by_strategy_id": r.superseded_by_strategy_id,
            "supersession_reason": r.supersession_reason,
            "superseded_at": r.superseded_at,
            "last_evaluated_at": r.last_evaluated_at,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
