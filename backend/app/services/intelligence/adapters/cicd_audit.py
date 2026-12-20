"""Adapter normalizing persisted CI/CD & Governance AuditRun findings and checks."""

from typing import Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import AuditRun, RepositorySnapshot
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
from backend.app.services.intelligence.entities import (
    build_file_entity,
    build_snapshot_entity,
)
from backend.app.services.intelligence.evidence import (
    build_evidence_entity_link,
    build_normalized_evidence,
)
from backend.app.services.intelligence.provenance import (
    attach_provenance,
    verify_snapshot_ownership,
)
from backend.app.services.intelligence.validation import validate_source_location


class CicdAuditAdapter(EngineNormalizationAdapter):
    """Normalizes persisted AuditRun checks and findings bound to a snapshot."""

    source_engine = SourceEngine.CICD_AUDIT

    def _resolve_audit(self, ctx: AdapterContext) -> Optional[AuditRun]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(AuditRun).where(
                    AuditRun.id == ctx.source_run_id,
                    AuditRun.repository_id == ctx.repository_id,
                    AuditRun.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(AuditRun)
            .where(
                AuditRun.repository_id == ctx.repository_id,
                AuditRun.snapshot_id == ctx.snapshot_id,
            )
            .order_by(desc(AuditRun.created_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        audit = self._resolve_audit(ctx)
        if audit is None:
            return acc.build()

        now = utc_now()
        try:
            verify_snapshot_ownership(
                expected_repository_id=ctx.repository_id,
                expected_snapshot_id=ctx.snapshot_id,
                record_repository_id=audit.repository_id,
                record_snapshot_id=audit.snapshot_id,
                source_record_type="AuditRun",
                source_record_id=audit.id,
            )
        except EntityValidationError as exc:
            acc.reject(
                source_record_type="AuditRun",
                source_record_id=audit.id,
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

        # Normalize audit findings JSON entries
        for idx, item in enumerate(audit.findings_json or []):
            if idx >= ctx.max_records:
                break
            if not isinstance(item, dict):
                continue
            rule_id = str(item.get("rule_id") or f"AUDIT-{idx}")
            fp = str(item.get("fingerprint") or idx)
            src_id = f"{audit.id}:finding:{idx}:{rule_id}"
            file_path = item.get("file_path")
            try:
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="AuditFindingItem",
                    source_record_id=src_id,
                    source_run_id=audit.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=audit.created_at,
                    normalized_at=now,
                )
                location = validate_source_location(
                    file_path=file_path,
                    start_line=item.get("start_line"),
                    start_column=item.get("start_column"),
                    end_line=item.get("end_line"),
                    end_column=item.get("end_column"),
                    metadata={"rule_id": rule_id},
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="AuditFindingItem",
                    source_record_id=src_id,
                    evidence_category=EvidenceCategory.CICD_AUDIT_FINDING,
                    title=str(item.get("rule_name") or rule_id),
                    description=str(item.get("evidence_summary") or item.get("description") or ""),
                    raw_severity=item.get("severity"),
                    version_token=fp,
                    location=location,
                    metadata={
                        "rule_id": rule_id,
                        "category": item.get("category"),
                        "confidence": item.get("confidence"),
                        "fingerprint": item.get("fingerprint"),
                    },
                    provenance=prov,
                    source_created_at=audit.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                if location and location.file_path:
                    file_entity = acc.add_entity(
                        build_file_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            file_path=location.file_path,
                            source_record_id=src_id,
                            source_record_type="AuditFindingItem.file_path",
                            timestamp=now,
                        )
                    )
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=file_entity,
                            relationship_type=EntityReferenceRole.AFFECTED_FILE,
                            confidence=item.get("confidence"),
                            created_at=now,
                        ),
                    )
                else:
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
                    source_record_type="AuditFindingItem",
                    source_record_id=src_id,
                    reason_code="validation_error",
                    message=exc.message,
                )

        # Normalize failed/warning audit gate checks where explicit severity is absent -> None
        for idx, chk in enumerate(audit.checks_json or []):
            if idx >= ctx.max_records:
                break
            if not isinstance(chk, dict):
                continue
            chk_status = str(chk.get("status") or "").upper()
            if chk_status not in ("FAILED", "WARNING"):
                continue
            check_id = str(chk.get("check_id") or f"CHECK-{idx}")
            src_id = f"{audit.id}:check:{check_id}"
            try:
                prov = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="AuditCheckItem",
                    source_record_id=src_id,
                    source_run_id=audit.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=audit.created_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="AuditCheckItem",
                    source_record_id=src_id,
                    evidence_category=EvidenceCategory.CICD_AUDIT_FINDING,
                    title=f"{check_id}: {chk.get('name', check_id)} ({chk_status})",
                    description=str(chk.get("description") or ""),
                    raw_severity=None,
                    version_token=audit.overall_status,
                    location=None,
                    metadata={
                        "check_id": check_id,
                        "category": chk.get("category"),
                        "check_status": chk_status,
                        "details": chk.get("details") or {},
                    },
                    provenance=prov,
                    source_created_at=audit.created_at,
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
                    source_record_type="AuditCheckItem",
                    source_record_id=src_id,
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
