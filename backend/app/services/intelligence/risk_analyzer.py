"""Risk Assessment & Deterministic Prioritization Engine (Phase 5.4)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import desc, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import ArchitectureRun, Repository, RepositorySnapshot
from backend.app.models.impact_risk import ImpactAnalysis, RiskAssessment
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import IntelligenceEvidence
from backend.app.models.root_cause import RootCauseCandidate, RootCauseEvidence
from backend.app.services.intelligence.impact_contracts import ImpactStatus
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    RootCauseStatus,
)
from backend.app.services.intelligence.risk_contracts import (
    RISK_METHODOLOGY_VERSION,
    RiskAssessmentDraft,
    RiskExecutionResult,
    RiskStatus,
)
from backend.app.services.intelligence.risk_identity import derive_risk_id
from backend.app.services.intelligence.risk_policy import (
    RiskEvidenceInput,
    RiskScoringPolicy,
)

RISK_BATCH_SIZE = 200
MAX_RISK_RECORDS = 5000


class RiskAssessmentService:
    """Deterministic, snapshot-isolated Risk Prioritization engine consuming Phases 5.1-5.4."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def assess_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        intelligence_run_id: Optional[str] = None,
        persist: bool = True,
        max_records: int = MAX_RISK_RECORDS,
    ) -> Tuple[RiskExecutionResult, List[RiskAssessmentDraft]]:
        """Evaluate and deterministically prioritize engineering risks for a snapshot."""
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

        # 1. Load RootCauseCandidates (active + non-obsolete; rejected candidates with contradiction stay tracked or excluded cleanly)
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
        # Skip manually rejected non-contradicted candidates; still prioritize contradicted/active candidates explicitly
        assessable_cands = [
            c
            for c in cand_rows
            if not (
                c.status == RootCauseStatus.REJECTED.value
                and c.verification_status != "contradicted"
            )
        ]

        # 2. Load active ImpactAnalyses keyed by root_cause_candidate_id (missing impact is handled gracefully)
        impact_rows = list(
            self.db.scalars(
                select(ImpactAnalysis)
                .where(
                    ImpactAnalysis.repository_id == repository_id,
                    ImpactAnalysis.snapshot_id == snapshot_id,
                    ImpactAnalysis.status == ImpactStatus.ACTIVE.value,
                )
            ).all()
        )
        impact_by_cand: Dict[str, Dict[str, Any]] = {
            imp.root_cause_candidate_id: {
                "id": imp.id,
                "primary_classification": imp.primary_classification,
                "direct_entity_count": imp.direct_entity_count,
                "indirect_entity_count": imp.indirect_entity_count,
                "contextual_entity_count": imp.contextual_entity_count,
                "unknown_entity_count": imp.unknown_entity_count,
                "path_reliability_score": imp.path_reliability_score,
            }
            for imp in impact_rows
        }

        # 3. Batched load of RootCauseEvidence joined with IntelligenceEvidence
        cand_ids = [c.id for c in assessable_cands]
        ev_inputs_by_cand: Dict[str, List[RiskEvidenceInput]] = defaultdict(list)
        if cand_ids:
            joined = list(
                self.db.execute(
                    select(RootCauseEvidence, IntelligenceEvidence)
                    .join(IntelligenceEvidence, IntelligenceEvidence.id == RootCauseEvidence.evidence_id)
                    .where(
                        RootCauseEvidence.root_cause_candidate_id.in_(cand_ids),
                        RootCauseEvidence.repository_id == repository_id,
                        RootCauseEvidence.snapshot_id == snapshot_id,
                    )
                ).all()
            )
            for rca_ev, ev in joined:
                loc = ev.location_json or {}
                ev_inputs_by_cand[rca_ev.root_cause_candidate_id].append(
                    RiskEvidenceInput(
                        evidence_id=ev.id,
                        evidence_role=rca_ev.evidence_role,
                        source_engine=ev.source_engine,
                        source_record_type=ev.source_record_type,
                        evidence_category=ev.evidence_category,
                        severity=ev.severity or ev.original_severity,
                        metadata=dict(ev.metadata_json or {}),
                        file_path=loc.get("file_path") if isinstance(loc, dict) else None,
                        start_line=loc.get("start_line") if isinstance(loc, dict) else None,
                        is_independent=bool(rca_ev.is_independent),
                    )
                )

        # 4. Check ArchitectureRun external_edges presence for reachability attribution
        arch_run = self.db.scalar(
            select(ArchitectureRun)
            .where(
                ArchitectureRun.repository_id == repository_id,
                ArchitectureRun.snapshot_id == snapshot_id,
                ArchitectureRun.status == "completed",
            )
            .order_by(desc(ArchitectureRun.started_at))
            .limit(1)
        )
        graph = ((arch_run.summary_json or {}).get("graph") or {}) if arch_run else {}
        ext_edges = list(graph.get("external_edges") or [])
        ext_pkgs = {
            str(e.get("target_path") or e.get("specifier") or "").lower().split(".")[0]
            for e in ext_edges
            if isinstance(e, dict)
        }

        drafts: List[RiskAssessmentDraft] = []
        for cand in assessable_cands:
            has_ext_edge = bool(ext_pkgs) and (
                cand.candidate_type == RootCauseCandidateType.DEPENDENCY_ORIGIN.value
                and any(
                    "import edge" in (s.get("statement") or "").lower()
                    for s in (cand.evidence_chain_json or [])
                    if isinstance(s, dict)
                )
            )
            draft = RiskScoringPolicy.assess_candidate(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id or cand.intelligence_run_id,
                candidate_id=cand.id,
                candidate_type=cand.candidate_type,
                candidate_title=cand.title,
                verification_status=cand.verification_status,
                rca_confidence_score=float(cand.confidence_score),
                missing_evidence=list(cand.missing_evidence_json or []),
                alternative_hypotheses=list(cand.alternative_hypotheses_json or []),
                evidence_inputs=ev_inputs_by_cand.get(cand.id, []),
                impact_summary=impact_by_cand.get(cand.id),
                has_verified_import_edge=has_ext_edge,
            )
            drafts.append(draft)

        # Deterministic ranking & 1-indexed priority_rank assignment
        drafts.sort(
            key=lambda d: (
                -d.priority_score,
                -(d.risk_magnitude_score if d.risk_magnitude_score is not None else 0.0),
                -d.risk_confidence_score,
                d.root_cause_candidate_id,
            )
        )
        ranked_drafts = [
            d.model_copy(update={"priority_rank": idx + 1})
            for idx, d in enumerate(drafts)
        ]

        evaluated_at = datetime.now(timezone.utc)
        reconciled_obsolete = 0
        if persist:
            reconciled_obsolete = self._persist_and_reconcile(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                drafts=ranked_drafts,
                evaluated_at=evaluated_at,
            )

        result = RiskExecutionResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            persisted=persist,
            root_causes_considered=len(cand_rows),
            active_assessments_count=len(ranked_drafts),
            reconciled_obsolete_count=reconciled_obsolete,
            methodology_version=RISK_METHODOLOGY_VERSION,
            evaluated_at=evaluated_at,
        )
        logger.info(
            "Assessed Risk snapshot [%s] repo=%s assessments=%d obsolete=%d",
            snapshot_id,
            repository_id,
            len(ranked_drafts),
            reconciled_obsolete,
        )
        return result, ranked_drafts

    def assess_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        persist: bool = True,
    ) -> Tuple[RiskExecutionResult, List[RiskAssessmentDraft]]:
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                "Intelligence run does not have an associated snapshot for risk assessment."
            )
        return self.assess_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only Queries (Strict Ownership + Prioritized Ordering)
    # ------------------------------------------------------------------

    def list_risks(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        risk_tier: Optional[str] = None,
        verification_status: Optional[str] = None,
        candidate_type: Optional[str] = None,
        min_confidence: Optional[float] = None,
        status: Optional[str] = RiskStatus.ACTIVE.value,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        conditions = [
            RiskAssessment.repository_id == repository_id,
            RiskAssessment.snapshot_id == snapshot_id,
        ]
        if status:
            conditions.append(RiskAssessment.status == status)
        if risk_tier:
            conditions.append(RiskAssessment.risk_tier == risk_tier)
        if verification_status:
            conditions.append(RiskAssessment.verification_status == verification_status)
        if candidate_type:
            conditions.append(RiskAssessment.candidate_type == candidate_type)
        if min_confidence is not None:
            conditions.append(RiskAssessment.risk_confidence_score >= min_confidence)

        safe_page = max(1, page)
        safe_page_size = max(1, min(page_size, RISK_BATCH_SIZE))
        total = int(
            self.db.scalar(select(func.count(RiskAssessment.id)).where(*conditions)) or 0
        )
        if total == 0:
            return [], 0
        offset = (safe_page - 1) * safe_page_size
        rows = list(
            self.db.scalars(
                select(RiskAssessment)
                .where(*conditions)
                .order_by(
                    desc(RiskAssessment.priority_score),
                    desc(RiskAssessment.risk_confidence_score),
                    RiskAssessment.root_cause_candidate_id.asc(),
                )
                .offset(offset)
                .limit(safe_page_size)
            ).all()
        )
        if not rows:
            return [], total
        return self._hydrate_risks(rows), total

    def get_risk(
        self,
        repository_id: str,
        snapshot_id: str,
        risk_id: str,
    ) -> Dict[str, Any]:
        row = self.db.scalar(
            select(RiskAssessment).where(
                RiskAssessment.id == risk_id,
                RiskAssessment.repository_id == repository_id,
                RiskAssessment.snapshot_id == snapshot_id,
            )
        )
        if row is None:
            raise NotFoundError("RiskAssessment", risk_id)
        return self._hydrate_risks([row])[0]

    def get_risk_summary(self, repository_id: str, snapshot_id: str) -> Dict[str, Any]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        rows = self.db.execute(
            select(
                RiskAssessment.status,
                RiskAssessment.risk_tier,
                RiskAssessment.verification_status,
                RiskAssessment.confidence_tier,
            ).where(
                RiskAssessment.repository_id == repository_id,
                RiskAssessment.snapshot_id == snapshot_id,
            )
        ).all()
        active = 0
        obsolete = 0
        by_tier: Dict[str, int] = defaultdict(int)
        by_verif: Dict[str, int] = defaultdict(int)
        by_conf: Dict[str, int] = defaultdict(int)
        for status_val, r_tier, verif_val, c_tier in rows:
            if status_val == RiskStatus.OBSOLETE.value:
                obsolete += 1
            else:
                active += 1
                by_tier[r_tier] += 1
                by_verif[verif_val] += 1
                by_conf[c_tier] += 1

        return {
            "repository_id": repository_id,
            "snapshot_id": snapshot_id,
            "active_assessments": active,
            "obsolete_assessments": obsolete,
            "by_risk_tier": dict(by_tier),
            "by_verification_status": dict(by_verif),
            "by_confidence_tier": dict(by_conf),
        }

    # ------------------------------------------------------------------
    # Internal Persistence, Reconciliation & Hydration
    # ------------------------------------------------------------------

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
        drafts: List[RiskAssessmentDraft],
        evaluated_at: datetime,
    ) -> int:
        rows: List[Dict[str, Any]] = []
        active_keys: Set[str] = set()

        for d in drafts:
            active_keys.add(d.risk_key)
            rid = derive_risk_id(
                repository_id=d.repository_id,
                snapshot_id=d.snapshot_id,
                risk_key=d.risk_key,
            )
            rows.append(
                {
                    "id": rid,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "root_cause_candidate_id": d.root_cause_candidate_id,
                    "impact_analysis_id": d.impact_analysis_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "risk_key": d.risk_key,
                    "title": d.title,
                    "status": d.status.value,
                    "risk_tier": d.risk_tier.value,
                    "risk_magnitude_score": d.risk_magnitude_score,
                    "risk_confidence_score": d.risk_confidence_score,
                    "confidence_tier": d.confidence_tier.value,
                    "priority_rank": d.priority_rank,
                    "priority_score": d.priority_score,
                    "candidate_type": d.candidate_type,
                    "verification_status": d.verification_status,
                    "source_max_severity": d.source_max_severity,
                    "competing_hypotheses_count": d.competing_hypotheses_count,
                    "contributing_factors_json": [f.model_dump(mode="json") for f in d.contributing_factors],
                    "supporting_evidence_ids_json": d.supporting_evidence_ids,
                    "contradicting_evidence_ids_json": d.contradicting_evidence_ids,
                    "missing_information_json": d.missing_information,
                    "explanation": d.explanation,
                    "limitations": d.limitations,
                    "methodology_version": d.methodology_version,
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

            obsolete_ids = list(
                self.db.scalars(
                    select(RiskAssessment.id).where(
                        RiskAssessment.repository_id == repository_id,
                        RiskAssessment.snapshot_id == snapshot_id,
                        RiskAssessment.status != RiskStatus.OBSOLETE.value,
                        RiskAssessment.risk_key.notin_(active_keys) if active_keys else True,
                    )
                ).all()
            )
            if obsolete_ids:
                for start in range(0, len(obsolete_ids), RISK_BATCH_SIZE):
                    batch = obsolete_ids[start : start + RISK_BATCH_SIZE]
                    self.db.execute(
                        update(RiskAssessment)
                        .where(RiskAssessment.id.in_(batch))
                        .values(
                            status=RiskStatus.OBSOLETE.value,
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
        for start in range(0, len(rows), RISK_BATCH_SIZE):
            chunk = rows[start : start + RISK_BATCH_SIZE]
            stmt = postgresql.insert(RiskAssessment).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_risk_assessment_identity",
                set_={
                    "impact_analysis_id": stmt.excluded.impact_analysis_id,
                    "intelligence_run_id": stmt.excluded.intelligence_run_id,
                    "title": stmt.excluded.title,
                    "status": stmt.excluded.status,
                    "risk_tier": stmt.excluded.risk_tier,
                    "risk_magnitude_score": stmt.excluded.risk_magnitude_score,
                    "risk_confidence_score": stmt.excluded.risk_confidence_score,
                    "confidence_tier": stmt.excluded.confidence_tier,
                    "priority_rank": stmt.excluded.priority_rank,
                    "priority_score": stmt.excluded.priority_score,
                    "candidate_type": stmt.excluded.candidate_type,
                    "verification_status": stmt.excluded.verification_status,
                    "source_max_severity": stmt.excluded.source_max_severity,
                    "competing_hypotheses_count": stmt.excluded.competing_hypotheses_count,
                    "contributing_factors_json": stmt.excluded.contributing_factors_json,
                    "supporting_evidence_ids_json": stmt.excluded.supporting_evidence_ids_json,
                    "contradicting_evidence_ids_json": stmt.excluded.contradicting_evidence_ids_json,
                    "missing_information_json": stmt.excluded.missing_information_json,
                    "explanation": stmt.excluded.explanation,
                    "limitations": stmt.excluded.limitations,
                    "metadata_json": stmt.excluded.metadata_json,
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(self, *, rows: List[Dict[str, Any]]) -> None:
        r_ids = [r["id"] for r in rows]
        existing_map: Dict[str, RiskAssessment] = {}
        for start in range(0, len(r_ids), RISK_BATCH_SIZE):
            for row in self.db.scalars(
                select(RiskAssessment).where(
                    RiskAssessment.id.in_(r_ids[start : start + RISK_BATCH_SIZE])
                )
            ).all():
                existing_map[row.id] = row

        for r in rows:
            existing = existing_map.get(r["id"])
            if existing is None:
                self.db.add(RiskAssessment(**r))
            else:
                for k in (
                    "impact_analysis_id",
                    "intelligence_run_id",
                    "title",
                    "status",
                    "risk_tier",
                    "risk_magnitude_score",
                    "risk_confidence_score",
                    "confidence_tier",
                    "priority_rank",
                    "priority_score",
                    "candidate_type",
                    "verification_status",
                    "source_max_severity",
                    "competing_hypotheses_count",
                    "contributing_factors_json",
                    "supporting_evidence_ids_json",
                    "contradicting_evidence_ids_json",
                    "missing_information_json",
                    "explanation",
                    "limitations",
                    "metadata_json",
                    "last_evaluated_at",
                    "updated_at",
                ):
                    setattr(existing, k, r[k])

    def _hydrate_risks(self, rows: List[RiskAssessment]) -> List[Dict[str, Any]]:
        imp_ids = sorted({r.impact_analysis_id for r in rows if r.impact_analysis_id})
        impact_brief: Dict[str, Dict[str, Any]] = {}
        if imp_ids:
            for imp in self.db.scalars(
                select(ImpactAnalysis).where(ImpactAnalysis.id.in_(imp_ids))
            ).all():
                impact_brief[imp.id] = {
                    "id": imp.id,
                    "primary_classification": imp.primary_classification,
                    "direct_entity_count": imp.direct_entity_count,
                    "indirect_entity_count": imp.indirect_entity_count,
                    "contextual_entity_count": imp.contextual_entity_count,
                    "affected_modules_count": imp.affected_modules_count,
                    "affected_dependencies_count": imp.affected_dependencies_count,
                    "max_propagation_depth": imp.max_propagation_depth,
                }

        out: List[Dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r.id,
                    "repository_id": r.repository_id,
                    "snapshot_id": r.snapshot_id,
                    "root_cause_candidate_id": r.root_cause_candidate_id,
                    "impact_analysis_id": r.impact_analysis_id,
                    "intelligence_run_id": r.intelligence_run_id,
                    "risk_key": r.risk_key,
                    "title": r.title,
                    "status": r.status,
                    "risk_tier": r.risk_tier,
                    "risk_magnitude_score": r.risk_magnitude_score,
                    "risk_confidence_score": r.risk_confidence_score,
                    "confidence_tier": r.confidence_tier,
                    "priority_rank": r.priority_rank,
                    "priority_score": r.priority_score,
                    "candidate_type": r.candidate_type,
                    "verification_status": r.verification_status,
                    "source_max_severity": r.source_max_severity,
                    "competing_hypotheses_count": r.competing_hypotheses_count,
                    "contributing_factors": list(r.contributing_factors_json or []),
                    "supporting_evidence_ids": list(r.supporting_evidence_ids_json or []),
                    "contradicting_evidence_ids": list(r.contradicting_evidence_ids_json or []),
                    "missing_information": list(r.missing_information_json or []),
                    "impact_summary": impact_brief.get(r.impact_analysis_id)
                    if r.impact_analysis_id
                    else None,
                    "explanation": r.explanation,
                    "limitations": r.limitations,
                    "methodology_version": r.methodology_version,
                    "metadata": dict(r.metadata_json or {}),
                    "last_evaluated_at": r.last_evaluated_at,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                }
            )
        return out
