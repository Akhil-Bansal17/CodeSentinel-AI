"""Registered asynchronous job handlers delegating to existing CodeSentinel domain engines."""

import json
from typing import Any, Dict, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.models.base import (
    AnalysisFinding,
    DependencyVulnerability,
    Repository,
    RepositorySnapshot,
)
from backend.app.models.job import Job
from backend.app.schemas.remediation import RemediationProposalCreateRequest
from backend.app.schemas.repository import RepositoryCreateRequest, RepositorySourceType
from backend.app.services.analysis.analysis_service import AnalysisService
from backend.app.services.architecture.architecture_service import ArchitectureService
from backend.app.services.audit.runner import AuditRunner
from backend.app.services.dependencies.discovery_service import DependencyDiscoveryService
from backend.app.services.health.health_service import CodebaseHealthService
from backend.app.services.remediation.service import default_remediation_service
from backend.app.services.repository_service import RepositoryService
from backend.app.services.search.indexing_service import CodeIndexingService


def _validate_optional_str(value: Any, field_name: str, *, max_length: int = 128) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Payload field '{field_name}' must be a string.")
    clean = value.strip()
    if not clean:
        raise ValueError(f"Payload field '{field_name}' cannot be empty.")
    if len(clean) > max_length:
        raise ValueError(f"Payload field '{field_name}' exceeds maximum length {max_length}.")
    return clean


def _validate_optional_dict(value: Any, field_name: str) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"Payload field '{field_name}' must be a JSON object.")
    return dict(value)


def _resolve_snapshot_for_job(
    db: Session,
    *,
    repository_id: str,
    snapshot_id: Optional[str] = None,
) -> RepositorySnapshot:
    """Resolve and verify completed snapshot ownership for a job handler."""
    repo = db.scalar(select(Repository).where(Repository.id == repository_id))
    if not repo:
        raise NotFoundError("Repository", repository_id)

    if snapshot_id:
        snap = db.scalars(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == snapshot_id,
                RepositorySnapshot.repository_id == repository_id,
            )
        ).first()
        if not snap:
            raise NotFoundError("RepositorySnapshot", snapshot_id)
        if snap.status != "completed":
            raise EntityValidationError(
                f"Snapshot '{snapshot_id}' has status '{snap.status}' and must be 'completed'.",
                details={"snapshot_id": snapshot_id, "status": snap.status},
            )
        return snap

    latest = db.scalars(
        select(RepositorySnapshot)
        .where(
            RepositorySnapshot.repository_id == repository_id,
            RepositorySnapshot.status == "completed",
        )
        .order_by(desc(RepositorySnapshot.started_at))
        .limit(1)
    ).first()
    if not latest:
        raise EntityValidationError(
            "No completed snapshot is available for this repository.",
            details={"repository_id": repository_id},
        )
    return latest


