"""Cross-Engine Correlation Execution, Idempotent Persistence & Reconciliation (Phase 5.2)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import desc, func, select, update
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
from backend.app.services.intelligence.contracts import (
    EntityType,
    EvidenceCategory,
    EvidenceEntityLinkContract,
    EvidenceProvenanceContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    SourceEngine,
    SourceLocationContract,
)
from backend.app.services.intelligence.correlation_contracts import (
    CorrelationExecutionResult,
    CorrelationGroupDraft,
    CorrelationStatus,
)
from backend.app.services.intelligence.correlation_identity import (
    derive_correlation_group_id,
    derive_correlation_membership_id,
)
from backend.app.services.intelligence.correlation_rules import (
    CorrelationEvaluationInput,
    CorrelationRuleRegistry,
    DEFAULT_CORRELATION_RULE_REGISTRY,
)
from backend.app.services.intelligence.validation import (
    validate_normalized_evidence,
    validate_source_engine,
)

CORRELATION_BATCH_SIZE = 200
MAX_EVIDENCE_LOAD = 5000


class CorrelationEngine:
    """Deterministic, snapshot-isolated Cross-Engine Correlation Engine."""

    def __init__(
        self,
        db: Session,
        rule_registry: Optional[CorrelationRuleRegistry] = None,
    ) -> None:
        self.db = db
        self.rule_registry = rule_registry or DEFAULT_CORRELATION_RULE_REGISTRY

    # ------------------------------------------------------------------
    # Correlation Evaluation, Persistence & Reconciliation
    # ------------------------------------------------------------------

    def correlate_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        intelligence_run_id: Optional[str] = None,
        rule_ids: Optional[Sequence[str]] = None,
        persist: bool = True,
        max_records: int = MAX_EVIDENCE_LOAD,
    ) -> Tuple[CorrelationExecutionResult, List[CorrelationGroupDraft]]:
        """Evaluate registered correlation rules strictly within a verified (repository_id, snapshot_id)."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)
        if not snapshot_id or not str(snapshot_id).strip():
            raise EntityValidationError("Explicit snapshot_id is required for correlation execution.")

        snapshot = self.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        )
        if snapshot is None:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        if intelligence_run_id:
            irun = self.db.scalar(
                select(RepositoryIntelligenceRun).where(
                    RepositoryIntelligenceRun.id == intelligence_run_id,
                    RepositoryIntelligenceRun.repository_id == repository_id,
                )
            )
            if irun is None:
                raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
            if irun.snapshot_id and irun.snapshot_id != snapshot_id:
                raise EntityValidationError(
                    "Intelligence run snapshot_id does not match target correlation snapshot_id."
                )

        eval_input, total_loaded, rejected_count = self._build_evaluation_input(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            max_records=max_records,
        )

        evaluated_rules, drafts = self.rule_registry.evaluate_all(
            eval_input, rule_ids=rule_ids
        )

        # Deduplicate drafts deterministically by correlation_key
        drafts_by_key: Dict[str, CorrelationGroupDraft] = {}
        for d in drafts:
            drafts_by_key[d.correlation_key] = d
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
                "Correlated snapshot [%s] repo=%s active_groups=%d obsolete=%d rejected_ev=%d",
                snapshot_id,
                repository_id,
                len(ordered_drafts),
                reconciled_obsolete,
                rejected_count,
            )

        memberships_total = sum(len(d.memberships) for d in ordered_drafts)
        summary = CorrelationExecutionResult(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            persisted=persist,
            evaluated_rules=evaluated_rules,
            evidence_considered=total_loaded,
            rejected_evidence_count=rejected_count,
            active_groups_count=len(ordered_drafts),
            reconciled_obsolete_count=reconciled_obsolete,
            memberships_count=memberships_total,
            evaluated_at=now,
        )
        return summary, ordered_drafts

    def correlate_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        persist: bool = True,
    ) -> Tuple[CorrelationExecutionResult, List[CorrelationGroupDraft]]:
        """Run deterministic correlations for an existing RepositoryIntelligenceRun's snapshot."""
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                f"Intelligence run '{intelligence_run_id}' has no resolved snapshot_id yet."
            )
        return self.correlate_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only API Query Helpers (Ownership-Validated, N+1 Free)
    # ------------------------------------------------------------------

    def verify_snapshot_access(self, repository_id: str, snapshot_id: str) -> RepositorySnapshot:
        """Verify repository and snapshot ownership consistently across endpoints."""
        snapshot = self.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        )
        if snapshot is None:
            raise NotFoundError("RepositorySnapshot", snapshot_id)
        return snapshot

    def list_correlations(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        correlation_type: Optional[str] = None,
        source_engine: Optional[str] = None,
        min_confidence: Optional[float] = None,
        status: Optional[str] = CorrelationStatus.ACTIVE.value,
        is_contextual: Optional[bool] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """List persisted CorrelationGroups with memberships for a verified repository snapshot."""
        self.verify_snapshot_access(repository_id, snapshot_id)
        if source_engine:
            validate_source_engine(source_engine)

        filters = [
            CorrelationGroup.repository_id == repository_id,
            CorrelationGroup.snapshot_id == snapshot_id,
        ]
        if status and status.lower() != "all":
            filters.append(CorrelationGroup.status == status.lower())
        if correlation_type:
            filters.append(CorrelationGroup.correlation_type == correlation_type)
        if min_confidence is not None:
            filters.append(CorrelationGroup.confidence >= min_confidence)
        if is_contextual is not None:
            filters.append(CorrelationGroup.is_contextual == is_contextual)

        safe_page = max(1, page)
        safe_page_size = max(1, min(page_size, CORRELATION_BATCH_SIZE))
        offset = (safe_page - 1) * safe_page_size
        order_clauses = (
            CorrelationGroup.is_contextual.asc(),
            desc(CorrelationGroup.confidence),
            CorrelationGroup.correlation_key.asc(),
        )

        # Cross-dialect JSON engine filtering: PostgreSQL/SQLite fast path uses SQL COUNT + LIMIT
        # when source_engine is omitted so large JSON columns are not loaded for unshown pages.
        if not source_engine:
            total = int(
                self.db.scalar(select(func.count(CorrelationGroup.id)).where(*filters)) or 0
            )
            if total == 0:
                return [], 0
            page_rows = list(
                self.db.scalars(
                    select(CorrelationGroup)
                    .where(*filters)
                    .order_by(*order_clauses)
                    .offset(offset)
                    .limit(safe_page_size)
                ).all()
            )
        else:
            rows_all = [
                g
                for g in self.db.scalars(
                    select(CorrelationGroup)
                    .where(*filters)
                    .order_by(*order_clauses)
                ).all()
                if source_engine in (g.source_engines_json or [])
            ]
            total = len(rows_all)
            page_rows = rows_all[offset : offset + safe_page_size]

        if not page_rows:
            return [], total

        return self._hydrate_groups(page_rows), total

    def get_correlation(
        self,
        repository_id: str,
        snapshot_id: str,
        correlation_id: str,
    ) -> Dict[str, Any]:
        """Retrieve one CorrelationGroup strictly scoped to (repository_id, snapshot_id)."""
        self.verify_snapshot_access(repository_id, snapshot_id)
        group = self.db.scalar(
            select(CorrelationGroup).where(
                CorrelationGroup.id == correlation_id,
                CorrelationGroup.repository_id == repository_id,
                CorrelationGroup.snapshot_id == snapshot_id,
            )
        )
        if group is None:
            raise NotFoundError("CorrelationGroup", correlation_id)
        return self._hydrate_groups([group])[0]

    def get_correlation_summary(
        self, repository_id: str, snapshot_id: str
    ) -> Dict[str, Any]:
        """Return read-only correlation summary counts per type/tier for a snapshot."""
        self.verify_snapshot_access(repository_id, snapshot_id)
        rows = self.db.execute(
            select(
                CorrelationGroup.status,
                CorrelationGroup.correlation_type,
                CorrelationGroup.confidence_tier,
                CorrelationGroup.is_contextual,
            ).where(
                CorrelationGroup.repository_id == repository_id,
                CorrelationGroup.snapshot_id == snapshot_id,
            )
        ).all()
        by_type: Dict[str, int] = defaultdict(int)
        by_tier: Dict[str, int] = defaultdict(int)
        active_count = 0
        obsolete_count = 0
        contextual_count = 0
        for status_val, corr_type, conf_tier, is_ctx in rows:
            if status_val == CorrelationStatus.ACTIVE.value:
                active_count += 1
                by_type[corr_type] += 1
                by_tier[conf_tier] += 1
                if is_ctx:
                    contextual_count += 1
            elif status_val == CorrelationStatus.OBSOLETE.value:
                obsolete_count += 1
        return {
            "repository_id": repository_id,
            "snapshot_id": snapshot_id,
            "active_groups": active_count,
            "obsolete_groups": obsolete_count,
            "contextual_groups": contextual_count,
            "strong_groups": active_count - contextual_count,
            "groups_by_type": dict(by_type),
            "groups_by_confidence_tier": dict(by_tier),
        }

    # ------------------------------------------------------------------
    # Internal Batched Loading, Validation, Persistence & Reconciliation
    # ------------------------------------------------------------------

    def _build_evaluation_input(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        max_records: int,
    ) -> Tuple[CorrelationEvaluationInput, int, int]:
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
            contract = EvidenceEntityLinkContract(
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
            links_by_evidence[lr.evidence_id].append(contract)
            links_by_entity[lr.entity_id].append(contract)

        evidence_by_id: Dict[str, NormalizedEvidenceContract] = {}
        rejected_count = 0
        for r in ev_rows:
            try:
                loc = SourceLocationContract(**r.location_json) if r.location_json else None
                prov = EvidenceProvenanceContract(**(r.provenance_json or {}))
                if prov.link_status != ProvenanceLinkStatus.VERIFIED:
                    rejected_count += 1
                    continue
                ev_contract = NormalizedEvidenceContract(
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
                validate_normalized_evidence(ev_contract)
                if ev_contract.repository_id != repository_id or ev_contract.snapshot_id != snapshot_id:
                    rejected_count += 1
                    continue
                evidence_by_id[ev_contract.id] = ev_contract
            except Exception:
                rejected_count += 1

        # Load verified ArchitectureRun graph edges strictly for this snapshot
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
        external_edges = list(graph.get("external_edges") or [])
        internal_edges = list(graph.get("internal_edges") or [])

        return (
            CorrelationEvaluationInput(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id,
                entities_by_id=entities_by_id,
                evidence_by_id=evidence_by_id,
                links_by_evidence=links_by_evidence,
                links_by_entity=links_by_entity,
                external_edges=external_edges,
                internal_edges=internal_edges,
            ),
            len(ev_rows),
            rejected_count,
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
        drafts: List[CorrelationGroupDraft],
        evaluated_at: datetime,
        reconcile_obsolete: bool,
    ) -> int:
        active_keys: Set[str] = {d.correlation_key for d in drafts}
        group_rows: List[Dict[str, Any]] = []
        membership_rows: List[Dict[str, Any]] = []

        for d in drafts:
            group_id = derive_correlation_group_id(
                repository_id=d.repository_id,
                snapshot_id=d.snapshot_id,
                correlation_key=d.correlation_key,
            )
            unique_evs = {m.evidence_id for m in d.memberships}
            unique_ents = {m.entity_id for m in d.memberships}
            group_rows.append(
                {
                    "id": group_id,
                    "repository_id": d.repository_id,
                    "snapshot_id": d.snapshot_id,
                    "intelligence_run_id": d.intelligence_run_id,
                    "correlation_key": d.correlation_key,
                    "correlation_type": d.correlation_type.value,
                    "title": d.title,
                    "status": CorrelationStatus.ACTIVE.value,
                    "is_contextual": d.is_contextual,
                    "confidence": d.confidence,
                    "confidence_tier": d.confidence_tier.value,
                    "confidence_method": d.confidence_method,
                    "confidence_factors_json": d.confidence_factors,
                    "explanation": d.explanation,
                    "limitations": d.limitations,
                    "rule_id": d.rule_id,
                    "rule_version": d.rule_version,
                    "source_engines_json": d.source_engines,
                    "evidence_count": len(unique_evs),
                    "entity_count": len(unique_ents),
                    "metadata_json": d.metadata,
                    "last_evaluated_at": evaluated_at,
                    "created_at": evaluated_at,
                    "updated_at": evaluated_at,
                }
            )
            for m in d.memberships:
                mem_id = derive_correlation_membership_id(
                    correlation_group_id=group_id,
                    evidence_id=m.evidence_id,
                    entity_id=m.entity_id,
                    relationship_role=m.relationship_role,
                )
                membership_rows.append(
                    {
                        "id": mem_id,
                        "correlation_group_id": group_id,
                        "repository_id": d.repository_id,
                        "snapshot_id": d.snapshot_id,
                        "evidence_id": m.evidence_id,
                        "entity_id": m.entity_id,
                        "relationship_role": m.relationship_role.value,
                        "relationship_explanation": m.relationship_explanation,
                        "provenance_reference_json": m.provenance_reference,
                        "status": CorrelationStatus.ACTIVE.value,
                        "created_at": evaluated_at,
                        "updated_at": evaluated_at,
                    }
                )

        try:
            if self._is_postgresql():
                self._upsert_postgresql(group_rows=group_rows, membership_rows=membership_rows)
            else:
                self._upsert_generic(group_rows=group_rows, membership_rows=membership_rows)

            obsolete_count = 0
            if reconcile_obsolete:
                obsolete_ids = list(
                    self.db.scalars(
                        select(CorrelationGroup.id).where(
                            CorrelationGroup.repository_id == repository_id,
                            CorrelationGroup.snapshot_id == snapshot_id,
                            CorrelationGroup.status == CorrelationStatus.ACTIVE.value,
                            CorrelationGroup.correlation_key.notin_(active_keys)
                            if active_keys
                            else True,
                        )
                    ).all()
                )
                if obsolete_ids:
                    obsolete_count = len(obsolete_ids)
                    for start in range(0, len(obsolete_ids), CORRELATION_BATCH_SIZE):
                        batch_ids = obsolete_ids[start : start + CORRELATION_BATCH_SIZE]
                        self.db.execute(
                            update(CorrelationGroup)
                            .where(CorrelationGroup.id.in_(batch_ids))
                            .values(
                                status=CorrelationStatus.OBSOLETE.value,
                                last_evaluated_at=evaluated_at,
                                updated_at=evaluated_at,
                            )
                        )
                        self.db.execute(
                            update(CorrelationMembership)
                            .where(CorrelationMembership.correlation_group_id.in_(batch_ids))
                            .values(
                                status=CorrelationStatus.OBSOLETE.value,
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
        group_rows: List[Dict[str, Any]],
        membership_rows: List[Dict[str, Any]],
    ) -> None:
        for start in range(0, len(group_rows), CORRELATION_BATCH_SIZE):
            chunk = group_rows[start : start + CORRELATION_BATCH_SIZE]
            stmt = postgresql.insert(CorrelationGroup).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_corr_group_identity",
                set_={
                    "intelligence_run_id": func.coalesce(
                        stmt.excluded.intelligence_run_id,
                        CorrelationGroup.intelligence_run_id,
                    ),
                    "status": stmt.excluded.status,
                    "confidence": stmt.excluded.confidence,
                    "confidence_tier": stmt.excluded.confidence_tier,
                    "confidence_factors_json": stmt.excluded.confidence_factors_json,
                    "explanation": stmt.excluded.explanation,
                    "limitations": stmt.excluded.limitations,
                    "source_engines_json": stmt.excluded.source_engines_json,
                    "evidence_count": stmt.excluded.evidence_count,
                    "entity_count": stmt.excluded.entity_count,
                    "metadata_json": stmt.excluded.metadata_json,
                    "last_evaluated_at": stmt.excluded.last_evaluated_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

        for start in range(0, len(membership_rows), CORRELATION_BATCH_SIZE):
            chunk = membership_rows[start : start + CORRELATION_BATCH_SIZE]
            stmt = postgresql.insert(CorrelationMembership).values(chunk)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_corr_membership_edge",
                set_={
                    "status": stmt.excluded.status,
                    "relationship_explanation": stmt.excluded.relationship_explanation,
                    "provenance_reference_json": stmt.excluded.provenance_reference_json,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

    def _upsert_generic(
        self,
        *,
        group_rows: List[Dict[str, Any]],
        membership_rows: List[Dict[str, Any]],
    ) -> None:
        g_ids = [r["id"] for r in group_rows]
        existing_groups: Dict[str, CorrelationGroup] = {}
        for start in range(0, len(g_ids), CORRELATION_BATCH_SIZE):
            for row in self.db.scalars(
                select(CorrelationGroup).where(
                    CorrelationGroup.id.in_(g_ids[start : start + CORRELATION_BATCH_SIZE])
                )
            ).all():
                existing_groups[row.id] = row

        for r in group_rows:
            existing = existing_groups.get(r["id"])
            if existing is None:
                self.db.add(CorrelationGroup(**r))
            else:
                if r["intelligence_run_id"]:
                    existing.intelligence_run_id = r["intelligence_run_id"]
                existing.status = r["status"]
                existing.confidence = r["confidence"]
                existing.confidence_tier = r["confidence_tier"]
                existing.confidence_factors_json = r["confidence_factors_json"]
                existing.explanation = r["explanation"]
                existing.limitations = r["limitations"]
                existing.source_engines_json = r["source_engines_json"]
                existing.evidence_count = r["evidence_count"]
                existing.entity_count = r["entity_count"]
                existing.metadata_json = r["metadata_json"]
                existing.last_evaluated_at = r["last_evaluated_at"]
                existing.updated_at = r["updated_at"]

        m_ids = [r["id"] for r in membership_rows]
        existing_mems: Dict[str, CorrelationMembership] = {}
        for start in range(0, len(m_ids), CORRELATION_BATCH_SIZE):
            for row in self.db.scalars(
                select(CorrelationMembership).where(
                    CorrelationMembership.id.in_(m_ids[start : start + CORRELATION_BATCH_SIZE])
                )
            ).all():
                existing_mems[row.id] = row

        for r in membership_rows:
            existing = existing_mems.get(r["id"])
            if existing is None:
                self.db.add(CorrelationMembership(**r))
            else:
                existing.status = r["status"]
                existing.relationship_explanation = r["relationship_explanation"]
                existing.provenance_reference_json = r["provenance_reference_json"]
                existing.updated_at = r["updated_at"]

    def _hydrate_groups(self, groups: List[CorrelationGroup]) -> List[Dict[str, Any]]:
        group_ids = [g.id for g in groups]
        mem_rows = list(
            self.db.execute(
                select(
                    CorrelationMembership,
                    IntelligenceEvidence,
                    IntelligenceEntity,
                )
                .join(IntelligenceEvidence, IntelligenceEvidence.id == CorrelationMembership.evidence_id)
                .join(IntelligenceEntity, IntelligenceEntity.id == CorrelationMembership.entity_id)
                .where(CorrelationMembership.correlation_group_id.in_(group_ids))
                .order_by(
                    CorrelationMembership.evidence_id.asc(),
                    CorrelationMembership.entity_id.asc(),
                    CorrelationMembership.relationship_role.asc(),
                )
            ).all()
        )
        members_by_group: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for mem, ev, ent in mem_rows:
            members_by_group[mem.correlation_group_id].append(
                {
                    "id": mem.id,
                    "correlation_group_id": mem.correlation_group_id,
                    "evidence_id": mem.evidence_id,
                    "entity_id": mem.entity_id,
                    "relationship_role": mem.relationship_role,
                    "relationship_explanation": mem.relationship_explanation,
                    "provenance_reference": dict(mem.provenance_reference_json or {}),
                    "status": mem.status,
                    "evidence_title": ev.title,
                    "evidence_category": ev.evidence_category,
                    "source_engine": ev.source_engine,
                    "severity": ev.severity,
                    "original_severity": ev.original_severity,
                    "location": ev.location_json,
                    "entity_type": ent.entity_type,
                    "entity_display_name": ent.display_name,
                    "entity_canonical_key": ent.canonical_key,
                    "entity_normalized_path": ent.normalized_path,
                }
            )

        out: List[Dict[str, Any]] = []
        for g in groups:
            out.append(
                {
                    "id": g.id,
                    "repository_id": g.repository_id,
                    "snapshot_id": g.snapshot_id,
                    "intelligence_run_id": g.intelligence_run_id,
                    "correlation_key": g.correlation_key,
                    "correlation_type": g.correlation_type,
                    "title": g.title,
                    "status": g.status,
                    "is_contextual": g.is_contextual,
                    "confidence": g.confidence,
                    "confidence_tier": g.confidence_tier,
                    "confidence_method": g.confidence_method,
                    "confidence_factors": dict(g.confidence_factors_json or {}),
                    "explanation": g.explanation,
                    "limitations": g.limitations,
                    "rule_id": g.rule_id,
                    "rule_version": g.rule_version,
                    "source_engines": list(g.source_engines_json or []),
                    "evidence_count": g.evidence_count,
                    "entity_count": g.entity_count,
                    "metadata": dict(g.metadata_json or {}),
                    "last_evaluated_at": g.last_evaluated_at,
                    "created_at": g.created_at,
                    "updated_at": g.updated_at,
                    "memberships": members_by_group.get(g.id, []),
                }
            )
        return out
