"""Adapter normalizing persisted Dependency Discovery & SCA vulnerability records."""

from typing import Dict, Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import (
    DependencyRun,
    DependencyVulnerability,
    RepositoryDependency,
)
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
from backend.app.services.intelligence.entities import (
    build_dependency_entity,
    build_file_entity,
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


class DependencyAnalysisAdapter(EngineNormalizationAdapter):
    """Normalizes DependencyRun inventory and DependencyVulnerability advisories."""

    source_engine = SourceEngine.DEPENDENCY_ANALYSIS

    def _resolve_run(self, ctx: AdapterContext) -> Optional[DependencyRun]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(DependencyRun).where(
                    DependencyRun.id == ctx.source_run_id,
                    DependencyRun.repository_id == ctx.repository_id,
                    DependencyRun.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(DependencyRun)
            .where(
                DependencyRun.repository_id == ctx.repository_id,
                DependencyRun.snapshot_id == ctx.snapshot_id,
                DependencyRun.status == "completed",
            )
            .order_by(desc(DependencyRun.started_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        run = self._resolve_run(ctx)
        if run is None:
            return acc.build()

        now = utc_now()
        deps = list(
            ctx.db.scalars(
                select(RepositoryDependency)
                .where(
                    RepositoryDependency.dependency_run_id == run.id,
                    RepositoryDependency.repository_id == ctx.repository_id,
                    RepositoryDependency.snapshot_id == ctx.snapshot_id,
                )
                .order_by(RepositoryDependency.ecosystem, RepositoryDependency.package_name, RepositoryDependency.id)
                .limit(ctx.max_records)
            ).all()
        )
        dep_entities_by_row_id: Dict[str, NormalizedEntityContract] = {}

        for dep in deps:
            try:
                verify_snapshot_ownership(
                    expected_repository_id=ctx.repository_id,
                    expected_snapshot_id=ctx.snapshot_id,
                    record_repository_id=dep.repository_id,
                    record_snapshot_id=dep.snapshot_id,
                    source_record_type="RepositoryDependency",
                    source_record_id=dep.id,
                )
                dep_entity = acc.add_entity(
                    build_dependency_entity(
                        repository_id=ctx.repository_id,
                        snapshot_id=ctx.snapshot_id,
                        ecosystem=dep.ecosystem,
                        package_name=dep.package_name,
                        resolved_version=dep.resolved_version,
                        source_record_id=dep.id,
                        metadata={
                            "original_package_name": dep.original_package_name,
                            "dependency_type": dep.dependency_type,
                            "is_direct": dep.is_direct,
                            "status": dep.status,
                        },
                        timestamp=now,
                    )
                )
                dep_entities_by_row_id[dep.id] = dep_entity

                manifest_entity: Optional[NormalizedEntityContract] = None
                if dep.manifest_path:
                    manifest_entity = acc.add_entity(
                        build_file_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            file_path=dep.manifest_path,
                            source_record_id=dep.manifest_path,
                            source_record_type="RepositoryDependency.manifest_path",
                            timestamp=now,
                        )
                    )

                location = validate_source_location(
                    file_path=dep.manifest_path,
                    metadata={
                        "lockfile_path": dep.lockfile_path,
                        "version_constraint": dep.version_constraint,
                    },
                )
                provenance = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="RepositoryDependency",
                    source_record_id=dep.id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=dep.created_at,
                    normalized_at=now,
                )
                ver_label = dep.resolved_version or dep.version_constraint or "unspecified"
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="RepositoryDependency",
                    source_record_id=dep.id,
                    evidence_category=EvidenceCategory.DEPENDENCY_RELATIONSHIP,
                    title=f"Dependency {dep.package_name} ({ver_label})",
                    description=(
                        f"Declared {dep.dependency_type} {dep.ecosystem} dependency "
                        f"{dep.package_name} ({ver_label}) in {dep.manifest_path}."
                    ),
                    raw_severity=None,
                    version_token=dep.resolved_version or dep.status,
                    location=location,
                    metadata={
                        "ecosystem": dep.ecosystem,
                        "package_name": dep.package_name,
                        "resolved_version": dep.resolved_version,
                        "version_constraint": dep.version_constraint,
                        "dependency_type": dep.dependency_type,
                        "is_direct": dep.is_direct,
                        "scope": dep.scope,
                        "status": dep.status,
                        "parser_name": dep.parser_name,
                        **(dep.metadata_json or {}),
                    },
                    provenance=provenance,
                    source_created_at=dep.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=dep_entity,
                        relationship_type=EntityReferenceRole.DECLARED_DEPENDENCY,
                        created_at=now,
                    ),
                )
                if manifest_entity is not None:
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=manifest_entity,
                            relationship_type=EntityReferenceRole.MANIFEST_FILE,
                            created_at=now,
                        ),
                    )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="RepositoryDependency",
                    source_record_id=getattr(dep, "id", None),
                    reason_code="validation_error",
                    message=exc.message,
                )

        vulns = list(
            ctx.db.scalars(
                select(DependencyVulnerability)
                .where(
                    DependencyVulnerability.dependency_run_id == run.id,
                    DependencyVulnerability.repository_id == ctx.repository_id,
                    DependencyVulnerability.snapshot_id == ctx.snapshot_id,
                )
                .order_by(DependencyVulnerability.package_name, DependencyVulnerability.advisory_id, DependencyVulnerability.id)
                .limit(ctx.max_records)
            ).all()
        )
        for vuln in vulns:
            try:
                verify_snapshot_ownership(
                    expected_repository_id=ctx.repository_id,
                    expected_snapshot_id=ctx.snapshot_id,
                    record_repository_id=vuln.repository_id,
                    record_snapshot_id=vuln.snapshot_id,
                    source_record_type="DependencyVulnerability",
                    source_record_id=vuln.id,
                )
                dep_entity = (
                    dep_entities_by_row_id.get(vuln.dependency_id)
                    if vuln.dependency_id
                    else None
                )
                if dep_entity is None:
                    dep_entity = acc.add_entity(
                        build_dependency_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            ecosystem=vuln.ecosystem,
                            package_name=vuln.package_name,
                            resolved_version=vuln.resolved_version,
                            source_record_id=vuln.dependency_id or vuln.id,
                            timestamp=now,
                        )
                    )

                manifest_entity = None
                if vuln.manifest_path:
                    manifest_entity = acc.add_entity(
                        build_file_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            file_path=vuln.manifest_path,
                            source_record_id=vuln.manifest_path,
                            source_record_type="DependencyVulnerability.manifest_path",
                            timestamp=now,
                        )
                    )

                location = validate_source_location(
                    file_path=vuln.manifest_path,
                    start_line=vuln.line_number,
                    metadata={"affected_range": vuln.affected_range},
                )
                provenance = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="DependencyVulnerability",
                    source_record_id=vuln.id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=vuln.created_at,
                    normalized_at=now,
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="DependencyVulnerability",
                    source_record_id=vuln.id,
                    evidence_category=EvidenceCategory.DEPENDENCY_VULNERABILITY,
                    title=f"{vuln.advisory_id}: {vuln.package_name}",
                    description=vuln.evidence_summary,
                    raw_severity=vuln.severity,
                    version_token=vuln.fingerprint,
                    location=location,
                    metadata={
                        "advisory_id": vuln.advisory_id,
                        "ecosystem": vuln.ecosystem,
                        "package_name": vuln.package_name,
                        "resolved_version": vuln.resolved_version,
                        "affected_range": vuln.affected_range,
                        "severity_source": vuln.severity_source,
                        "cvss_score": vuln.cvss_score,
                        "remediation_version": vuln.remediation_version,
                        "cve_ids": list(vuln.cve_ids or []),
                        "fingerprint": vuln.fingerprint,
                        **(vuln.metadata_json or {}),
                    },
                    provenance=provenance,
                    source_created_at=vuln.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=dep_entity,
                        relationship_type=EntityReferenceRole.VULNERABLE_DEPENDENCY,
                        created_at=now,
                    ),
                )
                if manifest_entity is not None:
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=manifest_entity,
                            relationship_type=EntityReferenceRole.MANIFEST_FILE,
                            created_at=now,
                        ),
                    )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="DependencyVulnerability",
                    source_record_id=getattr(vuln, "id", None),
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