class RepositoryIngestJobHandler(JobHandler):
    """Handler for repository ingestion and re-ingestion via RepositoryService."""

    job_type = "repository.ingest"
    is_idempotent = True
    requires_repository = False
    description = "Acquire, discover files, compute metrics, and snapshot a GitHub or local repository."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        mode = clean.get("mode")
        if mode is not None and mode not in {"ingest", "reingest"}:
            raise ValueError("Payload field 'mode' must be 'ingest' or 'reingest'.")

        if mode == "reingest" or ("source_type" not in clean and clean.get("mode") == "reingest"):
            local_path = _validate_optional_str(clean.get("local_path"), "local_path", max_length=1024)
            return {"mode": "reingest", "local_path": local_path}

        if "source_type" not in clean:
            # Allow reingest payloads omitting mode when caller targets an existing repository_id
            local_path = _validate_optional_str(clean.get("local_path"), "local_path", max_length=1024)
            return {"mode": "reingest", "local_path": local_path}

        try:
            req = RepositoryCreateRequest(**clean)
        except Exception as exc:
            raise ValueError(f"Invalid repository ingestion payload: {exc}") from exc

        if req.source_type == RepositorySourceType.GITHUB and not (req.source_url and req.source_url.strip()):
            raise ValueError("source_url is required when source_type is 'github'.")
        if req.source_type == RepositorySourceType.LOCAL and not (req.local_path and req.local_path.strip()):
            raise ValueError("local_path is required when source_type is 'local'.")

        return {
            "mode": "ingest",
            "source_type": req.source_type.value,
            "source_url": req.source_url.strip() if req.source_url else None,
            "local_path": req.local_path.strip() if req.local_path else None,
            "name": req.name.strip() if req.name else None,
            "default_branch": req.default_branch.strip() if req.default_branch else None,
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        context.check_cancelled()
        context.update_progress(10.0, stage="validating_source")

        service = RepositoryService(context.db)
        mode = context.payload.get("mode")

        if mode == "reingest" or (context.repository_id and "source_type" not in context.payload):
            if not context.repository_id:
                raise EntityValidationError("repository_id is required for repository re-ingestion jobs.")
            context.update_progress(25.0, stage="reingesting_repository")
            response = await service.reingest_repository(
                context.repository_id,
                local_path=context.payload.get("local_path"),
            )
        else:
            req = RepositoryCreateRequest(
                source_type=RepositorySourceType(context.payload["source_type"]),
                source_url=context.payload.get("source_url"),
                local_path=context.payload.get("local_path"),
                name=context.payload.get("name"),
                default_branch=context.payload.get("default_branch"),
            )
            context.update_progress(25.0, stage="acquiring_and_discovering")
            response = await service.ingest_repository(req)

            # Link newly created repository ID onto job row if initially null
            if context.repository_id is None and response.id:
                job_row = context.db.get(Job, context.job_id)
                if job_row is not None and job_row.repository_id is None:
                    job_row.repository_id = response.id
                    context.db.commit()

        context.check_cancelled("Repository ingestion was cancelled before completion.")
        snap = response.latest_snapshot
        return {
            "repository_id": response.id,
            "snapshot_id": snap.id if snap else None,
            "status": response.status,
            "snapshot_status": snap.status if snap else None,
            "file_count": snap.file_count if snap else 0,
            "source_file_count": snap.source_file_count if snap else 0,
            "total_lines_of_code": snap.total_lines_of_code if snap else 0,
        }


class StaticAnalysisJobHandler(JobHandler):
    """Handler for deterministic AST static code & security analysis."""

    job_type = "analysis.static"
    is_idempotent = True
    requires_repository = True
    description = "Execute deterministic AST static and application security analysis on a repository snapshot."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        return {
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
            "config": _validate_optional_dict(clean.get("config"), "config"),
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for static analysis jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(30.0, stage="running_static_analysis")
        service = AnalysisService(context.db)
        run = await service.execute_analysis_run(
            repository_id=context.repository_id,
            snapshot_id=snap.id,
            config=context.payload.get("config"),
        )

        context.check_cancelled("Static analysis was cancelled before completion.")
        return {
            "analysis_run_id": run.id,
            "repository_id": run.repository_id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "files_discovered": run.files_discovered,
            "files_analyzed": run.files_analyzed,
            "files_skipped": run.files_skipped,
            "findings_count": run.findings_count,
        }


class DependencyScanJobHandler(JobHandler):
    """Handler for deterministic dependency discovery and SCA vulnerability matching."""

    job_type = "dependency.scan"
    is_idempotent = True
    requires_repository = True
    description = "Execute dependency manifest parsing, version resolution, and SCA advisory matching."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        return {
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
            "config": _validate_optional_dict(clean.get("config"), "config"),
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for dependency scan jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(30.0, stage="scanning_dependencies")
        service = DependencyDiscoveryService(context.db)
        run = await service.execute_dependency_run(
            repository_id=context.repository_id,
            snapshot_id=snap.id,
            config=context.payload.get("config"),
        )

        context.check_cancelled("Dependency scan was cancelled before completion.")
        return {
            "dependency_run_id": run.id,
            "repository_id": run.repository_id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "manifest_files_count": run.manifest_files_count,
            "dependencies_discovered": run.dependencies_discovered,
            "dependencies_resolved": run.dependencies_resolved,
            "vulnerabilities_count": run.vulnerabilities_count,
        }


class ArchitectureAnalyzeJobHandler(JobHandler):
    """Handler for deterministic module dependency graph and boundary governance analysis."""

    job_type = "architecture.analyze"
    is_idempotent = True
    requires_repository = True
    description = "Build module dependency graphs, detect cycles, and evaluate architecture policies."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        snapshot_id = _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36)

        policy_override = clean.get("policy_override")
        if policy_override is not None:
            policy_override = _validate_optional_dict(policy_override, "policy_override")
        elif clean.get("policy_json") is not None:
            raw_json = clean.get("policy_json")
            if not isinstance(raw_json, str):
                raise ValueError("Payload field 'policy_json' must be a JSON string.")
            try:
                parsed = json.loads(raw_json)
            except Exception as exc:
                raise ValueError(f"Invalid policy_json payload: {exc}") from exc
            if not isinstance(parsed, dict):
                raise ValueError("Parsed policy_json must be a JSON object.")
            policy_override = parsed

        return {
            "snapshot_id": snapshot_id,
            "policy_override": policy_override,
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for architecture analysis jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(30.0, stage="analyzing_architecture")
        service = ArchitectureService(context.db)
        run = await service.execute_architecture_run(
            repository_id=context.repository_id,
            snapshot_id=snap.id,
            policy_override=context.payload.get("policy_override"),
        )

        context.check_cancelled("Architecture analysis was cancelled before completion.")
        return {
            "architecture_run_id": run.id,
            "repository_id": run.repository_id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "modules_analyzed": run.modules_analyzed,
            "internal_edges_count": run.internal_edges_count,
            "cycles_count": run.cycles_count,
            "violations_count": run.violations_count,
            "policy_configured": run.policy_configured,
        }


class SearchIndexJobHandler(JobHandler):
    """Handler for snapshot code chunking and optional embedding index generation."""

    job_type = "search.index"
    is_idempotent = True
    requires_repository = True
    description = "Chunk source files safely and build persistent search/Q&A index for a repository snapshot."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        force_reindex = clean.get("force_reindex", False)
        if not isinstance(force_reindex, bool):
            raise ValueError("Payload field 'force_reindex' must be a boolean.")
        return {
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
            "force_reindex": force_reindex,
            "local_path_override": _validate_optional_str(
                clean.get("local_path_override"),
                "local_path_override",
                max_length=1024,
            ),
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for search indexing jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(30.0, stage="indexing_source_chunks")
        service = CodeIndexingService(db=context.db)
        run = await service.get_or_create_index(
            repository_id=context.repository_id,
            snapshot_id=snap.id,
            force_reindex=bool(context.payload.get("force_reindex", False)),
            local_path_override=context.payload.get("local_path_override"),
        )

        # CodeIndexingService records run.status='failed' instead of re-raising; propagate explicitly
        if run.status == "failed":
            raise RuntimeError(run.failure_reason or run.failure_code or "Search indexing run failed.")

        context.check_cancelled("Search indexing was cancelled before completion.")
        return {
            "index_run_id": run.id,
            "repository_id": run.repository_id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "chunk_count": run.chunk_count,
            "files_indexed": run.files_indexed,
            "files_skipped": run.files_skipped,
            "embedding_provider": run.embedding_provider,
        }


class HealthAssessJobHandler(JobHandler):
    """Handler for deterministic multi-pillar codebase health scoring."""

    job_type = "health.assess"
    is_idempotent = True
    requires_repository = True
    description = "Compute and persist explainable codebase health scores from completed snapshot runs."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        return {
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
        }

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for health assessment jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(40.0, stage="computing_health_score")
        service = CodebaseHealthService(context.db)
        assessment = service.get_or_compute_health(
            repository_id=context.repository_id,
            snapshot_id=snap.id,
        )

        context.check_cancelled("Health assessment was cancelled before completion.")
        return {
            "assessment_id": assessment.id,
            "repository_id": assessment.repository_id,
            "snapshot_id": assessment.snapshot_id,
            "status": assessment.status,
            "overall_score": assessment.overall_score,
            "scoring_version": assessment.scoring_version,
        }


class RemediationProposalJobHandler(JobHandler):
    """Handler for synthesizing and validating non-destructive remediation proposals."""

    job_type = "remediation.propose"
    is_idempotent = False
    requires_repository = True
    description = "Synthesize and validate a reviewable patch proposal for a persisted finding without applying it."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        finding_id = _validate_optional_str(clean.get("finding_id"), "finding_id", max_length=36)
        if not finding_id:
            raise ValueError("Payload field 'finding_id' is required.")
        return {
            "finding_id": finding_id,
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
            "override_strategy_id": _validate_optional_str(
                clean.get("override_strategy_id"),
                "override_strategy_id",
                max_length=128,
            ),
            "notes": _validate_optional_str(clean.get("notes"), "notes", max_length=500),
        }

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for remediation proposal jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="validating_finding_ownership")

        repo = context.db.scalar(select(Repository).where(Repository.id == context.repository_id))
        if not repo:
            raise NotFoundError("Repository", context.repository_id)

        finding_id = context.payload["finding_id"]
        finding = context.db.scalar(
            select(AnalysisFinding).where(
                AnalysisFinding.id == finding_id,
                AnalysisFinding.repository_id == context.repository_id,
            )
        )
        if not finding:
            finding = context.db.scalar(
                select(DependencyVulnerability).where(
                    DependencyVulnerability.id == finding_id,
                    DependencyVulnerability.repository_id == context.repository_id,
                )
            )
        if not finding:
            raise NotFoundError(
                "Finding",
                finding_id,
                details={"repository_id": context.repository_id},
            )

        requested_snapshot_id = context.payload.get("snapshot_id")
        if requested_snapshot_id:
            _resolve_snapshot_for_job(
                context.db,
                repository_id=context.repository_id,
                snapshot_id=requested_snapshot_id,
            )

        context.update_progress(35.0, stage="synthesizing_and_validating_patch")
        req = RemediationProposalCreateRequest(
            repository_id=context.repository_id,
            finding_id=finding_id,
            snapshot_id=requested_snapshot_id,
            override_strategy_id=context.payload.get("override_strategy_id"),
            notes=context.payload.get("notes"),
        )
        proposal = await default_remediation_service.create_proposal(
            db=context.db,
            req=req,
            user_id="worker",
        )

        context.update_progress(90.0, stage="recording_validation_results")
        context.check_cancelled("Remediation proposal job was cancelled before completion.")

        validations = list(proposal.validations or [])
        failed_checks = [
            {
                "check_id": v.check_id,
                "check_name": v.check_name,
                "diagnostic": v.diagnostic_message or v.explanation,
            }
            for v in validations
            if v.status == "FAILED"
        ]
        validation_passed = proposal.status == "VALIDATED" and len(failed_checks) == 0

        return {
            "proposal_id": proposal.id,
            "repository_id": proposal.repository_id,
            "snapshot_id": proposal.snapshot_id,
            "finding_id": proposal.finding_id,
            "finding_type": proposal.finding_type,
            "remediation_rule_id": proposal.remediation_rule_id,
            "file_path": proposal.file_path,
            "status": proposal.status,
            "proposal_status": proposal.status,
            "validation_passed": validation_passed,
            "partial_failure": not validation_passed,
            "failed_checks": failed_checks,
            "checks_total": len(validations),
            "applied": False,
            "requires_human_approval": True,
        }


class CiCdAuditJobHandler(JobHandler):
    """Handler for multi-pillar CI/CD security audit execution and SARIF/Markdown synthesis."""

    job_type = "cicd.audit"
    is_idempotent = True
    requires_repository = True
    description = "Execute multi-pillar audit checks and generate persisted SARIF and Markdown reports."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        return {
            "snapshot_id": _validate_optional_str(clean.get("snapshot_id"), "snapshot_id", max_length=36),
        }

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        if not context.repository_id:
            raise EntityValidationError("repository_id is required for CI/CD audit jobs.")

        context.check_cancelled()
        context.update_progress(10.0, stage="resolving_snapshot")
        snap = _resolve_snapshot_for_job(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=context.payload.get("snapshot_id"),
        )

        context.update_progress(35.0, stage="executing_audit_pillars")
        audit_resp = AuditRunner.execute_audit(
            context.db,
            repository_id=context.repository_id,
            snapshot_id=snap.id,
        )

        context.update_progress(90.0, stage="preserving_audit_reports")
        context.check_cancelled("CI/CD audit job was cancelled before completion.")

        partial_failure = bool(
            audit_resp.summary.error > 0
            or audit_resp.summary.skipped > 0
            or audit_resp.summary.unsupported > 0
        )

        return {
            "audit_id": audit_resp.id,
            "repository_id": audit_resp.repository_id,
            "snapshot_id": audit_resp.snapshot_id,
            "status": audit_resp.status,
            "overall_status": audit_resp.overall_status,
            "total_checks": audit_resp.summary.total_checks,
            "passed_checks": audit_resp.summary.passed,
            "failed_checks": audit_resp.summary.failed,
            "warning_checks": audit_resp.summary.warning,
            "skipped_checks": audit_resp.summary.skipped,
            "error_checks": audit_resp.summary.error,
            "total_findings": audit_resp.summary.total_findings,
            "findings_by_severity": dict(audit_resp.summary.findings_by_severity or {}),
            "partial_failure": partial_failure,
            "has_sarif": bool(audit_resp.sarif_json),
            "has_markdown": bool(audit_resp.markdown_report),
        }
