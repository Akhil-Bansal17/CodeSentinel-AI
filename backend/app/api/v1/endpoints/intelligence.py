"""Versioned Repository Intelligence Orchestration REST endpoints under /api/v1."""

from typing import Optional

from fastapi import APIRouter, Body, Depends, Header, Query, status
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.intelligence import (
    IntelligenceRunStep,
    RepositoryIntelligenceRun,
    TERMINAL_INTELLIGENCE_STATUSES,
)
from backend.app.schemas.intelligence import (
    IntelligenceAggregatedResultResponse,
    IntelligenceRunCancelRequest,
    IntelligenceRunCreateRequest,
    IntelligenceRunDetailResponse,
    IntelligenceRunListResponse,
    IntelligenceRunRetryRequest,
    IntelligenceRunSummaryResponse,
    IntelligenceStepResponse,
)
from backend.app.services.intelligence.aggregator import IntelligenceAggregatorService
from backend.app.services.intelligence.orchestrator import (
    IntelligenceOrchestratorService,
    calculate_intelligence_progress,
)

repo_intelligence_router = APIRouter(
    prefix="/repositories/{repository_id}/intelligence-runs",
    tags=["Repository Intelligence"],
)
intelligence_router = APIRouter(
    prefix="/intelligence-runs",
    tags=["Repository Intelligence"],
)


def _serialize_step(step: IntelligenceRunStep) -> IntelligenceStepResponse:
    job = step.job
    return IntelligenceStepResponse(
        id=step.id,
        intelligence_run_id=step.intelligence_run_id,
        capability=step.capability,
        stage_group=step.stage_group,
        execution_order=step.execution_order,
        status=step.status,
        depends_on=list(step.depends_on_json or []),
        wait_for_completion=list(step.wait_for_completion_json or []),
        job_id=step.job_id,
        job_status=job.status if job else None,
        job_progress_percent=job.progress_percent if job else None,
        job_current_stage=job.current_stage if job else None,
        job_started_at=job.started_at if job else None,
        job_completed_at=job.completed_at if job else None,
        job_error_code=job.error_code if job else None,
        job_error_summary=job.error_summary if job else None,
        job_retry_count=job.retry_count if job else None,
        job_max_retries=job.max_retries if job else None,
        result_ref=step.result_ref_json,
        created_at=step.created_at,
        updated_at=step.updated_at,
    )


def _live_progress(run: RepositoryIntelligenceRun) -> float:
    if run.status in {s.value for s in TERMINAL_INTELLIGENCE_STATUSES}:
        return float(run.progress_percent)
    steps = list(run.steps or [])
    jobs_by_id = {s.job.id: s.job for s in steps if s.job is not None}
    return calculate_intelligence_progress(
        steps,
        previous_progress=float(run.progress_percent or 0.0),
        jobs_by_id=jobs_by_id,
    )


def _serialize_summary(run: RepositoryIntelligenceRun) -> IntelligenceRunSummaryResponse:
    steps = sorted(run.steps or [], key=lambda s: s.execution_order)
    return IntelligenceRunSummaryResponse(
        id=run.id,
        repository_id=run.repository_id,
        snapshot_id=run.snapshot_id,
        status=run.status,
        progress_percent=_live_progress(run),
        current_stage=run.current_stage,
        requested_capabilities=list(run.requested_capabilities_json or []),
        cancel_requested=run.cancel_requested,
        error_code=run.error_code,
        error_summary=run.error_summary,
        idempotency_key=run.idempotency_key,
        initiated_by=run.initiated_by,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
        summary_json=dict(run.summary_json or {}),
        steps=[_serialize_step(s) for s in steps],
    )


def _serialize_detail(db: Session, run: RepositoryIntelligenceRun) -> IntelligenceRunDetailResponse:
    summary = _serialize_summary(run)
    aggregated = IntelligenceAggregatorService(db).aggregate_run(run)
    return IntelligenceRunDetailResponse(
        **summary.model_dump(),
        aggregated=IntelligenceAggregatedResultResponse(**aggregated),
    )


@repo_intelligence_router.post(
    "",
    response_model=IntelligenceRunDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start a coordinated repository intelligence assessment",
)
def create_intelligence_run(
    repository_id: str,
    request: Optional[IntelligenceRunCreateRequest] = Body(default=None),
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Create a persistent RepositoryIntelligenceRun and enqueue initial DAG stages asynchronously."""
    req = request or IntelligenceRunCreateRequest()
    idem = (idempotency_key_header or "").strip() or req.idempotency_key
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.create_intelligence_run(
        repository_id,
        capabilities=req.capabilities,
        snapshot_id=req.snapshot_id,
        reingest=req.reingest,
        include_cicd_audit=req.include_cicd_audit,
        local_path=req.local_path,
        force_reindex=req.force_reindex,
        policy_json=req.policy_json,
        idempotency_key=idem,
        max_child_retries=req.max_child_retries,
    )
    return _serialize_detail(db, run)


@repo_intelligence_router.get(
    "",
    response_model=IntelligenceRunListResponse,
    summary="List repository intelligence assessments",
)
def list_intelligence_runs(
    repository_id: str,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> IntelligenceRunListResponse:
    """List persisted intelligence runs for a repository newest-first."""
    orchestrator = IntelligenceOrchestratorService(db)
    items, total = orchestrator.list_runs_for_repository(
        repository_id,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return IntelligenceRunListResponse(
        items=[_serialize_summary(r) for r in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@intelligence_router.get(
    "/{run_id}",
    response_model=IntelligenceRunDetailResponse,
    summary="Retrieve full intelligence run status, steps, and aggregated results",
)
def get_intelligence_run(
    run_id: str,
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Return full lifecycle telemetry, child job states, and grounded cross-engine evidence."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    return _serialize_detail(db, run)


@intelligence_router.post(
    "/{run_id}/cancel",
    response_model=IntelligenceRunDetailResponse,
    summary="Cooperatively cancel an active intelligence run",
)
def cancel_intelligence_run(
    run_id: str,
    request: Optional[IntelligenceRunCancelRequest] = Body(default=None),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Mark an intelligence run cancelling/cancelled and propagate cancellation to child jobs."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.cancel_run(run_id, reason=request.reason if request else None)
    return _serialize_detail(db, run)


@intelligence_router.post(
    "/{run_id}/retry",
    response_model=IntelligenceRunDetailResponse,
    summary="Retry eligible failed operations in an intelligence run",
)
def retry_intelligence_run(
    run_id: str,
    request: Optional[IntelligenceRunRetryRequest] = Body(default=None),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Retry failed or blocked capabilities without rerunning already-succeeded operations."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.retry_failed_steps(
        run_id,
        capabilities=request.capabilities if request else None,
    )
    return _serialize_detail(db, run)
