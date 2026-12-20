"""Adapter normalizing persisted Static Analysis findings into Intelligence Domain records."""

from typing import Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import AnalysisFinding, AnalysisRun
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
    SourceEngine,
)
from backend.app.services.intelligence.entities import build_file_entity
from backend.app.services.intelligence.evidence import (
    build_evidence_entity_link,
    build_normalized_evidence,
)
from backend.app.services.intelligence.provenance import (
    attach_provenance,
    verify_snapshot_ownership,
)
from backend.app.services.intelligence.validation import validate_source_location


class StaticAnalysisAdapter(EngineNormalizationAdapter):
    """Normalizes AnalysisRun + AnalysisFinding rows for a verified snapshot."""

    source_engine = SourceEngine.STATIC_ANALYSIS

    def _resolve_run(self, ctx: AdapterContext) -> Optional[AnalysisRun]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(AnalysisRun).where(
                    AnalysisRun.id == ctx.source_run_id,
                    AnalysisRun.repository_id == ctx.repository_id,
                    AnalysisRun.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.repository_id == ctx.repository_id,
                AnalysisRun.snapshot_id == ctx.snapshot_id,
                AnalysisRun.status == "completed",
            )
            .order_by(desc(AnalysisRun.started_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        run = self._resolve_run(ctx)
        if run is None:
            return acc.build()

        findings = list(
            ctx.db.scalars(
                select(AnalysisFinding)
                .where(
                    AnalysisFinding.analysis_run_id == run.id,
                    AnalysisFinding.repository_id == ctx.repository_id,
                    AnalysisFinding.snapshot_id == ctx.snapshot_id,
                )
                .order_by(AnalysisFinding.file_path, AnalysisFinding.start_line, AnalysisFinding.id)
                .limit(ctx.max_records)
            ).all()
        )
        now = utc_now()

        for finding in findings:
            try:
                verify_snapshot_ownership(
                    expected_repository_id=ctx.repository_id,
                    expected_snapshot_id=ctx.snapshot_id,
                    record_repository_id=finding.repository_id,
                    record_snapshot_id=finding.snapshot_id,
                    source_record_type="AnalysisFinding",
                    source_record_id=finding.id,
                )
                file_entity = acc.add_entity(
                    build_file_entity(
                        repository_id=ctx.repository_id,
                        snapshot_id=ctx.snapshot_id,
                        file_path=finding.file_path,
                        source_record_id=finding.file_path,
                        source_record_type="AnalysisFinding.file_path",
                        timestamp=now,
                    )
                )
                location = validate_source_location(
                    file_path=finding.file_path,
                    start_line=finding.start_line,
                    start_column=finding.start_column,
                    end_line=finding.end_line,
                    end_column=finding.end_column,
                    metadata={"rule_id": finding.rule_id},
                )
                provenance = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="AnalysisFinding",
                    source_record_id=finding.id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=finding.created_at,
                    normalized_at=now,
                )
                evidence = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="AnalysisFinding",
                    source_record_id=finding.id,
                    evidence_category=EvidenceCategory.STATIC_FINDING,
                    title=finding.title or finding.rule_name,
                    description=finding.description or finding.evidence_summary,
                    raw_severity=finding.severity,
                    version_token=finding.fingerprint,
                    location=location,
                    metadata={
                        "rule_id": finding.rule_id,
                        "rule_name": finding.rule_name,
                        "rule_version": finding.rule_version,
                        "category": finding.category,
                        "confidence": finding.confidence,
                        "fingerprint": finding.fingerprint,
                        "evidence_summary": finding.evidence_summary,
                        **(finding.metadata_json or {}),
                    },
                    provenance=provenance,
                    source_created_at=finding.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(evidence)
                acc.add_link(
                    evidence.id,
                    build_evidence_entity_link(
                        evidence=evidence,
                        entity=file_entity,
                        relationship_type=EntityReferenceRole.AFFECTED_FILE,
                        confidence=finding.confidence,
                        created_at=now,
                    ),
                )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="AnalysisFinding",
                    source_record_id=getattr(finding, "id", None),
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
