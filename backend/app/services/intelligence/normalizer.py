"""Orchestrating Normalization Pipeline & Idempotent Persistence Service (Phase 5.1)."""

from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.models.base import Repository, RepositoryFile, RepositorySnapshot
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import (
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceEvidenceEntity,
    REPOSITORY_SCOPE_SENTINEL,
)
from backend.app.services.intelligence.adapters import (
    AdapterContext,
    DEFAULT_ENGINE_ADAPTERS,
    EngineNormalizationAdapter,
)
from backend.app.services.intelligence.contracts import (
    EvidenceEntityLinkContract,
    EvidenceProvenanceContract,
    NormalizationBatchResult,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    RejectedRecordDetail,
    SourceEngine,
    SourceLocationContract,
)
from backend.app.services.intelligence.entities import (
    build_file_entity,
    build_repository_entity,
    build_snapshot_entity,
)
from backend.app.services.intelligence.validation import (
    validate_normalized_entity,
    validate_normalized_evidence,
    validate_source_engine,
)

# Maps SourceEngine -> IntelligenceRunStep capability & result_ref entity ID key
_ENGINE_TO_CAPABILITY: Dict[SourceEngine, Tuple[str, str]] = {
    SourceEngine.STATIC_ANALYSIS: ("analysis.static", "analysis_run_id"),
    SourceEngine.DEPENDENCY_ANALYSIS: ("dependency.scan", "dependency_run_id"),
    SourceEngine.ARCHITECTURE_ANALYSIS: ("architecture.analyze", "architecture_run_id"),
    SourceEngine.CODEBASE_HEALTH: ("health.assess", "assessment_id"),
    SourceEngine.CICD_AUDIT: ("cicd.audit", "audit_id"),
    SourceEngine.CODE_INDEXING: ("search.index", "index_run_id"),
}

PERSIST_BATCH_SIZE = 250


