"""Adapter normalizing Architecture violations, coupling metrics, and dependency cycles."""

from typing import Dict, Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import ArchitectureRun, ArchitectureViolation
from backend.app.services.intelligence.adapters.base import (
    AdapterBundleAccumulator,
    AdapterContext,
    EngineNormalizationAdapter,
    utc_now,
)
from backend.app.services.intelligence.contracts import (
    AdapterExtractionResult,
    EntityReferenceRole,
    EvidenceCategory,
    NormalizedEntityContract,
    SourceEngine,
)
from backend.app.services.intelligence.entities import build_module_entity
from backend.app.services.intelligence.evidence import (
    build_evidence_entity_link,
    build_normalized_evidence,
)
from backend.app.services.intelligence.identity import normalize_repo_relative_path
from backend.app.services.intelligence.provenance import (
    attach_provenance,
    verify_snapshot_ownership,
)
from backend.app.services.intelligence.validation import validate_source_location


class ArchitectureAnalysisAdapter(EngineNormalizationAdapter):
    """Normalizes ArchitectureRun violations, graph modules/coupling, and cycles."""

    source_engine = SourceEngine.ARCHITECTURE_ANALYSIS

    def _resolve_run(self, ctx: AdapterContext) -> Optional[ArchitectureRun]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(ArchitectureRun).where(
                    ArchitectureRun.id == ctx.source_run_id,
                    ArchitectureRun.repository_id == ctx.repository_id,
                    ArchitectureRun.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(ArchitectureRun)
            .where(
                ArchitectureRun.repository_id == ctx.repository_id,
                ArchitectureRun.snapshot_id == ctx.snapshot_id,
                ArchitectureRun.status == "completed",
            )
            .order_by(desc(ArchitectureRun.started_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        run = self._resolve_run(ctx)
        if run is None:
            return acc.build()

        now = utc_now()
        graph = (run.summary_json or {}).get("graph") or {}
        raw_modules = graph.get("modules") or {}
        modules_by_norm_path: Dict[str, NormalizedEntityContract] = {}

        # 1. Grounded Module entities & coupling observations
        for idx, (mod_key, mod_data) in enumerate(raw_modules.items()):
            if idx >= ctx.max_records:
                break
            if not isinstance(mod_data, dict):
                continue
            raw_path = mod_data.get("path") or str(mod_key)
            norm_path = normalize_repo_relative_path(raw_path)
            if not norm_path:
                continue
            try:
                module_entity = acc.add_entity(
                    build_module_entity(
                        repository_id=ctx.repository_id,
                        snapshot_id=ctx.snapshot_id,
                        module_path=norm_path,
                        language=mod_data.get("language"),
                        source_run_id=run.id,
                        metadata={
                            "afferent_coupling": mod_data.get("afferent_coupling"),
                            "efferent_coupling": mod_data.get("efferent_coupling"),
                            "instability": mod_data.get("instability"),
                            "abstractness": mod_data.get("abstractness"),
                        },
                        timestamp=now,
                    )
                )
                modules_by_norm_path[norm_path] = module_entity

                source_rec_id = f"{run.id}:{norm_path}"
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureModule",
                    source_record_id=source_rec_id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=run.completed_at or run.started_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureModule",
                    source_record_id=source_rec_id,
                    evidence_category=EvidenceCategory.ARCHITECTURE_COUPLING_METRIC,
                    title=f"Module Coupling Metrics: {norm_path}",
                    description=(
                        f"Afferent={mod_data.get('afferent_coupling', 0)}, "
                        f"Efferent={mod_data.get('efferent_coupling', 0)}, "
                        f"Instability={mod_data.get('instability', 0)}."
                    ),
                    raw_severity=None,
                    version_token=run.id,
                    location=validate_source_location(file_path=norm_path),
                    metadata={
                        "total_lines": mod_data.get("total_lines"),
                        "classes_count": mod_data.get("classes_count"),
                        "afferent_coupling": mod_data.get("afferent_coupling"),
                        "efferent_coupling": mod_data.get("efferent_coupling"),
                        "instability": mod_data.get("instability"),
                        "abstractness": mod_data.get("abstractness"),
                        "main_sequence_distance": mod_data.get("main_sequence_distance"),
                    },
                    provenance=prov,
                    source_created_at=run.completed_at or run.started_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=module_entity,
                        relationship_type=EntityReferenceRole.PRIMARY_SUBJECT,
                        created_at=now,
                    ),
                )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="ArchitectureModule",
                    source_record_id=f"{run.id}:{raw_path}",
                    reason_code="validation_error",
                    message=exc.message,
                )

        # 2. Grounded Architecture Cycles referencing multiple cycle member modules
        for idx, cyc in enumerate(graph.get("cycles") or []):
            if idx >= ctx.max_records:
                break
            if not isinstance(cyc, dict):
                continue
            cyc_id = str(cyc.get("id") or f"cycle-{idx}")
            raw_mods = [m for m in (cyc.get("modules") or []) if isinstance(m, str)]
            norm_mods = [normalize_repo_relative_path(m) for m in raw_mods]
            valid_mods = [m for m in norm_mods if m]
            if not valid_mods:
                continue
            try:
                source_rec_id = f"{run.id}:{cyc_id}"
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureCycle",
                    source_record_id=source_rec_id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=run.completed_at or run.started_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureCycle",
                    source_record_id=source_rec_id,
                    evidence_category=EvidenceCategory.ARCHITECTURE_CYCLE,
                    title=f"Circular Dependency {cyc_id} ({len(valid_mods)} modules)",
                    description=f"Cyclic import loop involving: {', '.join(valid_mods)}",
                    raw_severity=None,
                    version_token=run.id,
                    location=validate_source_location(
                        file_path=valid_mods[0],
                        metadata={"cycle_modules": valid_mods},
                    ),
                    metadata={
                        "cycle_id": cyc_id,
                        "cycle_length": cyc.get("length", len(valid_mods)),
                        "modules": valid_mods,
                    },
                    provenance=prov,
                    source_created_at=run.completed_at or run.started_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                for m_path in valid_mods:
                    m_entity = modules_by_norm_path.get(m_path)
                    if m_entity is None:
                        m_entity = acc.add_entity(
                            build_module_entity(
                                repository_id=ctx.repository_id,
                                snapshot_id=ctx.snapshot_id,
                                module_path=m_path,
                                source_run_id=run.id,
                                timestamp=now,
                            )
                        )
                        modules_by_norm_path[m_path] = m_entity
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=m_entity,
                            relationship_type=EntityReferenceRole.CYCLE_MEMBER,
                            created_at=now,
                        ),
                    )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="ArchitectureCycle",
                    source_record_id=f"{run.id}:{cyc_id}",
                    reason_code="validation_error",
                    message=exc.message,
                )

        # 3. Persisted ArchitectureViolation rows linking source & target modules
        violations = list(
            ctx.db.scalars(
                select(ArchitectureViolation)
                .where(
                    ArchitectureViolation.architecture_run_id == run.id,
                    ArchitectureViolation.repository_id == ctx.repository_id,
                    ArchitectureViolation.snapshot_id == ctx.snapshot_id,
                )
                .order_by(ArchitectureViolation.source_module, ArchitectureViolation.line_number, ArchitectureViolation.id)
                .limit(ctx.max_records)
            ).all()
        )
        for viol in violations:
            try:
                verify_snapshot_ownership(
                    expected_repository_id=ctx.repository_id,
                    expected_snapshot_id=ctx.snapshot_id,
                    record_repository_id=viol.repository_id,
                    record_snapshot_id=viol.snapshot_id,
                    source_record_type="ArchitectureViolation",
                    source_record_id=viol.id,
                )
                src_norm = normalize_repo_relative_path(viol.source_module)
                tgt_norm = normalize_repo_relative_path(viol.target_module)
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureViolation",
                    source_record_id=viol.id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=viol.created_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="ArchitectureViolation",
                    source_record_id=viol.id,
                    evidence_category=EvidenceCategory.ARCHITECTURE_VIOLATION,
                    title=f"{viol.rule_id}: {viol.violated_boundary}",
                    description=viol.description,
                    raw_severity=viol.severity,
                    version_token=viol.fingerprint,
                    location=validate_source_location(
                        file_path=src_norm or viol.source_module,
                        start_line=viol.line_number,
                        metadata={"target_module": tgt_norm or viol.target_module},
                    ),
                    metadata={
                        "rule_id": viol.rule_id,
                        "policy_id": viol.policy_id,
                        "violated_boundary": viol.violated_boundary,
                        "edge_specifier": viol.edge_specifier,
                        "remediation": viol.remediation,
                        "confidence": viol.confidence,
                        "fingerprint": viol.fingerprint,
                        **(viol.metadata_json or {}),
                    },
                    provenance=prov,
                    source_created_at=viol.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                if src_norm:
                    src_entity = modules_by_norm_path.get(src_norm) or acc.add_entity(
                        build_module_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            module_path=src_norm,
                            source_run_id=run.id,
                            timestamp=now,
                        )
                    )
                    modules_by_norm_path[src_norm] = src_entity
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=src_entity,
                            relationship_type=EntityReferenceRole.SOURCE_MODULE,
                            confidence=viol.confidence,
                            created_at=now,
                        ),
                    )
                if tgt_norm:
                    tgt_entity = modules_by_norm_path.get(tgt_norm) or acc.add_entity(
                        build_module_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            module_path=tgt_norm,
                            source_run_id=run.id,
                            timestamp=now,
                        )
                    )
                    modules_by_norm_path[tgt_norm] = tgt_entity
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=tgt_entity,
                            relationship_type=EntityReferenceRole.TARGET_MODULE,
                            confidence=viol.confidence,
                            created_at=now,
                        ),
                    )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="ArchitectureViolation",
                    source_record_id=getattr(viol, "id", None),
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
