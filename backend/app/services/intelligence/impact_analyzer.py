"""Impact Analysis Orchestration, Persistence & Reconciliation Service (Phase 5.4)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import desc, exists, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import ArchitectureRun, Repository, RepositorySnapshot
from backend.app.models.impact_risk import ImpactAnalysis, ImpactNode
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import (
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceEvidenceEntity,
)
from backend.app.models.root_cause import RootCauseCandidate, RootCauseEvidence
from backend.app.services.intelligence.contracts import (
    EvidenceEntityLinkContract,
    EvidenceProvenanceContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    SourceLocationContract,
)
from backend.app.services.intelligence.identity import normalize_repo_relative_path
from backend.app.services.intelligence.impact_contracts import (
    IMPACT_METHODOLOGY_VERSION,
    ImpactAnalysisDraft,
    ImpactExecutionResult,
    ImpactStatus,
)
from backend.app.services.intelligence.impact_identity import (
    derive_impact_id,
    derive_impact_node_id,
)
from backend.app.services.intelligence.impact_propagation import ImpactPropagationService
from backend.app.services.intelligence.rca_contracts import RootCauseStatus
from backend.app.services.intelligence.validation import validate_normalized_evidence

IMPACT_BATCH_SIZE = 200
MAX_IMPACT_RECORDS = 5000


class ImpactAnalysisService:
    """Deterministic, snapshot-isolated Impact Analysis engine for Phase 5.4."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def analyze_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        intelligence_run_id: Optional[str] = None,
        persist: bool = True,
        max_records: int = MAX_IMPACT_RECORDS,
    ) -> Tuple[ImpactExecutionResult, List[ImpactAnalysisDraft]]:
        """Evaluate bounded impact propagation for active RootCauseCandidates in one snapshot."""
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

        # 1. Load snapshot-scoped entities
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
        for r in entity_rows:
            entities_by_id[r.id] = NormalizedEntityContract(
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

        # 2. Load verified evidence & entity links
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
        for lr, etype, ckey in link_rows:
            if lr.entity_id not in entities_by_id:
                continue
            links_by_evidence[lr.evidence_id].append(
                EvidenceEntityLinkContract(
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
            )

        ev_rows = list(
            self.db.scalars(
                select(IntelligenceEvidence)
                .where(
                    IntelligenceEvidence.repository_id == repository_id,
                    IntelligenceEvidence.snapshot_id == snapshot_id,
                )
                .limit(max_records)
            ).all()
        )
        evidence_by_id: Dict[str, NormalizedEvidenceContract] = {}
        for r in ev_rows:
            try:
                loc = SourceLocationContract(**r.location_json) if r.location_json else None
                prov = EvidenceProvenanceContract(**(r.provenance_json or {}))
                if prov.link_status != ProvenanceLinkStatus.VERIFIED:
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
                if ev.repository_id == repository_id and ev.snapshot_id == snapshot_id:
                    evidence_by_id[ev.id] = ev
            except Exception:
                continue

        # 3. Load verified ArchitectureRun graph edges for this snapshot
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
        adjacency = ImpactPropagationService.build_snapshot_adjacency(
            entities_by_id=entities_by_id,
            evidence_by_id=evidence_by_id,
            links_by_evidence=links_by_evidence,
            internal_edges=list(graph.get("internal_edges") or []),
            external_edges=list(graph.get("external_edges") or []),
            cycles=list(graph.get("cycles") or []),
            normalizer_path_fn=normalize_repo_relative_path,
        )

        # 4. Load RootCauseCandidates for this snapshot (batched evidence hydration)
        cand_rows = list(
            self.db.scalars(
                select(RootCauseCandidate)
                .where(
                    RootCauseCandidate.repository_id == repository_id,
                    RootCauseCandidate.snapshot_id == snapshot_id,
                )
                .order_by(RootCauseCandidate.id)
                .limit(max_records)
            ).all()
        )
        cand_ids = [c.id for c in cand_rows]
        ev_by_cand: Dict[str, List[Tuple[str, Optional[str], str]]] = defaultdict(list)
        if cand_ids:
            for lk in self.db.scalars(
                select(RootCauseEvidence).where(
                    RootCauseEvidence.root_cause_candidate_id.in_(cand_ids),
                    RootCauseEvidence.repository_id == repository_id,
                    RootCauseEvidence.snapshot_id == snapshot_id,
                )
            ).all():
                ev_by_cand[lk.root_cause_candidate_id].append(
                    (lk.evidence_id, lk.entity_id, lk.evidence_role)
                )

        drafts: List[ImpactAnalysisDraft] = []
        skipped_rejected = 0
        for cand in cand_rows:
            if cand.status in (RootCauseStatus.REJECTED.value, RootCauseStatus.OBSOLETE.value):
                skipped_rejected += 1
                continue
            draft = ImpactPropagationService.analyze_candidate(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id or cand.intelligence_run_id,
                candidate_id=cand.id,
                candidate_type=cand.candidate_type,
                candidate_title=cand.title,
                evidence_links=ev_by_cand.get(cand.id, []),
                entities_by_id=entities_by_id,
                evidence_by_id=evidence_by_id,
                links_by_evidence=links_by_evidence,
                adjacency=adjacency,
            )
            drafts.append(draft)

        evaluated_at = datetime.now(timezone.utc)
        reconciled_obsolete = 0
        if persist:
            reconciled_obsolete = self._persist_and_reconcile(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                drafts=drafts,
                evaluated_at=evaluated_at,
            )

        total_nodes = sum(len(d.nodes) for d in drafts)
        result = ImpactExecutionResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            persisted=persist,
            root_causes_considered=len(cand_rows),
            skipped_rejected_root_causes=skipped_rejected,
            active_impacts_count=len(drafts),
            total_nodes_count=total_nodes,
            reconciled_obsolete_count=reconciled_obsolete,
            methodology_version=IMPACT_METHODOLOGY_VERSION,
            evaluated_at=evaluated_at,
        )
        logger.info(
            "Analyzed Impact snapshot [%s] repo=%s impacts=%d nodes=%d obsolete=%d",
            snapshot_id,
            repository_id,
            len(drafts),
            total_nodes,
            reconciled_obsolete,
        )
        return result, drafts

    def analyze_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        persist: bool = True,
    ) -> Tuple[ImpactExecutionResult, List[ImpactAnalysisDraft]]:
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                "Intelligence run does not have an associated snapshot for impact analysis."
            )
        return self.analyze_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only Queries (Strict Ownership + N+1 Free Hydration)
    # ------------------------------------------------------------------

    def list_impacts(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        impact_classification: Optional[str] = None,
        entity_type: Optional[str] = None,
        root_cause_candidate_id: Optional[str] = None,
        status: Optional[str] = ImpactStatus.ACTIVE.value,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        conditions = [
            ImpactAnalysis.repository_id == repository_id,
            ImpactAnalysis.snapshot_id == snapshot_id,
        ]
        if status:
            conditions.append(ImpactAnalysis.status == status)
        if impact_classification:
            conditions.append(ImpactAnalysis.primary_classification == impact_classification)
        if root_cause_candidate_id:
            conditions.append(ImpactAnalysis.root_cause_candidate_id == root_cause_candidate_id)
        if entity_type:
            conditions.append(
                exists(
                    select(ImpactNode.id).where(
                        ImpactNode.impact_analysis_id == ImpactAnalysis.id,
                        ImpactNode.entity_type == entity_type,
                    )
                )
            )

        safe_page = max(1, page)
        safe_page_size = max(1, min(page_size, IMPACT_BATCH_SIZE))
        total = int(
            self.db.scalar(select(func.count(ImpactAnalysis.id)).where(*conditions)) or 0
        )
        if total == 0:
            return [], 0
        offset = (safe_page - 1) * safe_page_size
        rows = list(
            self.db.scalars(
                select(ImpactAnalysis)
                .where(*conditions)
                .order_by(
                    desc(ImpactAnalysis.direct_entity_count),
                    desc(ImpactAnalysis.indirect_entity_count),
                    ImpactAnalysis.id.asc(),
                )
                .offset(offset)
                .limit(safe_page_size)
            ).all()
        )
        if not rows:
            return [], total
        return self._hydrate_impacts(rows), total

    def get_impact(
        self,
        repository_id: str,
        snapshot_id: str,
        impact_id: str,
    ) -> Dict[str, Any]:
        row = self.db.scalar(
            select(ImpactAnalysis).where(
                ImpactAnalysis.id == impact_id,
                ImpactAnalysis.repository_id == repository_id,
                ImpactAnalysis.snapshot_id == snapshot_id,
            )
        )
        if row is None:
            raise NotFoundError("ImpactAnalysis", impact_id)
        return self._hydrate_impacts([row])[0]

    def get_root_cause_impact(
        self,
        repository_id: str,
        snapshot_id: str,
        root_cause_candidate_id: str,
    ) -> Dict[str, Any]:
        row = self.db.scalar(
            select(ImpactAnalysis).where(
                ImpactAnalysis.repository_id == repository_id,
                ImpactAnalysis.snapshot_id == snapshot_id,
                ImpactAnalysis.root_cause_candidate_id == root_cause_candidate_id,
            )
        )
        if row is None:
            raise NotFoundError("ImpactAnalysis", root_cause_candidate_id)
        return self._hydrate_impacts([row])[0]

    def get_impact_summary(self, repository_id: str, snapshot_id: str) -> Dict[str, Any]:
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        rows = self.db.execute(
            select(
                ImpactAnalysis.status,
                ImpactAnalysis.primary_classification,
                ImpactAnalysis.direct_entity_count,
                ImpactAnalysis.indirect_entity_count,
            ).where(
                ImpactAnalysis.repository_id == repository_id,
                ImpactAnalysis.snapshot_id == snapshot_id,
            )
        ).all()
        active = 0
        obsolete = 0
        by_class: Dict[str, int] = defaultdict(int)
        total_direct = 0
        total_indirect = 0
        for status_val, prim_class, direct_cnt, indirect_cnt in rows:
            if status_val == ImpactStatus.OBSOLETE.value:
                obsolete += 1
            else:
                active += 1
                by_class[prim_class] += 1
                total_direct += int(direct_cnt or 0)
                total_indirect += int(indirect_cnt or 0)

        return {
            "repository_id": repository_id,
            "snapshot_id": snapshot_id,
            "active_analyses": active,
            "obsolete_analyses": obsolete,
            "total_direct_entities": total_direct,
            "total_indirect_entities": total_indirect,
            "by_classification": dict(by_class),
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
        drafts: List[ImpactAnalysisDraft],
        evaluated_at: datetime,
    ) -> int:
        impact_rows: List[Dict[str, Any]] = []
        node_rows: List[Dict[str, Any]] = []
        active_keys: Set[str] = set()
        active_node_keys_by_impact: Dict[str, Set[str]] = defaultdict(set)

        for d in drafts:
            active_keys.add(d.impact_key)
            imp_id = derive_impact_id(
                repository_id=d.repository_id,
                snapshot_id=d.snapshot_id,
                impact_key=d.impact_key,
            )
            impact_rows.append(
                {
                    "id": imp_id,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "root_cause_candidate_id": d.root_cause_candidate_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "impact_key": d.impact_key,
                    "title": d.title,
                    "summary": d.summary,
                    "status": d.status.value,
                    "primary_classification": d.primary_classification.value,
                    "direct_entity_count": d.direct_entity_count,
                    "indirect_entity_count": d.indirect_entity_count,
                    "contextual_entity_count": d.contextual_entity_count,
                    "unknown_entity_count": d.unknown_entity_count,
                    "affected_files_count": d.affected_files_count,
                    "affected_symbols_count": d.affected_symbols_count,
                    "affected_modules_count": d.affected_modules_count,
                    "affected_packages_count": d.affected_packages_count,
                    "affected_dependencies_count": d.affected_dependencies_count,
                    "max_propagation_depth": d.max_propagation_depth,
                    "evidence_coverage_ratio": d.evidence_coverage_ratio,
                    "path_reliability_score": d.path_reliability_score,
                    "blast_radius_summary_json": d.blast_radius_summary.model_dump(mode="json"),
                    "impact_paths_json": [p.model_dump(mode="json") for p in d.impact_paths],
                    "limitations": d.limitations,
                    "methodology_version": d.methodology_version,
                    "metadata_json": d.metadata,
                    "last_evaluated_at": evaluated_at,
                    "created_at": evaluated_at,
                    "updated_at": evaluated_at,
                }
            )
            for n in d.nodes:
                nid = derive_impact_node_id(impact_analysis_id=imp_id, node_key=n.node_key)
                active_node_keys_by_impact[imp_id].add(n.node_key)
                node_rows.append(
                    {
                        "id": nid,
                        "impact_analysis_id": imp_id,
                        "repository_id": d.repository_id,
                        "snapshot_id": d.snapshot_id,
                        "entity_id": n.entity_id,
                        "node_key": n.node_key,
                        "entity_type": n.entity_type,
                        "entity_display_name": n.entity_display_name,
                        "entity_canonical_key": n.entity_canonical_key,
                        "normalized_path": n.normalized_path,
                        "impact_classification": n.impact_classification.value,
                        "relationship_classification": n.relationship_classification.value,
                        "propagation_depth": n.propagation_depth,
                        "is_verified_reach": n.is_verified_reach,
                        "path_reliability": n.path_reliability,
                        "explanation": n.explanation,
                        "supporting_evidence_ids_json": n.supporting_evidence_ids,
                        "propagation_path_json": n.propagation_path,
                        "status": ImpactStatus.ACTIVE.value,
                        "created_at": evaluated_at,
                        "updated_at": evaluated_at,
                    }
                )

        try:
            if self._is_postgresql():
                self._upsert_postgresql(impact_rows=impact_rows, node_rows=node_rows)
            else:
                self._upsert_generic(impact_rows=impact_rows, node_rows=node_rows)

            # Mark dropped nodes inside active impact analyses obsolete
            for imp_id, keep_keys in active_node_keys_by_impact.items():
                stale_node_ids = list(
                    self.db.scalars(
                        select(ImpactNode.id).where(
                            ImpactNode.impact_analysis_id == imp_id,
                            ImpactNode.status != ImpactStatus.OBSOLETE.value,
                            ImpactNode.node_key.notin_(keep_keys) if keep_keys else True,
                        )
                    ).all()
                )
                if stale_node_ids:
                    self.db.execute(
                        update(ImpactNode)
                        .where(ImpactNode.id.in_(stale_node_ids))
                        .values(status=ImpactStatus.OBSOLETE.value, updated_at=evaluated_at)
                    )

            # Reconcile obsolete ImpactAnalysis rows
            obsolete_ids = list(
                self.db.scalars(
                    select(ImpactAnalysis.id).where(
                        ImpactAnalysis.repository_id == repository_id,
                        ImpactAnalysis.snapshot_id == snapshot_id,
                        ImpactAnalysis.status != ImpactStatus.OBSOLETE.value,
                        ImpactAnalysis.impact_key.notin_(active_keys) if active_keys else True,
                    )
                ).all()
            )
            if obsolete_ids:
                for start in range(0, len(obsolete_ids), IMPACT_BATCH_SIZE):
                    batch_ids = obsolete_ids[start : start + IMPACT_BATCH_SIZE]
                    self.db.execute(
                        update(ImpactAnalysis)
                        .where(ImpactAnalysis.id.in_(batch_ids))
                        .values(
                            status=ImpactStatus.OBSOLETE.value,
                            last_evaluated_at=evaluated_at,
                            updated_at=evaluated_at,
                        )
                    )
                    self.db.execute(
                        update(ImpactNode)
                        .where(ImpactNode.impact_analysis_id.in_(batch_ids))
                        .values(status=ImpactStatus.OBSOLETE.value, updated_at=evaluated_at)
                    )

            self.db.commit()
            return len(obsolete_ids)
        except Exception:
            self.db.rollback()
            raise

    def _upsert_postgresql(
        self,
        *,
        impact_rows: List[Dict[str, Any]],
        node_rows: List[Dict[str, Any]],
    ) -> None:
        for start in range(0, len(impact_rows), IMPACT_BATCH_SIZE):
            chunk = impact_rows[start : start + IMPACT_BATCH_SIZE]
            stmt = postgresql.insert(ImpactAnalysis).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_impact_analysis_identity",
                set_={
                    "intelligence_run_id": stmt.excluded.intelligence_run_id,
                    "title": stmt.excluded.title,
                    "summary": stmt.excluded.summary,
                    "status": stmt.excluded.status,
                    "primary_classification": stmt.excluded.primary_classification,
                    "direct_entity_count": stmt.excluded.direct_entity_count,
                    "indirect_entity_count": stmt.excluded.indirect_entity_count,
                    "contextual_entity_count": stmt.excluded.contextual_entity_count,
                    "unknown_entity_count": stmt.excluded.unknown_entity_count,
                    "affected_files_count": stmt.excluded.affected_files_count,
                    "affected_symbols_count": stmt.excluded.affected_symbols_count,
                    "affected_modules_count": stmt.excluded.affected_modules_count,
                    "affected_packages_count": stmt.excluded.affected_packages_count,
                    "affected_dependencies_count": stmt.excluded.affected_dependencies_count,
                    "max_propagation_depth": stmt.excluded.max_propagation_depth,
                    "evidence_coverage_ratio": stmt.excluded.evidence_coverage_ratio,
                    "path_reliability_score": stmt.excluded.path_reliability_score,
                    "blast_radius_summary_json": stmt.excluded.blast_radius_summary_json,
                    "impact_paths_json": stmt.excluded.impact_paths_json,
                    "limitations": stmt.excluded.limitations,
                    "metadata_json": stmt.excluded.metadata_json,
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

        for start in range(0, len(node_rows), IMPACT_BATCH_SIZE):
            chunk = node_rows[start : start + IMPACT_BATCH_SIZE]
            stmt = postgresql.insert(ImpactNode).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_impact_node_identity",
                set_={
                    "entity_id": stmt.excluded.entity_id,
                    "impact_classification": stmt.excluded.impact_classification,
                    "relationship_classification": stmt.excluded.relationship_classification,
                    "propagation_depth": stmt.excluded.propagation_depth,
                    "is_verified_reach": stmt.excluded.is_verified_reach,
                    "path_reliability": stmt.excluded.path_reliability,
                    "explanation": stmt.excluded.explanation,
                    "supporting_evidence_ids_json": stmt.excluded.supporting_evidence_ids_json,
                    "propagation_path_json": stmt.excluded.propagation_path_json,
                    "status": stmt.excluded.status,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(
        self,
        *,
        impact_rows: List[Dict[str, Any]],
        node_rows: List[Dict[str, Any]],
    ) -> None:
        i_ids = [r["id"] for r in impact_rows]
        existing_impacts: Dict[str, ImpactAnalysis] = {}
        for start in range(0, len(i_ids), IMPACT_BATCH_SIZE):
            for row in self.db.scalars(
                select(ImpactAnalysis).where(
                    ImpactAnalysis.id.in_(i_ids[start : start + IMPACT_BATCH_SIZE])
                )
            ).all():
                existing_impacts[row.id] = row

        for r in impact_rows:
            existing = existing_impacts.get(r["id"])
            if existing is None:
                self.db.add(ImpactAnalysis(**r))
            else:
                for k in (
                    "intelligence_run_id",
                    "title",
                    "summary",
                    "status",
                    "primary_classification",
                    "direct_entity_count",
                    "indirect_entity_count",
                    "contextual_entity_count",
                    "unknown_entity_count",
                    "affected_files_count",
                    "affected_symbols_count",
                    "affected_modules_count",
                    "affected_packages_count",
                    "affected_dependencies_count",
                    "max_propagation_depth",
                    "evidence_coverage_ratio",
                    "path_reliability_score",
                    "blast_radius_summary_json",
                    "impact_paths_json",
                    "limitations",
                    "metadata_json",
                    "last_evaluated_at",
                    "updated_at",
                ):
                    setattr(existing, k, r[k])

        n_ids = [r["id"] for r in node_rows]
        existing_nodes: Dict[str, ImpactNode] = {}
        for start in range(0, len(n_ids), IMPACT_BATCH_SIZE):
            for row in self.db.scalars(
                select(ImpactNode).where(
                    ImpactNode.id.in_(n_ids[start : start + IMPACT_BATCH_SIZE])
                )
            ).all():
                existing_nodes[row.id] = row

        for r in node_rows:
            existing = existing_nodes.get(r["id"])
            if existing is None:
                self.db.add(ImpactNode(**r))
            else:
                for k in (
                    "entity_id",
                    "impact_classification",
                    "relationship_classification",
                    "propagation_depth",
                    "is_verified_reach",
                    "path_reliability",
                    "explanation",
                    "supporting_evidence_ids_json",
                    "propagation_path_json",
                    "status",
                    "updated_at",
                ):
                    setattr(existing, k, r[k])

    def _hydrate_impacts(self, rows: List[ImpactAnalysis]) -> List[Dict[str, Any]]:
        imp_ids = [r.id for r in rows]
        nodes_by_imp: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        if imp_ids:
            for n in self.db.scalars(
                select(ImpactNode)
                .where(
                    ImpactNode.impact_analysis_id.in_(imp_ids),
                    ImpactNode.status == ImpactStatus.ACTIVE.value,
                )
                .order_by(
                    ImpactNode.propagation_depth.asc(),
                    ImpactNode.entity_canonical_key.asc(),
                )
            ).all():
                nodes_by_imp[n.impact_analysis_id].append(
                    {
                        "id": n.id,
                        "impact_analysis_id": n.impact_analysis_id,
                        "entity_id": n.entity_id,
                        "entity_type": n.entity_type,
                        "entity_display_name": n.entity_display_name,
                        "entity_canonical_key": n.entity_canonical_key,
                        "normalized_path": n.normalized_path,
                        "impact_classification": n.impact_classification,
                        "relationship_classification": n.relationship_classification,
                        "propagation_depth": n.propagation_depth,
                        "is_verified_reach": n.is_verified_reach,
                        "path_reliability": n.path_reliability,
                        "explanation": n.explanation,
                        "supporting_evidence_ids": list(n.supporting_evidence_ids_json or []),
                        "propagation_path": list(n.propagation_path_json or []),
                        "status": n.status,
                    }
                )

        out: List[Dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r.id,
                    "repository_id": r.repository_id,
                    "snapshot_id": r.snapshot_id,
                    "root_cause_candidate_id": r.root_cause_candidate_id,
                    "intelligence_run_id": r.intelligence_run_id,
                    "impact_key": r.impact_key,
                    "title": r.title,
                    "summary": r.summary,
                    "status": r.status,
                    "primary_classification": r.primary_classification,
                    "direct_entity_count": r.direct_entity_count,
                    "indirect_entity_count": r.indirect_entity_count,
                    "contextual_entity_count": r.contextual_entity_count,
                    "unknown_entity_count": r.unknown_entity_count,
                    "affected_files_count": r.affected_files_count,
                    "affected_symbols_count": r.affected_symbols_count,
                    "affected_modules_count": r.affected_modules_count,
                    "affected_packages_count": r.affected_packages_count,
                    "affected_dependencies_count": r.affected_dependencies_count,
                    "max_propagation_depth": r.max_propagation_depth,
                    "evidence_coverage_ratio": r.evidence_coverage_ratio,
                    "path_reliability_score": r.path_reliability_score,
                    "blast_radius_summary": dict(r.blast_radius_summary_json or {}),
                    "impact_paths": list(r.impact_paths_json or []),
                    "nodes": nodes_by_imp.get(r.id, []),
                    "limitations": r.limitations,
                    "methodology_version": r.methodology_version,
                    "metadata": dict(r.metadata_json or {}),
                    "last_evaluated_at": r.last_evaluated_at,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                }
            )
        return out
