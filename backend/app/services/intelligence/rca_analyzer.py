"""Root Cause Analysis (RCA) Orchestration, Persistence & Reconciliation Engine (Phase 5.3)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import case, desc, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import ArchitectureRun, Repository, RepositorySnapshot
from backend.app.models.correlation import CorrelationGroup, CorrelationMembership
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import (
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceEvidenceEntity,
)
from backend.app.models.root_cause import RootCauseCandidate, RootCauseEvidence
from backend.app.services.intelligence.contracts import (
    EntityType,
    EvidenceCategory,
    EvidenceEntityLinkContract,
    EvidenceProvenanceContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    SourceLocationContract,
)
from backend.app.services.intelligence.correlation_contracts import (
    ConfidenceTier,
    CorrelationGroupDraft,
    CorrelationMembershipDraft,
    CorrelationMembershipRole,
    CorrelationStatus,
    CorrelationType,
)
from backend.app.services.intelligence.identity import normalize_repo_relative_path
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateDraft,
    RootCauseExecutionResult,
    RootCauseStatus,
)
from backend.app.services.intelligence.rca_identity import (
    derive_candidate_id,
    derive_rca_evidence_link_id,
)
from backend.app.services.intelligence.rca_rules import (
    DEFAULT_RCA_RULE_REGISTRY,
    RCAEvaluationContext,
    RootCauseRuleRegistry,
)
from backend.app.services.intelligence.validation import validate_normalized_evidence

RCA_BATCH_SIZE = 200
MAX_RCA_RECORDS = 5000


class RootCauseAnalyzer:
    """Deterministic, snapshot-isolated Root Cause Analysis Engine."""

    def __init__(
        self,
        db: Session,
        rule_registry: Optional[RootCauseRuleRegistry] = None,
    ) -> None:
        self.db = db
        self.rule_registry = rule_registry or DEFAULT_RCA_RULE_REGISTRY

    # ------------------------------------------------------------------
    # RCA Execution, Persistence & Reconciliation
    # ------------------------------------------------------------------

    def analyze_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        intelligence_run_id: Optional[str] = None,
        rule_ids: Optional[Sequence[str]] = None,
        persist: bool = True,
        max_records: int = MAX_RCA_RECORDS,
    ) -> Tuple[RootCauseExecutionResult, List[RootCauseCandidateDraft]]:
        """Investigate snapshot correlations & normalized evidence to produce RCA candidates."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)
        if not snapshot_id or not str(snapshot_id).strip():
            raise EntityValidationError("Explicit snapshot_id is required for RCA analysis.")

        snapshot = self.verify_snapshot_access(repository_id, snapshot_id)
        if intelligence_run_id:
            irun = self.db.scalar(
                select(RepositoryIntelligenceRun).where(
                    RepositoryIntelligenceRun.id == intelligence_run_id,
                    RepositoryIntelligenceRun.repository_id == repository_id,
                )
            )
            if irun is None:
                raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
            if irun.snapshot_id and irun.snapshot_id != snapshot.id:
                raise EntityValidationError(
                    "Intelligence run snapshot_id does not match target RCA snapshot_id."
                )

        ctx, ev_considered = self._build_evaluation_context(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            max_records=max_records,
        )

        evaluated_rules, drafts = self.rule_registry.evaluate_all(ctx, rule_ids=rule_ids)

        drafts_by_key: Dict[str, RootCauseCandidateDraft] = {}
        for d in drafts:
            drafts_by_key[d.candidate_key] = d
        ordered_drafts = [drafts_by_key[k] for k in sorted(drafts_by_key.keys())]

        now = datetime.now(timezone.utc)
        reconciled_obsolete = 0
        if persist:
            reconciled_obsolete = self._persist_and_reconcile(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                drafts=ordered_drafts,
                evaluated_at=now,
                reconcile_obsolete=(rule_ids is None),
            )
            logger.info(
                "Analyzed RCA snapshot [%s] repo=%s candidates=%d obsolete=%d rejected_ev=%d",
                snapshot_id,
                repository_id,
                len(ordered_drafts),
                reconciled_obsolete,
                ctx.rejected_evidence_count,
            )

        rejected_cands = sum(
            1 for d in ordered_drafts if d.status == RootCauseStatus.REJECTED
        )
        summary = RootCauseExecutionResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            persisted=persist,
            evaluated_rules=evaluated_rules,
            correlations_considered=len(ctx.correlations_by_id),
            evidence_considered=ev_considered,
            rejected_evidence_count=ctx.rejected_evidence_count,
            active_candidates_count=len(ordered_drafts),
            rejected_candidates_count=rejected_cands,
            reconciled_obsolete_count=reconciled_obsolete,
            evaluated_at=now,
        )
        return summary, ordered_drafts

    def analyze_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        persist: bool = True,
    ) -> Tuple[RootCauseExecutionResult, List[RootCauseCandidateDraft]]:
        """Run RCA investigation for a persisted RepositoryIntelligenceRun's snapshot."""
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                f"Intelligence run '{intelligence_run_id}' has no resolved snapshot_id yet."
            )
        return self.analyze_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only API Query Helpers (Ownership-Validated, N+1 Free)
    # ------------------------------------------------------------------

    def verify_snapshot_access(self, repository_id: str, snapshot_id: str) -> RepositorySnapshot:
        """Verify repository and snapshot ownership consistently."""
        snapshot = self.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        )
        if snapshot is None:
            raise NotFoundError("RepositorySnapshot", snapshot_id)
        return snapshot

    def list_candidates(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        status: Optional[str] = None,
        confidence_tier: Optional[str] = None,
        candidate_type: Optional[str] = None,
        correlation_group_id: Optional[str] = None,
        verification_status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """List persisted RootCauseCandidates scoped strictly to repository and snapshot."""
        self.verify_snapshot_access(repository_id, snapshot_id)

        filters = [
            RootCauseCandidate.repository_id == repository_id,
            RootCauseCandidate.snapshot_id == snapshot_id,
        ]
        if status and status.lower() != "all":
            filters.append(RootCauseCandidate.status == status.lower())
        elif status is None:
            filters.append(RootCauseCandidate.status != RootCauseStatus.OBSOLETE.value)

        if confidence_tier:
            filters.append(RootCauseCandidate.confidence_tier == confidence_tier.lower())
        if candidate_type:
            filters.append(RootCauseCandidate.candidate_type == candidate_type.lower())
        if verification_status:
            filters.append(RootCauseCandidate.verification_status == verification_status.lower())

        safe_page = max(1, page)
        safe_page_size = max(1, min(page_size, RCA_BATCH_SIZE))
        offset = (safe_page - 1) * safe_page_size
        order_clauses = (
            desc(RootCauseCandidate.confidence_score),
            RootCauseCandidate.candidate_key.asc(),
        )

        if not correlation_group_id:
            total = int(
                self.db.scalar(select(func.count(RootCauseCandidate.id)).where(*filters)) or 0
            )
            if total == 0:
                return [], 0
            page_rows = list(
                self.db.scalars(
                    select(RootCauseCandidate)
                    .where(*filters)
                    .order_by(*order_clauses)
                    .offset(offset)
                    .limit(safe_page_size)
                ).all()
            )
        else:
            rows_all = [
                r
                for r in self.db.scalars(
                    select(RootCauseCandidate)
                    .where(*filters)
                    .order_by(*order_clauses)
                ).all()
                if r.correlation_group_id == correlation_group_id
                or correlation_group_id in (r.correlation_group_ids_json or [])
            ]
            total = len(rows_all)
            page_rows = rows_all[offset : offset + safe_page_size]

        if not page_rows:
            return [], total

        return self._hydrate_candidates(page_rows), total

    def get_candidate(
        self,
        repository_id: str,
        snapshot_id: str,
        candidate_id: str,
    ) -> Dict[str, Any]:
        """Retrieve a single RootCauseCandidate strictly validated against repository & snapshot."""
        self.verify_snapshot_access(repository_id, snapshot_id)
        candidate = self.db.scalar(
            select(RootCauseCandidate).where(
                RootCauseCandidate.id == candidate_id,
                RootCauseCandidate.repository_id == repository_id,
                RootCauseCandidate.snapshot_id == snapshot_id,
            )
        )
        if candidate is None:
            raise NotFoundError("RootCauseCandidate", candidate_id)
        return self._hydrate_candidates([candidate])[0]

    def get_candidate_summary(self, repository_id: str, snapshot_id: str) -> Dict[str, Any]:
        """Return aggregate RCA candidate counts per status, verification state, and tier."""
        self.verify_snapshot_access(repository_id, snapshot_id)
        rows = self.db.execute(
            select(
                RootCauseCandidate.status,
                RootCauseCandidate.verification_status,
                RootCauseCandidate.confidence_tier,
                RootCauseCandidate.candidate_type,
            ).where(
                RootCauseCandidate.repository_id == repository_id,
                RootCauseCandidate.snapshot_id == snapshot_id,
            )
        ).all()
        by_status: Dict[str, int] = defaultdict(int)
        by_verif: Dict[str, int] = defaultdict(int)
        by_tier: Dict[str, int] = defaultdict(int)
        by_type: Dict[str, int] = defaultdict(int)
        active_total = 0

        for status_val, verif_val, tier_val, ctype_val in rows:
            by_status[status_val] += 1
            if status_val not in (
                RootCauseStatus.OBSOLETE.value,
                RootCauseStatus.REJECTED.value,
            ):
                active_total += 1
                by_verif[verif_val] += 1
                by_tier[tier_val] += 1
                by_type[ctype_val] += 1

        return {
            "repository_id": repository_id,
            "snapshot_id": snapshot_id,
            "active_candidates": active_total,
            "obsolete_candidates": by_status.get(RootCauseStatus.OBSOLETE.value, 0),
            "rejected_candidates": by_status.get(RootCauseStatus.REJECTED.value, 0),
            "candidates_by_type": dict(by_type),
            "candidates_by_confidence_tier": dict(by_tier),
            "candidates_by_verification_status": dict(by_verif),
        }

    # ------------------------------------------------------------------
    # Internal Batched Loading, Graph Edge Resolution, Persistence
    # ------------------------------------------------------------------

    def _build_evaluation_context(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        max_records: int,
    ) -> Tuple[RCAEvaluationContext, int]:
        # 1. Load normalized entities
        entity_rows = list(
            self.db.scalars(
                select(IntelligenceEntity)
                .where(
                    IntelligenceEntity.repository_id == repository_id,
                    (IntelligenceEntity.snapshot_id == snapshot_id)
                    | (IntelligenceEntity.snapshot_id.is_(None)),
                )
                .limit(max_records)
            ).all()
        )
        entities_by_id: Dict[str, NormalizedEntityContract] = {}
        module_by_path: Dict[str, NormalizedEntityContract] = {}
        for r in entity_rows:
            ent = NormalizedEntityContract(
                id=r.id,
                repository_id=r.repository_id,
                snapshot_id=r.snapshot_id,
                entity_type=r.entity_type,
                canonical_key=r.canonical_key,
                display_name=r.display_name,
                normalized_path=r.normalized_path,
                language=r.language,
                metadata=dict(r.metadata_json or {}),
                source_reference=dict(r.source_reference_json or {}),
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            entities_by_id[ent.id] = ent
            if ent.entity_type == EntityType.MODULE and ent.normalized_path:
                module_by_path[ent.normalized_path] = ent

        # 2. Load evidence & links with strict provenance verification
        ev_rows = list(
            self.db.scalars(
                select(IntelligenceEvidence)
                .where(
                    IntelligenceEvidence.repository_id == repository_id,
                    IntelligenceEvidence.snapshot_id == snapshot_id,
                )
                .order_by(IntelligenceEvidence.id)
                .limit(max_records)
            ).all()
        )

        link_rows = list(
            self.db.execute(
                select(
                    IntelligenceEvidenceEntity,
                    IntelligenceEntity.entity_type,
                    IntelligenceEntity.canonical_key,
                )
                .join(IntelligenceEntity, IntelligenceEntity.id == IntelligenceEvidenceEntity.entity_id)
                .where(
                    IntelligenceEvidenceEntity.repository_id == repository_id,
                    IntelligenceEvidenceEntity.snapshot_id == snapshot_id,
                )
            ).all()
        )
        links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]] = defaultdict(list)
        links_by_entity: Dict[str, List[EvidenceEntityLinkContract]] = defaultdict(list)
        for lr, etype, ckey in link_rows:
            if lr.entity_id not in entities_by_id:
                continue
            c = EvidenceEntityLinkContract(
                id=lr.id,
                evidence_id=lr.evidence_id,
                entity_id=lr.entity_id,
                entity_type=etype,
                canonical_key=ckey,
                relationship_type=lr.relationship_type,
                source_reference=dict(lr.source_reference_json or {}),
                confidence=lr.confidence,
                metadata=dict(lr.metadata_json or {}),
                created_at=lr.created_at,
            )
            links_by_evidence[lr.evidence_id].append(c)
            links_by_entity[lr.entity_id].append(c)

        evidence_by_id: Dict[str, NormalizedEvidenceContract] = {}
        health_dimensions: Dict[str, NormalizedEvidenceContract] = {}
        rejected_count = 0
        for r in ev_rows:
            try:
                loc = SourceLocationContract(**r.location_json) if r.location_json else None
                prov = EvidenceProvenanceContract(**(r.provenance_json or {}))
                if prov.link_status != ProvenanceLinkStatus.VERIFIED:
                    rejected_count += 1
                    continue
                ev = NormalizedEvidenceContract(
                    id=r.id,
                    evidence_key=r.evidence_key,
                    repository_id=r.repository_id,
                    snapshot_id=r.snapshot_id,
                    source_engine=r.source_engine,
                    source_record_type=r.source_record_type,
                    source_record_id=r.source_record_id,
                    evidence_category=r.evidence_category,
                    title=r.title,
                    description=r.description,
                    severity=NormalizedSeverity(r.severity) if r.severity else None,
                    original_severity=r.original_severity,
                    severity_mapping_rule=r.severity_mapping_rule,
                    entity_references=links_by_evidence.get(r.id, []),
                    location=loc,
                    metadata=dict(r.metadata_json or {}),
                    provenance=prov,
                    source_created_at=r.source_created_at,
                    normalized_at=r.normalized_at,
                    schema_version=r.schema_version,
                )
                validate_normalized_evidence(ev)
                if ev.repository_id != repository_id or ev.snapshot_id != snapshot_id:
                    rejected_count += 1
                    continue
                evidence_by_id[ev.id] = ev
                if (
                    ev.evidence_category == EvidenceCategory.HEALTH_OBSERVATION
                    and ev.source_record_type == "HealthDimension"
                ):
                    dkey = str((ev.metadata or {}).get("dimension_key") or "")
                    if dkey:
                        health_dimensions[dkey] = ev
            except Exception:
                rejected_count += 1

        # 3. Load active Phase 5.2 CorrelationGroups + memberships cleanly in 2 queries
        corr_rows = list(
            self.db.scalars(
                select(CorrelationGroup)
                .where(
                    CorrelationGroup.repository_id == repository_id,
                    CorrelationGroup.snapshot_id == snapshot_id,
                    CorrelationGroup.status == CorrelationStatus.ACTIVE.value,
                )
                .order_by(CorrelationGroup.id)
                .limit(max_records)
            ).all()
        )
        corr_ids = [c.id for c in corr_rows]
        mem_by_corr: Dict[str, List[CorrelationMembershipDraft]] = defaultdict(list)
        if corr_ids:
            mems = list(
                self.db.scalars(
                    select(CorrelationMembership).where(
                        CorrelationMembership.correlation_group_id.in_(corr_ids),
                        CorrelationMembership.repository_id == repository_id,
                        CorrelationMembership.snapshot_id == snapshot_id,
                        CorrelationMembership.status == CorrelationStatus.ACTIVE.value,
                    )
                ).all()
            )
            for m in mems:
                if m.evidence_id not in evidence_by_id:
                    continue
                mem_by_corr[m.correlation_group_id].append(
                    CorrelationMembershipDraft(
                        evidence_id=m.evidence_id,
                        entity_id=m.entity_id,
                        relationship_role=CorrelationMembershipRole(m.relationship_role),
                        relationship_explanation=m.relationship_explanation,
                        provenance_reference=dict(m.provenance_reference_json or {}),
                    )
                )

        correlations_by_id: Dict[str, CorrelationGroupDraft] = {}
        for c in corr_rows:
            c_mems = mem_by_corr.get(c.id, [])
            if not c_mems:
                continue
            correlations_by_id[c.id] = CorrelationGroupDraft(
                repository_id=c.repository_id,
                snapshot_id=c.snapshot_id,
                intelligence_run_id=c.intelligence_run_id,
                correlation_key=c.correlation_key,
                correlation_type=CorrelationType(c.correlation_type),
                title=c.title,
                is_contextual=c.is_contextual,
                confidence=c.confidence,
                confidence_tier=ConfidenceTier(c.confidence_tier),
                confidence_method=c.confidence_method,
                confidence_factors=dict(c.confidence_factors_json or {}),
                explanation=c.explanation,
                limitations=c.limitations,
                rule_id=c.rule_id,
                rule_version=c.rule_version,
                source_engines=list(c.source_engines_json or []),
                memberships=c_mems,
                metadata={"correlation_group_id": c.id, **(c.metadata_json or {})},
            )

        # 4. Extract verified structural graph edges strictly from ArchitectureRun for this snapshot
        verified_structural_edges: List[Tuple[str, str, str, str]] = []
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
        for edge in graph.get("internal_edges") or []:
            if not isinstance(edge, dict):
                continue
            src = normalize_repo_relative_path(edge.get("source_path"))
            tgt = normalize_repo_relative_path(edge.get("target_path"))
            if src in module_by_path and tgt in module_by_path:
                verified_structural_edges.append(
                    (
                        module_by_path[src].id,
                        module_by_path[tgt].id,
                        "imports_module",
                        f"Verified internal import edge '{src}' -> '{tgt}'.",
                    )
                )

        # Also add verified symbol-containment edges (File -> Function/Class)
        file_by_path = {
            e.normalized_path: e
            for e in entities_by_id.values()
            if e.entity_type == EntityType.FILE and e.normalized_path
        }
        for ent in entities_by_id.values():
            if ent.entity_type in (EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL):
                if ent.normalized_path and ent.normalized_path in file_by_path:
                    verified_structural_edges.append(
                        (
                            file_by_path[ent.normalized_path].id,
                            ent.id,
                            "contains_symbol",
                            f"Verified source file '{ent.normalized_path}' contains '{ent.display_name}'.",
                        )
                    )

        return (
            RCAEvaluationContext(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id,
                entities_by_id=entities_by_id,
                evidence_by_id=evidence_by_id,
                links_by_evidence=links_by_evidence,
                links_by_entity=links_by_entity,
                correlations_by_id=correlations_by_id,
                verified_structural_edges=verified_structural_edges,
                health_dimensions=health_dimensions,
                rejected_evidence_count=rejected_count,
            ),
            len(ev_rows),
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
        drafts: List[RootCauseCandidateDraft],
        evaluated_at: datetime,
        reconcile_obsolete: bool,
    ) -> int:
        active_keys: Set[str] = {d.candidate_key for d in drafts}
        cand_rows: List[Dict[str, Any]] = []
        ev_link_rows: List[Dict[str, Any]] = []

        for d in drafts:
            cand_id = derive_candidate_id(
                repository_id=d.repository_id,
                snapshot_id=d.snapshot_id,
                candidate_key=d.candidate_key,
            )
            cand_rows.append(
                {
                    "id": cand_id,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "correlation_group_id": d.correlation_group_id,
                    "candidate_key": d.candidate_key,
                    "candidate_type": d.candidate_type.value,
                    "title": d.title,
                    "description": d.description,
                    "status": d.status.value,
                    "verification_status": d.verification_status.value,
                    "confidence_score": d.confidence_score,
                    "confidence_tier": d.confidence_tier.value,
                    "confidence_method": d.confidence_method,
                    "confidence_factors_json": d.confidence_factors,
                    "reasoning_summary": d.reasoning_summary,
                    "evidence_chain_json": [s.model_dump(mode="json") for s in d.evidence_chain],
                    "alternative_hypotheses_json": [
                        a.model_dump(mode="json") for a in d.alternative_hypotheses
                    ],
                    "causal_graph_json": d.causal_graph.model_dump(mode="json"),
                    "missing_evidence_json": d.missing_evidence,
                    "limitations": d.limitations,
                    "rule_id": d.rule_id,
                    "rule_version": d.rule_version,
                    "correlation_group_ids_json": d.correlation_group_ids,
                    "supporting_evidence_count": d.supporting_evidence_count,
                    "contradicting_evidence_count": d.contradicting_evidence_count,
                    "metadata_json": d.metadata,
                    "last_evaluated_at": evaluated_at,
                    "created_at": evaluated_at,
                    "updated_at": evaluated_at,
                }
            )
            for lk in d.evidence_links:
                link_id = derive_rca_evidence_link_id(
                    candidate_id=cand_id,
                    evidence_id=lk.evidence_id,
                    evidence_role=lk.evidence_role,
                )
                ev_link_rows.append(
                    {
                        "id": link_id,
                        "root_cause_candidate_id": cand_id,
                        "repository_id": d.repository_id,
                        "snapshot_id": d.snapshot_id,
                        "evidence_id": lk.evidence_id,
                        "entity_id": lk.entity_id,
                        "evidence_role": lk.evidence_role.value,
                        "support_strength": lk.support_strength,
                        "is_independent": lk.is_independent,
                        "explanation": lk.explanation,
                        "provenance_reference_json": lk.provenance_reference,
                        "status": "active",
                        "created_at": evaluated_at,
                        "updated_at": evaluated_at,
                    }
                )

        try:
            if self._is_postgresql():
                self._upsert_postgresql(cand_rows=cand_rows, ev_link_rows=ev_link_rows)
            else:
                self._upsert_generic(cand_rows=cand_rows, ev_link_rows=ev_link_rows)

            obsolete_count = 0
            if reconcile_obsolete:
                obsolete_ids = list(
                    self.db.scalars(
                        select(RootCauseCandidate.id).where(
                            RootCauseCandidate.repository_id == repository_id,
                            RootCauseCandidate.snapshot_id == snapshot_id,
                            RootCauseCandidate.status.notin_(
                                [
                                    RootCauseStatus.OBSOLETE.value,
                                    RootCauseStatus.REJECTED.value,
                                ]
                            ),
                            RootCauseCandidate.candidate_key.notin_(active_keys)
                            if active_keys
                            else True,
                        )
                    ).all()
                )
                if obsolete_ids:
                    obsolete_count = len(obsolete_ids)
                    for start in range(0, len(obsolete_ids), RCA_BATCH_SIZE):
                        batch_ids = obsolete_ids[start : start + RCA_BATCH_SIZE]
                        self.db.execute(
                            update(RootCauseCandidate)
                            .where(RootCauseCandidate.id.in_(batch_ids))
                            .values(
                                status=RootCauseStatus.OBSOLETE.value,
                                last_evaluated_at=evaluated_at,
                                updated_at=evaluated_at,
                            )
                        )
                        self.db.execute(
                            update(RootCauseEvidence)
                            .where(RootCauseEvidence.root_cause_candidate_id.in_(batch_ids))
                            .values(
                                status="obsolete",
                                updated_at=evaluated_at,
                            )
                        )

            self.db.commit()
            return obsolete_count
        except Exception:
            self.db.rollback()
            raise

    def _upsert_postgresql(
        self,
        *,
        cand_rows: List[Dict[str, Any]],
        ev_link_rows: List[Dict[str, Any]],
    ) -> None:
        for start in range(0, len(cand_rows), RCA_BATCH_SIZE):
            chunk = cand_rows[start : start + RCA_BATCH_SIZE]
            stmt = postgresql.insert(RootCauseCandidate).values(chunk)
            # Rejected candidates never silently reappear as supported/confirmed
            preserved_status = case(
                (
                    RootCauseCandidate.status == RootCauseStatus.REJECTED.value,
                    RootCauseCandidate.status,
                ),
                else_=stmt.excluded.status,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_rca_candidate_identity",
                set_={
                    "status": preserved_status,
                    "verification_status": stmt.excluded.verification_status,
                    "confidence_score": stmt.excluded.confidence_score,
                    "confidence_tier": stmt.excluded.confidence_tier,
                    "confidence_factors_json": stmt.excluded.confidence_factors_json,
                    "reasoning_summary": stmt.excluded.reasoning_summary,
                    "evidence_chain_json": stmt.excluded.evidence_chain_json,
                    "alternative_hypotheses_json": stmt.excluded.alternative_hypotheses_json,
                    "causal_graph_json": stmt.excluded.causal_graph_json,
                    "missing_evidence_json": stmt.excluded.missing_evidence_json,
                    "limitations": stmt.excluded.limitations,
                    "supporting_evidence_count": stmt.excluded.supporting_evidence_count,
                    "contradicting_evidence_count": stmt.excluded.contradicting_evidence_count,
                    "metadata_json": stmt.excluded.metadata_json,
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

        for start in range(0, len(ev_link_rows), RCA_BATCH_SIZE):
            chunk = ev_link_rows[start : start + RCA_BATCH_SIZE]
            stmt = postgresql.insert(RootCauseEvidence).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_rca_cand_evidence_role",
                set_={
                    "status": stmt.excluded.status,
                    "support_strength": stmt.excluded.support_strength,
                    "is_independent": stmt.excluded.is_independent,
                    "explanation": stmt.excluded.explanation,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(
        self,
        *,
        cand_rows: List[Dict[str, Any]],
        ev_link_rows: List[Dict[str, Any]],
    ) -> None:
        c_ids = [r["id"] for r in cand_rows]
        existing_cands: Dict[str, RootCauseCandidate] = {}
        for start in range(0, len(c_ids), RCA_BATCH_SIZE):
            for row in self.db.scalars(
                select(RootCauseCandidate).where(
                    RootCauseCandidate.id.in_(c_ids[start : start + RCA_BATCH_SIZE])
                )
            ).all():
                existing_cands[row.id] = row

        for r in cand_rows:
            existing = existing_cands.get(r["id"])
            if existing is None:
                self.db.add(RootCauseCandidate(**r))
            else:
                if existing.status != RootCauseStatus.REJECTED.value:
                    existing.status = r["status"]
                existing.verification_status = r["verification_status"]
                existing.confidence_score = r["confidence_score"]
                existing.confidence_tier = r["confidence_tier"]
                existing.confidence_factors_json = r["confidence_factors_json"]
                existing.reasoning_summary = r["reasoning_summary"]
                existing.evidence_chain_json = r["evidence_chain_json"]
                existing.alternative_hypotheses_json = r["alternative_hypotheses_json"]
                existing.causal_graph_json = r["causal_graph_json"]
                existing.missing_evidence_json = r["missing_evidence_json"]
                existing.limitations = r["limitations"]
                existing.supporting_evidence_count = r["supporting_evidence_count"]
                existing.contradicting_evidence_count = r["contradicting_evidence_count"]
                existing.metadata_json = r["metadata_json"]
                existing.last_evaluated_at = r["last_evaluated_at"]
                existing.updated_at = r["updated_at"]

        l_ids = [r["id"] for r in ev_link_rows]
        existing_links: Dict[str, RootCauseEvidence] = {}
        for start in range(0, len(l_ids), RCA_BATCH_SIZE):
            for row in self.db.scalars(
                select(RootCauseEvidence).where(
                    RootCauseEvidence.id.in_(l_ids[start : start + RCA_BATCH_SIZE])
                )
            ).all():
                existing_links[row.id] = row

        for r in ev_link_rows:
            existing = existing_links.get(r["id"])
            if existing is None:
                self.db.add(RootCauseEvidence(**r))
            else:
                existing.status = r["status"]
                existing.support_strength = r["support_strength"]
                existing.is_independent = r["is_independent"]
                existing.explanation = r["explanation"]
                existing.updated_at = r["updated_at"]

    def _hydrate_candidates(self, candidates: List[RootCauseCandidate]) -> List[Dict[str, Any]]:
        cand_ids = [c.id for c in candidates]
        ev_rows = list(
            self.db.execute(
                select(
                    RootCauseEvidence,
                    IntelligenceEvidence,
                    IntelligenceEntity,
                )
                .join(IntelligenceEvidence, IntelligenceEvidence.id == RootCauseEvidence.evidence_id)
                .outerjoin(IntelligenceEntity, IntelligenceEntity.id == RootCauseEvidence.entity_id)
                .where(RootCauseEvidence.root_cause_candidate_id.in_(cand_ids))
                .order_by(RootCauseEvidence.evidence_role.asc(), RootCauseEvidence.evidence_id.asc())
            ).all()
        )
        items_by_cand: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for rca_ev, ev, ent in ev_rows:
            items_by_cand[rca_ev.root_cause_candidate_id].append(
                {
                    "id": rca_ev.id,
                    "root_cause_candidate_id": rca_ev.root_cause_candidate_id,
                    "evidence_id": rca_ev.evidence_id,
                    "entity_id": rca_ev.entity_id,
                    "evidence_role": rca_ev.evidence_role,
                    "support_strength": rca_ev.support_strength,
                    "is_independent": rca_ev.is_independent,
                    "explanation": rca_ev.explanation,
                    "provenance_reference": dict(rca_ev.provenance_reference_json or {}),
                    "status": rca_ev.status,
                    "evidence_title": ev.title,
                    "evidence_category": ev.evidence_category,
                    "source_engine": ev.source_engine,
                    "severity": ev.severity,
                    "original_severity": ev.original_severity,
                    "location": ev.location_json,
                    "entity_type": ent.entity_type if ent else None,
                    "entity_display_name": ent.display_name if ent else None,
                    "entity_canonical_key": ent.canonical_key if ent else None,
                }
            )

        out: List[Dict[str, Any]] = []
        for c in candidates:
            out.append(
                {
                    "id": c.id,
                    "repository_id": c.repository_id,
                    "snapshot_id": c.snapshot_id,
                    "intelligence_run_id": c.intelligence_run_id,
                    "correlation_group_id": c.correlation_group_id,
                    "correlation_group_ids": list(c.correlation_group_ids_json or []),
                    "candidate_key": c.candidate_key,
                    "candidate_type": c.candidate_type,
                    "title": c.title,
                    "description": c.description,
                    "status": c.status,
                    "verification_status": c.verification_status,
                    "confidence_score": c.confidence_score,
                    "confidence_tier": c.confidence_tier,
                    "confidence_method": c.confidence_method,
                    "confidence_factors": dict(c.confidence_factors_json or {}),
                    "reasoning_summary": c.reasoning_summary,
                    "evidence_chain": list(c.evidence_chain_json or []),
                    "alternative_hypotheses": list(c.alternative_hypotheses_json or []),
                    "causal_graph": dict(c.causal_graph_json or {}),
                    "missing_evidence": list(c.missing_evidence_json or []),
                    "limitations": c.limitations,
                    "rule_id": c.rule_id,
                    "rule_version": c.rule_version,
                    "supporting_evidence_count": c.supporting_evidence_count,
                    "contradicting_evidence_count": c.contradicting_evidence_count,
                    "metadata": dict(c.metadata_json or {}),
                    "last_evaluated_at": c.last_evaluated_at,
                    "created_at": c.created_at,
                    "updated_at": c.updated_at,
                    "evidence_items": items_by_cand.get(c.id, []),
                }
            )
        return out