class IntelligenceNormalizationPipeline:
    """Reusable pipeline converting persisted engine outputs into normalized Intelligence Domain rows."""

    def __init__(
        self,
        db: Session,
        adapters: Optional[Dict[SourceEngine, EngineNormalizationAdapter]] = None,
    ) -> None:
        self.db = db
        self.adapters = dict(adapters or DEFAULT_ENGINE_ADAPTERS)

    # ------------------------------------------------------------------
    # Public Normalization API
    # ------------------------------------------------------------------

    def normalize_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        engines: Optional[Sequence[SourceEngine | str]] = None,
        intelligence_run_id: Optional[str] = None,
        include_file_inventory: bool = True,
        persist: bool = True,
        max_records_per_engine: int = 2000,
    ) -> NormalizationBatchResult:
        """Normalize all supported persisted records for a verified (repository_id, snapshot_id)."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)

        if not snapshot_id or not str(snapshot_id).strip():
            raise EntityValidationError("Explicit snapshot_id is required; latest snapshot is never assumed.")

        snapshot = self.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        )
        if snapshot is None:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        selected_engines = self._resolve_engines(engines)
        step_hints = self._load_intelligence_run_hints(repository_id, snapshot_id, intelligence_run_id)

        entities_by_id: Dict[str, NormalizedEntityContract] = {}
        evidence_by_id: Dict[str, NormalizedEvidenceContract] = {}
        links_by_id: Dict[str, EvidenceEntityLinkContract] = {}
        rejected: List[RejectedRecordDetail] = []

        now = datetime.now(timezone.utc)

        # 1. Baseline Repository, Snapshot, and optionally RepositoryFile entities
        repo_entity = build_repository_entity(
            repository_id=repo.id,
            name=repo.name,
            source_type=repo.source_type,
            timestamp=now,
        )
        entities_by_id[repo_entity.id] = repo_entity

        snap_entity = build_snapshot_entity(
            repository_id=repo.id,
            snapshot_id=snapshot.id,
            branch=snapshot.branch,
            commit_sha=snapshot.commit_sha,
            metadata={
                "status": snapshot.status,
                "file_count": snapshot.file_count,
                "source_file_count": snapshot.source_file_count,
            },
            timestamp=now,
        )
        entities_by_id[snap_entity.id] = snap_entity

        if include_file_inventory:
            inv_files = list(
                self.db.scalars(
                    select(RepositoryFile)
                    .where(RepositoryFile.snapshot_id == snapshot.id)
                    .order_by(RepositoryFile.relative_path)
                    .limit(max_records_per_engine)
                ).all()
            )
            for rf in inv_files:
                try:
                    fe = build_file_entity(
                        repository_id=repo.id,
                        snapshot_id=snapshot.id,
                        file_path=rf.relative_path,
                        language=rf.language,
                        source_record_id=rf.id,
                        source_record_type="RepositoryFile",
                        metadata={
                            "extension": rf.extension,
                            "category": rf.category,
                            "line_count": rf.line_count,
                            "sha256": rf.sha256,
                            "is_source_file": rf.is_source_file,
                        },
                        timestamp=now,
                    )
                    entities_by_id[fe.id] = fe
                except EntityValidationError as exc:
                    rejected.append(
                        RejectedRecordDetail(
                            source_engine="repository_inventory",
                            source_record_type="RepositoryFile",
                            source_record_id=getattr(rf, "id", None),
                            reason_code="validation_error",
                            message=exc.message,
                        )
                    )

        # 2. Execute each engine adapter cleanly & validate outputs
        processed_engines: List[SourceEngine] = []
        for engine in selected_engines:
            adapter = self.adapters.get(engine)
            if adapter is None:
                raise EntityValidationError(f"No normalization adapter registered for '{engine.value}'.")

            child_job_id, source_run_id = step_hints.get(engine, (None, None))
            ctx = AdapterContext(
                db=self.db,
                repository_id=repo.id,
                snapshot_id=snapshot.id,
                intelligence_run_id=intelligence_run_id,
                child_job_id=child_job_id,
                source_run_id=source_run_id,
                max_records=max_records_per_engine,
            )
            extracted = adapter.extract(ctx)
            processed_engines.append(engine)

            for ent in extracted.entities:
                validate_normalized_entity(ent)
                if ent.id not in entities_by_id:
                    entities_by_id[ent.id] = ent

            for ev in extracted.evidence:
                validate_normalized_evidence(ev)
                evidence_by_id[ev.id] = ev

            for lk in extracted.links:
                if lk.entity_id not in entities_by_id:
                    rejected.append(
                        RejectedRecordDetail(
                            source_engine=engine.value,
                            source_record_type="EvidenceEntityLink",
                            source_record_id=lk.id,
                            reason_code="dangling_entity_reference",
                            message=f"Link {lk.id} referenced missing entity {lk.entity_id}.",
                        )
                    )
                    continue
                links_by_id[lk.id] = lk

            rejected.extend(extracted.rejected_records)

        # Attach filtered validated links back onto normalized evidence contracts
        links_per_ev: Dict[str, List[EvidenceEntityLinkContract]] = {}
        for lk in links_by_id.values():
            links_per_ev.setdefault(lk.evidence_id, []).append(lk)

        final_evidence = [
            ev.model_copy(update={"entity_references": links_per_ev.get(ev.id, [])})
            for ev in evidence_by_id.values()
        ]
        final_entities = list(entities_by_id.values())
        final_links = list(links_by_id.values())

        if persist:
            self._persist_batch(
                entities=final_entities,
                evidence=final_evidence,
                links=final_links,
            )

        return NormalizationBatchResult(
            repository_id=repo.id,
            snapshot_id=snapshot.id,
            intelligence_run_id=intelligence_run_id,
            persisted=persist,
            entities_normalized=len(final_entities),
            evidence_normalized=len(final_evidence),
            links_normalized=len(final_links),
            rejected_count=len(rejected),
            engines_processed=processed_engines,
            entities=final_entities,
            evidence=final_evidence,
            links=final_links,
            rejected_records=rejected,
        )

    def normalize_intelligence_run(
        self,
        intelligence_run_id: str,
        *,
        persist: bool = True,
        include_file_inventory: bool = True,
    ) -> NormalizationBatchResult:
        """Normalize all completed capabilities linked to an existing RepositoryIntelligenceRun."""
        run = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if not run.snapshot_id:
            raise EntityValidationError(
                f"Intelligence run '{intelligence_run_id}' has no resolved snapshot_id yet."
            )
        return self.normalize_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            include_file_inventory=include_file_inventory,
            persist=persist,
        )

    # ------------------------------------------------------------------
    # Read-Only Query Helpers
    # ------------------------------------------------------------------

    def get_snapshot_summary(self, repository_id: str, snapshot_id: str) -> Dict[str, object]:
        """Return persisted entity/evidence/link counts for a verified repository snapshot."""
        snapshot = self.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        )
        if snapshot is None:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        entity_counts = dict(
            self.db.execute(
                select(IntelligenceEntity.entity_type, func.count(IntelligenceEntity.id))
                .where(
                    IntelligenceEntity.repository_id == repository_id,
                    (IntelligenceEntity.snapshot_id == snapshot_id)
                    | (IntelligenceEntity.snapshot_id.is_(None)),
                )
                .group_by(IntelligenceEntity.entity_type)
            ).all()
        )
        engine_counts = dict(
            self.db.execute(
                select(IntelligenceEvidence.source_engine, func.count(IntelligenceEvidence.id))
                .where(
                    IntelligenceEvidence.repository_id == repository_id,
                    IntelligenceEvidence.snapshot_id == snapshot_id,
                )
                .group_by(IntelligenceEvidence.source_engine)
            ).all()
        )
        category_counts = dict(
            self.db.execute(
                select(IntelligenceEvidence.evidence_category, func.count(IntelligenceEvidence.id))
                .where(
                    IntelligenceEvidence.repository_id == repository_id,
                    IntelligenceEvidence.snapshot_id == snapshot_id,
                )
                .group_by(IntelligenceEvidence.evidence_category)
            ).all()
        )
        links_total = int(
            self.db.scalar(
                select(func.count(IntelligenceEvidenceEntity.id)).where(
                    IntelligenceEvidenceEntity.repository_id == repository_id,
                    IntelligenceEvidenceEntity.snapshot_id == snapshot_id,
                )
            )
            or 0
        )

        return {
            "repository_id": repository_id,
            "snapshot_id": snapshot_id,
            "entities_total": sum(int(v) for v in entity_counts.values()),
            "evidence_total": sum(int(v) for v in engine_counts.values()),
            "links_total": links_total,
            "entities_by_type": {k: int(v) for k, v in entity_counts.items()},
            "evidence_by_engine": {k: int(v) for k, v in engine_counts.items()},
            "evidence_by_category": {k: int(v) for k, v in category_counts.items()},
        }

    def list_persisted_entities(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        entity_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[NormalizedEntityContract], int]:
        """Query persisted normalized entities scoped strictly to repository and snapshot."""
        stmt = select(IntelligenceEntity).where(
            IntelligenceEntity.repository_id == repository_id,
            (IntelligenceEntity.snapshot_id == snapshot_id)
            | (IntelligenceEntity.snapshot_id.is_(None)),
        )
        count_stmt = select(func.count(IntelligenceEntity.id)).where(
            IntelligenceEntity.repository_id == repository_id,
            (IntelligenceEntity.snapshot_id == snapshot_id)
            | (IntelligenceEntity.snapshot_id.is_(None)),
        )
        if entity_type:
            stmt = stmt.where(IntelligenceEntity.entity_type == entity_type)
            count_stmt = count_stmt.where(IntelligenceEntity.entity_type == entity_type)

        total = int(self.db.scalar(count_stmt) or 0)
        offset = (max(1, page) - 1) * page_size
        rows = list(
            self.db.scalars(
                stmt.order_by(IntelligenceEntity.entity_type, IntelligenceEntity.canonical_key)
                .offset(offset)
                .limit(page_size)
            ).all()
        )
        return [
            NormalizedEntityContract(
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
            for r in rows
        ], total

    def list_persisted_evidence(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        source_engine: Optional[str] = None,
        evidence_category: Optional[str] = None,
        entity_id: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Tuple[List[NormalizedEvidenceContract], int]:
        """Query persisted normalized evidence with provenance & entity links."""
        if source_engine:
            validate_source_engine(source_engine)

        base_filters = [
            IntelligenceEvidence.repository_id == repository_id,
            IntelligenceEvidence.snapshot_id == snapshot_id,
        ]
        if source_engine:
            base_filters.append(IntelligenceEvidence.source_engine == source_engine)
        if evidence_category:
            base_filters.append(IntelligenceEvidence.evidence_category == evidence_category)
        if entity_id:
            ev_ids_subq = select(IntelligenceEvidenceEntity.evidence_id).where(
                IntelligenceEvidenceEntity.entity_id == entity_id,
                IntelligenceEvidenceEntity.repository_id == repository_id,
                IntelligenceEvidenceEntity.snapshot_id == snapshot_id,
            )
            base_filters.append(IntelligenceEvidence.id.in_(ev_ids_subq))

        total = int(
            self.db.scalar(select(func.count(IntelligenceEvidence.id)).where(*base_filters)) or 0
        )
        offset = (max(1, page) - 1) * page_size
        rows = list(
            self.db.scalars(
                select(IntelligenceEvidence)
                .where(*base_filters)
                .order_by(IntelligenceEvidence.source_engine, IntelligenceEvidence.created_at, IntelligenceEvidence.id)
                .offset(offset)
                .limit(page_size)
            ).all()
        )
        if not rows:
            return [], total

        ev_ids = [r.id for r in rows]
        link_rows = list(
            self.db.execute(
                select(
                    IntelligenceEvidenceEntity,
                    IntelligenceEntity.entity_type,
                    IntelligenceEntity.canonical_key,
                )
                .join(IntelligenceEntity, IntelligenceEntity.id == IntelligenceEvidenceEntity.entity_id)
                .where(
                    IntelligenceEvidenceEntity.evidence_id.in_(ev_ids),
                    IntelligenceEvidenceEntity.repository_id == repository_id,
                    IntelligenceEvidenceEntity.snapshot_id == snapshot_id,
                )
            ).all()
        )
        links_by_ev: Dict[str, List[EvidenceEntityLinkContract]] = {}
        for link_row, ent_type, canonical_key in link_rows:
            links_by_ev.setdefault(link_row.evidence_id, []).append(
                EvidenceEntityLinkContract(
                    id=link_row.id,
                    evidence_id=link_row.evidence_id,
                    entity_id=link_row.entity_id,
                    entity_type=ent_type,
                    canonical_key=canonical_key,
                    relationship_type=link_row.relationship_type,
                    source_reference=dict(link_row.source_reference_json or {}),
                    confidence=link_row.confidence,
                    metadata=dict(link_row.metadata_json or {}),
                    created_at=link_row.created_at,
                )
            )

        out: List[NormalizedEvidenceContract] = []
        for r in rows:
            loc = SourceLocationContract(**r.location_json) if r.location_json else None
            prov = EvidenceProvenanceContract(**(r.provenance_json or {}))
            out.append(
                NormalizedEvidenceContract(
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
                    entity_references=links_by_ev.get(r.id, []),
                    location=loc,
                    metadata=dict(r.metadata_json or {}),
                    provenance=prov,
                    source_created_at=r.source_created_at,
                    normalized_at=r.normalized_at,
                    schema_version=r.schema_version,
                )
            )
        return out, total

    # ------------------------------------------------------------------
    # Internal Resolution & Batched Idempotent Persistence
    # ------------------------------------------------------------------

    def _resolve_engines(
        self, engines: Optional[Sequence[SourceEngine | str]]
    ) -> List[SourceEngine]:
        if not engines:
            return list(SourceEngine)
        resolved: List[SourceEngine] = []
        for item in engines:
            eng = validate_source_engine(item)
            if eng not in resolved:
                resolved.append(eng)
        return resolved

    def _load_intelligence_run_hints(
        self,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
    ) -> Dict[SourceEngine, Tuple[Optional[str], Optional[str]]]:
        if not intelligence_run_id:
            return {}
        run = self.db.scalar(
            select(RepositoryIntelligenceRun).where(
                RepositoryIntelligenceRun.id == intelligence_run_id,
                RepositoryIntelligenceRun.repository_id == repository_id,
            )
        )
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", intelligence_run_id)
        if run.snapshot_id and run.snapshot_id != snapshot_id:
            raise EntityValidationError(
                "Intelligence run snapshot_id does not match requested snapshot_id."
            )

        steps_by_cap = {s.capability: s for s in (run.steps or [])}
        hints: Dict[SourceEngine, Tuple[Optional[str], Optional[str]]] = {}
        for engine, (cap, ref_key) in _ENGINE_TO_CAPABILITY.items():
            step = steps_by_cap.get(cap)
            if step is None:
                continue
            ref_id = None
            if isinstance(step.result_ref_json, dict):
                val = step.result_ref_json.get(ref_key)
                if isinstance(val, str) and val:
                    ref_id = val
            hints[engine] = (step.job_id, ref_id)
        return hints

    def _is_postgresql(self) -> bool:
        try:
            bind = self.db.get_bind()
            return bind is not None and bind.dialect.name == "postgresql"
        except Exception:
            return False

    def _persist_batch(
        self,
        *,
        entities: List[NormalizedEntityContract],
        evidence: List[NormalizedEvidenceContract],
        links: List[EvidenceEntityLinkContract],
    ) -> None:
        try:
            if self._is_postgresql():
                self._persist_postgresql_upsert(entities=entities, evidence=evidence, links=links)
            else:
                self._persist_generic_batch(entities=entities, evidence=evidence, links=links)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _persist_postgresql_upsert(
        self,
        *,
        entities: List[NormalizedEntityContract],
        evidence: List[NormalizedEvidenceContract],
        links: List[EvidenceEntityLinkContract],
    ) -> None:
        # 1. Upsert entities using native PostgreSQL ON CONFLICT DO UPDATE (concurrency-safe)
        for start in range(0, len(entities), PERSIST_BATCH_SIZE):
            chunk = entities[start : start + PERSIST_BATCH_SIZE]
            rows = [
                {
                    "id": e.id,
                    "repository_id": e.repository_id,
                    "snapshot_id": e.snapshot_id,
                    "snapshot_scope_key": e.snapshot_id or REPOSITORY_SCOPE_SENTINEL,
                    "entity_type": e.entity_type.value,
                    "canonical_key": e.canonical_key,
                    "display_name": e.display_name,
                    "normalized_path": e.normalized_path,
                    "language": e.language,
                    "metadata_json": e.metadata,
                    "source_reference_json": e.source_reference,
                    "created_at": e.created_at,
                    "updated_at": e.updated_at,
                }
                for e in chunk
            ]
            stmt = postgresql.insert(IntelligenceEntity).values(rows)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_intel_entity_identity",
                set_={
                    "display_name": stmt.excluded.display_name,
                    "normalized_path": stmt.excluded.normalized_path,
                    "language": stmt.excluded.language,
                    "metadata_json": stmt.excluded.metadata_json,
                    "source_reference_json": stmt.excluded.source_reference_json,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

        # 2. Upsert evidence records without overwriting original creation timestamps or original records
        for start in range(0, len(evidence), PERSIST_BATCH_SIZE):
            chunk = evidence[start : start + PERSIST_BATCH_SIZE]
            rows = [
                {
                    "id": ev.id,
                    "evidence_key": ev.evidence_key,
                    "repository_id": ev.repository_id,
                    "snapshot_id": ev.snapshot_id,
                    "source_engine": ev.source_engine.value,
                    "source_record_type": ev.source_record_type,
                    "source_record_id": ev.source_record_id,
                    "source_run_id": ev.provenance.source_run_id,
                    "intelligence_run_id": ev.provenance.intelligence_run_id,
                    "child_job_id": ev.provenance.child_job_id,
                    "evidence_category": ev.evidence_category.value,
                    "title": ev.title,
                    "description": ev.description,
                    "severity": ev.severity.value if ev.severity else None,
                    "original_severity": ev.original_severity,
                    "severity_mapping_rule": ev.severity_mapping_rule,
                    "location_json": ev.location.model_dump(mode="json") if ev.location else None,
                    "metadata_json": ev.metadata,
                    "provenance_json": ev.provenance.model_dump(mode="json"),
                    "source_created_at": ev.source_created_at,
                    "normalized_at": ev.normalized_at,
                    "normalizer_version": ev.provenance.normalizer_version,
                    "schema_version": ev.schema_version,
                    "created_at": ev.normalized_at,
                    "updated_at": ev.normalized_at,
                }
                for ev in chunk
            ]
            stmt = postgresql.insert(IntelligenceEvidence).values(rows)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_intel_evidence_key",
                set_={
                    "intelligence_run_id": func.coalesce(
                        stmt.excluded.intelligence_run_id, IntelligenceEvidence.intelligence_run_id
                    ),
                    "child_job_id": func.coalesce(
                        stmt.excluded.child_job_id, IntelligenceEvidence.child_job_id
                    ),
                    "metadata_json": stmt.excluded.metadata_json,
                    "provenance_json": stmt.excluded.provenance_json,
                    "normalized_at": stmt.excluded.normalized_at,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.db.execute(stmt)

        # 3. Insert missing evidence-entity association rows idempotently
        ev_lookup = {ev.id: ev for ev in evidence}
        for start in range(0, len(links), PERSIST_BATCH_SIZE):
            chunk = links[start : start + PERSIST_BATCH_SIZE]
            rows = []
            for lk in chunk:
                ev = ev_lookup.get(lk.evidence_id)
                if ev is None:
                    continue
                rows.append(
                    {
                        "id": lk.id,
                        "evidence_id": lk.evidence_id,
                        "entity_id": lk.entity_id,
                        "repository_id": ev.repository_id,
                        "snapshot_id": ev.snapshot_id,
                        "relationship_type": lk.relationship_type.value,
                        "source_reference_json": lk.source_reference,
                        "confidence": lk.confidence,
                        "metadata_json": lk.metadata,
                        "created_at": lk.created_at,
                        "updated_at": lk.created_at,
                    }
                )
            if not rows:
                continue
            stmt = postgresql.insert(IntelligenceEvidenceEntity).values(rows)
            stmt = stmt.on_conflict_do_nothing(constraint="uq_intel_ev_entity_rel")
            self.db.execute(stmt)

    def _persist_generic_batch(
        self,
        *,
        entities: List[NormalizedEntityContract],
        evidence: List[NormalizedEvidenceContract],
        links: List[EvidenceEntityLinkContract],
    ) -> None:
        # Prefetch existing IDs cleanly in batches to avoid N+1 SQLite/generic queries
        ent_ids = [e.id for e in entities]
        existing_entities: Dict[str, IntelligenceEntity] = {}
        for start in range(0, len(ent_ids), PERSIST_BATCH_SIZE):
            for row in self.db.scalars(
                select(IntelligenceEntity).where(IntelligenceEntity.id.in_(ent_ids[start : start + PERSIST_BATCH_SIZE]))
            ).all():
                existing_entities[row.id] = row

        for e in entities:
            existing = existing_entities.get(e.id)
            if existing is None:
                self.db.add(
                    IntelligenceEntity(
                        id=e.id,
                        repository_id=e.repository_id,
                        snapshot_id=e.snapshot_id,
                        snapshot_scope_key=e.snapshot_id or REPOSITORY_SCOPE_SENTINEL,
                        entity_type=e.entity_type.value,
                        canonical_key=e.canonical_key,
                        display_name=e.display_name,
                        normalized_path=e.normalized_path,
                        language=e.language,
                        metadata_json=e.metadata,
                        source_reference_json=e.source_reference,
                        created_at=e.created_at,
                        updated_at=e.updated_at,
                    )
                )
            else:
                existing.display_name = e.display_name
                existing.normalized_path = e.normalized_path
                existing.language = e.language
                existing.metadata_json = e.metadata
                existing.source_reference_json = e.source_reference
                existing.updated_at = e.updated_at

        ev_keys = [ev.evidence_key for ev in evidence]
        existing_evidence: Dict[str, IntelligenceEvidence] = {}
        for start in range(0, len(ev_keys), PERSIST_BATCH_SIZE):
            for row in self.db.scalars(
                select(IntelligenceEvidence).where(
                    IntelligenceEvidence.evidence_key.in_(ev_keys[start : start + PERSIST_BATCH_SIZE])
                )
            ).all():
                existing_evidence[row.evidence_key] = row

        for ev in evidence:
            existing = existing_evidence.get(ev.evidence_key)
            if existing is None:
                self.db.add(
                    IntelligenceEvidence(
                        id=ev.id,
                        evidence_key=ev.evidence_key,
                        repository_id=ev.repository_id,
                        snapshot_id=ev.snapshot_id,
                        source_engine=ev.source_engine.value,
                        source_record_type=ev.source_record_type,
                        source_record_id=ev.source_record_id,
                        source_run_id=ev.provenance.source_run_id,
                        intelligence_run_id=ev.provenance.intelligence_run_id,
                        child_job_id=ev.provenance.child_job_id,
                        evidence_category=ev.evidence_category.value,
                        title=ev.title,
                        description=ev.description,
                        severity=ev.severity.value if ev.severity else None,
                        original_severity=ev.original_severity,
                        severity_mapping_rule=ev.severity_mapping_rule,
                        location_json=ev.location.model_dump(mode="json") if ev.location else None,
                        metadata_json=ev.metadata,
                        provenance_json=ev.provenance.model_dump(mode="json"),
                        source_created_at=ev.source_created_at,
                        normalized_at=ev.normalized_at,
                        normalizer_version=ev.provenance.normalizer_version,
                        schema_version=ev.schema_version,
                        created_at=ev.normalized_at,
                        updated_at=ev.normalized_at,
                    )
                )
            else:
                if ev.provenance.intelligence_run_id:
                    existing.intelligence_run_id = ev.provenance.intelligence_run_id
                if ev.provenance.child_job_id:
                    existing.child_job_id = ev.provenance.child_job_id
                existing.metadata_json = ev.metadata
                existing.provenance_json = ev.provenance.model_dump(mode="json")
                existing.normalized_at = ev.normalized_at
                existing.updated_at = ev.normalized_at

        link_ids = [lk.id for lk in links]
        existing_link_ids = set()
        for start in range(0, len(link_ids), PERSIST_BATCH_SIZE):
            existing_link_ids.update(
                self.db.scalars(
                    select(IntelligenceEvidenceEntity.id).where(
                        IntelligenceEvidenceEntity.id.in_(link_ids[start : start + PERSIST_BATCH_SIZE])
                    )
                ).all()
            )
        ev_lookup = {ev.id: ev for ev in evidence}
        for lk in links:
            if lk.id in existing_link_ids:
                continue
            ev = ev_lookup.get(lk.evidence_id)
            if ev is None:
                continue
            self.db.add(
                IntelligenceEvidenceEntity(
                    id=lk.id,
                    evidence_id=lk.evidence_id,
                    entity_id=lk.entity_id,
                    repository_id=ev.repository_id,
                    snapshot_id=ev.snapshot_id,
                    relationship_type=lk.relationship_type.value,
                    source_reference_json=lk.source_reference,
                    confidence=lk.confidence,
                    metadata_json=lk.metadata,
                    created_at=lk.created_at,
                    updated_at=lk.created_at,
                )
            )
