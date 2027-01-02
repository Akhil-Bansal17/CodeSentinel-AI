"""Persistent Engineering Decision Domain Service (Phase 5.5.1)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import desc, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import (
    RemediationProposal,
    Repository,
    RepositorySnapshot,
)
from backend.app.models.decision import EngineeringDecision
from backend.app.models.impact_risk import ImpactAnalysis, ImpactNode, RiskAssessment
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import IntelligenceEvidence
from backend.app.models.root_cause import RootCauseCandidate, RootCauseEvidence
from backend.app.services.intelligence.contracts import (
    EvidenceProvenanceContract,
    ProvenanceLinkStatus,
)
from backend.app.services.intelligence.decision_contracts import (
    DEFAULT_DECISION_POLICY_ID,
    DEFAULT_DECISION_POLICY_VERSION,
    DecisionActorContext,
    DecisionEvaluationInput,
    DecisionExecutionResult,
    DecisionImpactSnapshot,
    DecisionStatus,
    EngineeringDecisionDraft,
    ExistingRemediationContext,
)
from backend.app.services.intelligence.decision_identity import derive_decision_id
from backend.app.services.intelligence.decision_policy import DecisionPolicy
from backend.app.services.intelligence.impact_contracts import ImpactStatus
from backend.app.services.intelligence.rca_contracts import (
    RootCauseEvidenceRole,
    RootCauseStatus,
)
from backend.app.services.intelligence.risk_contracts import RiskStatus

DECISION_BATCH_SIZE = 200
MAX_DECISION_RECORDS = 5000


class EngineeringDecisionService:
    """Evaluates, persists, and queries snapshot-isolated EngineeringDecision records."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def evaluate_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        intelligence_run_id: Optional[str] = None,
        policy_id: str = DEFAULT_DECISION_POLICY_ID,
        policy_version: str = DEFAULT_DECISION_POLICY_VERSION,
        actor: Optional[DecisionActorContext] = None,
        persist: bool = True,
        max_records: int = MAX_DECISION_RECORDS,
    ) -> Tuple[DecisionExecutionResult, List[EngineeringDecisionDraft]]:
        """Evaluate all non-obsolete RootCauseCandidates in a snapshot using DecisionPolicy."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)

        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        if intelligence_run_id is not None:
            irun = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
            if irun is None or irun.repository_id != repository_id:
                raise EntityValidationError(
                    "Intelligence run does not belong to the specified repository."
                )

        resolved_actor = actor or DecisionActorContext.system_default()

        # 1. Load RootCauseCandidates for this exact repository & snapshot (skip obsolete records)
        cand_rows = list(
            self.db.scalars(
                select(RootCauseCandidate)
                .where(
                    RootCauseCandidate.repository_id == repository_id,
                    RootCauseCandidate.snapshot_id == snapshot_id,
                    RootCauseCandidate.status != RootCauseStatus.OBSOLETE.value,
                )
                .order_by(RootCauseCandidate.id)
                .limit(max_records)
            ).all()
        )
        cand_ids = [c.id for c in cand_rows]

        # 2. Batched load of RootCauseEvidence + IntelligenceEvidence with strict scope & provenance validation
        ev_links_by_cand: Dict[str, List[Tuple[RootCauseEvidence, IntelligenceEvidence]]] = defaultdict(list)
        finding_ids_by_cand: Dict[str, Set[str]] = defaultdict(set)
        rejected_cross_scope = 0

        if cand_ids:
            joined_ev = list(
                self.db.execute(
                    select(RootCauseEvidence, IntelligenceEvidence)
                    .join(
                        IntelligenceEvidence,
                        IntelligenceEvidence.id == RootCauseEvidence.evidence_id,
                    )
                    .where(RootCauseEvidence.root_cause_candidate_id.in_(cand_ids))
                ).all()
            )
            for rca_ev, ev in joined_ev:
                # Reject cross-repository or cross-snapshot evidence leakage explicitly
                if (
                    rca_ev.repository_id != repository_id
                    or rca_ev.snapshot_id != snapshot_id
                    or ev.repository_id != repository_id
                    or ev.snapshot_id != snapshot_id
                ):
                    rejected_cross_scope += 1
                    continue
                ev_links_by_cand[rca_ev.root_cause_candidate_id].append((rca_ev, ev))
                if (
                    rca_ev.evidence_role != RootCauseEvidenceRole.CONTRADICTING.value
                    and ev.source_engine in ("static_analysis", "dependency_analysis")
                    and ev.source_record_id
                ):
                    finding_ids_by_cand[rca_ev.root_cause_candidate_id].add(ev.source_record_id)

        # 3. Batched load of active ImpactAnalyses & ImpactNodes (strict repo + snapshot scope)
        impact_by_cand: Dict[str, ImpactAnalysis] = {}
        nodes_by_impact: Dict[str, List[ImpactNode]] = defaultdict(list)
        if cand_ids:
            imp_rows = list(
                self.db.scalars(
                    select(ImpactAnalysis).where(
                        ImpactAnalysis.repository_id == repository_id,
                        ImpactAnalysis.snapshot_id == snapshot_id,
                        ImpactAnalysis.status == ImpactStatus.ACTIVE.value,
                        ImpactAnalysis.root_cause_candidate_id.in_(cand_ids),
                    )
                ).all()
            )
            imp_ids = []
            for imp in imp_rows:
                impact_by_cand[imp.root_cause_candidate_id] = imp
                imp_ids.append(imp.id)

            if imp_ids:
                for n in self.db.scalars(
                    select(ImpactNode).where(
                        ImpactNode.impact_analysis_id.in_(imp_ids),
                        ImpactNode.repository_id == repository_id,
                        ImpactNode.snapshot_id == snapshot_id,
                        ImpactNode.status == ImpactStatus.ACTIVE.value,
                    )
                ).all():
                    nodes_by_impact[n.impact_analysis_id].append(n)

        # 4. Batched load of active RiskAssessments (strict repo + snapshot scope)
        risk_by_cand: Dict[str, RiskAssessment] = {}
        if cand_ids:
            for r in self.db.scalars(
                select(RiskAssessment).where(
                    RiskAssessment.repository_id == repository_id,
                    RiskAssessment.snapshot_id == snapshot_id,
                    RiskAssessment.status == RiskStatus.ACTIVE.value,
                    RiskAssessment.root_cause_candidate_id.in_(cand_ids),
                )
            ).all():
                risk_by_cand[r.root_cause_candidate_id] = r

        # 5. Read-only load of Phase 7 RemediationProposals scoped to this exact repository & snapshot
        all_finding_ids = sorted(
            {fid for fids in finding_ids_by_cand.values() for fid in fids}
        )
        proposals_by_finding: Dict[str, List[RemediationProposal]] = defaultdict(list)
        if all_finding_ids:
            for prop in self.db.scalars(
                select(RemediationProposal).where(
                    RemediationProposal.repository_id == repository_id,
                    RemediationProposal.snapshot_id == snapshot_id,
                    RemediationProposal.finding_id.in_(all_finding_ids),
                )
            ).all():
                if prop.finding_id:
                    proposals_by_finding[prop.finding_id].append(prop)

        # 6. Evaluate each candidate through pure DecisionPolicy
        drafts: List[EngineeringDecisionDraft] = []
        counts_by_outcome: Dict[str, int] = defaultdict(int)

        for cand in cand_rows:
            ev_pairs = ev_links_by_cand.get(cand.id, [])
            supp_ids: List[str] = []
            contra_ids: List[str] = []
            prov_verified = 0
            prov_total = len(ev_pairs)

            for rca_ev, ev in ev_pairs:
                is_verif = self._is_provenance_verified(ev)
                if is_verif:
                    prov_verified += 1
                if rca_ev.evidence_role == RootCauseEvidenceRole.CONTRADICTING.value:
                    contra_ids.append(ev.id)
                elif is_verif:
                    supp_ids.append(ev.id)

            risk = risk_by_cand.get(cand.id)
            unknown_factors: List[str] = []
            missing_info: List[str] = list(cand.missing_evidence_json or [])
            if risk is not None:
                for m in (risk.missing_information_json or []):
                    if m not in missing_info:
                        missing_info.append(m)
                for f in (risk.contributing_factors_json or []):
                    if isinstance(f, dict) and not f.get("is_known", True):
                        fid = str(f.get("factor_id") or "")
                        if fid:
                            unknown_factors.append(fid)

            imp = impact_by_cand.get(cand.id)
            if imp is not None:
                imp_nodes = nodes_by_impact.get(imp.id, [])
                verif_direct = sum(
                    1
                    for n in imp_nodes
                    if n.impact_classification == "direct" and n.is_verified_reach
                )
                verif_indirect = sum(
                    1
                    for n in imp_nodes
                    if n.impact_classification == "indirect" and n.is_verified_reach
                )
                inferred_reach = sum(
                    1
                    for n in imp_nodes
                    if not n.is_verified_reach and n.impact_classification != "contextual"
                )
                br = imp.blast_radius_summary_json or {}
                impact_snap = DecisionImpactSnapshot(
                    impact_analysis_id=imp.id,
                    primary_classification=imp.primary_classification,
                    verified_direct_components=verif_direct or int(br.get("verified_direct_components") or 0),
                    verified_indirect_components=verif_indirect,
                    inferred_or_unverified_reach=inferred_reach or int(br.get("unverified_potential_reach") or 0),
                    contextual_associations=int(imp.contextual_entity_count or 0),
                    affected_modules_count=int(imp.affected_modules_count or 0),
                    affected_dependencies_count=int(imp.affected_dependencies_count or 0),
                    max_propagation_depth=int(imp.max_propagation_depth or 0),
                    path_reliability_score=float(imp.path_reliability_score or 0.0),
                    has_impact_assessment=True,
                )
            else:
                impact_snap = DecisionImpactSnapshot(has_impact_assessment=False)

            rem_ctx = self._build_remediation_context(
                finding_ids_by_cand.get(cand.id, set()),
                proposals_by_finding,
            )

            alts = list(cand.alternative_hypotheses_json or [])
            has_plausible_alt = any(
                isinstance(a, dict)
                and str(a.get("relative_support") or "").lower() in ("stronger", "plausible")
                for a in alts
            )

            eval_input = DecisionEvaluationInput(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id or cand.intelligence_run_id,
                root_cause_candidate_id=cand.id,
                candidate_type=cand.candidate_type,
                candidate_title=cand.title,
                candidate_status=cand.status,
                verification_status=cand.verification_status,
                rca_confidence_score=float(cand.confidence_score),
                evidence_chain_steps=len(cand.evidence_chain_json or []),
                competing_hypotheses_count=len(alts),
                has_strong_or_plausible_alternative=has_plausible_alt,
                supporting_evidence_ids=supp_ids,
                contradicting_evidence_ids=contra_ids,
                missing_information=missing_info,
                provenance_verified_count=prov_verified,
                provenance_total_count=prov_total,
                risk_assessment_id=risk.id if risk else None,
                risk_tier=risk.risk_tier if risk else None,
                risk_magnitude_score=risk.risk_magnitude_score if risk else None,
                risk_confidence_score=risk.risk_confidence_score if risk else None,
                source_max_severity=risk.source_max_severity if risk else None,
                unknown_risk_factors=unknown_factors,
                priority_rank=risk.priority_rank if risk else 0,
                impact=impact_snap,
                remediation_context=rem_ctx,
            )

            draft = DecisionPolicy.evaluate(
                eval_input,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )
            drafts.append(draft)
            counts_by_outcome[draft.decision_outcome.value] += 1

        evaluated_at = datetime.now(timezone.utc)
        reconciled_obsolete = 0
        if persist:
            reconciled_obsolete = self._persist_and_reconcile(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                policy_id=policy_id,
                policy_version=policy_version,
                drafts=drafts,
                evaluated_at=evaluated_at,
            )

        result = DecisionExecutionResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            policy_id=policy_id,
            policy_version=policy_version,
            persisted=persist,
            root_causes_considered=len(cand_rows),
            active_decisions_count=len(drafts),
            reconciled_obsolete_count=reconciled_obsolete,
            rejected_cross_scope_count=rejected_cross_scope,
            counts_by_outcome=dict(counts_by_outcome),
            evaluated_at=evaluated_at,
        )
        logger.info(
            "Evaluated EngineeringDecisions snapshot [%s] repo=%s policy=%s@%s active=%d obsolete=%d cross_scope_rejected=%d",
            snapshot_id,
            repository_id,
            policy_id,
            policy_version,
            len(drafts),
            reconciled_obsolete,
            rejected_cross_scope,
        )
        return result, drafts

    def evaluate_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        policy_id: str = DEFAULT_DECISION_POLICY_ID,
        policy_version: str = DEFAULT_DECISION_POLICY_VERSION,
        actor: Optional[DecisionActorContext] = None,
        persist: bool = True,
    ) -> Tuple[DecisionExecutionResult, List[EngineeringDecisionDraft]]:
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                "Intelligence run does not have an associated snapshot for decision evaluation."
            )
        return self.evaluate_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            policy_id=policy_id,
            policy_version=policy_version,
            actor=actor,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only Queries (Strict Repository & Snapshot Ownership)
    # ------------------------------------------------------------------

    def list_decisions(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        decision_outcome: Optional[str] = None,
        policy_version: Optional[str] = None,
        root_cause_candidate_id: Optional[str] = None,
        status: Optional[str] = DecisionStatus.ACTIVE.value,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        conditions = [
            EngineeringDecision.repository_id == repository_id,
            EngineeringDecision.snapshot_id == snapshot_id,
        ]
        if status:
            conditions.append(EngineeringDecision.status == status)
        if decision_outcome:
            conditions.append(EngineeringDecision.decision_outcome == decision_outcome)
        if policy_version:
            conditions.append(EngineeringDecision.policy_version == policy_version)
        if root_cause_candidate_id:
            conditions.append(
                EngineeringDecision.root_cause_candidate_id == root_cause_candidate_id
            )

        safe_page = max(1, page)
        safe_page_size = max(1, min(page_size, DECISION_BATCH_SIZE))
        total = int(
            self.db.scalar(select(func.count(EngineeringDecision.id)).where(*conditions)) or 0
        )
        if total == 0:
            return [], 0
        offset = (safe_page - 1) * safe_page_size
        rows = list(
            self.db.scalars(
                select(EngineeringDecision)
                .where(*conditions)
                .order_by(
                    EngineeringDecision.priority_rank.asc(),
                    desc(EngineeringDecision.confidence_score),
                    EngineeringDecision.root_cause_candidate_id.asc(),
                )
                .offset(offset)
                .limit(safe_page_size)
            ).all()
        )
        return [self._serialize_row(r) for r in rows], total

    def get_decision(
        self,
        repository_id: str,
        snapshot_id: str,
        decision_id: str,
    ) -> Dict[str, Any]:
        row = self.db.scalar(
            select(EngineeringDecision).where(
                EngineeringDecision.id == decision_id,
                EngineeringDecision.repository_id == repository_id,
                EngineeringDecision.snapshot_id == snapshot_id,
            )
        )
        if row is None:
            raise NotFoundError("EngineeringDecision", decision_id)
        return self._serialize_row(row)

    # ------------------------------------------------------------------
    # Internal Helpers, Persistence & Policy-Scoped Reconciliation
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

    @staticmethod
    def _build_remediation_context(
        finding_ids: Sequence[str] | Set[str],
        proposals_by_finding: Dict[str, List[RemediationProposal]],
    ) -> ExistingRemediationContext:
        seen_props: Dict[str, RemediationProposal] = {}
        for fid in finding_ids:
            for prop in proposals_by_finding.get(fid, []):
                seen_props[prop.id] = prop

        if not seen_props:
            return ExistingRemediationContext()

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

        summary = (
            f"Found {len(seen_props)} Phase 7 RemediationProposal(s) on snapshot "
            f"(applied={applied}, approved={approved}, validated={validated}, "
            f"validation_failed={failed}, stale={stale}, rejected={rejected}). "
            "Presence of a proposal does not bypass human validation/approval gates."
        )
        return ExistingRemediationContext(
            proposals_found=len(seen_props),
            applied_count=applied,
            approved_count=approved,
            validated_count=validated,
            validation_failed_count=failed,
            stale_count=stale,
            rejected_count=rejected,
            proposal_ids=sorted(seen_props.keys()),
            summary=summary,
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
        drafts: List[EngineeringDecisionDraft],
        evaluated_at: datetime,
    ) -> int:
        rows: List[Dict[str, Any]] = []
        active_keys: Set[str] = set()

        for d in drafts:
            active_keys.add(d.decision_key)
            dec_id = derive_decision_id(
                repository_id=d.repository_id,
                snapshot_id=d.snapshot_id,
                decision_key=d.decision_key,
            )
            rows.append(
                {
                    "id": dec_id,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "root_cause_candidate_id": d.root_cause_candidate_id,
                    "impact_analysis_id": d.impact_analysis_id,
                    "risk_assessment_id": d.risk_assessment_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "decision_key": d.decision_key,
                    "decision_outcome": d.decision_outcome.value,
                    "status": d.status.value,
                    "title": d.title,
                    "explanation": d.explanation,
                    "decision_reasons_json": [r.model_dump(mode="json") for r in d.decision_reasons],
                    "supporting_evidence_ids_json": d.supporting_evidence_ids,
                    "contradicting_evidence_ids_json": d.contradicting_evidence_ids,
                    "missing_information_json": d.missing_information,
                    "uncertainty_factors_json": d.uncertainty_factors,
                    "change_triggers_json": d.change_triggers,
                    "decision_factors_json": d.decision_factors,
                    "existing_remediation_context_json": d.existing_remediation_context.model_dump(mode="json"),
                    "confidence_score": d.confidence_score,
                    "confidence_tier": d.confidence_tier.value,
                    "policy_id": d.policy_id,
                    "policy_version": d.policy_version,
                    "actor_id": d.actor_id,
                    "actor_type": d.actor_type,
                    "priority_rank": d.priority_rank,
                    "metadata_json": d.metadata,
                    "last_evaluated_at": evaluated_at,
                    "created_at": evaluated_at,
                    "updated_at": evaluated_at,
                }
            )

        try:
            if self._is_postgresql():
                self._upsert_postgresql(rows=rows)
            else:
                self._upsert_generic(rows=rows)

            # Reconcile ONLY within the exact (policy_id, policy_version) so older historical policy runs remain untouched
            obsolete_ids = list(
                self.db.scalars(
                    select(EngineeringDecision.id).where(
                        EngineeringDecision.repository_id == repository_id,
                        EngineeringDecision.snapshot_id == snapshot_id,
                        EngineeringDecision.policy_id == policy_id,
                        EngineeringDecision.policy_version == policy_version,
                        EngineeringDecision.status != DecisionStatus.OBSOLETE.value,
                        EngineeringDecision.decision_key.notin_(active_keys) if active_keys else True,
                    )
                ).all()
            )
            if obsolete_ids:
                for start in range(0, len(obsolete_ids), DECISION_BATCH_SIZE):
                    batch = obsolete_ids[start : start + DECISION_BATCH_SIZE]
                    self.db.execute(
                        update(EngineeringDecision)
                        .where(EngineeringDecision.id.in_(batch))
                        .values(
                            status=DecisionStatus.OBSOLETE.value,
                            last_evaluated_at=evaluated_at,
                            updated_at=evaluated_at,
                        )
                    )

            self.db.commit()
            return len(obsolete_ids)
        except Exception:
            self.db.rollback()
            raise

    def _upsert_postgresql(self, *, rows: List[Dict[str, Any]]) -> None:
        for start in range(0, len(rows), DECISION_BATCH_SIZE):
            chunk = rows[start : start + DECISION_BATCH_SIZE]
            stmt = postgresql.insert(EngineeringDecision).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_eng_decision_identity",
                set_={
                    "impact_analysis_id": stmt.excluded.impact_analysis_id,
                    "risk_assessment_id": stmt.excluded.risk_assessment_id,
                    "intelligence_run_id": stmt.excluded.intelligence_run_id,
                    "decision_outcome": stmt.excluded.decision_outcome,
                    "status": stmt.excluded.status,
                    "title": stmt.excluded.title,
                    "explanation": stmt.excluded.explanation,
                    "decision_reasons_json": stmt.excluded.decision_reasons_json,
                    "supporting_evidence_ids_json": stmt.excluded.supporting_evidence_ids_json,
                    "contradicting_evidence_ids_json": stmt.excluded.contradicting_evidence_ids_json,
                    "missing_information_json": stmt.excluded.missing_information_json,
                    "uncertainty_factors_json": stmt.excluded.uncertainty_factors_json,
                    "change_triggers_json": stmt.excluded.change_triggers_json,
                    "decision_factors_json": stmt.excluded.decision_factors_json,
                    "existing_remediation_context_json": stmt.excluded.existing_remediation_context_json,
                    "confidence_score": stmt.excluded.confidence_score,
                    "confidence_tier": stmt.excluded.confidence_tier,
                    "actor_id": stmt.excluded.actor_id,
                    "actor_type": stmt.excluded.actor_type,
                    "priority_rank": stmt.excluded.priority_rank,
                    "metadata_json": stmt.excluded.metadata_json,
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(self, *, rows: List[Dict[str, Any]]) -> None:
        d_ids = [r["id"] for r in rows]
        existing_map: Dict[str, EngineeringDecision] = {}
        for start in range(0, len(d_ids), DECISION_BATCH_SIZE):
            for row in self.db.scalars(
                select(EngineeringDecision).where(
                    EngineeringDecision.id.in_(d_ids[start : start + DECISION_BATCH_SIZE])
                )
            ).all():
                existing_map[row.id] = row

        for r in rows:
            existing = existing_map.get(r["id"])
            if existing is None:
                self.db.add(EngineeringDecision(**r))
            else:
                for k in (
                    "impact_analysis_id",
                    "risk_assessment_id",
                    "intelligence_run_id",
                    "decision_outcome",
                    "status",
                    "title",
                    "explanation",
                    "decision_reasons_json",
                    "supporting_evidence_ids_json",
                    "contradicting_evidence_ids_json",
                    "missing_information_json",
                    "uncertainty_factors_json",
                    "change_triggers_json",
                    "decision_factors_json",
                    "existing_remediation_context_json",
                    "confidence_score",
                    "confidence_tier",
                    "actor_id",
                    "actor_type",
                    "priority_rank",
                    "metadata_json",
                    "last_evaluated_at",
                    "updated_at",
                ):
                    setattr(existing, k, r[k])

    @staticmethod
    def _serialize_row(r: EngineeringDecision) -> Dict[str, Any]:
        return {
            "id": r.id,
            "repository_id": r.repository_id,
            "snapshot_id": r.snapshot_id,
            "root_cause_candidate_id": r.root_cause_candidate_id,
            "impact_analysis_id": r.impact_analysis_id,
            "risk_assessment_id": r.risk_assessment_id,
            "intelligence_run_id": r.intelligence_run_id,
            "decision_key": r.decision_key,
            "decision_outcome": r.decision_outcome,
            "status": r.status,
            "title": r.title,
            "explanation": r.explanation,
            "decision_reasons": list(r.decision_reasons_json or []),
            "supporting_evidence_ids": list(r.supporting_evidence_ids_json or []),
            "contradicting_evidence_ids": list(r.contradicting_evidence_ids_json or []),
            "missing_information": list(r.missing_information_json or []),
            "uncertainty_factors": list(r.uncertainty_factors_json or []),
            "change_triggers": list(r.change_triggers_json or []),
            "decision_factors": dict(r.decision_factors_json or {}),
            "existing_remediation_context": dict(r.existing_remediation_context_json or {}),
            "confidence_score": r.confidence_score,
            "confidence_tier": r.confidence_tier,
            "policy_id": r.policy_id,
            "policy_version": r.policy_version,
            "actor_id": r.actor_id,
            "actor_type": r.actor_type,
            "priority_rank": r.priority_rank,
            "metadata": dict(r.metadata_json or {}),
            "last_evaluated_at": r.last_evaluated_at,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
