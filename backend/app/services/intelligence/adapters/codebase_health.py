"""Adapter normalizing persisted CodebaseHealthAssessment observations (Phase 5.1)."""

from typing import Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import CodebaseHealthAssessment, RepositorySnapshot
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
from backend.app.services.intelligence.entities import build_snapshot_entity
from backend.app.services.intelligence.evidence import (
    build_evidence_entity_link,
    build_normalized_evidence,
)
from backend.app.services.intelligence.provenance import (
    attach_provenance,
    verify_snapshot_ownership,
)


class CodebaseHealthAdapter(EngineNormalizationAdapter):
    """Normalizes CodebaseHealthAssessment dimensions and recommendations per snapshot."""

    source_engine = SourceEngine.CODEBASE_HEALTH

    def _resolve_assessment(self, ctx: AdapterContext) -> Optional[CodebaseHealthAssessment]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(CodebaseHealthAssessment).where(
                    CodebaseHealthAssessment.id == ctx.source_run_id,
                    CodebaseHealthAssessment.repository_id == ctx.repository_id,
                    CodebaseHealthAssessment.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(CodebaseHealthAssessment)
            .where(
                CodebaseHealthAssessment.repository_id == ctx.repository_id,
                CodebaseHealthAssessment.snapshot_id == ctx.snapshot_id,
            )
            .order_by(desc(CodebaseHealthAssessment.created_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        assessment = self._resolve_assessment(ctx)
        if assessment is None:
            return acc.build()

        now = utc_now()
        try:
            verify_snapshot_ownership(
                expected_repository_id=ctx.repository_id,
                expected_snapshot_id=ctx.snapshot_id,
                record_repository_id=assessment.repository_id,
                record_snapshot_id=assessment.snapshot_id,
                source_record_type="CodebaseHealthAssessment",
                source_record_id=assessment.id,
            )
        except EntityValidationError as exc:
            acc.reject(
                source_record_type="CodebaseHealthAssessment",
                source_record_id=assessment.id,
                reason_code="validation_error",
                message=exc.message,
            )
            return acc.build()

        snapshot = ctx.db.scalar(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == ctx.snapshot_id,
                RepositorySnapshot.repository_id == ctx.repository_id,
            )
        )
        snapshot_entity = acc.add_entity(
            build_snapshot_entity(
                repository_id=ctx.repository_id,
                snapshot_id=ctx.snapshot_id,
                branch=snapshot.branch if snapshot else None,
                commit_sha=snapshot.commit_sha if snapshot else None,
                timestamp=now,
            )
        )

        # 1. Normalize each persisted dimension observation
        dimensions = assessment.dimensions_json or {}
        for dim_key, dim_val in dimensions.items():
            if not isinstance(dim_val, dict):
                continue
            dim_status = dim_val.get("status")
            dim_name = str(dim_val.get("name") or dim_key)
            reasons = dim_val.get("reasons") or []
            src_id = f"{assessment.id}:dim:{dim_key}"
            try:
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="HealthDimension",
                    source_record_id=src_id,
                    source_run_id=assessment.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=assessment.created_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="HealthDimension",
                    source_record_id=src_id,
                    evidence_category=EvidenceCategory.HEALTH_OBSERVATION,
                    title=f"Health Dimension — {dim_name}: {dim_status or 'UNKNOWN'}",
                    description="; ".join(str(r) for r in reasons) if reasons else f"Dimension score: {dim_val.get('score')}",
                    raw_severity=str(dim_status) if dim_status is not None else None,
                    version_token=assessment.scoring_version,
                    location=None,
                    metadata={
                        "dimension_key": dim_key,
                        "score": dim_val.get("score"),
                        "weight": dim_val.get("weight"),
                        "contribution": dim_val.get("contribution"),
                        "metrics": dim_val.get("metrics") or {},
                        "assessment_overall_score": assessment.overall_score,
                        "contributing_runs": {
                            "analysis_run_id": assessment.analysis_run_id,
                            "dependency_run_id": assessment.dependency_run_id,
                            "architecture_run_id": assessment.architecture_run_id,
                        },
                    },
                    provenance=prov,
                    source_created_at=assessment.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=snapshot_entity,
                        relationship_type=EntityReferenceRole.REPOSITORY_SNAPSHOT,
                        created_at=now,
                    ),
                )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="HealthDimension",
                    source_record_id=src_id,
                    reason_code="validation_error",
                    message=exc.message,
                )

        # 2. Normalize persisted recommendations (preserving original priority cleanly)
        for idx, rec in enumerate(assessment.recommendations_json or []):
            if idx >= ctx.max_records:
                break
            if not isinstance(rec, dict):
                continue
            src_id = f"{assessment.id}:rec:{idx}"
            try:
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="HealthRecommendation",
                    source_record_id=src_id,
                    source_run_id=assessment.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=assessment.created_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="HealthRecommendation",
                    source_record_id=src_id,
                    evidence_category=EvidenceCategory.HEALTH_OBSERVATION,
                    title=str(rec.get("title") or f"Health recommendation #{idx + 1}"),
                    description=str(rec.get("action") or ""),
                    raw_severity=str(rec.get("priority")) if rec.get("priority") else None,
                    version_token=assessment.scoring_version,
                    location=None,
                    metadata={
                        "dimension": rec.get("dimension"),
                        "recommendation_index": idx,
                    },
                    provenance=prov,
                    source_created_at=assessment.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=snapshot_entity,
                        relationship_type=EntityReferenceRole.REPOSITORY_SNAPSHOT,
                        created_at=now,
                    ),
                )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="HealthRecommendation",
                    source_record_id=src_id,
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
